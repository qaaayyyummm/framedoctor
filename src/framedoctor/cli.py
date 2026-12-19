"""Command line: check a stream, serve metrics, generate a fault test video."""
from __future__ import annotations

import argparse
import json
import sys
import threading
from typing import List

from .analyzer import Thresholds
from .metrics import make_server
from .monitor import DEGRADED, DOWN, CvSource, StreamMonitor, set_rtsp_transport
from .simulate import make_fault_video


def _src(url: str):
    return int(url) if url.isdigit() else url


def _supervise(mon: StreamMonitor, stop: threading.Event) -> None:
    """Keep a monitor alive: if the capture library throws, count it, wait, and start observing again."""
    while not stop.is_set():
        try:
            mon.run(10 ** 9, should_stop=stop.is_set)
        except Exception as exc:  # noqa: BLE001 - a bad frame or backend error must not freeze the metrics
            mon.crashes += 1
            print(f"[framedoctor] {mon.name}: monitor error {type(exc).__name__}: {exc}; restarting", file=sys.stderr)
            stop.wait(2.0)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="framedoctor", description="Camera stream health diagnostics")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="observe a stream for a while and report its health")
    c.add_argument("source", help="RTSP/HTTP URL, device index or video file")
    c.add_argument("--name", default="stream")
    c.add_argument("--duration", type=float, default=10.0, help="seconds to observe (wall clock)")
    c.add_argument("--offline", action="store_true", help="treat source as a file: analyse as fast as possible")
    c.add_argument("--expected-fps", type=float, default=None)
    c.add_argument("--json", action="store_true")
    c.add_argument("--timeout", type=float, default=5.0, help="seconds to wait when opening/reading a network stream")
    c.add_argument("--rtsp-transport", choices=("tcp", "udp"), default=None)

    s = sub.add_parser("serve", help="monitor streams continuously and expose /metrics and /health")
    s.add_argument("sources", nargs="+", help="name=url pairs or plain URLs")
    s.add_argument("--port", type=int, default=9108)
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--expected-fps", type=float, default=None)
    s.add_argument("--timeout", type=float, default=5.0, help="seconds to wait when opening/reading a network stream")
    s.add_argument("--rtsp-transport", choices=("tcp", "udp"), default=None)
    s.add_argument("--recent-window", type=float, default=60.0,
                   help="a fault keeps the stream 'degraded' for this many seconds after it ends")
    s.add_argument("--down-after", type=float, default=5.0, help="seconds without frames before the stream is 'down'")

    m = sub.add_parser("make-fault-video", help="write a synthetic video with freezes, black frames and blur")
    m.add_argument("output")
    m.add_argument("--seconds", type=float, default=32.0)

    a = p.parse_args(argv)
    if a.cmd == "make-fault-video":
        print(make_fault_video(a.output, seconds=a.seconds))
        return 0

    if a.rtsp_transport:
        set_rtsp_transport(a.rtsp_transport)

    if a.cmd == "check":
        mon = StreamMonitor(a.name, lambda: CvSource(_src(a.source), offline=a.offline, timeout_ms=int(a.timeout * 1000)),
                            expected_fps=a.expected_fps)
        report = mon.run(a.duration if not a.offline else 10 ** 6)
        if a.json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(f"{report.name}: {report.status.upper()} - {report.reason}")
            an = report.analysis
            print(f"  frames={an['frames']} fps={an['fps']} luminance={an['luminance']} sharpness={an['sharpness']}")
            def secs(v):
                return "n/a" if v is None else f"{v}s"
            print(f"  open={secs(report.open_latency)} first_frame={secs(report.first_frame_latency)} "
                  f"reconnects={report.reconnects} open_failures={report.open_failures}")
            for e in an["events"]:
                print(f"  {e['kind']:<11} {e['start']:>8.2f}s -> {e['end']}  ({e['duration']}s)")
        return {"ok": 0, DEGRADED: 1, DOWN: 2}[report.status]

    monitors: List[StreamMonitor] = []
    stop = threading.Event()
    for i, spec in enumerate(a.sources, start=1):
        name, _, url = spec.partition("=") if "=" in spec and "://" not in spec.split("=")[0] else (f"stream{i}", "", spec)
        monitors.append(StreamMonitor(name, (lambda u=url: CvSource(_src(u), timeout_ms=int(a.timeout * 1000))),
                                      expected_fps=a.expected_fps, recent_window=a.recent_window,
                                      down_after=a.down_after))
    for mon in monitors:
        threading.Thread(target=_supervise, args=(mon, stop), daemon=True).start()
    server = make_server(lambda: [m.report() for m in monitors], a.host, a.port)
    print(f"serving http://{a.host}:{a.port}/metrics and /health for {len(monitors)} stream(s); Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
