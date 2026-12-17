"""A loopback webhook endpoint, so the serving stage needs no third-party alert credential.

The application refuses to start in production when no alert can reach a person. This sink is
a real HTTP endpoint on 127.0.0.1 that accepts the application's webhook payload and appends it
to a log, which is what a plant's own integration endpoint would do with it.

Usage:  python tests/serving/webhook_sink.py --port 9099 --log .serving/webhook.log
"""

from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def sink_handler(log_path: Path):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:  # noqa: N802 - the base class names it
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            try:
                payload = json.loads(body or b"{}")
            except json.JSONDecodeError:
                payload = {"unparsed": body.decode("utf-8", "replace")}
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"path": self.path, "payload": payload}) + "\n")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, format: str, *args) -> None:  # noqa: A002 - base signature
            pass

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Loopback alert webhook sink for the CI stage")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--log", required=True)
    args = parser.parse_args()

    log_path = Path(args.log).resolve()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.touch()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), sink_handler(log_path))
    print(f"webhook sink listening on http://127.0.0.1:{args.port}/alerts -> {log_path}")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
