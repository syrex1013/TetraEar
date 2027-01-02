"""
Parsing of TETRA encryption key files.

Supported line formats (one key per line):

    ALGORITHM:KEY_ID:HEX_KEY      (e.g. TEA1:0:0123456789ABCDEF0123)
    ALGORITHM:HEX_KEY             (e.g. TEA1:0123456789ABCDEF0123)
    HEX_KEY                       (20 hex chars -> TEA1, 32 hex chars -> TEA2/TEA3/TEA4)

Blank lines and lines starting with '#' or '//' are ignored, as is any
trailing comment introduced by whitespace followed by '#' or '//'.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

ALGORITHM_HEX_LENGTHS = {
    "TEA1": 20,  # 80-bit key
    "TEA2": 32,  # 128-bit key
    "TEA3": 32,  # 128-bit key
    "TEA4": 32,  # 128-bit key
}

BARE_HEX_LENGTHS = (20, 32)

HEX_DIGITS = frozenset("0123456789abcdefABCDEF")

# (algorithm or None when the line did not name one, lowercase hex string)
ParsedKey = Tuple[Optional[str], str]


class KeyLineError(ValueError):
    """Raised when a key file line cannot be parsed."""


@dataclass
class KeyFileResult:
    """Outcome of parsing a key file."""

    keys: List[ParsedKey] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


def parse_key_line(raw_line: str) -> Optional[ParsedKey]:
    """Parse one key file line.

    Returns None for blank lines and comments, a (algorithm, hex_key) tuple for
    valid key lines and raises KeyLineError for malformed lines.
    """
    line = raw_line.strip()
    if not line or line.startswith("#") or line.startswith("//"):
        return None

    for marker in (" #", "\t#", " //", "\t//"):
        index = line.find(marker)
        if index != -1:
            line = line[:index].strip()
    if not line:
        return None

    parts = [part.strip() for part in line.split(":")]
    if len(parts) == 1:
        algorithm, hex_key = None, parts[0]
    elif len(parts) == 2:
        algorithm, hex_key = parts[0], parts[1]
    elif len(parts) == 3:
        algorithm, _key_id, hex_key = parts
    else:
        raise KeyLineError("expected ALGORITHM:KEY_ID:HEX_KEY")

    if algorithm is not None:
        algorithm = algorithm.upper()
        if algorithm not in ALGORITHM_HEX_LENGTHS:
            raise KeyLineError(
                f"unknown algorithm '{parts[0]}' (expected TEA1, TEA2, TEA3 or TEA4)"
            )

    if hex_key[:2].lower() == "0x":
        hex_key = hex_key[2:]
    if not hex_key:
        raise KeyLineError("missing key")
    if any(char not in HEX_DIGITS for char in hex_key):
        raise KeyLineError("key is not hexadecimal")

    if algorithm is None:
        if len(hex_key) not in BARE_HEX_LENGTHS:
            raise KeyLineError(
                "bare hex key must be 20 characters (TEA1) or 32 characters "
                f"(TEA2/TEA3/TEA4), got {len(hex_key)}"
            )
        # A bare 20-character key can only be TEA1; a bare 32-character key
        # stays unlabelled so the decoder tries TEA2/TEA3/TEA4.
        if len(hex_key) == 20:
            algorithm = "TEA1"
    else:
        expected = ALGORITHM_HEX_LENGTHS[algorithm]
        if len(hex_key) != expected:
            raise KeyLineError(
                f"{algorithm} key must be {expected} hex characters, got {len(hex_key)}"
            )

    return algorithm, hex_key.lower()


def parse_key_file_text(text: str) -> KeyFileResult:
    """Parse the content of a key file, collecting valid keys and line errors."""
    result = KeyFileResult()
    seen = set()
    for line_number, raw_line in enumerate(text.splitlines(), 1):
        try:
            parsed = parse_key_line(raw_line)
        except KeyLineError as exc:
            result.errors.append(f"line {line_number}: {exc} ('{raw_line.strip()}')")
            continue
        if parsed is None or parsed in seen:
            continue
        seen.add(parsed)
        result.keys.append(parsed)
    return result


def load_key_file(path: str | Path) -> KeyFileResult:
    """Read and parse a key file from disk."""
    text = Path(path).read_text(encoding="utf-8", errors="ignore")
    return parse_key_file_text(text)
