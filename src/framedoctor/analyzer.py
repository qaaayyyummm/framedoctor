"""Frame-level health analysis: freeze, black, over-exposure, blur, gaps, fps."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional

import cv2
import numpy as np

SIZE = (160, 90)


@dataclass
class Event:
    kind: str
    start: float
    end: Optional[float] = None  # None while still active

    @property
    def duration(self) -> Optional[float]:
        return None if self.end is None else round(self.end - self.start, 3)


@dataclass
class Thresholds:
    freeze_diff: float = 0.4      # mean abs pixel difference below this = "no change"
    freeze_seconds: float = 2.0
    black_lum: float = 12.0
    black_seconds: float = 1.0
    bright_lum: float = 243.0
    bright_seconds: float = 1.0
    blur_var: float = 8.0         # absolute floor: Laplacian variance below this is always "blurry"
    blur_ratio: float = 0.25      # ...or below this fraction of the stream's own baseline sharpness
    blur_seconds: float = 3.0
    gap_seconds: float = 1.0      # missing video longer than this is a gap
    fps_window: float = 5.0


class _Condition:
    """A condition that must hold continuously for `min_seconds` before it is reported."""

    def __init__(self, kind: str, min_seconds: float):
        self.kind, self.min_seconds = kind, min_seconds
        self.raw_since: Optional[float] = None
        self.event: Optional[Event] = None

    def update(self, ts: float, raw: bool, events: List[Event]) -> None:
        if raw:
            if self.raw_since is None:
                self.raw_since = ts
            if self.event is None and ts - self.raw_since >= self.min_seconds:
                self.event = Event(self.kind, self.raw_since)
                events.append(self.event)
        else:
            if self.event is not None:
                self.event.end = ts
                self.event = None
            self.raw_since = None

    @property
    def active(self) -> bool:
        return self.event is not None


class StreamAnalyzer:
    def __init__(self, thresholds: Optional[Thresholds] = None):
        self.t = thresholds or Thresholds()
        self.events: List[Event] = []
        self.frames = 0
        self.first_ts: Optional[float] = None
        self.last_ts: Optional[float] = None
        self.luminance = 0.0
        self.sharpness = 0.0
        self.diff = 0.0
        self._prev: Optional[np.ndarray] = None
        self._baseline: Optional[float] = None
        self._recent: Deque[float] = deque()
        self._conds: Dict[str, _Condition] = {
            "frozen": _Condition("frozen", self.t.freeze_seconds),
            "black": _Condition("black", self.t.black_seconds),
            "overexposed": _Condition("overexposed", self.t.bright_seconds),
            "blurry": _Condition("blurry", self.t.blur_seconds),
        }

    def feed(self, ts: float, frame: np.ndarray) -> None:
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, SIZE, interpolation=cv2.INTER_AREA)
        if self.last_ts is not None and ts - self.last_ts > self.t.gap_seconds:
            self.events.append(Event("gap", self.last_ts, ts))
        self.luminance = float(small.mean())
        self.sharpness = float(cv2.Laplacian(small, cv2.CV_64F).var())
        self.diff = 0.0 if self._prev is None else float(
            np.abs(small.astype(np.int16) - self._prev.astype(np.int16)).mean())
        self._prev = small

        black = self.luminance < self.t.black_lum
        bright = self.luminance > self.t.bright_lum
        # A black or blown-out picture is reported as such, not also as "frozen".
        still = self.frames > 0 and self.diff < self.t.freeze_diff and not black and not bright
        # Blur is judged against this camera's own recent sharpness, so busy and plain scenes both work.
        lit = not black and not bright
        low = self.sharpness < self.t.blur_var or (
            self._baseline is not None and self.sharpness < self.t.blur_ratio * self._baseline)
        blurry = lit and low
        if lit and not low:
            self._baseline = self.sharpness if self._baseline is None else \
                0.98 * self._baseline + 0.02 * self.sharpness
        elif lit and self._baseline is None:
            self._baseline = self.sharpness
        self._conds["frozen"].update(ts, still, self.events)
        self._conds["black"].update(ts, black, self.events)
        self._conds["overexposed"].update(ts, bright, self.events)
        self._conds["blurry"].update(ts, blurry, self.events)

        if len(self.events) > 500:  # bound memory on long-running monitors
            del self.events[:100]
        self.frames += 1
        self.first_ts = ts if self.first_ts is None else self.first_ts
        self.last_ts = ts
        self._recent.append(ts)
        while self._recent and ts - self._recent[0] > self.t.fps_window:
            self._recent.popleft()

    @property
    def fps(self) -> float:
        if len(self._recent) < 2:
            return 0.0
        span = self._recent[-1] - self._recent[0]
        return (len(self._recent) - 1) / span if span > 0 else 0.0

    @property
    def active(self) -> List[str]:
        return [name for name, c in self._conds.items() if c.active]

    def close(self, ts: Optional[float] = None) -> None:
        """Close open events at end of observation."""
        end = ts if ts is not None else self.last_ts
        for cond in self._conds.values():
            if cond.event is not None and end is not None:
                cond.event.end = end
                cond.event = None

    def summary(self) -> Dict[str, object]:
        by_kind: Dict[str, int] = {}
        for e in self.events:
            by_kind[e.kind] = by_kind.get(e.kind, 0) + 1
        return {
            "frames": self.frames,
            "fps": round(self.fps, 2),
            "luminance": round(self.luminance, 1),
            "sharpness": round(self.sharpness, 1),
            "active": self.active,
            "event_counts": by_kind,
            "events": [
                {"kind": e.kind, "start": round(e.start, 3), "end": None if e.end is None else round(e.end, 3),
                 "duration": e.duration}
                for e in self.events
            ],
        }
