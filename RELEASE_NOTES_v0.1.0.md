# FrameDoctor v0.1.0

First public release.

- Detects frozen, black, over-exposed and blurry video, frame gaps, low fps, failed opens and reconnects
- Blur judged against each stream's own baseline sharpness
- `framedoctor check` with exit codes 0 ok / 1 degraded / 2 down
- `framedoctor serve`: Prometheus `/metrics` and JSON `/health`
- Flaky-stream simulator (`FlakySource`, `make-fault-video`) for camera-free testing
- Reconnect with exponential backoff; pluggable `Source` interface
- Open/read timeouts for network streams (`--timeout`), `--rtsp-transport`, `--down-after`, `--recent-window`
- A stream that goes silent is reported `down` (found by killing a live stream)
- `serve` supervises monitors and survives backend errors
- Dockerfile; Grafana dashboard and Prometheus alert rules in `deploy/`
- Tested on a live HTTP/MPEG-TS stream, a hung camera, an outage and recovery, and in a Linux container

Known limits: judges the picture, not the scene; tuned thresholds may be needed per site; tested on synthetic and file video, not yet on a wide range of real RTSP cameras.

Not yet tested on physical RTSP cameras or an RTSP server; one decoder thread per stream (about 0.8 core per 1080p/30 fps stream, so use sub-streams). See the README.
