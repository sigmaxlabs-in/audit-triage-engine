#!/usr/bin/env python3
"""Tiny local Alertmanager webhook sink for prod-sim verification."""

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

OUT = Path(os.getenv("ALERT_SINK_FILE", "/data/alerts.jsonl"))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return None

    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path != "/alert":
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with OUT.open("a", encoding="utf-8") as handle:
            handle.write(body.decode("utf-8", errors="replace").strip() + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", int(os.getenv("ALERT_SINK_PORT", "9099"))), Handler).serve_forever()
