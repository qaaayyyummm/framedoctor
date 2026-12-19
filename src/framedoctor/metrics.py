"""Prometheus text exposition and a tiny HTTP server (stdlib only)."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, List

from .monitor import DOWN, OK, Report

_STATUS = {OK: 0, "degraded": 1, DOWN: 2}


def _esc(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_prometheus(reports: List[Report]) -> str:
    rows = [
        ("framedoctor_up", "gauge", "1 if the stream is delivering frames", lambda r: 0 if r.status == DOWN else 1),
        ("framedoctor_status", "gauge", "0 ok, 1 degraded, 2 down", lambda r: _STATUS[r.status]),
        ("framedoctor_fps", "gauge", "Measured frames per second", lambda r: r.analysis.get("fps", 0)),
        ("framedoctor_frames_total", "counter", "Frames analysed", lambda r: r.analysis.get("frames", 0)),
        ("framedoctor_reconnects_total", "counter", "Reconnects after read failures", lambda r: r.reconnects),
        ("framedoctor_open_failures_total", "counter", "Failed open attempts", lambda r: r.open_failures),
        ("framedoctor_luminance", "gauge", "Mean luminance of the latest frame (0-255)", lambda r: r.analysis.get("luminance", 0)),
        ("framedoctor_sharpness", "gauge", "Laplacian variance of the latest frame", lambda r: r.analysis.get("sharpness", 0)),
        ("framedoctor_open_latency_seconds", "gauge", "Time to open the stream", lambda r: r.open_latency or 0),
        ("framedoctor_first_frame_seconds", "gauge", "Time from open to first frame", lambda r: r.first_frame_latency or 0),
        ("framedoctor_last_frame_age_seconds", "gauge", "Seconds since the last frame", lambda r: r.seconds_since_last_frame or 0),
    ]
    out: List[str] = []
    for name, typ, help_, fn in rows:
        out.append(f"# HELP {name} {help_}")
        out.append(f"# TYPE {name} {typ}")
        for r in reports:
            out.append(f'{name}{{stream="{_esc(r.name)}"}} {fn(r)}')
    out.append("# HELP framedoctor_condition_active 1 while a fault condition is active")
    out.append("# TYPE framedoctor_condition_active gauge")
    for r in reports:
        active = set(r.analysis.get("active", []))
        for cond in ("frozen", "black", "overexposed", "blurry"):
            out.append(f'framedoctor_condition_active{{stream="{_esc(r.name)}",condition="{cond}"}} {1 if cond in active else 0}')
    return "\n".join(out) + "\n"


def make_server(get_reports: Callable[[], List[Report]], host: str = "127.0.0.1", port: int = 9108) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            reports = get_reports()
            if self.path == "/metrics":
                body, code, ctype = render_prometheus(reports).encode(), 200, "text/plain; version=0.0.4"
            elif self.path == "/health":
                healthy = all(r.status == OK for r in reports)
                body = json.dumps({"healthy": healthy, "streams": [r.to_dict() for r in reports]}, indent=2).encode()
                code, ctype = (200 if healthy else 503), "application/json"
            else:
                body, code, ctype = b"not found", 404, "text/plain"
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # keep the console quiet
            pass

    return ThreadingHTTPServer((host, port), Handler)
