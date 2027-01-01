"""Tests for audio output sample-rate handling in tetraear.ui.modern."""

import numpy as np
import pytest

from tetraear.ui import modern


class FakeStream:
    def __init__(self, samplerate, channels, dtype, device):
        self.samplerate = samplerate
        self.channels = channels
        self.dtype = dtype
        self.device = device
        self.active = False
        self.written = []
        self.closed = False

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def close(self):
        self.closed = True
        self.active = False

    def write(self, data):
        self.written.append(np.asarray(data))


class FakeOutputStream:
    """Mimics sounddevice.OutputStream, rejecting rates the fake device refuses."""

    def __init__(self, rejected_rates, rejected_devices=()):
        self.rejected_rates = set(rejected_rates)
        self.rejected_devices = set(rejected_devices)
        self.attempts = []

    def __call__(self, samplerate, channels, dtype, device):
        self.attempts.append((samplerate, device))
        if samplerate in self.rejected_rates or device in self.rejected_devices:
            raise ValueError("Error opening OutputStream: Invalid sample rate [PaErrorCode -9997]")
        return FakeStream(samplerate, channels, dtype, device)


class DummySettings:
    def __init__(self, device):
        self.device = device

    def get(self, key, default=None):
        return self.device if key == "audio_device" else default


class DummyGUI:
    def __init__(self, device):
        self.settings_manager = DummySettings(device)
        self.logged = []
        self.audio_stream = None
        self.audio_stream_rate = None

    def log(self, msg, color=None):
        self.logged.append(msg)

    def init_audio(self):
        return modern.ModernTetraGUI.init_audio(self)

    def _reset_audio_stream(self):
        return modern.ModernTetraGUI._reset_audio_stream(self)

    def _play_audio(self, data, src_rate):
        return modern.ModernTetraGUI._play_audio(self, data, src_rate)


def patch_sd(monkeypatch, stream_factory, query=None):
    monkeypatch.setattr(modern.sd, "OutputStream", stream_factory)
    if query is not None:
        monkeypatch.setattr(modern.sd, "query_devices", query)


def test_init_audio_uses_device_default_rate(monkeypatch):
    factory = FakeOutputStream(rejected_rates={8000})
    patch_sd(monkeypatch, factory, lambda device, kind=None: {"default_samplerate": 96000.0})
    gui = DummyGUI(14)

    assert modern.ModernTetraGUI.init_audio(gui) is True
    assert gui.audio_stream_rate == 96000
    assert gui.audio_stream.samplerate == 96000
    assert gui.audio_stream.active


def test_init_audio_falls_back_when_device_rejects_8000(monkeypatch):
    factory = FakeOutputStream(rejected_rates={8000})
    patch_sd(monkeypatch, factory, lambda device, kind=None: {"default_samplerate": 8000.0})
    gui = DummyGUI(14)

    assert modern.ModernTetraGUI.init_audio(gui) is True
    assert gui.audio_stream_rate == 48000
    assert (8000, 14) in factory.attempts
    assert (48000, 14) in factory.attempts


def test_init_audio_falls_back_to_default_device(monkeypatch):
    factory = FakeOutputStream(rejected_rates={8000}, rejected_devices={14})
    patch_sd(monkeypatch, factory, lambda device, kind=None: {"default_samplerate": 48000.0})
    gui = DummyGUI(14)

    assert modern.ModernTetraGUI.init_audio(gui) is True
    assert gui.audio_stream_rate == 48000
    assert gui.audio_stream.device is None


def test_init_audio_failure_is_reported_once(monkeypatch):
    factory = FakeOutputStream(rejected_rates=set(range(1, 200000)))
    patch_sd(monkeypatch, factory, lambda device, kind=None: {"default_samplerate": 8000.0})
    gui = DummyGUI(14)

    assert modern.ModernTetraGUI.init_audio(gui) is False
    assert modern.ModernTetraGUI.init_audio(gui) is False
    assert gui.audio_stream is None
    assert len(gui.logged) == 1


def test_resample_audio_lengths_and_dtype():
    data = np.sin(2 * np.pi * 1000 * np.arange(480) / 8000).astype(np.float32)

    up = modern.resample_audio(data, 8000, 48000)
    assert up.dtype == np.float32
    assert len(up) == 480 * 6

    up2 = modern.resample_audio(data, 48000, 96000)
    assert len(up2) == 480 * 2


def test_resample_audio_same_rate_is_passthrough():
    data = np.arange(16, dtype=np.float32)
    out = modern.resample_audio(data, 8000, 8000)
    assert np.array_equal(out, data)


def test_resample_audio_empty_and_single_sample():
    assert modern.resample_audio(np.array([], dtype=np.float32), 8000, 48000).size == 0
    single = modern.resample_audio(np.array([0.5], dtype=np.float32), 8000, 48000)
    assert single.size >= 1


def test_resample_preserves_tone_frequency():
    src_rate = 8000
    t = np.arange(src_rate) / src_rate
    tone = np.sin(2 * np.pi * 1000 * t).astype(np.float32)
    out = modern.resample_audio(tone, 8000, 48000)
    spectrum = np.abs(np.fft.rfft(out))
    freqs = np.fft.rfftfreq(len(out), d=1.0 / 48000)
    peak = freqs[int(np.argmax(spectrum))]
    assert abs(peak - 1000) < 20


def test_resample_dc_has_no_edge_pop():
    dc = np.full(480, 0.25, dtype=np.float32)
    out = modern.resample_audio(dc, 8000, 48000)
    assert np.allclose(out, 0.25, atol=1e-3)


def test_play_audio_resamples_before_write(monkeypatch):
    gui = DummyGUI(None)
    gui.audio_stream = FakeStream(48000, 1, "float32", None)
    gui.audio_stream_rate = 48000
    gui.audio_stream.active = True

    voice = np.ones(480, dtype=np.float32) * 0.25
    gui._play_audio(voice, modern.VOICE_SAMPLE_RATE)
    assert len(gui.audio_stream.written) == 1
    written = gui.audio_stream.written[0]
    assert written.dtype == np.float32
    assert len(written) == 2880

    raw = np.ones(9600, dtype=np.float32) * 0.25
    gui._play_audio(raw, modern.RAW_MONITOR_SAMPLE_RATE)
    written_raw = gui.audio_stream.written[1]
    assert len(written_raw) == 9600


def test_play_audio_write_error_does_not_raise(monkeypatch):
    gui = DummyGUI(None)
    gui.audio_stream = FakeStream(48000, 1, "float32", None)
    gui.audio_stream_rate = 48000
    gui.audio_stream.active = True
    gui.audio_stream.write = lambda data: (_ for _ in ()).throw(RuntimeError("boom"))

    gui._play_audio(np.ones(480, dtype=np.float32), 8000)
    assert gui.audio_stream is None
    assert gui.audio_stream_rate is None
