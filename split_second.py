"""Command-line proof, comparison server, and JSON replay exporter."""

import argparse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sys
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit

from experiment import ROOT, run_archil, run_local

WEB = ROOT / "web"
ASSETS = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}


def write_replay(output, replay):
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(output.suffix + ".tmp")
    temp.write_text(json.dumps(replay, separators=(",", ":")))
    temp.replace(output)


def offline(output, recordings=()):
    replays = [json.loads(path.read_text()) for path in recordings]
    if not replays:
        replays = [run_local(pressure, lambda *_: None) for pressure in (15, 35, 80)]
    replays.sort(key=lambda replay: replay["pressure"])
    html = (WEB / "index.html").read_text()
    html = html.replace('<link rel="stylesheet" href="/app.css">', '<style>' + (WEB / "app.css").read_text() + "</style>")
    inline = json.dumps(replays, separators=(",", ":")).replace("<", r"\u003c")
    entry = "<script>window.SPLIT_REPLAYS=" + inline + ";</script>"
    entry += "<script>" + (WEB / "app.js").read_text() + "</script>"
    html = html.replace('  <script defer src="/app.js"></script>\n', "")
    html = html.replace("</body>", entry + "</body>")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html)


@dataclass
class Job:
    events: list = field(default_factory=list)
    done: bool = False

    def emit(self, event, data):
        self.events.append({"event": event, **data})


def make_handler(mode, pace, replay_root, *, fixed_freeze=False):
    lock = Lock()
    jobs = {}
    preview = run_local(35, lambda *_: None, fixed_freeze=fixed_freeze)

    def start(ident, job, pressure):
        try:
            if mode == "archil":
                result = run_archil(pressure, job.emit, pace=pace, fixed_freeze=fixed_freeze)
            else:
                result = run_local(pressure, job.emit, sumo=mode == "sumo", pace=pace, fixed_freeze=fixed_freeze)
            write_replay(replay_root / f"{ident}.json", result)
            job.emit("result", {"winner": result["winner"], "replay": f"/api/replays/{ident}"})
        except RuntimeError as error:
            job.emit("error", {"message": str(error)})
        except Exception as error:
            print(f"Run {ident}: {type(error).__name__}", file=sys.stderr)
            job.emit("error", {"message": f"{mode.capitalize()} run failed ({type(error).__name__})."})
        finally:
            job.done = True

    class Handler(BaseHTTPRequestHandler):
        def respond(self, body, mime="application/json", status=200):
            if not isinstance(body, bytes):
                body = json.dumps(body, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def is_local(self):
            authority = self.headers.get("Host", "")
            return authority in {f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}"}

        def do_GET(self):
            if not self.is_local():
                self.respond({"error": "Use localhost"}, status=403)
                return
            split = urlsplit(self.path)
            path = split.path
            if path in ASSETS:
                file, mime = ASSETS[path]
                self.respond((WEB / file).read_bytes(), f"{mime}; charset=utf-8")
            elif path == "/api/config":
                self.respond({"mode": mode, "preview": {"plans": preview["plans"], "frame": preview["rounds"][0][0]}})
            elif path.startswith("/api/runs/"):
                ident = path.removeprefix("/api/runs/")
                try:
                    cursor = max(0, int(parse_qs(split.query).get("cursor", ["0"])[0]))
                except ValueError:
                    self.respond({"error": "Invalid cursor"}, status=400)
                    return
                job = jobs.get(ident)
                if job is None:
                    self.respond({"error": "Run not found"}, status=404)
                    return
                end = len(job.events)
                self.respond({"events": job.events[cursor:end], "cursor": end,
                              "done": job.done and end == len(job.events)})
            elif path.startswith("/api/replays/"):
                ident = path.removeprefix("/api/replays/")
                file = replay_root / f"{ident}.json"
                if len(ident) == 12 and all(c in "0123456789abcdef" for c in ident) and file.is_file():
                    self.respond(file.read_bytes())
                else:
                    self.respond({"error": "Replay not found"}, status=404)
            else:
                self.respond({"error": "Not found"}, status=404)

        def do_POST(self):
            origin = self.headers.get("Origin")
            if not self.is_local() or (origin and origin != f"http://{self.headers['Host']}"):
                self.respond({"error": "Use the local web app"}, status=403)
                return
            if self.path != "/api/runs":
                self.respond({"error": "Not found"}, status=404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024 or self.headers.get_content_type() != "application/json":
                    raise ValueError("Expected JSON")
                pressure = json.loads(self.rfile.read(length))["pressure"]
                if type(pressure) is not int or not 0 <= pressure <= 100:
                    raise ValueError("Pressure must be 0–100")
            except (KeyError, TypeError, ValueError) as error:
                self.respond({"error": str(error)}, status=400)
                return
            with lock:
                if any(not job.done for job in jobs.values()):
                    self.respond({"error": "A comparison is already running"}, status=409)
                    return
                while len(jobs) >= 4:
                    del jobs[next(iter(jobs))]
                ident = secrets.token_hex(6)
                job = jobs[ident] = Job()
                Thread(target=start, args=(ident, job, pressure), daemon=True).start()
            self.respond({"id": ident}, status=202)

        def log_message(self, format, *args):
            pass

    return Handler


def pressure_arg(value):
    value = int(value)
    if not 0 <= value <= 100:
        raise argparse.ArgumentTypeError("must be from 0 to 100")
    return value


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Open the interactive comparison dashboard")
    mode = serve.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_const", const="archil", dest="mode")
    mode.add_argument("--sumo", action="store_const", const="sumo", dest="mode")
    serve.set_defaults(mode="local")
    serve.add_argument("--port", type=int, default=8060)
    serve.add_argument("--pace", type=float, default=.26)
    serve.add_argument("--runs", type=Path, default=ROOT / "runs")
    proof = sub.add_parser("proof", help="Verify two live in-memory Archil copies")
    proof.add_argument("--pressure", type=pressure_arg, default=35)
    proof.add_argument("--keep", action="store_true", help="Leave the public workers up until their timeouts")
    proof.add_argument("--out", type=Path, default=ROOT / "runs" / "proof.json")
    live = sub.add_parser("live", help="Run four Archil forks and save the measured replay")
    live.add_argument("--pressure", type=pressure_arg, required=True)
    live.add_argument("--out", type=Path, required=True)
    record = sub.add_parser("record", help="Generate a comparison replay without Archil")
    record.add_argument("--pressure", type=pressure_arg, default=35)
    record.add_argument("--sumo", action="store_true")
    record.add_argument("--out", type=Path, default=ROOT / "runs" / "local.json")
    for command in (serve, proof, live, record):
        command.add_argument("--fixed-freeze", action="store_true", help="Use the 176-second freeze for regression checks")
    preview = sub.add_parser("offline", help="Export a standalone interactive preview")
    preview.add_argument("--recording", action="append", type=Path, default=[],
                         help="Embed a saved comparison replay, repeat for multiple traffic settings")
    preview.add_argument("--out", type=Path, default=ROOT / "runs" / "Split-Second.html")
    args = cli.parse_args()

    def emit(event, data):
        if event == "proof":
            print(json.dumps(data, indent=2), flush=True)
        elif event in {"stage", "freeze"}:
            print(data.get("stage", "Traffic frozen"), flush=True)

    if args.command == "serve":
        handler = make_handler(args.mode, args.pace, args.runs, fixed_freeze=args.fixed_freeze)
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
            print(f"Open http://localhost:{args.port} · {args.mode} mode", flush=True)
            server.serve_forever()
    elif args.command == "offline":
        offline(args.out, args.recording)
        print(args.out)
    else:
        if args.command in {"proof", "live"}:
            result = run_archil(args.pressure, emit, proof_only=args.command == "proof",
                                keep=getattr(args, "keep", False), pace=0, fixed_freeze=args.fixed_freeze)
        else:
            result = run_local(args.pressure, emit, sumo=args.sumo, fixed_freeze=args.fixed_freeze)
        write_replay(args.out, result)
        print(result["winner"]["sentence"])
        print(args.out)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit(130)
