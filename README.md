# FrameDoctor

[![CI](https://github.com/qaaayyyummm/framedoctor/actions/workflows/ci.yml/badge.svg)](https://github.com/qaaayyyummm/framedoctor/actions/workflows/ci.yml)

**Health diagnostics for RTSP and IP camera streams.** Point it at a stream and it tells you whether the video is actually healthy: not just "connected", but frozen, black, blown-out, out of focus, dropping frames, or reconnecting.

A camera can hold an open connection and still deliver useless video. FrameDoctor looks at the pixels and the timing.

## What it detects

| Condition | How |
|---|---|
| **Frozen** picture | Consecutive frames are (near-)identical for 2 s or more |
| **Black** picture | Mean luminance very low for 1 s or more |
| **Over-exposed** picture | Mean luminance very high for 1 s or more |
| **Blurry / obscured** | Sharpness drops below a fraction of this camera's own baseline |
| **Gaps** | Video missing for longer than 1 s |
| **Low FPS** | Measured fps under half of `--expected-fps` |
| **Down** | Cannot open, opens but never delivers frames, or goes silent for 5 s (`--down-after`) |
| **Reconnects** | Read failures, retried with exponential backoff |

Black and over-exposed pictures are reported as such, not also as "frozen". Blur is judged against the stream's own recent sharpness, so busy and plain scenes both work. All thresholds are configurable (`Thresholds`).

## Install

```bash
pip install -e .          # from a clone; a PyPI release is planned
```

Requires Python 3.9+, NumPy and OpenCV (headless). Or use Docker (below).

### Docker

```bash
docker build -t framedoctor .
docker run --rm -p 9108:9108 framedoctor serve --host 0.0.0.0 lobby=rtsp://user:pass@camera.local/stream
```

Stream URLs (and any credentials in them) are never printed or exposed in metrics; streams are identified only by the name you give them.

## Use it

Check a stream and get an exit code you can use in scripts (`0` ok, `1` degraded, `2` down):

```bash
framedoctor check rtsp://camera.local/stream --duration 15 --expected-fps 15
```

Useful flags for real cameras: `--rtsp-transport tcp` (many cameras and firewalls need TCP), `--timeout 5` (seconds to wait when opening or reading a network stream; without it OpenCV can block for 30 s per attempt), `--down-after 5`, `--recent-window 60` (how long a fault keeps a stream "degraded" after it ends).

Continuous monitoring with Prometheus metrics and a health endpoint:

```bash
framedoctor serve lobby=rtsp://cam1/stream dock=rtsp://cam2/stream --port 9108
# http://127.0.0.1:9108/metrics   -> Prometheus text format
# http://127.0.0.1:9108/health    -> JSON, HTTP 503 if any stream is not ok
```

Ready-made monitoring in [`deploy/`](deploy): a Grafana dashboard (`grafana-dashboard.json`), Prometheus alert rules for down, frozen, black, blurry, flapping and low-fps cameras (`prometheus-alerts.yml`) and a scrape config.

Metrics include `framedoctor_up`, `framedoctor_status`, `framedoctor_fps`, `framedoctor_reconnects_total`, `framedoctor_luminance`, `framedoctor_sharpness`, `framedoctor_open_latency_seconds`, `framedoctor_last_frame_age_seconds` and `framedoctor_condition_active{condition="frozen|black|overexposed|blurry"}`.

## Try it with no camera: the flaky-stream simulator

```bash
framedoctor make-fault-video demo/faults.mp4
framedoctor check demo/faults.mp4 --offline --name demo-cam
```

```
demo-cam: DEGRADED - faults in last 60s: black x1, blurry x1, frozen x1
  frames=450 fps=15.0 luminance=98.1 sharpness=3262.0
  frozen          6.47s -> 10.0  (3.533s)
  black          14.00s -> 16.533  (2.533s)
  blurry         20.00s -> 25.0  (5.0s)
```

The video is entirely synthetic. It contains a freeze, a black period and a defocus period, and FrameDoctor reports one event per injected fault. Use `FlakySource` in your own tests to inject faults deterministically.

## As a library

```python
from framedoctor import StreamMonitor, CvSource

monitor = StreamMonitor("lobby", lambda: CvSource("rtsp://camera.local/stream"), expected_fps=15)
report = monitor.run(duration=15)
print(report.status, report.reason)        # degraded  faults in last 60s: frozen x1
```

Bring your own `Source` (a tiny interface: `open`, `read`, `release`) for other capture backends.

## What has been tested

- Unit tests with deterministic fault injection (18 tests), and the same fault video through the Linux Docker image with identical results.
- A **live, paced network stream** (H.264 over HTTP/MPEG-TS from FFmpeg, looping the fault video): the same three faults are found as offline, plus the stream's own loop-restart gap.
- **Outage and recovery:** kill the stream, FrameDoctor reports `down` after 5 s (`/health` returns 503, `framedoctor_up` 0), restart it and it recovers.
- A **hung camera** (accepts the TCP connection, never answers): the check ends on time instead of blocking for 75 s.
- Not yet tested: physical RTSP cameras or an RTSP server, H.265, very long soak runs. RTSP goes through the same OpenCV/FFmpeg path as the HTTP test, but camera quirks (auth schemes, odd keyframe intervals, proprietary extensions) are exactly what a lab stream cannot show. Reports from real cameras are welcome.

## Limits

- It judges the picture, not the scene: it cannot tell a deliberately dark room from a broken camera, so tune `Thresholds` per site.
- Blur detection is relative to the stream's own recent sharpness, so a camera that has *always* been out of focus looks normal.
- A stream stays "degraded" for `--recent-window` seconds after a fault ends, and `/health` returns 503 while degraded. That can be noisy for flaky cameras; lower `--recent-window` or alert on `framedoctor_condition_active` instead.
- Open and read timeouts need an OpenCV build with the FFmpeg backend and version 4.5+; on other builds a hung camera can still block for the backend's own timeout.
- One thread per stream, and decoding is the cost: a 1080p / 30 fps H.264 stream measured about 26 ms of CPU per frame (roughly 0.8 of a core, decode threads included; the analysis itself is about 1.2 ms). Lower resolutions and frame rates cost far less, so **point FrameDoctor at the camera's low-resolution sub-stream** when it has one. Measure on your hardware before scaling out.
- Detection runs on downscaled grayscale frames (160x90) to stay cheap on small devices; very small obstructions are not seen.
- OpenCV prints a harmless `Stream timeout triggered` warning to stderr for each timed-out attempt. Silence it with `OPENCV_LOG_LEVEL=ERROR` in the environment (the Docker image does).
- The metrics/health server has no authentication or TLS. Bind it to a private interface.

## Development

```bash
pip install -e ".[dev]"
pytest
```

MIT licensed.
