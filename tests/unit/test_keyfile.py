"""Tests for key file parsing and explicit-algorithm key loading."""

from pathlib import Path

import pytest

from tetraear.core.decoder import TetraDecoder
from tetraear.core.keyfile import (
    KeyLineError,
    load_key_file,
    parse_key_file_text,
    parse_key_line,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

TEA1_HEX = "0123456789ABCDEF0123"
TEA1_HEX_ALT = "55555555555555555555"
TEA2_HEX = "0123456789ABCDEF0123456789ABCDEF"


class TestParseKeyLine:
    def test_full_format(self):
        assert parse_key_line(f"TEA1:0:{TEA1_HEX}") == ("TEA1", TEA1_HEX.lower())

    def test_algorithm_and_key_only(self):
        assert parse_key_line(f"TEA2:{TEA2_HEX}") == ("TEA2", TEA2_HEX.lower())

    def test_algorithm_is_case_insensitive(self):
        assert parse_key_line(f"tea4:7:{TEA2_HEX}") == ("TEA4", TEA2_HEX.lower())

    def test_bare_hex_key(self):
        assert parse_key_line(TEA1_HEX) == ("TEA1", TEA1_HEX.lower())
        # A bare 128-bit key stays unlabelled so the decoder tries TEA2/TEA3/TEA4.
        assert parse_key_line(TEA2_HEX) == (None, TEA2_HEX.lower())

    def test_zero_x_prefix_is_accepted(self):
        assert parse_key_line(f"TEA1:0:0x{TEA1_HEX}") == ("TEA1", TEA1_HEX.lower())

    def test_blank_and_comment_lines_are_skipped(self):
        assert parse_key_line("") is None
        assert parse_key_line("   ") is None
        assert parse_key_line("  # TEA1:0:" + TEA1_HEX) is None
        assert parse_key_line("// TEA1:0:" + TEA1_HEX) is None

    def test_trailing_comment_is_stripped(self):
        assert parse_key_line(f"TEA1:0:{TEA1_HEX}  # test key") == ("TEA1", TEA1_HEX.lower())
        assert parse_key_line(f"{TEA1_HEX} // test key") == ("TEA1", TEA1_HEX.lower())

    def test_algorithm_name_is_never_treated_as_hex(self):
        # "TEA1" contains hex letters; it must not leak into the key.
        algorithm, hex_key = parse_key_line(f"TEA1:0:{TEA1_HEX}")
        assert algorithm == "TEA1"
        assert hex_key == TEA1_HEX.lower()

    @pytest.mark.parametrize(
        "line",
        [
            f"TEA2:0:{TEA1_HEX}",  # TEA2 needs 32 hex chars
            f"TEA1:0:{TEA2_HEX}",  # TEA1 needs 20 hex chars
            "TEA1:0:0123456789ABCDEF",  # 16 hex chars: too short for TEA1
            "TEA1:0:ZZZZZZZZZZZZZZZZZZZZ",  # not hexadecimal
            "TEA1:0:",
            "XYZ:0:" + TEA1_HEX,  # unknown algorithm
            "TEA1:0:1:1:1",  # too many fields
            "DEADBEEFCAFEBABE",  # bare hex of invalid length
        ],
    )
    def test_invalid_lines_raise(self, line):
        with pytest.raises(KeyLineError):
            parse_key_line(line)


class TestParseKeyFileText:
    def test_collects_keys_and_reports_invalid_lines(self):
        text = "\n".join(
            [
                "# comment",
                f"TEA1:0:{TEA1_HEX}",
                "not a key",
                f"TEA2:1:{TEA2_HEX}",
                "",
                "TEA3:0:1234",
            ]
        )
        result = parse_key_file_text(text)
        assert result.keys == [
            ("TEA1", TEA1_HEX.lower()),
            ("TEA2", TEA2_HEX.lower()),
        ]
        assert len(result.errors) == 2
        assert result.errors[0].startswith("line 3:")
        assert result.errors[1].startswith("line 6:")

    def test_duplicate_keys_are_loaded_once(self):
        text = f"TEA1:0:{TEA1_HEX}\n{TEA1_HEX}\nTEA1:1:{TEA1_HEX}\n"
        result = parse_key_file_text(text)
        assert result.keys == [("TEA1", TEA1_HEX.lower())]
        assert result.errors == []

    def test_commented_only_file_yields_no_keys(self):
        text = f"# TEA1:0:{TEA1_HEX}\n# TEA2:0:{TEA2_HEX}\n"
        result = parse_key_file_text(text)
        assert result.keys == []
        assert result.errors == []

    def test_load_key_file_from_disk(self, tmp_path):
        key_file = tmp_path / "keys.txt"
        key_file.write_text(f"TEA1:0:{TEA1_HEX}\nTEA1:0:bad\n", encoding="utf-8")
        result = load_key_file(key_file)
        assert result.keys == [("TEA1", TEA1_HEX.lower())]
        assert len(result.errors) == 1


class TestExampleKeyFile:
    def test_example_file_is_usable_out_of_the_box(self):
        result = load_key_file(REPO_ROOT / "keys.example.txt")
        assert result.errors == []
        assert result.keys == [
            ("TEA1", TEA1_HEX.lower()),
            ("TEA2", TEA2_HEX.lower()),
        ]


class TestDecoderExplicitAlgorithm:
    def test_explicit_tea1_key(self):
        decoder = TetraDecoder()
        decoder.set_keys([("TEA1", TEA1_HEX)])
        assert decoder.user_keys == [("TEA1", bytes.fromhex(TEA1_HEX))]

    def test_explicit_tea2_key_is_not_cross_tried(self):
        decoder = TetraDecoder()
        decoder.set_keys([("TEA2", TEA2_HEX)])
        assert decoder.user_keys == [("TEA2", bytes.fromhex(TEA2_HEX))]

    def test_explicit_algorithm_rejects_wrong_length(self):
        decoder = TetraDecoder()
        decoder.set_keys([("TEA2", TEA1_HEX), ("TEA1", TEA2_HEX), ("TEA9", TEA1_HEX)])
        assert decoder.user_keys == []

    def test_bare_hex_key_infers_algorithm(self):
        decoder = TetraDecoder()
        decoder.set_keys([TEA1_HEX, TEA2_HEX])
        assert decoder.user_keys == [
            ("TEA1", bytes.fromhex(TEA1_HEX)),
            ("TEA2", bytes.fromhex(TEA2_HEX)),
            ("TEA3", bytes.fromhex(TEA2_HEX)),
            ("TEA4", bytes.fromhex(TEA2_HEX)),
        ]

    def test_keys_loaded_from_file_match_decoder_expectations(self):
        result = parse_key_file_text(
            f"TEA1:0:{TEA1_HEX}\nTEA3:2:{TEA2_HEX}\nTEA1:0:{TEA1_HEX_ALT}\n"
        )
        decoder = TetraDecoder()
        decoder.set_keys(result.keys)
        assert decoder.user_keys == [
            ("TEA1", bytes.fromhex(TEA1_HEX)),
            ("TEA3", bytes.fromhex(TEA2_HEX)),
            ("TEA1", bytes.fromhex(TEA1_HEX_ALT)),
        ]
