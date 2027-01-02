"""Non-regression tests for vectorised training-sequence detection and demodulation."""

import numpy as np
import pytest

from tetraear.core.decoder import TetraDecoder
from tetraear.core.lower_mac import (
    TrainSeq,
    Y_BITS,
    N_BITS,
    P_BITS,
    Q_BITS,
    detect_training_sequence,
    detect_training_sequences,
    find_bursts,
)
from tetraear.signal.processor import SignalProcessor


def _reference_detect(bits: np.ndarray, start: int = 0) -> tuple[TrainSeq, float]:
    """Scalar reference implementation (pre-vectorisation behaviour)."""
    if len(bits) < start + 510:
        return TrainSeq.UNKNOWN, 0.0
    sync_window = bits[start + 214 : start + 214 + len(Y_BITS)]
    sync_corr = float(np.mean(sync_window == Y_BITS)) if len(sync_window) == len(Y_BITS) else 0.0
    norm_window = bits[start + 244 : start + 244 + len(N_BITS)]
    if len(norm_window) != len(N_BITS):
        return TrainSeq.UNKNOWN, 0.0

    n_corr = float(np.mean(norm_window == N_BITS))
    p_corr = float(np.mean(norm_window == P_BITS))
    q_corr = float(np.mean(norm_window == Q_BITS))
    best_norm = max(n_corr, p_corr, q_corr)

    if sync_corr >= 0.75 and sync_corr >= best_norm:
        return TrainSeq.SYNC, sync_corr
    if best_norm >= 0.8:
        if n_corr >= p_corr and n_corr >= q_corr:
            return TrainSeq.NORM_1, n_corr
        if p_corr >= q_corr:
            return TrainSeq.NORM_2, p_corr
        return TrainSeq.NORM_3, q_corr
    return TrainSeq.UNKNOWN, max(sync_corr, best_norm)


def _reference_score(bits: np.ndarray) -> int:
    matches = 0
    idx = 0
    max_len = min(len(bits), 510 * 12)
    while idx + 510 <= max_len:
        ts, corr = _reference_detect(bits, idx)
        if ts != TrainSeq.UNKNOWN and corr >= 0.75:
            matches += 1
            idx += 510
        else:
            idx += 2
    return matches


def _reference_candidates(bits: np.ndarray) -> list[tuple[int, TrainSeq]]:
    """Scalar reference for the strongest-non-overlapping burst selection."""
    if len(bits) < 510:
        return []
    hard = (np.asarray(bits) != 0).astype(np.uint8)
    candidates: list[tuple[float, int, TrainSeq]] = []
    for pos in range(0, len(hard) - 510 + 1, 2):
        sync_corr = float(np.mean(hard[pos + 214 : pos + 214 + len(Y_BITS)] == Y_BITS))
        norm_window = hard[pos + 244 : pos + 244 + len(N_BITS)]
        norm_scores = [
            (float(np.mean(norm_window == pattern)), seq)
            for pattern, seq in ((N_BITS, TrainSeq.NORM_1), (P_BITS, TrainSeq.NORM_2), (Q_BITS, TrainSeq.NORM_3))
        ]
        best_norm, best_seq = max(norm_scores, key=lambda item: item[0])
        if sync_corr >= 0.75 and sync_corr >= best_norm:
            candidates.append((sync_corr, pos, TrainSeq.SYNC))
        elif best_norm >= 0.75:
            candidates.append((best_norm, pos, best_seq))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    selected: list[tuple[int, TrainSeq]] = []
    occupied: list[int] = []
    for _, pos, seq in candidates:
        if all(abs(pos - other) >= 510 for other in occupied):
            occupied.append(pos)
            selected.append((pos, seq))
    selected.sort(key=lambda item: item[0])
    return selected


def _reference_extract(bits: np.ndarray) -> list[tuple[int, TrainSeq]]:
    bursts: list[tuple[int, TrainSeq]] = []
    idx = 0
    while idx + 510 <= len(bits):
        ts, corr = _reference_detect(bits, idx)
        if ts != TrainSeq.UNKNOWN and corr >= 0.75:
            bursts.append((idx, ts))
            idx += 510
        else:
            idx += 2
    return bursts


def _make_burst(train_seq: TrainSeq, rng: np.random.Generator, noise: float = 0.0) -> np.ndarray:
    burst = rng.integers(0, 2, size=510).astype(np.uint8)
    if train_seq == TrainSeq.SYNC:
        burst[214 : 214 + len(Y_BITS)] = Y_BITS
    elif train_seq == TrainSeq.NORM_1:
        burst[244 : 244 + len(N_BITS)] = N_BITS
    elif train_seq == TrainSeq.NORM_2:
        burst[244 : 244 + len(N_BITS)] = P_BITS
    elif train_seq == TrainSeq.NORM_3:
        burst[244 : 244 + len(N_BITS)] = Q_BITS
    if noise > 0:
        flip = rng.random(510) < noise
        burst[flip] ^= 1
    return burst


class TestTrainingSequenceDetectionParity:
    @pytest.mark.parametrize("seed", [0, 1, 2, 3, 4, 5, 6, 7])
    def test_random_bits_match_scalar_reference(self, seed):
        rng = np.random.default_rng(seed)
        length = int(rng.integers(511, 1400))
        bits = rng.integers(0, 2, size=length).astype(np.uint8)
        codes, corrs = detect_training_sequences(bits, stride=2)
        expected_starts = list(range(0, length - 510 + 1, 2))
        assert len(codes) == len(expected_starts)
        for i, start in enumerate(expected_starts):
            ts, corr = _reference_detect(bits, start)
            assert ts.value == (
                "UNKNOWN" if codes[i] == 0 else {1: "SYNC", 2: "NORM_1", 3: "NORM_2", 4: "NORM_3"}[int(codes[i])]
            )
            assert corrs[i] == pytest.approx(corr)
            # Singular entry point must agree too.
            ts_single, corr_single = detect_training_sequence(bits, start)
            assert ts_single == ts
            assert corr_single == corr

    @pytest.mark.parametrize("seed", [10, 11, 12, 13])
    def test_find_bursts_matches_scalar_reference(self, seed):
        rng = np.random.default_rng(seed)
        # Mix random noise with planted bursts so both hit and miss paths run.
        chunks = []
        for seq in (TrainSeq.SYNC, TrainSeq.NORM_1, TrainSeq.NORM_2, TrainSeq.NORM_3):
            chunks.append(_make_burst(seq, rng, noise=0.05))
            chunks.append(rng.integers(0, 2, size=int(rng.integers(20, 120))).astype(np.uint8))
        bits = np.concatenate(chunks)
        assert find_bursts(bits) == _reference_extract(bits)
        decoder = TetraDecoder(auto_decrypt=False)
        expected = _reference_candidates(bits)
        assert decoder._extract_bursts(bits) == expected
        assert decoder._score_training_sequences(bits) == len(expected)

    def test_random_score_matches_scalar_reference(self):
        rng = np.random.default_rng(42)
        decoder = TetraDecoder(auto_decrypt=False)
        for _ in range(5):
            bits = rng.integers(0, 2, size=1152).astype(np.uint8)
            assert decoder._score_training_sequences(bits) == len(_reference_candidates(bits))

    def test_soft_bits_keep_scalar_behaviour(self):
        rng = np.random.default_rng(99)
        bits = rng.integers(-100, 101, size=900).astype(np.int16)
        codes, corrs = detect_training_sequences(bits, stride=2)
        for i, start in enumerate(range(0, len(bits) - 510 + 1, 2)):
            ts, corr = _reference_detect(bits, start)
            assert int(codes[i]) == {
                TrainSeq.UNKNOWN: 0,
                TrainSeq.SYNC: 1,
                TrainSeq.NORM_1: 2,
                TrainSeq.NORM_2: 3,
                TrainSeq.NORM_3: 4,
            }[ts]
            assert corrs[i] == pytest.approx(corr)

    def test_short_inputs(self):
        for length in (0, 200, 510, 511):
            bits = np.zeros(length, dtype=np.uint8)
            codes, corrs = detect_training_sequences(bits)
            if length < 510:
                assert len(codes) == 0 and len(corrs) == 0
            else:
                assert len(codes) == 1
            assert detect_training_sequence(bits, 0) == _reference_detect(bits, 0)


class TestKnownBursts:
    def test_planted_bursts_detected(self):
        rng = np.random.default_rng(3)
        sequences = [TrainSeq.SYNC, TrainSeq.NORM_1, TrainSeq.NORM_2, TrainSeq.NORM_3]
        bits = np.concatenate([_make_burst(seq, rng) for seq in sequences])
        bursts = find_bursts(bits)
        assert bursts == [(i * 510, seq) for i, seq in enumerate(sequences)]

    def test_burst_after_offset_detected(self):
        burst = np.zeros(510, dtype=np.uint8)
        burst[214 : 214 + len(Y_BITS)] = Y_BITS
        bits = np.concatenate([np.zeros(240, dtype=np.uint8), burst])
        ts, corr = detect_training_sequence(bits, 240)
        assert ts == TrainSeq.SYNC
        assert corr == pytest.approx(1.0)
        # Greedy scan output must match the historical scalar implementation.
        assert find_bursts(bits) == _reference_extract(bits)

    def test_score_counts_all_bursts(self):
        rng = np.random.default_rng(5)
        sequences = [TrainSeq.SYNC, TrainSeq.NORM_2, TrainSeq.NORM_1]
        bits = np.concatenate([_make_burst(seq, rng) for seq in sequences])
        decoder = TetraDecoder(auto_decrypt=False)
        assert decoder._score_training_sequences(bits) == 3


class TestDemodulateParity:
    @staticmethod
    def _scalar_demodulate(samples):
        if len(samples) < 2:
            return np.array([], dtype=np.uint8), np.array([], dtype=np.float32)
        sample_power = np.abs(samples)
        max_power = np.max(sample_power)
        if max_power > 0:
            samples = samples / max_power
        symbols = []
        confidences = []
        raw_diffs = [samples[i + 1] * np.conj(samples[i]) for i in range(len(samples) - 1)]
        mean_rot = np.mean(np.array(raw_diffs) ** 4) if raw_diffs else 0.0
        delta = np.angle(-mean_rot) / 4.0 if abs(mean_rot) > 1e-12 else 0.0
        ideal_angles = np.array([np.pi / 4, -np.pi / 4, 3 * np.pi / 4, -3 * np.pi / 4])
        for raw in raw_diffs:
            diff = raw * np.exp(-1j * delta)
            phase_diff = np.angle(diff)
            diffs = np.abs(np.angle(np.exp(1j * (phase_diff - ideal_angles))))
            closest_idx = int(np.argmin(diffs))
            symbols.append(closest_idx)
            conf = 1.0 - (diffs[closest_idx] / (np.pi / 4))
            confidences.append(float(np.clip(conf, 0.0, 1.0)))
        return np.array(symbols, dtype=np.uint8), np.array(confidences, dtype=np.float32)

    def test_demodulate_matches_scalar_reference(self):
        rng = np.random.default_rng(21)
        processor = SignalProcessor(sample_rate=2.048e6)
        for trial in range(6):
            if trial % 2 == 0:
                samples = (rng.standard_normal(400) + 1j * rng.standard_normal(400)).astype(np.complex64)
            else:
                syms = rng.integers(0, 4, size=100)
                angles = np.cumsum(np.array([np.pi / 4, -np.pi / 4, 3 * np.pi / 4, -3 * np.pi / 4])[syms])
                samples = np.repeat(np.exp(1j * angles), 4).astype(np.complex64)
                samples = samples + 0.05 * (rng.standard_normal(len(samples)) + 1j * rng.standard_normal(len(samples)))
            ref_symbols, ref_conf = self._scalar_demodulate(samples)
            symbols = processor.demodulate_dqpsk(samples)
            np.testing.assert_array_equal(symbols, ref_symbols)
            np.testing.assert_allclose(processor.symbol_confidence, ref_conf, atol=1e-5)
