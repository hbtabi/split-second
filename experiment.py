"""Run the same comparison workflow against local models or live Archil forks."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import gzip
from http.client import HTTPException
import json
import os
from pathlib import Path
import secrets
import sys
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from traffic import DURATION, LocalModel, Plan, Simulation, Sumo, recommendation

ROOT = Path(__file__).resolve().parent
WORKER_PORT = 8000
STEP = 5
BATCH = 60
CONTROL_URLS = {
    "aws-us-east-1": "https://control.green.us-east-1.aws.prod.archil.com",
    "aws-us-west-2": "https://control.green.us-west-2.aws.prod.archil.com",
    "aws-eu-west-1": "https://control.green.eu-west-1.aws.prod.archil.com",
    "gcp-us-central1": "https://control.blue.us-central1.gcp.prod.archil.com",
}


def settings():
    values = {}
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text().splitlines():
            name, sep, value = line.strip().removeprefix("export ").partition("=")
            if sep and name.strip() in {"ARCHIL_API_KEY", "ARCHIL_REGION"}:
                values[name.strip()] = value.strip().strip('"\'')
    return {
        "api_key": os.environ.get("ARCHIL_API_KEY") or values.get("ARCHIL_API_KEY"),
        "region": os.environ.get("ARCHIL_REGION") or values.get("ARCHIL_REGION", "aws-us-east-1"),
    }


def request(origin, path, token, body=None, *, wait=75, attempt_timeout=25, retry_delay=.65):
    deadline = monotonic() + wait
    headers = {"X-Split-Token": token, "Connection": "close", "Content-Type": "application/json",
               "Accept-Encoding": "gzip"}
    data = None if body is None else json.dumps(body).encode()
    while True:
        try:
            remaining = deadline - monotonic()
            with urlopen(Request(origin + path, data=data, headers=headers),
                         timeout=max(1, min(attempt_timeout, remaining))) as response:
                payload = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    payload = gzip.decompress(payload)
                return json.loads(payload)
        except HTTPError as error:
            transient = {408, 429, 500, 502, 503, 504}
            if path == "/health":
                transient |= {404, 409}
            if error.code not in transient or monotonic() >= deadline:
                raise RuntimeError(f"Worker {path} returned HTTP {error.code}") from error
        except (OSError, HTTPException, EOFError, json.JSONDecodeError) as error:
            if monotonic() >= deadline:
                raise RuntimeError(f"Worker {path} did not return complete frames ({type(error).__name__})") from error
        sleep(retry_delay)


def cleanup(sandbox):
    try:
        sandbox.stop().delete()
    except Exception as error:
        print(f"Archil cleanup for {sandbox.id}: {type(error).__name__}", file=sys.stderr)


def cleanup_run(client, label, audit):
    # Resolve the run by name so a fork accepted during a lost HTTP response is also found.
    sandboxes = client.sandboxes.list(name_prefix=label)
    children = [sandbox for sandbox in sandboxes if sandbox.name.startswith(label + "-")]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(cleanup, children))
    for sandbox in sandboxes:
        if sandbox.name == label:
            cleanup(sandbox)
    remaining = [sandbox for sandbox in client.sandboxes.list(name_prefix=label) if sandbox.status != "deleted"]
    audit.update({"tracked_sandboxes": len(sandboxes), "remaining": len(remaining),
                  "running": sum(sandbox.status == "running" for sandbox in remaining)})
    if remaining:
        raise RuntimeError(f"Archil cleanup left {len(remaining)} sandboxes for run {label}")


def ms(start, end):
    return round((end - start) * 1000)


def run_archil(pressure, emit, *, proof_only=False, keep=False, pace=0.25, fixed_freeze=False):
    config = settings()
    if not config["api_key"]:
        raise RuntimeError("Set ARCHIL_API_KEY in the project's .env")
    try:
        from archil import Archil
        from httpx import Client
    except ImportError as error:
        raise RuntimeError("Install requirements-archil.txt to run live forks") from error

    token = secrets.token_hex(32)
    label = f"split-{secrets.token_hex(4)}"
    audit = {}
    control_url = CONTROL_URLS.get(config["region"])
    if not control_url:
        raise RuntimeError(f"Unsupported Archil region {config['region']}")
    with Archil(**config, timeout=60) as client, ExitStack() as resources:
        resources.callback(cleanup_run, client, label, audit)
        emit("stage", {"stage": "booting"})
        source = client.sandboxes.create(name=label, base_image="python:3.12-bookworm", vcpu_count=1,
                                         mem_size_mib=1024, max_ttl_seconds=900, idle_ttl_seconds=300,
                                         on_timeout="delete")
        setup = source.exec("mkdir -p /app", timeout_seconds=10)
        if setup.exit_code:
            raise RuntimeError("Could not create the SUMO worker directory")
        for name in ("worker.py", "traffic.py", "requirements-sumo.txt"):
            source.files.upload_file(str(ROOT / name), f"/app/{name}")
        install_command = (
            "apt-get update && apt-get install -y --no-install-recommends "
            "libgl1 libglib2.0-0 libxrender1 libxext6 && rm -rf /var/lib/apt/lists/* "
            "&& python -m pip install --no-cache-dir --disable-pip-version-check -r requirements-sumo.txt "
            "&& python -c 'import libsumo' && netconvert --version"
        )
        install = source.exec(install_command, cwd="/app", timeout_seconds=240)
        if install.exit_code:
            raise RuntimeError(f"SUMO installation failed: {install.stderr[-700:]}")
        freeze_flag = " --fixed-freeze" if fixed_freeze else ""
        process = source.run(f"exec python worker.py --pressure {pressure}{freeze_flag} > /tmp/split-worker.log 2>&1",
                             cwd="/app", env={"SPLIT_WORKER_TOKEN": token})
        process.disconnect()
        source_url = "https://" + source.expose_port(WORKER_PORT)
        try:
            frozen = request(source_url, "/state", token, wait=50)
        except RuntimeError as error:
            log = source.exec("tail -30 /tmp/split-worker.log", timeout_seconds=10)
            raise RuntimeError(f"SUMO service did not start: {log.stdout[-1000:]}") from error

        plans = tuple(Plan(p["id"], p["name"], tuple(p["greens"])) for p in frozen["proof"]["plans"])
        plans = (plans[0], plans[-1]) if proof_only else plans
        warmup = frozen["warmup"]
        emit("freeze", {"frame": frozen["current"], "plans": [p.payload() for p in plans], "warmup": warmup})
        pause_start = monotonic()
        origin = source.pause()
        if not origin.checkpoint:
            raise RuntimeError("Archil did not return a committed checkpoint")
        fork_plans = plans[1:] if proof_only else plans
        # The SDK fork wrapper calls pause again. Time the documented non-blocking REST POST directly.
        with Client(base_url=control_url, headers={"Authorization": f"Bearer {config['api_key']}"},
                    timeout=60, http2=True) as control, ThreadPoolExecutor(max_workers=len(fork_plans)) as pool:
            def fork(plan):
                started = monotonic()
                response = control.post(f"/api/sandboxes/{origin.id}/fork", params={"wait": "false"},
                                        json={"name": f"{label}-{plan.id.lower()}", "checkpoint": origin.checkpoint})
                ended = monotonic()
                if response.status_code != 202:
                    raise RuntimeError(f"Archil fork for plan {plan.id} returned HTTP {response.status_code}")
                return response.json()["data"]["sandbox_id"], started, ended

            acknowledgements = list(pool.map(fork, fork_plans))
        fork_start = min(started for _, started, _ in acknowledgements)
        fork_end = max(ended for _, _, ended in acknowledgements)
        branch_ids = ([source.id] if proof_only else []) + [ident for ident, _, _ in acknowledgements]
        emit("stage", {"stage": "reconnecting"})

        with ThreadPoolExecutor(max_workers=len(plans)) as pool:
            def reach(ident):
                if ident == source.id:
                    origin.resume(wait=False)
                    host = source_url
                else:
                    host = "https://" + client.sandboxes.get(ident).expose_port(WORKER_PORT)
                request(host, "/health", token, attempt_timeout=5, retry_delay=.25)
                return host, monotonic()

            endpoints = list(pool.map(reach, branch_ids))
            hosts = [host for host, _ in endpoints]
            reached = max(ended for _, ended in endpoints)
            if len(set(hosts)) != len(plans) or len(set(branch_ids)) != len(plans):
                raise RuntimeError("Archil returned overlapping branches")
            snapshots = list(pool.map(lambda host: request(host, "/state", token, wait=45), hosts))
            if any(snapshot != frozen for snapshot in snapshots):
                raise RuntimeError("Fork proof failed: memory, traffic, or future demand differs")
            verified = monotonic()
            timings = {"pause_ms": ms(pause_start, fork_start), "fork_api_ms": ms(fork_start, fork_end),
                       "boot_reachable_ms": ms(fork_end, reached), "state_verified_ms": ms(reached, verified),
                       "ready_ms": ms(fork_start, reached), "freeze_to_verified_ms": ms(pause_start, verified),
                       "per_fork_api_ms": {plan.id: ms(started, ended)
                                           for plan, (_, started, ended) in zip(fork_plans, acknowledgements)}}
            proof = {**frozen["proof"], "source": source.id, "branches": branch_ids,
                     "matching_copies": len(branch_ids), "fork_count": len(fork_plans), "timings": timings}
            if proof_only and keep:
                proof["public_urls"] = hosts
            emit("proof", proof)
            list(pool.map(lambda pair: request(pair[0], "/plan", token, pair[1].payload()), zip(hosts, plans)))

            frames_by_time = {}

            def frames_at(target):
                if target not in frames_by_time:
                    targets = list(range(target, min(DURATION, target + BATCH - STEP) + 1, STEP))
                    batches = pool.map(lambda host: request(host, "/series", token, {"targets": targets}), hosts)
                    frames_by_time.update(zip(targets, zip(*batches, strict=True), strict=True))
                return list(frames_by_time.pop(target))

            result = compare(pressure, "archil", plans, frozen["current"], proof, frames_at, emit, pace, warmup)
        if proof_only and len({(frame["avg"], frame["side"]) for frame in result["rounds"][-1]}) < 2:
            raise RuntimeError("Both plans produced the same final wait metrics")
        if keep:
            resources.pop_all()
    result["cleanup"] = audit if not keep else {"kept": True}
    return result


def run_local(pressure, emit, *, sumo=False, pace=0, fixed_freeze=False):
    engine = Sumo if sumo else LocalModel
    # libsumo allows one instance per process. Exercise each plan sequentially in local SUMO mode.
    if sumo:
        series = {}
        for index in range(4):
            sim = Simulation(pressure, engine, fixed_freeze=fixed_freeze)
            try:
                if index == 0:
                    proof = sim.proof
                    initial = sim.frozen
                    plans = sim.candidates
                    warmup = sim.warmup_frames
                    emit("freeze", {"frame": initial, "plans": [p.payload() for p in plans], "warmup": warmup})
                expectation = {k: v for k, v in proof.items() if k != "memory_sha256"}
                if any(sim.proof[key] != val for key, val in expectation.items()):
                    raise RuntimeError("Local SUMO starting states disagree")
                sim.configure(plans[index])
                for target in range(STEP, DURATION + 1, STEP):
                    series.setdefault(target, []).append(sim.advance(target))
            finally:
                sim.engine.close()
        return compare(pressure, "sumo", plans, initial, proof, series.__getitem__, emit, pace, warmup)

    sims = [Simulation(pressure, engine, fixed_freeze=fixed_freeze) for _ in range(4)]
    first = sims[0]
    plans = first.candidates
    for sim, plan in zip(sims, plans):
        sim.configure(plan)
    emit("freeze", {"frame": first.frozen, "plans": [p.payload() for p in plans], "warmup": first.warmup_frames})
    return compare(pressure, "local", plans, first.frozen, first.proof,
                   lambda target: [sim.advance(target) for sim in sims], emit, pace, first.warmup_frames)


def compare(pressure, mode, plans, initial, proof, frames_at, emit, pace, warmup):
    rounds = [[initial] * len(plans)]
    for target in range(STEP, DURATION + 1, STEP):
        started = monotonic()
        frames = frames_at(target)
        if {frame["t"] for frame in frames} != {target} or len({frame["sample"] for frame in frames}) != 1:
            raise RuntimeError("Branches lost the shared clock or arrival cohort")
        rounds.append(frames)
        emit("frames", {"frames": frames})
        sleep(max(0, pace - (monotonic() - started)))
    return {"version": 1, "pressure": pressure, "mode": mode, "plans": [p.payload() for p in plans],
            "proof": proof, "warmup": warmup, "rounds": rounds, "winner": recommendation(plans, rounds[-1])}
