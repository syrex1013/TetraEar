#!/usr/bin/env python3
"""
TETRA Codec Installer (Linux / macOS / Windows MSYS2)
Original bash script by sq5bpf – Python port

Requirements:
  Linux/macOS: gcc, make (Xcode command line tools on macOS)
  Windows:     pacman -S mingw-w64-x86_64-gcc make (MSYS2)

Usage:
  python -m tetraear.tools.install_tetra_codec [etsi_codec.zip]

Output:
  ./tetraear/tetra_codec/bin/{cdecoder,sdecoder,ccoder,scoder}[.exe]
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
import ssl
from pathlib import Path

ssl._create_default_https_context = ssl._create_unverified_context

# ================= CONFIG =================

URL = "http://www.etsi.org/deliver/etsi_en/300300_300399/30039502/01.03.01_60/en_30039502v010301p0.zip"
CODECSUM = "a8115fe68ef8f8cc466f4192572a1e3e"

TETRAEAR_ROOT = Path(__file__).resolve().parents[1]
INSTALL_DIR = TETRAEAR_ROOT / "tetra_codec" / "bin"

CODEC_FILE = os.path.basename(URL)
SCRIPT_VERSION = "2.0"

IS_WINDOWS = os.name == "nt"
EXE_SUFFIX = ".exe" if IS_WINDOWS else ""
BINARIES = ("cdecoder", "sdecoder", "ccoder", "scoder")


def fail(msg):
    print(f"[ERROR] {msg}")
    sys.exit(1)


def check_prerequisites():
    print("[*] Checking build toolchain...")

    if shutil.which("gcc") is None:
        fail("Missing required tool in PATH: gcc")

    if find_make() is None:
        fail("Missing required tool in PATH: make")


def download_codec(archive):
    if os.path.isfile(CODEC_FILE):
        print(f"[*] Using existing codec archive: {CODEC_FILE}")
        return CODEC_FILE

    print("[*] Downloading codec from ETSI")
    try:
        urllib.request.urlretrieve(URL, CODEC_FILE)
    except Exception as e:
        fail(f"Download failed: {e} (place {CODEC_FILE} in the current directory and retry)")
    return CODEC_FILE


def check_codec_checksum(archive):
    print("[*] Verifying checksum...")
    md5 = hashlib.md5()
    with open(archive, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            md5.update(chunk)

    digest = md5.hexdigest()
    if digest != CODECSUM:
        fail(f"Checksum mismatch: {digest} (expected {CODECSUM})")

    print("[+] Checksum OK")


def unzip_codec(archive, work_dir):
    print(f"[*] Extracting codec to {work_dir}")
    with zipfile.ZipFile(archive, "r") as z:
        z.extractall(work_dir)


def find_c_code_dir(root):
    for dirpath, dirnames, _ in os.walk(root):
        for d in dirnames:
            if d.lower() == "c-code":
                return Path(dirpath) / d
    fail("C-CODE directory not found in ETSI archive")
    return None


def normalize_sources(code_dir):
    """Make sources build on case-sensitive filesystems and normalize line endings."""
    print("[*] Normalizing file names and line endings...")

    # ETSI ships C-CODE in upper case while its makefile references lower-case
    # names; rename everything to lower case and fix quoted includes to match.
    for entry in sorted(code_dir.iterdir()):
        lower = entry.name.lower()
        if entry.name != lower:
            entry.rename(code_dir / lower)

    for path in code_dir.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in (".c", ".h", ".tab", "") and path.name.lower() != "makefile":
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        data = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        text = data.decode("latin-1")
        if path.suffix.lower() in (".c", ".h"):
            text = re.sub(
                r'(#include\s*")([^"]+)(")',
                lambda m: m.group(1) + m.group(2).lower() + m.group(3),
                text,
            )
        path.write_text(text, encoding="latin-1")


def fix_makefile(code_dir):
    print("[*] Adjusting makefile for modern GCC...")
    makefiles = [p for p in code_dir.iterdir() if p.name.lower() == "makefile"]
    if not makefiles:
        fail("Makefile not found in c-code directory")

    path = makefiles[0]
    data = path.read_text(encoding="latin-1")

    # ETSI used the ancient "acc" compiler; build with gcc instead.
    data = re.sub(r"(?m)^(\s*CC\s*=\s*)acc\s*$", r"\1gcc", data)
    data = re.sub(r"(?m)^(\s*)acc\b", r"\1gcc", data)

    cflags = "-I. -O2 -std=gnu89 -fcommon -w"
    data = re.sub(r"(?m)^(\s*CFLAGS\s*=\s*).*$", lambda m: m.group(1) + cflags, data)

    path.write_text(data, encoding="latin-1")


def patch_sources(code_dir):
    """Portability fixes for 64-bit Linux and modern compilers (based on
    the sq5bpf/osmo-tetra ETSI codec patches, without the keystream extension)."""
    print("[*] Applying portability patches (64-bit types, round() collision)...")

    for path in code_dir.rglob("*"):
        if path.suffix.lower() not in (".c", ".h"):
            continue
        text = path.read_text(encoding="latin-1")
        original = text

        if path.name.lower() in ("source.h", "channel.h"):
            # long is 64-bit on LP64 (Linux/macOS); the codec expects 32-bit.
            text = re.sub(
                r"typedef\s+short\s+Word16\s*;",
                "#include <stdint.h>\n\ntypedef int16_t Word16;",
                text,
                count=1,
            )
            text = re.sub(
                r"typedef\s+long\s+Word32\s*;",
                "typedef int32_t Word32;",
                text,
                count=1,
            )
            text = re.sub(
                r"typedef\s+int\s+Flag\s*;",
                "typedef int     Flag;",
                text,
                count=1,
            )

        # round() collides with the C99 math library declaration.
        text = re.sub(r"\bround\s*\(", "etsi_round(", text)

        # Uninitialized variable flagged by modern compilers in sub_cd.c
        text = re.sub(r"\bWord16(\s+)Best(\s*);", r"Word16\1Best = 0\2;", text)

        if text != original:
            path.write_text(text, encoding="latin-1")


def find_make():
    for candidate in ("make", "gmake", "mingw32-make"):
        if shutil.which(candidate):
            return candidate
    return None


def compile_codec(code_dir):
    make_cmd = find_make()
    print(f"[*] Compiling codec ({make_cmd}) in {code_dir} ...")
    subprocess.check_call([make_cmd, "all"], cwd=code_dir)


def install_codec(code_dir):
    print(f"[*] Installing binaries to {INSTALL_DIR}")
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)

    missing = []
    for name in BINARIES:
        candidates = [name + EXE_SUFFIX, name, name + ".exe"]
        src = None
        for candidate in candidates:
            p = code_dir / candidate
            if p.is_file():
                src = p
                break
        if src is None:
            missing.append(name)
            continue
        dst = INSTALL_DIR / (name + EXE_SUFFIX)
        shutil.copy2(src, dst)
        if not IS_WINDOWS:
            dst.chmod(dst.stat().st_mode | 0o755)
        print(f"  + {dst}")

    if missing:
        fail(f"Missing binaries after build: {', '.join(missing)}")


def check_install():
    for name in BINARIES:
        path = INSTALL_DIR / (name + EXE_SUFFIX)
        if not path.is_file():
            return False
        if not IS_WINDOWS and not os.access(path, os.X_OK):
            return False
    return True


def cleanup(work_dir):
    print("[*] Cleaning up build directory")
    shutil.rmtree(work_dir, ignore_errors=True)


def main():
    print(f"====== TETRA Codec Installer v{SCRIPT_VERSION} ======")

    archive_arg = sys.argv[1] if len(sys.argv) > 1 else None
    if archive_arg:
        archive = os.path.abspath(archive_arg)
        if not os.path.isfile(archive):
            fail(f"Archive not found: {archive}")
    else:
        archive = download_codec(archive_arg)

    check_prerequisites()
    check_codec_checksum(archive)

    work_dir = tempfile.mkdtemp(prefix="tetra-codec-")
    try:
        unzip_codec(archive, work_dir)
        code_dir = find_c_code_dir(work_dir)
        normalize_sources(code_dir)
        fix_makefile(code_dir)
        patch_sources(code_dir)
        compile_codec(code_dir)
        install_codec(code_dir)
    finally:
        cleanup(work_dir)

    if check_install():
        print(f"[SUCCESS] Codec installed in {INSTALL_DIR}")
    else:
        fail("Installation verification failed")


if __name__ == "__main__":
    main()
