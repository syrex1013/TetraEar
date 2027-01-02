"""Decode a short excerpt of a real off-air TETRA capture.

The fixture is 120 000 interleaved int8 IQ samples (2.048 MS/s) captured on a
real TETRA carrier (MCC 262, MNC 1001, main carrier 3612 -> 390.3125 MHz).
Before the validator fix, every frame carrying this network identity was
dropped as invalid, so no call metadata ever reached the UI tables.
"""

from pathlib import Path

import numpy as np
import pytest

from tetraear.core.decoder import TetraDecoder
from tetraear.core.validator import TetraSignalValidator
from tetraear.signal.processor import SignalProcessor

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "tetra_real_iq_120k.i8"


def _load_fixture():
    iq8 = np.fromfile(FIXTURE, dtype=np.int8)
    return (iq8[0::2].astype(np.float32) + 1j * iq8[1::2].astype(np.float32)).astype(np.complex64)


@pytest.mark.integration
def test_real_iq_produces_validated_call_metadata():
    assert FIXTURE.exists(), "real IQ fixture missing"
    samples = _load_fixture()
    proc = SignalProcessor(sample_rate=2_048_000)
    symbols = proc.process(samples)
    decoder = TetraDecoder()
    frames = decoder.decode(symbols, confidences=proc.symbol_confidence)

    assert any(f.get("type_name") == "SB1" and f.get("crc_ok") for f in frames)

    metas = [f["call_metadata"] for f in frames if f.get("call_metadata")]
    assert metas, "expected call metadata from real broadcast frames"
    sysinfo = [m for m in metas if m.get("call_type") == "SYSINFO"]
    assert sysinfo, "expected SYSINFO metadata from BNCH"
    assert sysinfo[0]["mcc"] == 262
    assert sysinfo[0]["mnc"] == 1001
    assert sysinfo[0]["location_area"] == 283
    assert sysinfo[0]["main_carrier"] == 3612

    validator = TetraSignalValidator()
    sysinfo_frame = next(
        f for f in frames if f.get("call_metadata") and f["call_metadata"].get("call_type") == "SYSINFO"
    )
    is_valid, confidence, issues = validator.validate_frame(sysinfo_frame)
    assert is_valid is True
    assert confidence >= 0.7
    assert issues == []
