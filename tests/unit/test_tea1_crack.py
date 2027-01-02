"""Unit tests for TEA1 keystream and reduced-key recovery (CVE-2022-24402)."""

import json
import threading

import pytest

from tetraear.core.crypto import TEADecryptor
from tetraear.core.tea1_crack import (
    KEYSPACE_SIZE,
    TEA1Cipher,
    TEA1Frame,
    TdmaClock,
    TdmaTime,
    build_iv,
    candidate_from_decoded_frame,
    crack_known_keystream,
    crack_two_frames,
    decrypt_frame_bytes,
    expand_iv,
    expand_keystream_bytes,
    init_key_register,
    keystream_bytes,
    keystream_from_key80,
    load_candidates_from_jsonl,
    native_engine_info,
    suggest_frame_pairs,
    verify_key,
    xor_bits_with_keystream,
)


# Reference vectors from MidnightBlueLabs/TETRA_crypto (tests.c, tea1.c)
MIDNIGHT_KEY_1 = bytes(10)
MIDNIGHT_KEY_2 = bytes.fromhex("A79839E4BA88EE54A029")


@pytest.mark.unit
class TestTEA1Primitives:
    def test_reference_keystream_vectors(self):
        assert keystream_bytes(init_key_register(MIDNIGHT_KEY_1), 0x11111111, 10).hex() == (
            "d33fd8a605a0a1bb9023"
        )
        assert keystream_bytes(init_key_register(MIDNIGHT_KEY_2), 0x01234567, 10).hex() == (
            "1dec9c7ec6223d87c2cc"
        )

    def test_key_register_compression(self):
        assert init_key_register(MIDNIGHT_KEY_1) == 0xC24E273B
        assert init_key_register(MIDNIGHT_KEY_2) == 0x67757D92
        # 32-bit reduced key accepted directly
        assert keystream_from_key80(MIDNIGHT_KEY_2, 1, 1, 1, 1, 0, 4) == keystream_bytes(
            init_key_register(MIDNIGHT_KEY_2), build_iv(1, 1, 1, 1, 0), 4
        )

    def test_keystream_known_vector(self):
        iv = build_iv(110, 30, 6, 1, 0)
        assert keystream_bytes(0xFF000000, iv, 4).hex() == "752d9458"

    def test_key_register_wraps_32_bits(self):
        # Compression must stay in 32 bits whatever the 80-bit key is
        reg = init_key_register(bytes(range(10)))
        assert 0 <= reg <= 0xFFFFFFFF

    def test_build_iv_layout(self):
        # tn-1 in bits 0-1, fn<<2, mn<<7, (hn & 0x7fff)<<13, dir<<28
        assert build_iv(0, 1, 1, 1, 0) == (0 | (1 << 2) | (1 << 7))
        assert build_iv(0x1234, 30, 6, 4, 1) == (
            (4 - 1) | (6 << 2) | (30 << 7) | ((0x1234 & 0x7FFF) << 13) | (1 << 28)
        )

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"tn": 0}, {"tn": 5}, {"fn": 0}, {"fn": 19}, {"mn": 0}, {"mn": 61},
            {"hn": -1}, {"direction": 2},
        ],
    )
    def test_build_iv_validation(self, kwargs):
        params = {"hn": 0, "mn": 1, "fn": 1, "tn": 1, "direction": 0}
        params.update(kwargs)
        with pytest.raises(ValueError):
            build_iv(**params)

    def test_expand_iv_is_bijective_shape(self):
        iv = 0x12345678
        expanded = expand_iv(iv)
        assert 0 <= expanded < (1 << 64)
        assert expand_iv(iv) == expand_iv(iv)

    def test_keystream_bit_expansion(self):
        assert expand_keystream_bytes(bytes([0b10110000]), 4) == [1, 0, 1, 1]
        bits = [0, 1, 1, 0, 1, 0, 0, 1]
        ks = bytes([0b11000000, 0b01000000])
        assert xor_bits_with_keystream(bits, ks) == [1, 0, 1, 0, 1, 0, 0, 1]

    def test_cipher_roundtrip(self):
        cipher = TEA1Cipher(MIDNIGHT_KEY_2)
        data = bytes(range(16))
        ks = cipher.keystream(110, 30, 6, 1, 0, len(data))
        enc = bytes(a ^ b for a, b in zip(data, ks))
        assert bytes(a ^ b for a, b in zip(enc, ks)) == data


@pytest.mark.unit
class TestTea1Cracker:
    def test_two_frame_teatime_vector_python_engine(self):
        frame1 = TEA1Frame.from_hex(110, 30, 6, 1, 0, "151ef027")
        frame2 = TEA1Frame.from_hex(110, 30, 7, 1, 0, "4d00159e")
        result = crack_two_frames(frame1, frame2, key_range=(0, 0x1000), engine="python", threads=2)
        assert result is not None
        assert result.key == 0x00000111
        assert result.mode == "two_frame"

    def test_two_frame_teatime_vector_native_engine(self):
        if not native_engine_info()["available"]:
            pytest.skip("native TEA1 engine unavailable")
        frame1 = TEA1Frame.from_hex(110, 30, 6, 1, 0, "151ef027")
        frame2 = TEA1Frame.from_hex(110, 30, 7, 1, 0, "4d00159e")
        result = crack_two_frames(frame1, frame2, key_range=(0, 0x1000), engine="native", threads=4)
        assert result is not None
        assert result.key == 0x00000111
        assert result.engine == "native"

    def test_known_keystream_recovery(self):
        key = 0x0000BEEF
        tdma = TdmaTime(hn=110, mn=30, fn=6, tn=1)
        ks = keystream_bytes(key, tdma.short_iv(), 6)
        known_plaintext = bytes.fromhex("aabbccddeeff")
        ciphertext = bytes(a ^ b for a, b in zip(known_plaintext, ks))
        frame = TEA1Frame(tdma=tdma, ciphertext=ciphertext)
        result = crack_known_keystream(frame, ks, key_range=(0xBEE0, 0xBF10), threads=2)
        assert result is not None
        assert result.key == key
        assert decrypt_frame_bytes(frame, key, 6) == known_plaintext

    def test_known_keystream_wrong_key_no_match(self):
        tdma = TdmaTime(hn=0, mn=1, fn=1, tn=1)
        ks = keystream_bytes(0x55555555, tdma.short_iv(), 4)
        frame = TEA1Frame(tdma=tdma, ciphertext=ks)
        result = crack_known_keystream(frame, ks, key_range=(0, 2000), threads=2)
        assert result is None

    def test_cancel(self):
        from tetraear.core.tea1_crack import SearchCancelled

        frame1 = TEA1Frame.from_hex(110, 30, 6, 1, 0, "151ef027")
        frame2 = TEA1Frame.from_hex(110, 30, 7, 1, 0, "4d00159e")
        cancel = threading.Event()
        cancel.set()
        with pytest.raises(SearchCancelled):
            crack_two_frames(frame1, frame2, key_range=(0, 0x100000), cancel=cancel, threads=2)

    def test_accept_callback_skips_false_positives(self):
        tdma = TdmaTime(hn=0, mn=1, fn=1, tn=1)
        iv = tdma.short_iv()
        target_first = keystream_bytes(0x20, iv, 1)
        matches = [k for k in range(0, 1000) if keystream_bytes(k, iv, 1) == target_first]
        assert len(matches) >= 2
        wanted = matches[-1]
        frame = TEA1Frame(tdma=tdma, ciphertext=b"\x00\x00\x00\x00")
        result = crack_known_keystream(
            frame, target_first, key_range=(0, 1000), threads=2, engine="python",
            accept=lambda key: key == wanted,
        )
        assert result is not None
        assert result.key == wanted

    def test_two_frames_need_distinct_tdma(self):
        frame = TEA1Frame.from_hex(110, 30, 6, 1, 0, "151ef027")
        same = TEA1Frame.from_hex(110, 30, 6, 1, 0, "151ef027")
        with pytest.raises(ValueError):
            crack_two_frames(frame, same, key_range=(0, 10))

    def test_verify_key_across_frames(self):
        key = 0x00000111
        frame1 = TEA1Frame.from_hex(110, 30, 6, 1, 0, "151ef027")
        frame2 = TEA1Frame.from_hex(110, 30, 7, 1, 0, "4d00159e")
        assert verify_key([frame1, frame2], key)
        assert not verify_key([frame1, frame2], key + 1)

    def test_suggest_frame_pairs(self):
        frames = [
            TEA1Frame.from_hex(110, 30, 6, 1, 0, "151ef027"),
            TEA1Frame.from_hex(110, 30, 7, 1, 0, "4d00159e"),
            TEA1Frame.from_hex(110, 30, 6, 2, 0, "00000000"),
        ]
        assert suggest_frame_pairs(frames) == [(0, 1)]

    @pytest.mark.skipif(
        not __import__("os").environ.get("TETRAEAR_TEA1_FULL_TEST"),
        reason="full 2^32 key search test (set TETRAEAR_TEA1_FULL_TEST=1 to run)",
    )
    def test_full_keyspace_two_frame_teatime_vector(self):
        frame1 = TEA1Frame.from_hex(110, 30, 6, 1, 0, "151ef027")
        frame2 = TEA1Frame.from_hex(110, 30, 7, 1, 0, "4d00159e")
        result = crack_two_frames(frame1, frame2, key_range=(0, KEYSPACE_SIZE))
        assert result is not None
        assert result.key == 0x00000111


@pytest.mark.unit
class TestTdmaClockAndCandidates:
    def test_tdma_clock_advances(self):
        clock = TdmaClock()
        assert clock.time() is None
        clock.set_from_bsch(tn=4, fn=18, mn=60)
        clock.advance_slots(1)
        assert (clock.tn, clock.fn, clock.mn, clock.hn) == (1, 1, 1, 1)
        clock.advance_slots(4 * 18)
        assert (clock.tn, clock.fn, clock.mn) == (1, 1, 2)

    def test_candidate_from_decoded_frame(self):
        record = {
            "tdma": {"hn": 0, "mn": 30, "fn": 6, "tn": 1},
            "tea1_ciphertext_hex": "151EF027",
        }
        frame = candidate_from_decoded_frame(record)
        assert frame is not None
        assert frame.ciphertext == bytes.fromhex("151ef027")
        assert frame.tdma.short_iv() == build_iv(0, 30, 6, 1, 0)
        assert candidate_from_decoded_frame({"tdma": None}) is None

    def test_candidate_from_bits(self):
        tdma = TdmaTime(hn=0, mn=1, fn=1, tn=1)
        bits = [1, 0, 1, 0, 0, 0, 0, 1] + [0] * 24
        frame = TEA1Frame.from_bits(tdma, bits, nbits=32)
        assert frame.ciphertext[:2] == bytes([0xA1, 0x00])

    def test_load_candidates_from_jsonl(self, tmp_path):
        path = tmp_path / "frames.jsonl"
        lines = [
            {"event": "frame_decoded", "frame_number": 1},
            {"tdma": {"hn": 0, "mn": 30, "fn": 6, "tn": 1}, "tea1_ciphertext_hex": "151EF027"},
            {"tdma": {"hn": 0, "mn": 30, "fn": 7, "tn": 1}, "tea1_ciphertext_hex": "4D00159E"},
        ]
        path.write_text("\n".join(json.dumps(line) for line in lines) + "\nnot json\n", encoding="utf-8")
        candidates = load_candidates_from_jsonl(path)
        assert len(candidates) == 2
        assert candidates[0].ciphertext.hex() == "151ef027"


@pytest.mark.unit
class TestCryptoIntegration:
    def test_tea1_decryptor_uses_real_keystream(self):
        key80 = bytes.fromhex("00112233445566778899")
        cipher = TEA1Cipher(key80)
        plaintext_bits = [1, 0, 1, 1, 0, 1, 0, 0] * 4
        enc_bits = cipher.decrypt_bits(plaintext_bits, 110, 30, 6, 1, 0, bit_offset=0)
        ciphertext = bytes(int("".join(str(b) for b in enc_bits[i:i + 8]), 2) for i in range(0, 32, 8))

        decryptor = TEADecryptor(key80, algorithm="TEA1")
        assert decryptor.decrypt_tea1_frame(ciphertext, hn=110, mn=30, fn=6, tn=1) == bytes(
            [0xB4, 0xB4, 0xB4, 0xB4]
        )

    def test_reduced_key_matches_80bit_key(self):
        key80 = bytes.fromhex("00112233445566778899")
        short = init_key_register(key80)
        key4 = short.to_bytes(4, "big")
        ciphertext = bytes.fromhex("151ef027")

        d80 = TEADecryptor(key80, algorithm="TEA1")
        d4 = TEADecryptor(key4, algorithm="TEA1")
        assert d80.tea1_short_key == short
        assert d80.decrypt_tea1_frame(ciphertext, hn=110, mn=30, fn=6, tn=1) == d4.decrypt_tea1_frame(
            ciphertext, hn=110, mn=30, fn=6, tn=1
        )

    def test_tea1_decryptor_rejects_8_byte_key(self):
        with pytest.raises(ValueError, match="Key length mismatch"):
            TEADecryptor(bytes(8), algorithm="TEA1")
