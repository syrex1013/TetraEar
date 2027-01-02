"""Regression test on a real over-the-air TETRA capture.

The fixture is 120000 complex samples of a real 390.313 MHz capture at
2.048 MS/s, stored as interleaved signed 8-bit I/Q. It contains three sync
bursts (F correction field, SB1, BBK, SB2) from MCC 262 / MNC 1001 followed
by a SCH_F burst. It guards the ETSI EN 300 392-2 Table 5.1 dibit mapping
(+pi/4 -> 00, +3pi/4 -> 01, -pi/4 -> 10, -3pi/4 -> 11): swapping 01 and 10
still decodes the synthetic transmitter if both sides share the mistake but
fails every CRC on real signals.
"""

from pathlib import Path

import numpy as np
import pytest

from tetraear.core.decoder import TetraDecoder
from tetraear.signal.processor import SignalProcessor

FIXTURE = Path(__file__).parent.parent / "fixtures" / "tetra_real_iq_120k.i8"
SAMPLE_RATE = 2_048_000


def _load_fixture() -> np.ndarray:
    raw = np.fromfile(FIXTURE, dtype=np.int8)
    return (raw[0::2].astype(np.float32) + 1j * raw[1::2].astype(np.float32)).astype(np.complex64)


@pytest.mark.unit
class TestRealIqCapture:
    def test_real_sync_bursts_decode_with_valid_crc(self):
        processor = SignalProcessor(sample_rate=SAMPLE_RATE)
        symbols = processor.process(_load_fixture())
        decoder = TetraDecoder()
        frames = decoder.decode(symbols, confidences=processor.symbol_confidence)

        assert frames, "real IQ must yield bursts"
        assert all(frame["crc_ok"] for frame in frames)

        sb1 = [frame for frame in frames if frame["type"] == "SB1"]
        sb2 = [frame for frame in frames if frame["type"] == "SB2"]
        sch_f = [frame for frame in frames if frame["type"] == "SCH_F"]
        assert len(sb1) == 3
        assert len(sb2) == 3
        assert len(sch_f) == 1
        assert all(frame["mcc"] == 262 and frame["mnc"] == 1001 for frame in sb1)
        assert decoder.lower_mac.mcc == 262
        assert decoder.lower_mac.mnc == 1001
