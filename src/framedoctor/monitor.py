"""Stream monitor: open, read, analyse, reconnect with backoff, report health."""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

from .analyzer import StreamAnalyzer, Thresholds

OK, DEGRADED, DOWN = "ok", "degraded", "down"


class Source:
    """Interface: open() -> bool, read() -> (ok, frame, ts_or_None), release()."""

    def open(self) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def read(self) -> Tuple[bool, Optional[np.ndarray], Optional[float]]:  # pragma: no cover
        raise NotImplementedError

    def release(self) -> None:  # pragma: no cover
        pass


class CvSource(Source):
    """OpenCV capture for RTSP/HTTP URLs, device indexes and video files."""

    def __init__(self, url, offline: bool = False, timeout_ms: int = 5000):
        """`timeout_ms` bounds how long opening a stream and reading each frame may block (network sources).
        OpenCV's own default is 30 s per attempt, which makes a hung camera look like a hung monitor."""
        self.url, self.offline, self.timeout_ms = url, offline, timeout_ms
        self._cap: Optional[cv2.VideoCapture] = None
        self._fps = 25.0
        self._n = 0

    def open(self) -> bool:
        if isinstance(self.url, str) and not self.offline and self.timeout_ms:
            self._cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG, [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(self.timeout_ms),
                cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(self.timeout_ms)])
        else:
            self._cap = cv2.VideoCapture(self.url)
        ok = bool(self._cap.isOpened())
        if ok:
            self._fps = self._cap.get(cv2.CAP_PROP_FPS) or 25.0
            self._n = 0
        return ok

    def read(self):
        if self._cap is None:
            return False, None, None
        ok, frame = self._cap.read()
        if not ok:
            return False, None, None
        ts = self._n / self._fps if self.offline else None
        self._n += 1
        return True, frame, ts

    def release(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None


def set_rtsp_transport(transport: str) -> None:
    """Force RTSP over "tcp" or "udp" (many cameras and firewalls need tcp). Call before opening streams."""
    if transport not in ("tcp", "udp"):
        raise ValueError("transport must be 'tcp' or 'udp'")
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = f"rtsp_transport;{transport}"


@dataclass
class Report:
    name: str
    status: str
    reason: str
    opened: bool
    open_latency: Optional[float]
    first_frame_latency: Optional[float]
    reconnects: int
    open_failures: int
    seconds_since_last_frame: Optional[float]
    analysis: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return self.__dict__.copy()


class StreamMonitor:
    def __init__(
        self,
        name: str,
        factory: Callable[[], Source],
        thresholds: Optional[Thresholds] = None,
        expected_fps: Optional[float] = None,
        down_after: float = 5.0,
        recent_window: float = 60.0,
        backoff: Tuple[float, float] = (0.5, 30.0),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.name, self.factory = name, factory
        self.analyzer = StreamAnalyzer(thresholds)
        self.expected_fps, self.down_after = expected_fps, down_after
        self.recent_window = recent_window
        self.backoff, self.clock, self.sleep = backoff, clock, sleep
        self.reconnects = 0
        self.open_failures = 0
        self.open_latency: Optional[float] = None
        self.first_frame_latency: Optional[float] = None
        self.opened_ever = False
        self.crashes = 0
        self._origin: Optional[float] = None   # wall-clock of the first live frame: event times are relative to it
        self._last_frame_clock: Optional[float] = None
        self._started = clock()
        self._lock = threading.RLock()       # run() feeds frames while another thread may call report()

    def run(self, duration: float, max_frames: Optional[int] = None,
            should_stop: Optional[Callable[[], bool]] = None) -> Report:
        """Observe the stream for `duration` seconds of wall-clock (or until the source ends offline)."""
        end = self.clock() + duration
        delay = self.backoff[0]
        source = self.factory()
        connected = False
        t_open = self.clock()
        while self.clock() < end and not (should_stop and should_stop()):
            if not connected:
                t0 = self.clock()
                connected = source.open()
                if connected:
                    self.opened_ever = True
                    if self.open_latency is None:
                        self.open_latency = self.clock() - t0
                    t_open = self.clock()
                    delay = self.backoff[0]
                else:
                    self.open_failures += 1
                    self.sleep(min(delay, max(0.0, end - self.clock())))
                    delay = min(delay * 2, self.backoff[1])
                    continue
            ok, frame, ts = source.read()
            if not ok:
                source.release()
                if getattr(source, "offline", False):
                    break
                connected = False
                self.reconnects += 1
                continue
            now = self.clock()
            if self.first_frame_latency is None:
                self.first_frame_latency = now - t_open
            with self._lock:
                self._last_frame_clock = now
                if self._origin is None:
                    self._origin = now
                self.analyzer.feed(ts if ts is not None else now - self._origin, frame)
            if max_frames is not None and self.analyzer.frames >= max_frames:
                break
        source.release()
        with self._lock:
            self.analyzer.close()
        return self.report()

    def report(self) -> Report:
        with self._lock:
            return self._report()

    def _report(self) -> Report:
        a = self.analyzer
        now = self.clock()
        since = None if self._last_frame_clock is None else now - self._last_frame_clock
        status, reason = OK, "healthy"
        if not self.opened_ever:
            status, reason = DOWN, "could not open stream"
        elif a.frames == 0:
            status, reason = DOWN, "opened but delivered no frames"
        elif since is not None and since >= self.down_after:
            status, reason = DOWN, f"no frames for {since:.1f}s"
        elif a.active:
            status, reason = DEGRADED, "active condition: " + ", ".join(a.active)
        elif self.expected_fps and a.fps < self.expected_fps * 0.5:
            status, reason = DEGRADED, f"fps {a.fps:.1f} below half of expected {self.expected_fps}"
        else:
            recent = [e for e in a.events
                      if a.last_ts is not None and (e.end is None or e.end >= a.last_ts - self.recent_window)]
            if recent:
                counts: Dict[str, int] = {}
                for e in recent:
                    counts[e.kind] = counts.get(e.kind, 0) + 1
                status = DEGRADED
                reason = f"faults in last {self.recent_window:g}s: " + ", ".join(f"{k} x{v}" for k, v in sorted(counts.items()))
        analysis = a.summary()
        if status == DOWN:
            analysis = dict(analysis, fps=0.0)          # the last measured fps is history, not the current rate
        return Report(
            name=self.name, status=status, reason=reason, opened=self.opened_ever,
            open_latency=None if self.open_latency is None else round(self.open_latency, 3),
            first_frame_latency=None if self.first_frame_latency is None else round(self.first_frame_latency, 3),
            reconnects=self.reconnects, open_failures=self.open_failures,
            seconds_since_last_frame=None if since is None else round(since, 3),
            analysis=analysis,
        )
