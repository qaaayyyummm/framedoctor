# Changelog

All notable changes are listed here. Format based on Keep a Changelog; versions follow SemVer.

## [0.1.0] - unreleased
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

