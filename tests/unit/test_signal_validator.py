"""Unit tests for TETRA signal validation (MCC/MNC rules)."""

import pytest

from tetraear.core.validator import TetraSignalValidator


@pytest.mark.unit
class TestTetraSignalValidator:
    def test_14bit_mnc_is_valid(self):
        validator = TetraSignalValidator()
        is_valid, confidence, reason = validator.validate_mcc_mnc(262, 1001)
        assert is_valid is True
        assert confidence >= 0.7
        assert "MNC" not in reason

    def test_mnc_out_of_14bit_range_rejected(self):
        validator = TetraSignalValidator()
        is_valid, confidence, reason = validator.validate_mcc_mnc(262, 16384)
        assert is_valid is False
        assert confidence == 0.0
        assert "16384" in reason

    def test_sb1_frame_with_mnc_1001_is_accepted(self):
        validator = TetraSignalValidator()
        frame = {
            "type_name": "SB1",
            "crc_ok": True,
            "additional_info": {"mcc": 262, "mnc": 1001, "colour_code": 14},
        }
        is_valid, confidence, issues = validator.validate_frame(frame)
        assert is_valid is True
        assert confidence >= 0.7
        assert issues == []

    def test_call_metadata_with_mnc_1001_is_accepted(self):
        validator = TetraSignalValidator()
        frame = {
            "type_name": "SCH_F",
            "crc_ok": True,
            "call_metadata": {"call_type": "Group", "mcc": 262, "mnc": 1001},
        }
        is_valid, confidence, issues = validator.validate_frame(frame)
        assert is_valid is True
        assert confidence >= 0.7
        assert issues == []
