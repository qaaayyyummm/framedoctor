"""FrameDoctor: health diagnostics for camera streams."""
from .analyzer import Event, StreamAnalyzer, Thresholds
from .metrics import make_server, render_prometheus
from .monitor import CvSource, Report, Source, StreamMonitor
from .simulate import FlakySource, Fault, make_fault_video

__version__ = "0.1.0"
__all__ = [
    "CvSource", "Event", "Fault", "FlakySource", "Report", "Source", "StreamAnalyzer", "StreamMonitor",
    "Thresholds", "make_fault_video", "make_server", "render_prometheus",
]
