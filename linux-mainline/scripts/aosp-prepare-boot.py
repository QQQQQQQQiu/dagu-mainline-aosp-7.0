#!/usr/bin/env python3
"""Prepare the raw ARM64 Image and DTB for dagu's ABL / AnyKernel3.

Reuses the exact transformations from scripts/build-bootimg.sh (verified on
this board's HyperOS/ABL chain):

  * Image: scramble any embedded FDT magic, then wrap the mainline Image in
    the stock 0x80000 text_offset layout (boot header with a branch to the
    real Image at +0x80000) so ABL accepts it in a boot v3 slot.
  * DTB: add root qcom,msm-id = <0x164 0x20001> and qcom,board-id = <0 0>,
    matching the stock konaboard v2.1 DTB selection.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path


def b_imm(delta: int) -> int:
    return 0x14000000 | ((delta >> 2) & 0x3FFFFFF)


def prepare_image(src: Path, dst: Path) -> None:
    inner = bytearray(src.read_bytes())
    if len(inner) < 64 or inner[56:60] != b"ARM\x64":
        raise SystemExit(f"error: {src} is not an ARM64 Image")

    text_off_in = struct.unpack_from("<Q", inner, 8)[0]
    n = 0
    off = 0
    while True:
        i = inner.find(b"\xd0\x0d\xfe\xed", off)
        if i < 0:
            break
        inner[i : i + 4] = b"\x00\x00\x00\x00"
        n += 1
        off = i + 4

    pad = 0x80000
    if text_off_in == pad:
        out = bytes(inner)
        note = f"already text_offset={pad:#x}"
    else:
        inner_size = len(inner)
        hdr = bytearray(pad)
        struct.pack_into("<I", hdr, 0, b_imm(pad))
        struct.pack_into("<I", hdr, 4, 0)
        struct.pack_into("<Q", hdr, 8, pad)
        struct.pack_into("<Q", hdr, 16, pad + inner_size)
        hdr[24:56] = inner[24:56]
        hdr[56:60] = b"ARM\x64"
        out = bytes(hdr) + bytes(inner)
        note = (
            f"text_offset {text_off_in:#x} -> {pad:#x}, "
            f"image_size {inner_size:#x} -> {pad + inner_size:#x}"
        )

    dst.write_bytes(out)
    print(f"Image prepared: {src.stat().st_size} -> {dst.stat().st_size} bytes; "
          f"scrambled {n} embedded FDT magic(s); {note}")


def prepare_dtb(src: Path, dst: Path) -> None:
    if src.read_bytes()[:4] != b"\xd0\x0d\xfe\xed":
        raise SystemExit(f"error: {src} is not a DTB")
    fdtput = shutil.which("fdtput")
    if not fdtput:
        raise SystemExit("error: fdtput not found (install device-tree-compiler)")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dagu.dtb"
        tmp.write_bytes(src.read_bytes())
        subprocess.check_call(
            [fdtput, "-tx", str(tmp), "/", "qcom,msm-id", "0x164", "0x20001"]
        )
        subprocess.check_call(
            [fdtput, "-tx", str(tmp), "/", "qcom,board-id", "0x0", "0x0"]
        )
        # Allow pstore to dump on SHUTDOWN/EMERG as well as OOPS/PANIC: the
        # ramoops DT default max-reason is OOPS(2); KMSG_DUMP_SHUTDOWN is 4.
        # With max-reason=5 an init-triggered reboot or emergency_restart
        # still leaves the last 10 KB of dmesg in ramoops.
        subprocess.check_call(
            [fdtput, "-tx", str(tmp),
             "/reserved-memory/ramoops@b0000000", "max-reason", "5"]
        )
        data = tmp.read_bytes()
    if data[:4] != b"\xd0\x0d\xfe\xed":
        raise SystemExit("error: prepared DTB lost FDT magic")
    dst.write_bytes(data)
    print(f"DTB prepared: {src.stat().st_size} -> {dst.stat().st_size} bytes; "
          f"root qcom,msm-id=0x164,0x20001 board-id=0,0; ramoops max-reason=5")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True, type=Path)
    ap.add_argument("--dtb", required=True, type=Path)
    ap.add_argument("--outdir", required=True, type=Path)
    a = ap.parse_args()

    a.outdir.mkdir(parents=True, exist_ok=True)
    prepare_image(a.image, a.outdir / "Image")
    prepare_dtb(a.dtb, a.outdir / "dtb")

    lines = []
    for f in (a.image, a.dtb, a.outdir / "Image", a.outdir / "dtb"):
        lines.append(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}")
    (a.outdir / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
