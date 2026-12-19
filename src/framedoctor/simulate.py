"""Flaky-stream simulator: deterministic synthetic video with injected faults.

Everything here is synthetic. No real cameras, customers or footage are involved.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np

from .monitor import Source

W, H = 320, 180


@dataclass(frozen=True)
class Fault:
    kind: str     # freeze | black | bright | blur | drop | disconnect
    start: float  # seconds
    end: float


DEFAULT_FAULTS = [
    Fault("freeze", 6.0, 10.0),
    Fault("black", 14.0, 16.5),
    Fault("blur", 20.0, 25.0),
    Fault("drop", 28.0, 30.0),
]


def _base_frame(i: int, rng: np.random.Generator) -> np.ndarray:
    img = np.full((H, W, 3), 90, np.uint8)
    for x in range(0, W, 20):
        cv2.line(img, (x, 0), (x, H), (200, 200, 200), 1)
    for y in range(0, H, 20):
        cv2.line(img, (0, y), (W, y), (200, 200, 200), 1)
    x = (i * 6) % (W - 40)
    cv2.rectangle(img, (x, 60), (x + 40, 100), (30, 30, 240), -1)
    noise = rng.normal(0, 2.0, img.shape)
    return np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)


class FlakySource(Source):
    """Offline source producing frames with timestamps, applying scheduled faults."""

    offline = True

    def __init__(self, seconds: float = 32.0, fps: float = 15.0, faults: Optional[List[Fault]] = None, seed: int = 7):
        self.seconds, self.fps = seconds, fps
        self.faults = DEFAULT_FAULTS if faults is None else faults
        self.rng = np.random.default_rng(seed)
        self._i = 0
        self._last_good: Optional[np.ndarray] = None

    def open(self) -> bool:
        return True

    def _active(self, t: float) -> Optional[str]:
        for f in self.faults:
            if f.start <= t < f.end:
                return f.kind
        return None

    def read(self) -> Tuple[bool, Optional[np.ndarray], Optional[float]]:
        while True:
            t = self._i / self.fps
            if t >= self.seconds:
                return False, None, None
            kind = self._active(t)
            i = self._i
            self._i += 1
            if kind == "drop" or kind == "disconnect":
                continue  # frames never arrive: timestamps jump
            frame = _base_frame(i, self.rng)
            if kind == "freeze" and self._last_good is not None:
                frame = self._last_good.copy()
            elif kind == "black":
                frame = np.zeros_like(frame)
            elif kind == "bright":
                frame = np.full_like(frame, 255)
            elif kind == "blur":
                frame = cv2.GaussianBlur(frame, (0, 0), 12)
                # sensor noise survives defocus, so a blurry picture is not a frozen one
                frame = np.clip(frame.astype(np.float32) + self.rng.normal(0, 6.0, frame.shape), 0, 255).astype(np.uint8)
            if kind != "freeze":
                self._last_good = frame if kind is None else self._last_good
            return True, frame, t

    def release(self) -> None:
        pass


def make_fault_video(path: "str | Path", seconds: float = 32.0, fps: float = 15.0,
                     faults: Optional[List[Fault]] = None) -> Path:
    """Write a real mp4 containing the faults, for end-to-end testing with OpenCV capture.

    Dropped frames are written as repeats of nothing: the writer simply skips them,
    so the file's timeline shortens (offline analysis uses frame index time).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
    if not writer.isOpened():
        raise RuntimeError("could not open video writer (mp4v codec unavailable)")
    src = FlakySource(seconds, fps, faults)
    while True:
        ok, frame, _ = src.read()
        if not ok:
            break
        writer.write(frame)
    writer.release()
    return path
