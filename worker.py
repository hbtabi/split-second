"""HTTP access to one live SUMO process. Control requests are server-to-server."""

import argparse
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
from threading import Lock

from traffic import DURATION, Plan, Simulation, Sumo


def handler(sim, token):
    lock = Lock()
    last_targets, last_frames = None, None

    class Handler(BaseHTTPRequestHandler):
        def reply(self, payload, status=200):
            body = json.dumps(payload, separators=(",", ":")).encode()
            compressed = len(body) >= 1024 and self.headers.get("Accept-Encoding") == "gzip"
            if compressed:
                body = gzip.compress(body, compresslevel=3)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path not in {"/health", "/state"}:
                self.reply({"error": "Not found"}, 404)
                return
            if not self.authorized():
                self.reply({"error": "Forbidden"}, 403)
                return
            if self.path == "/health":
                self.reply({"ready": True})
                return
            with lock:
                self.reply({"proof": sim.proof, "current": sim.frame(), "warmup": sim.warmup_frames})

        def authorized(self):
            return secrets.compare_digest(self.headers.get("X-Split-Token", ""), token)

        def do_POST(self):
            nonlocal last_targets, last_frames
            if not self.authorized():
                self.reply({"error": "Forbidden"}, 403)
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 1024:
                    raise ValueError("Invalid request size")
                body = json.loads(self.rfile.read(length))
                with lock:
                    if self.path == "/plan":
                        greens = tuple(body["greens"])
                        if len(greens) != 3 or any(type(n) is not int or not 5 <= n <= 60 for n in greens):
                            raise ValueError("Invalid green times")
                        sim.configure(Plan(body["id"], body["name"], greens))
                        self.reply(sim.frame())
                    elif self.path == "/advance":
                        self.reply(sim.advance(int(body["target"])))
                    elif self.path == "/series":
                        targets = body["targets"]
                        if not isinstance(targets, list) or not 1 <= len(targets) <= 12:
                            raise ValueError("Invalid frame batch")
                        if targets != last_targets:
                            earliest = sim.elapsed
                            if any(type(target) is not int or not earliest <= target <= DURATION for target in targets):
                                raise ValueError("Frame targets are outside the remaining simulation")
                            if targets != sorted(set(targets)):
                                raise ValueError("Frame targets must be strictly increasing")
                            last_frames = [sim.advance(target) for target in targets]
                            last_targets = targets
                        self.reply(last_frames)
                    else:
                        self.reply({"error": "Not found"}, 404)
            except (KeyError, TypeError, ValueError) as error:
                self.reply({"error": str(error)}, 400)

        def log_message(self, format, *args):
            pass

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pressure", type=int, required=True)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--fixed-freeze", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.pressure <= 100:
        parser.error("pressure must be from 0 to 100")
    token = os.environ["SPLIT_WORKER_TOKEN"]
    if not token:
        parser.error("SPLIT_WORKER_TOKEN is empty")
    sim = Simulation(args.pressure, Sumo, fixed_freeze=args.fixed_freeze)
    with ThreadingHTTPServer(("0.0.0.0", args.port), handler(sim, token)) as server:
        print(f"SUMO frozen on port {args.port}, time={sim.time}, cars={sim.proof['vehicles']}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
