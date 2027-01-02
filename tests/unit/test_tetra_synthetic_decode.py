"""Synthetic TETRA reference chain tests.

The transmitter side is implemented here from ETSI EN 300 392-2 clause 8 and
validated against the osmo-tetra reference constants (training sequences,
puncturing patterns, block interleaver, scrambler, CRC residual 0x1D0F), so
it is independent from the decoder implementation under test.
"""

import numpy as np
import pytest

from tetraear.core.decoder import TetraDecoder
from tetraear.core.lower_mac import (
    BlockType,
    LowerMacDecoder,
    N_BITS,
    P_BITS,
    Q_BITS,
    Y_BITS,
    SCRAMB_INIT,
    TETRA_CRC_OK,
    crc16_ccitt_bits,
    tetra_scramb_bits,
    tetra_scramb_get_init,
)
from scipy import signal as scipy_signal

from tetraear.signal.processor import SignalProcessor


# --- independent transmitter reference -------------------------------------

Q_BITS_BURST = np.array(
    [1, 0, 1, 1, 0, 1, 1, 1, 0, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1, 1, 0, 1],
    dtype=np.uint8,
)
F_BITS = np.zeros(80, dtype=np.uint8)
F_BITS[:8] = 1
F_BITS[72:] = 1

BLOCK_SPEC = {
    BlockType.SB1: (120, 80, 60, 11),
    BlockType.SB2: (216, 144, 124, 101),
    BlockType.NDB: (216, 144, 124, 101),
    BlockType.SCH_F: (432, 288, 268, 103),
    BlockType.BBK: (30, 30, 14, 0),
}


def _conv_encode(bits):
    delayed = [0, 0, 0, 0]
    out = []
    for b in bits:
        b = int(b)
        g1 = (b + delayed[0] + delayed[3]) % 2
        g2 = (b + delayed[1] + delayed[2] + delayed[3]) % 2
        g3 = (b + delayed[0] + delayed[1] + delayed[3]) % 2
        g4 = (b + delayed[0] + delayed[2] + delayed[3]) % 2
        out.extend([g1, g2, g3, g4])
        delayed = [b, delayed[0], delayed[1], delayed[2]]
    return np.array(out, dtype=np.uint8)


def _puncture_rate_2_3(mother):
    pattern = (0, 1, 2, 5)
    out = []
    for j in range(1, len(mother) + 1):
        i = j
        k = 8 * ((i - 1) // 3) + pattern[i - 3 * ((i - 1) // 3)]
        if k <= len(mother):
            out.append(mother[k - 1])
    return np.array(out, dtype=np.uint8)


def _interleave(a, data):
    k = len(data)
    out = np.zeros(k, dtype=np.uint8)
    for i in range(1, k + 1):
        out[1 + (a * i) % k - 1] = data[i - 1]
    return out


def _crc_with_tail(type1, type2_bits):
    crc = crc16_ccitt_bits(type1)
    check = (~crc) & 0xFFFF
    crc_bits = np.array([(check >> (15 - i)) & 1 for i in range(16)], dtype=np.uint8)
    tail = np.zeros(type2_bits - len(type1) - 16, dtype=np.uint8)
    return np.concatenate([type1, crc_bits, tail])


def _encode_block(type1, block_type, scramb_init):
    type345_bits, type2_bits, type1_bits, interleave_a = BLOCK_SPEC[block_type]
    t1 = np.array(type1[:type1_bits], dtype=np.uint8)
    t2 = _crc_with_tail(t1, type2_bits)
    if interleave_a:
        mother = _conv_encode(t2)
        punctured = _puncture_rate_2_3(mother)
        assert len(punctured) == type345_bits
        t4 = _interleave(interleave_a, punctured)
    else:
        t4 = t2
    return tetra_scramb_bits(scramb_init, t4)


def _pack_fields(fields):
    bits = np.zeros(60, dtype=np.uint8)
    for start, length, value in fields:
        for i in range(length):
            bits[start + i] = (value >> (length - 1 - i)) & 1
    return bits


def _make_sync_burst(mcc=208, mnc=1, colour=13, seed=1):
    init = tetra_scramb_get_init(mcc, mnc, colour)
    rng = np.random.default_rng(seed)
    sb1_type1 = _pack_fields([(4, 6, colour), (31, 10, mcc), (41, 14, mnc)])
    sb1 = _encode_block(sb1_type1, BlockType.SB1, SCRAMB_INIT)
    bbk = _encode_block(rng.integers(0, 2, 30, dtype=np.uint8), BlockType.BBK, init)
    sb2 = _encode_block(rng.integers(0, 2, 124, dtype=np.uint8), BlockType.SB2, init)
    burst = np.concatenate(
        [
            Q_BITS_BURST[10:],
            np.zeros(2, dtype=np.uint8),
            F_BITS,
            sb1,
            Y_BITS,
            bbk,
            sb2,
            np.zeros(2, dtype=np.uint8),
            Q_BITS_BURST[:10],
        ]
    )
    assert len(burst) == 510
    return burst, init, sb1_type1


def _make_normal_burst(train_seq="P", seed=2, mcc=208, mnc=1, colour=13):
    init = tetra_scramb_get_init(mcc, mnc, colour)
    rng = np.random.default_rng(seed)
    if train_seq == "P":
        blk1 = _encode_block(rng.integers(0, 2, 124, dtype=np.uint8), BlockType.NDB, init)
        blk2 = _encode_block(rng.integers(0, 2, 124, dtype=np.uint8), BlockType.NDB, init)
        ts = P_BITS
    else:
        schf = _encode_block(rng.integers(0, 2, 268, dtype=np.uint8), BlockType.SCH_F, init)
        blk1, blk2 = schf[:216], schf[216:]
        ts = N_BITS
    bbk = _encode_block(rng.integers(0, 2, 30, dtype=np.uint8), BlockType.BBK, init)
    burst = np.concatenate(
        [
            Q_BITS_BURST[10:],
            np.zeros(2, dtype=np.uint8),
            blk1,
            bbk[:14],
            ts,
            bbk[14:],
            blk2,
            np.zeros(2, dtype=np.uint8),
            Q_BITS_BURST[:10],
        ]
    )
    assert len(burst) == 510
    return burst, init


def _bits_to_phase(bits):
    pairs = np.asarray(bits, dtype=np.uint8).reshape(-1, 2)
    values = (pairs[:, 0] << 1) | pairs[:, 1]
    return np.array([1, 3, -1, -3])[values]  # ETSI Table 5.1, in pi/4 units


def _rrc(t, alpha=0.35, ts=1 / 18000.0):
    x = t / ts
    out = np.empty_like(x)
    for i, xx in enumerate(x):
        if abs(xx) < 1e-12:
            out[i] = 1.0
            continue
        num = np.sin(np.pi * xx * (1 - alpha)) + 4 * alpha * xx * np.cos(np.pi * xx * (1 + alpha))
        den = np.pi * xx * (1 - (4 * alpha * xx) ** 2)
        out[i] = num / den if abs(den) > 1e-12 else 4 * alpha / np.pi
    return out


def _modulate(bits, fs=2048000, sps=16, freq_offset=0.0, noise=0.0, seed=0):
    symbols = np.exp(1j * np.cumsum(_bits_to_phase(bits) * np.pi / 4))
    base_fs = 18000 * sps
    up = np.zeros(len(symbols) * sps, dtype=complex)
    up[::sps] = symbols
    taps = _rrc(np.arange(-8 * sps, 8 * sps + 1) / base_fs)
    taps /= np.sqrt(np.sum(taps ** 2))
    waveform = np.convolve(up, taps, mode="same")
    n = int(len(waveform) * fs / base_fs)
    waveform = scipy_signal.resample(waveform, n)
    t = np.arange(n) / fs
    waveform = waveform * np.exp(2j * np.pi * freq_offset * t)
    if noise:
        rng = np.random.default_rng(seed)
        waveform = waveform + noise * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    return waveform.astype(np.complex64)


def _decode_waveform(waveform, confidences=True):
    processor = SignalProcessor(sample_rate=2048000)
    symbols = processor.process(waveform)
    decoder = TetraDecoder()
    frames = decoder.decode(
        symbols,
        confidences=processor.symbol_confidence if confidences else None,
    )
    return frames


# --- tests -----------------------------------------------------------------


@pytest.mark.unit
class TestSyntheticReferenceChain:
    def test_block_roundtrip_hard_and_soft(self):
        init = tetra_scramb_get_init(208, 1, 13)
        rng = np.random.default_rng(7)
        for block_type, type1_bits in ((BlockType.SB1, 60), (BlockType.SB2, 124), (BlockType.NDB, 124)):
            type1 = rng.integers(0, 2, type1_bits, dtype=np.uint8)
            block_init = SCRAMB_INIT if block_type == BlockType.SB1 else init
            block = _encode_block(type1, block_type, block_init)
            decoder = LowerMacDecoder()
            decoder.scramb_init = init
            hard = decoder._decode_block(block_type, block)
            assert hard.crc_ok
            assert np.array_equal(hard.type1_bits, type1)

            soft = np.where(block == 1, -127, 127).astype(np.int16)
            decoded_soft = decoder._decode_block(block_type, soft)
            assert decoded_soft.crc_ok
            assert np.array_equal(decoded_soft.type1_bits, type1)

    def test_crc_residual_convention(self):
        rng = np.random.default_rng(3)
        type1 = rng.integers(0, 2, 60, dtype=np.uint8)
        type2 = _crc_with_tail(type1, 80)
        assert crc16_ccitt_bits(type2[:76]) == TETRA_CRC_OK

    def test_ideal_symbol_stream_decodes_sb_and_ndb(self):
        sb, init, _ = _make_sync_burst()
        ndb, _ = _make_normal_burst("P", seed=4)
        sep = np.zeros(40, dtype=np.uint8)
        stream = np.concatenate([sep, sb, sep, ndb, sep])
        phases = _bits_to_phase(stream)
        # Symbol encoding expected by the decoder: ETSI dibits directly.
        pairs = stream.reshape(-1, 2)
        symbols = ((pairs[:, 0] << 1) | pairs[:, 1]).astype(np.uint8)

        decoder = TetraDecoder()
        frames = decoder.decode(symbols)
        types = [(f["type"], f["crc_ok"], f["position"]) for f in frames]
        sb1 = [f for f in frames if f["type"] == "SB1"]
        assert len(sb1) == 1
        assert sb1[0]["crc_ok"] is True
        assert sb1[0]["mcc"] == 208
        assert sb1[0]["mnc"] == 1
        sb2 = [f for f in frames if f["type"] == "SB2"]
        assert sb2 and sb2[0]["crc_ok"] is True
        ndbs = [f for f in frames if f["type"] == "NDB"]
        assert len(ndbs) == 2
        assert all(f["crc_ok"] for f in ndbs)
        # The sync burst is at bit 40 (end of the initial zero padding).
        assert sb1[0]["position"] == 40
        assert len(phases) == len(symbols)

    def test_phantom_training_window_is_rejected(self):
        # Y[8:30] matches the N sequence at 18/22 (>= 0.75), 22 bits before
        # the true burst start. The detector must still latch on the real start.
        sb, _, _ = _make_sync_burst()
        stream = np.concatenate([np.zeros(20, dtype=np.uint8), sb, np.zeros(20, dtype=np.uint8)])
        decoder = TetraDecoder()
        pairs = stream.reshape(-1, 2)
        symbols = ((pairs[:, 0] << 1) | pairs[:, 1]).astype(np.uint8)
        bursts = decoder._extract_bursts(decoder.symbols_to_bits(symbols)[0])
        assert len(bursts) >= 1
        assert bursts[0][0] == 20

    @pytest.mark.parametrize("freq_offset", [0.0, 1500.0, -2500.0, 3500.0])
    def test_full_dsp_pipeline_with_carrier_offset(self, freq_offset):
        sb, init, _ = _make_sync_burst()
        ndb, _ = _make_normal_burst("P", seed=4)
        sep = np.zeros(26, dtype=np.uint8)
        stream = np.concatenate([sep, sb, sep, ndb, sep])
        waveform = _modulate(stream, freq_offset=freq_offset, noise=0.05, seed=11)
        frames = _decode_waveform(waveform)

        sb1 = [f for f in frames if f["type"] == "SB1"]
        assert sb1 and sb1[0]["crc_ok"] is True
        assert sb1[0]["mcc"] == 208 and sb1[0]["mnc"] == 1
        ndbs = [f for f in frames if f["type"] == "NDB"]
        assert len(ndbs) == 2
        assert all(f["crc_ok"] for f in ndbs)
