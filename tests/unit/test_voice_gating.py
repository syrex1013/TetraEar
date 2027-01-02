"""Tests for gating of codec subprocess work on plausible voice frames."""

import pytest

pytest.importorskip("PyQt6")

from tetraear.ui.modern import is_voice_candidate_frame  # noqa: E402


def test_noise_sch_f_with_failed_crc_is_skipped():
    frame = {"type_name": "SCH_F", "crc_ok": False, "position": 100}
    assert is_voice_candidate_frame(frame) is False


def test_noise_bbk_stb_sb2_are_skipped_even_with_crc_flag():
    for type_name in ("BBK", "SB1", "SB2", "MAC-BROADCAST"):
        frame = {"type_name": type_name, "crc_ok": True, "position": 0}
        assert is_voice_candidate_frame(frame) is False


def test_crc_valid_block_is_a_candidate():
    frame = {"type_name": "SCH_F", "crc_ok": True, "position": 0}
    assert is_voice_candidate_frame(frame) is True


def test_lower_mac_codec_input_is_a_candidate():
    frame = {"type_name": "SCH_F", "crc_ok": False, "codec_input": b"\x00" * 1380}
    assert is_voice_candidate_frame(frame) is True


def test_voice_typed_frames_are_candidates():
    for type_name in ("TCH", "MAC-FRAG", "tch"):
        frame = {"type_name": type_name, "crc_ok": False}
        assert is_voice_candidate_frame(frame) is True


def test_frame_without_type_is_skipped():
    assert is_voice_candidate_frame({"crc_ok": False}) is False
