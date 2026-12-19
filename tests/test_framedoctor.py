import json
import threading
import urllib.request

import numpy as np
import pytest

from framedoctor import (Fault, FlakySource, StreamAnalyzer, StreamMonitor, Thresholds,
                          make_fault_video, make_server, render_prometheus)
from framedoctor.cli import main
from framedoctor.monitor import CvSource, Source


def analyse(faults, seconds=32.0, fps=15.0):
    src = FlakySource(seconds, fps, faults)
    an = StreamAnalyzer()
    while True:
        ok, frame, ts = src.read()
        if not ok:
            break
        an.feed(ts, frame)
    an.close()
    return an


def kinds(an):
    return {e.kind for e in an.events}


def test_healthy_stream_has_no_events():
    an = analyse([], seconds=12)
    assert an.events == []
    assert 14 <= an.fps <= 16


def test_freeze_detected_with_correct_window():
    an = analyse([Fault("freeze", 4.0, 8.0)], seconds=12)
    ev = [e for e in an.events if e.kind == "frozen"]
    assert len(ev) == 1
    assert 3.5 <= ev[0].start <= 4.5 and 7.5 <= ev[0].end <= 8.5


def test_short_freeze_below_threshold_ignored():
    assert "frozen" not in kinds(analyse([Fault("freeze", 4.0, 4.8)], seconds=10))


def test_black_overexposed_blur_and_gap():
    an = analyse([Fault("black", 2, 4), Fault("bright", 6, 8), Fault("blur", 10, 15), Fault("drop", 17, 19)], seconds=22)
    assert {"black", "overexposed", "blurry", "gap"} <= kinds(an)
    gap = next(e for e in an.events if e.kind == "gap")
    assert 1.8 <= gap.duration <= 2.3


def test_no_false_positive_on_brief_black_flash():
    assert "black" not in kinds(analyse([Fault("black", 3.0, 3.4)], seconds=8))


def test_default_fault_schedule_all_found():
    an = analyse(None)
    assert {"frozen", "black", "blurry", "gap"} <= kinds(an)


class Scripted(Source):
    """Delivers `n` frames, then fails; opens fail `fail_opens` times first."""
    def __init__(self, state):
        self.s = state
    def open(self):
        self.s["opens"] += 1
        return self.s["opens"] > self.s["fail_opens"]
    def read(self):
        if self.s["left"] <= 0:
            self.s["left"] = self.s["n"]
            return False, None, None
        self.s["left"] -= 1
        rng = np.random.default_rng(self.s["left"])
        return True, rng.integers(0, 255, (90, 160), dtype=np.uint8), None
    def release(self):
        pass


def test_reconnect_with_backoff_and_counts():
    state = {"opens": 0, "fail_opens": 2, "n": 5, "left": 5}
    t = {"now": 0.0}
    sleeps = []
    def sleep(s):
        sleeps.append(s)
        t["now"] += s
    def clock():
        t["now"] += 0.01
        return t["now"]
    mon = StreamMonitor("cam", lambda: Scripted(state), clock=clock, sleep=sleep, backoff=(0.5, 4.0))
    rep = mon.run(duration=8.0)
    assert rep.open_failures == 2
    assert sleeps[:2] == [0.5, 1.0]            # exponential backoff
    assert rep.reconnects >= 1
    assert rep.analysis["frames"] > 5


def test_down_when_never_opens():
    state = {"opens": 0, "fail_opens": 10 ** 9, "n": 1, "left": 1}
    t = {"now": 0.0}
    def sleep(s):
        t["now"] += s
    mon = StreamMonitor("cam", lambda: Scripted(state), clock=lambda: t["now"], sleep=sleep)
    rep = mon.run(duration=5.0)
    assert rep.status == "down" and "could not open" in rep.reason


def test_degraded_reports_active_condition():
    mon = StreamMonitor("cam", lambda: FlakySource(12, 15, [Fault("black", 6, 12)]))
    rep = mon.run(duration=60)
    assert rep.status == "degraded"
    assert "black" in rep.reason
    assert rep.analysis["event_counts"]["black"] == 1


def test_healthy_stream_reports_ok():
    rep = StreamMonitor("cam", lambda: FlakySource(10, 15, [])).run(duration=60)
    assert rep.status == "ok" and rep.reason == "healthy"


def test_old_faults_age_out_of_status():
    mon = StreamMonitor("cam", lambda: FlakySource(40, 15, [Fault("black", 2, 5)]), recent_window=10)
    assert mon.run(duration=60).status == "ok"


def test_end_to_end_with_real_video_file(tmp_path):
    path = make_fault_video(tmp_path / "faults.mp4", seconds=32)
    mon = StreamMonitor("file", lambda: CvSource(str(path), offline=True))
    rep = mon.run(duration=10 ** 6)
    counts = rep.analysis["event_counts"]
    assert counts.get("frozen", 0) >= 1 and counts.get("black", 0) >= 1 and counts.get("blurry", 0) >= 1


def test_prometheus_and_http(tmp_path):
    mon = StreamMonitor("cam-1", lambda: FlakySource(8, 15, [Fault("black", 2, 6)]))
    mon.run(duration=60)
    text = render_prometheus([mon.report()])
    assert 'framedoctor_fps{stream="cam-1"}' in text
    assert 'framedoctor_condition_active{stream="cam-1",condition="black"}' in text
    server = make_server(lambda: [mon.report()], "127.0.0.1", 0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        body = urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics").read().decode()
        assert "framedoctor_up" in body
        with pytest.raises(urllib.error.HTTPError) as err:   # degraded stream -> 503
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health")
        assert err.value.code == 503
        assert json.loads(err.value.read())["healthy"] is False
    finally:
        server.shutdown()


def test_cli_check_offline(tmp_path, capsys):
    path = make_fault_video(tmp_path / "f.mp4", seconds=32)
    code = main(["check", str(path), "--offline", "--name", "demo"])
    out = capsys.readouterr().out
    assert code in (0, 1) and "frozen" in out and "demo" in out


def test_stream_that_goes_silent_is_reported_down():
    """Found by killing a live stream: status stayed 'ok' with no frames arriving. Never again."""
    state = {"opens": 0, "fail_opens": 0, "n": 10 ** 9, "left": 10 ** 9}
    t = {"now": 0.0}
    def clock():
        t["now"] += 0.05
        return t["now"]
    mon = StreamMonitor("cam", lambda: Scripted(state), clock=clock, sleep=lambda s: None, down_after=5.0)
    rep = mon.run(duration=3.0)
    assert rep.status == "ok" and rep.analysis["frames"] > 10
    t["now"] += 4.0                                    # camera silent for just under down_after
    assert mon.report().status == "ok"
    t["now"] += 2.0                                    # now past down_after
    rep = mon.report()
    assert rep.status == "down" and "no frames for" in rep.reason
    assert rep.analysis["fps"] == 0                    # stale fps must not look healthy
    assert rep.seconds_since_last_frame >= 5.0


def test_hung_camera_does_not_block_for_opencvs_default_30_seconds():
    """A camera that accepts the connection and never answers used to block each attempt for 30+ s."""
    import socket
    import time
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    accepted = []
    threading.Thread(target=lambda: [accepted.append(srv.accept()[0]) for _ in range(3)], daemon=True).start()
    try:
        src = CvSource(f"rtsp://127.0.0.1:{srv.getsockname()[1]}/live", timeout_ms=800)
        t0 = time.time()
        assert src.open() is False
        assert time.time() - t0 < 10
        src.release()
    finally:
        srv.close()


def test_supervisor_restarts_a_crashed_monitor():
    import threading as th
    from framedoctor.cli import _supervise

    class Boom:
        name, crashes, calls = "cam", 0, 0
        def run(self, duration, should_stop=None):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("backend exploded")
            stop.set()

    stop = th.Event()
    mon = Boom()
    stop.wait = lambda timeout=None: False        # skip the 2 s pause in the test
    _supervise(mon, stop)
    assert mon.crashes == 1 and mon.calls == 2


def test_live_event_times_are_relative_to_stream_start():
    state = {"opens": 0, "fail_opens": 0, "n": 10 ** 9, "left": 10 ** 9}
    t = {"now": 564712.0}                          # a monotonic clock is a large arbitrary number
    def clock():
        t["now"] += 0.05
        return t["now"]
    mon = StreamMonitor("cam", lambda: Scripted(state), clock=clock, sleep=lambda s: None)
    mon.run(duration=2.0)
    assert mon.analyzer.last_ts < 10
