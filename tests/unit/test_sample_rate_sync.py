"""
Tests for keeping the DSP and GUI in sync with the SDR's actual sample rate.
"""

import os

import numpy as np
import pytest

pytest.importorskip("PyQt6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread, pyqtSignal  # noqa: E402

from tetraear.ui import modern  # noqa: E402

VALID_RATES = [0.225e6, 0.9e6, 1.024e6, 1.536e6, 1.8e6, 1.92e6, 2.048e6, 2.4e6, 2.56e6, 2.88e6, 3.2e6]


class _FakeRTL:
    def __init__(self, frequency=0, sample_rate=0, gain=0, bias_tee=False):
        self.frequency = frequency
        self.sample_rate = sample_rate
        self.gain = gain
        self.bias_tee = bias_tee
        self.sdr = object()
        self.closed = False

    def open(self):
        self.sample_rate = min(VALID_RATES, key=lambda r: abs(r - self.sample_rate))
        return True

    def read_samples(self, num_samples):
        raise RuntimeError("stop loop")

    def close(self):
        self.closed = True


class _FakeProcessor:
    created_with = []

    def __init__(self, sample_rate=2.4e6):
        self.sample_rate = sample_rate
        _FakeProcessor.created_with.append(sample_rate)


class _FakeDecoder:
    def __init__(self, auto_decrypt=True):
        self.auto_decrypt = auto_decrypt

    def set_keys(self, keys):
        pass


class _FakeVoiceProcessor:
    pass


@pytest.mark.unit
def test_capture_thread_syncs_processor_with_rounded_capture_rate(monkeypatch):
    """SignalProcessor must use the rate RTLCapture actually applied, not the requested one."""
    monkeypatch.setattr(modern, "RTLCapture", _FakeRTL)
    monkeypatch.setattr(modern, "SignalProcessor", _FakeProcessor)
    monkeypatch.setattr(modern, "TetraDecoder", _FakeDecoder)
    monkeypatch.setattr(modern, "VoiceProcessor", _FakeVoiceProcessor)
    _FakeProcessor.created_with = []

    thread = modern.CaptureThread()
    thread.sample_rate = 2.0e6  # rounds to 2.048 MHz on the SDR
    thread.run()

    assert _FakeProcessor.created_with == [2.048e6]
    assert thread.sample_rate == 2.048e6
    assert thread.processor.sample_rate == 2.048e6


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def window(qapp):
    win = modern.ModernTetraGUI()
    yield win
    win.close()


@pytest.mark.unit
def test_start_uses_valid_rate_for_slider_index(window, monkeypatch):
    """Starting capture must request the slider's real rate (2.048 MHz), not a formula guess."""
    seen = {}

    class FakeCaptureThread(QThread):
        signal_detected = pyqtSignal(float, float)
        signal_lost = pyqtSignal()
        frame_decoded = pyqtSignal(dict)
        raw_audio_data = pyqtSignal(np.ndarray)
        voice_audio_data = pyqtSignal(np.ndarray)
        error_occurred = pyqtSignal(str)
        status_update = pyqtSignal(str)
        spectrum_update = pyqtSignal(np.ndarray, np.ndarray)
        sample_rate_changed = pyqtSignal(float)

        def __init__(self):
            super().__init__()
            self.sample_rate = None
            seen["instance"] = self

        def set_monitor_raw(self, enabled):
            pass

        def set_bias_tee(self, enabled):
            pass

        def set_keys(self, keys):
            pass

        def start(self):
            pass

    monkeypatch.setattr(modern, "CaptureThread", FakeCaptureThread)
    window.sample_rate_slider.setValue(2)  # 2.048 MHz
    window.on_start()

    assert seen["instance"].sample_rate == 2.048e6


@pytest.mark.unit
def test_ui_reflects_actual_sample_rate(window):
    """A rounded sample rate reported by the capture thread updates slider, label and state."""
    window.sample_rate_slider.setValue(0)
    window.on_actual_sample_rate_changed(2.048e6)

    assert window.sample_rate == 2.048e6
    assert window.sample_rate_slider.value() == 2
    assert window.sample_rate_label.text() == "2.048 MHz"
