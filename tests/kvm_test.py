"""Offline checks. Optional arguments: switched USB interface ID and microphone name."""
import sys
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dictate"))
import dictate as d


def test_marks():
    out = d.Output([])
    assert out.prepare("the first—") + out.prepare("—second") == "the first second"
    assert out.prepare("third— fourth") == " third fourth"
    assert out.prepare("well-known 10–20") == " well-known 10–20"
    assert out.prepare("a em dash b") == " a — b"
    out.set_dictionary({"long mark": "—"})
    assert "—" in out.prepare("long mark")


def fixture(hardware, name):
    app = d.App.__new__(d.App)
    app.s = {"microphone": name}
    app.kvm = hardware
    app.engine = Mock()
    app.out = d.Output([])
    app.session_lock = threading.RLock()
    app.sessions = []
    app.worker = app.usb_seen = app.retry_at = None
    app.listening = app.beeps = False
    app.state = "off"
    app.set_state = lambda state: setattr(app, "state", state)
    app.loop = lambda q, flag: flag.wait()
    return app


def test_recovery():
    app = fixture("test", "receiver")
    sd = Mock()
    sd.PortAudioError = RuntimeError
    sd.query_devices.return_value = [{"name": "other", "max_input_channels": 1}]
    with patch.dict(sys.modules, sounddevice=sd), patch.object(d, "log", lambda msg: None):
        app.check_kvm(True, 0)
        app.check_kvm(True, 2)
        assert not app.listening and not sd.InputStream.called
        sd.query_devices.return_value[0]["name"] = "Receiver"
        app.check_kvm(True, 8)
        assert app.state == "connecting"
        app.frame_clock = [9, True]
        app.check_kvm(True, 9)
        assert app.state == "listening"
        app.check_kvm(None, 10)
        app.check_kvm(True, 13)
        assert not app.listening
        app.worker.join(1)
        app.check_kvm(True, 15)
        assert app.listening
        app.stop()
        app.worker.join(1)
        app.check_kvm(True, 20)
        assert not app.listening
        app.check_kvm(False, 21)
        app.check_kvm(True, 22)
        app.check_kvm(True, 24)
        assert app.listening and len(app.sessions) == 1
        app.check_kvm(False, 25)
        assert not app.listening and not app.sessions


def device_trial(hardware, name):
    assert d.usb_present(hardware)
    app = fixture(hardware, name)
    with patch.object(d, "log", lambda msg: None):
        try:
            for cycle in range(2):
                app.check_kvm(True, time.monotonic())
                time.sleep(1.1)
                app.check_kvm(True, time.monotonic())
                time.sleep(0.6)
                app.check_kvm(True, time.monotonic())
                assert app.state == "listening" and app.q.qsize() >= 5
                print("Audio blocks received:", app.q.qsize())
                app.check_kvm(False, time.monotonic())
                app.worker.join(1)
        finally:
            app.stop()


if __name__ == "__main__":
    test_marks()
    test_recovery()
    print("Marks and simulated recovery passed")
    if len(sys.argv) == 3:
        device_trial(*sys.argv[1:])
