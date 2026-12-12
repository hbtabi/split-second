"""Deterministic demand, signal plans, and metrics for the Boxing Day junction."""

from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import json
import random
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

SEED = 2612
DURATION = 300
ROADS = ("main", "side", "park")
FIXED_FREEZE = 176
MIN_WARMUP = 144
MAX_WARMUP = 240
QUEUE_PLATEAU = 12
CENTRE = 205

@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    greens: tuple[int, int, int]

    def payload(self):
        return {"id": self.id, "name": self.name, "greens": self.greens,
                "cycle": sum(self.greens) + 12}


def choose_plans(queues):
    busy_side = queues["side"] >= max(7, queues["main"] + 2)
    return (
        Plan("A", "Normal lights", (32, 10, 18)),
        Plan("B", "Longer main green", (43, 8, 16)),
        Plan("C", "Shorter cycle", (19, 9, 14)),
        Plan("D", "Longer side green", (22, 35, 18) if busy_side else (26, 24, 18)),
    )


def demand(pressure):
    arrivals = []
    for index, road in enumerate(ROADS):
        rng = random.Random(SEED + index)
        fractions = [rng.random() for _ in range(MAX_WARMUP + DURATION + 1)]
        base = {"main": .215, "side": .038 + pressure * .0036, "park": .128}[road]
        for second, draw in enumerate(fractions):
            surge = 1.42 if 55 <= second < 189 else 1
            if draw < base * surge:
                arrivals.append((second, f"{road}-{second:03d}", road))
    return sorted(arrivals)


def digest(obj):
    return sha256(json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def signals(greens, clock):
    for idx, green in enumerate(greens):
        for length, colour in ((green, "G"), (3, "y"), (1, "r")):
            if clock < length:
                return "".join(colour if i == idx else "r" for i in range(3))
            clock -= length
    raise ValueError("Clock outside cycle")


class Sumo:
    """One libsumo instance per process, with no TraCI socket or state file."""

    name = "Eclipse SUMO"

    def __init__(self, arrivals):
        import libsumo

        if not shutil.which("netconvert"):
            raise RuntimeError("netconvert is missing. Install requirements-sumo.txt.")
        self.api = libsumo
        self.files = tempfile.TemporaryDirectory(prefix="split-second-")
        root = Path(self.files.name)
        nodes = {"w": (0, CENTRE), "s": (CENTRE, 0), "n": (CENTRE, 410),
                 "j": (CENTRE, CENTRE), "e": (440, CENTRE)}
        root.joinpath("nodes.xml").write_text("<nodes>" + "".join(
            f'<node id="{name}" x="{x}" y="{y}" type="{"traffic_light" if name == "j" else "priority"}"/>'
            for name, (x, y) in nodes.items()
        ) + "</nodes>")
        incoming = dict(zip(ROADS, ("w", "s", "n")))
        edges = {road: (node, "j") for road, node in incoming.items()}
        edges["exit"] = ("j", "e")
        root.joinpath("edges.xml").write_text("<edges>" + "".join(
            f'<edge id="{road}" from="{origin}" to="{destination}" numLanes="1" speed="13.89"/>'
            for road, (origin, destination) in edges.items()
        ) + "</edges>")
        root.joinpath("links.xml").write_text("<connections>" + "".join(
            f'<connection from="{road}" to="exit" fromLane="0" toLane="0"/>' for road in incoming
        ) + "</connections>")
        subprocess.run(["netconvert", "-n", "nodes.xml", "-e", "edges.xml", "-x", "links.xml",
                        "-o", "junction.net.xml", "--offset.disable-normalization", "true"],
                       cwd=root, check=True, capture_output=True, text=True)
        root.joinpath("routes.xml").write_text(
            '<routes><vType id="car" accel="2.6" decel="4.5" tau="1.05" length="4.6" '
            'minGap="2.5" sigma="0" speedFactor="1"/>'
            + "".join(f'<route id="{road}" edges="{road} exit"/>' for road in ROADS)
            + "".join(f'<vehicle id="{ident}" type="car" route="{road}" depart="{second}" '
                      'departSpeed="max"/>' for second, ident, road in arrivals)
            + "</routes>"
        )
        self.api.start(["sumo", "-n", str(root / "junction.net.xml"), "-r", str(root / "routes.xml"),
                        "--seed", str(SEED), "--time-to-teleport", "-1",
                        "--no-step-log", "true", "--duration-log.disable", "true"])
        self.light, = self.api.trafficlight.getIDList()
        links = self.api.trafficlight.getControlledLinks(self.light)
        self.indices = [ROADS.index(group[0][0].removesuffix("_0")) for group in links]
        self.active_signal = ""

    def step(self, second, signal):
        if self.active_signal != signal:
            self.api.trafficlight.setRedYellowGreenState(
                self.light, "".join(signal[index] for index in self.indices))
            self.active_signal = signal
        self.api.simulationStep()
        api = self.api.vehicle
        vehicles = {}
        for ident in api.getIDList():
            x, y = api.getPosition(ident)
            angle = api.getAngle(ident)
            vehicles[ident] = (x, y, angle, api.getSpeed(ident))
        return vehicles, self.api.simulation.getDepartedIDList(), self.api.simulation.getArrivedIDList()

    def close(self):
        self.api.close()
        self.files.cleanup()


class LocalModel:
    """Small single-lane traffic model for the offline UI preview."""

    name = "Local traffic model"

    def __init__(self, arrivals):
        self.by_time = {}
        for second, ident, road in arrivals:
            self.by_time.setdefault(second, []).append((ident, road))
        self.pending = {road: [] for road in ROADS}
        self.lanes = {road: [] for road in ROADS}
        self.exit = []

    def step(self, second, signal):
        departed, arrived, vehicles = [], [], {}
        exit_flow = []
        for ident, position in self.exit:
            position += 13
            if position >= 440:
                arrived.append(ident)
                continue
            exit_flow.append((ident, position))
            vehicles[ident] = (position, CENTRE - 2, 90, 13)
        for ident, road in self.by_time.get(second - 1, ()):
            self.pending[road].append(ident)
        for index, road in enumerate(ROADS):
            limit = 193
            if signal[index] == "G" and (not exit_flow or exit_flow[-1][1] > CENTRE + 10):
                limit = 206
            remaining = []
            leader = limit + 8
            for ident, position, speed in self.lanes[road]:
                next_pos = max(position, min(position + min(speed + 2.4, 13), leader - 8))
                velocity = max(0, next_pos - position)
                if next_pos >= 205:
                    exit_flow.append((ident, next_pos))
                    vehicles[ident] = (next_pos, CENTRE - 2, 90, velocity)
                    leader = next_pos
                    continue
                remaining.append((ident, next_pos, velocity))
                vehicles[ident] = self.coordinates(road, next_pos, velocity)
                leader = next_pos
            if self.pending[road] and leader >= 15:
                ident = self.pending[road].pop(0)
                departed.append(ident)
                remaining.append((ident, 5, 10))
                vehicles[ident] = self.coordinates(road, 5, 10)
            self.lanes[road] = remaining
        self.exit = exit_flow
        return vehicles, departed, arrived

    @staticmethod
    def coordinates(road, position, speed):
        if road == "main":
            return position, CENTRE - 2, 90, speed
        if road == "side":
            return CENTRE + 2, position, 0, speed
        return CENTRE - 2, 410 - position, 180, speed

    def close(self):
        pass


class Simulation:
    def __init__(self, pressure, engine, *, fixed_freeze=False):
        self.arrivals = demand(pressure)
        self.engine = engine(self.arrivals)
        self.remaining = iter(self.arrivals)
        self.next_arrival = next(self.remaining, None)
        self.pending = set()
        self.vehicles = {}
        self.time = 0
        self.nonce = secrets.token_hex(16)
        self.waits = {}
        self.side_wait = 0
        self.cleared = 0
        self.plan = None
        self.light = "rrr"
        self.before = "rrr"
        self.freeze_time = 0
        recent = deque(maxlen=29)
        normal = choose_plans(dict.fromkeys(ROADS, 0))[0]
        limit = FIXED_FREEZE if fixed_freeze else MAX_WARMUP
        reason = "fixed" if fixed_freeze else "time_cap"
        previous_side = 0
        flat_steps = 0
        for _ in range(limit):
            self.tick(signals(normal.greens, self.time % (sum(normal.greens) + 12)))
            frame = self.frame()
            recent.append(frame)
            side = frame["queues"]["side"]
            if not fixed_freeze and self.time > MIN_WARMUP:
                flat_steps = flat_steps + 1 if 0 < side <= previous_side else 0
                if flat_steps >= QUEUE_PLATEAU:
                    reason = "side_queue_plateau"
                    break
            previous_side = side
        self.freeze_time = self.time
        self.warmup_frames = [{**frame, "t": frame["t"] - self.freeze_time} for frame in list(recent)[:-1:4]]
        self.before = self.light
        self.waits = dict.fromkeys(self.vehicles.keys() | self.pending, 0)
        self.frozen = self.frame()
        self.candidates = choose_plans(self.frozen["queues"])
        self.proof = {
            "engine": self.engine.name, "time": self.time, "vehicles": len(self.vehicles),
            "positions_sha256": digest(self.vehicles),
            "arrivals_sha256": digest([entry for entry in self.arrivals
                                       if self.freeze_time <= entry[0] < self.freeze_time + DURATION]),
            "memory_sha256": digest(self.nonce), "pending": len(self.pending),
            "queues": self.frozen["queues"],
            "freeze_reason": reason,
            "plans": [plan.payload() for plan in self.candidates],
        }

    def tick(self, light):
        self.light = light
        self.time += 1
        while self.next_arrival is not None and self.next_arrival[0] < self.time:
            _, ident, _ = self.next_arrival
            self.pending.add(ident)
            if self.plan is not None:
                self.waits[ident] = 0
            self.next_arrival = next(self.remaining, None)
        self.vehicles, departed, arrived = self.engine.step(self.time, light)
        self.pending.difference_update(departed)
        if self.plan is not None:
            self.cleared += len(arrived)
            stopped = self.pending | {ident for ident, pos in self.vehicles.items() if pos[3] < .1}
            for ident in stopped:
                count = self.waits[ident] + 1
                self.waits[ident] = count
                if ident.startswith("side-"):
                    self.side_wait = max(self.side_wait, count)

    def configure(self, plan):
        if self.plan is not None and self.plan != plan:
            raise ValueError("This simulation already has a signal plan")
        self.plan = plan

    def advance(self, target):
        elapsed = self.elapsed
        if not self.plan or not elapsed <= target <= DURATION:
            raise ValueError("Invalid step target")
        while elapsed < target:
            if elapsed < 3:
                light = self.before.replace("G", "y")
            elif elapsed == 3:
                light = "rrr"
            else:
                span = sum(self.plan.greens) + 12
                light = signals(self.plan.greens, (elapsed - 4) % span)
            self.tick(light)
            elapsed += 1
        return self.frame()

    @property
    def elapsed(self):
        return self.time - self.freeze_time

    def frame(self):
        queues = dict.fromkeys(ROADS, 0)
        cars = []
        for ident, (x, y, angle, speed) in sorted(self.vehicles.items()):
            road = ident.split("-")[0]
            stopped = speed < .1
            if stopped:
                queues[road] += 1
            cars.append([ident, round(x, 1), round(y, 1), round(angle), stopped])
        for ident in self.pending:
            queues[ident.split("-")[0]] += 1
        return {"t": self.elapsed, "signal": self.light, "cars": cars,
                "queues": queues, "avg": round(sum(self.waits.values()) / max(len(self.waits), 1), 1),
                "side": self.side_wait, "cleared": self.cleared, "sample": len(self.waits)}


def recommendation(plans, frames):
    baseline = frames[0]
    index = min(range(len(plans)), key=lambda i: (
        frames[i]["avg"], frames[i]["side"], -frames[i]["cleared"], plans[i].id))
    winner, result = plans[index], frames[index]
    if index == 0:
        sentence = (f"Keep normal lights: they had the lowest average stop ({result['avg']:.1f}s), "
                    f"with a longest side-road wait of {result['side']}s and {result['cleared']} cars cleared.")
    else:
        delta = round(baseline["avg"] - result["avg"], 1)
        change = result["side"] - baseline["side"]
        direction = "longer" if change > 0 else "shorter"
        tradeoff = f"{abs(change)}s {direction}" if change else "unchanged"
        sentence = (f"Choose {winner.name.lower()}: averaged {delta:.1f}s less stopped time per car, "
                    f"with the longest side-road wait {tradeoff} at {result['side']}s "
                    f"and {result['cleared']} cars cleared.")
    return {"id": winner.id, "name": winner.name, "sentence": sentence}
