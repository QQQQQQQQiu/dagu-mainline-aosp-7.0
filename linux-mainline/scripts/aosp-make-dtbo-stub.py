#!/usr/bin/env python3
"""Generate a dagu-safe DTBO table (no-op overlays) for the mainline kernel.

Why this is needed on this device
---------------------------------
dagu's ABL always merges a DTBO entry on top of the DTB from vendor_boot.
The stock DTBO (29 overlays) carries a ~494 KiB CAF board overlay at idx 15
with fixups against downstream labels.  A mainline DTB has different
labels/nodes, so libufdt overlay application fails and the ABL treats it
as a Load Error without jumping to the kernel -- the device shows the logo
for ~2-3 s and drops back to fastboot.

The fix is the same one the Linux mainline port uses (see
docs/dagu-dtbo-abl.md and scripts/build-chain-extras.py): ship a DTBO table
whose entries are no-op overlays that only add a marker property under
&soc.  The table keeps 29 entries with the dagu board-id <0x33 0x0> at
index 15 so ABL still selects idx 15 and Android's
androidboot.dtbo_idx keeps the value vendor init scripts expect.

Requires the base DTB to be built with `-@` (__symbols__), which
scripts/apply-dts.sh already arranges for sm8250-xiaomi-dagu.dtb.
"""

from __future__ import annotations

import argparse
import struct
import subprocess
import tempfile
from pathlib import Path

DT_TABLE_MAGIC = 0xD7B7AB1E
ENTRY_COUNT = 29
DAGU_INDEX = 15
DAGU_BOARD_ID = (0x33, 0x0)

STUB_DTS = """/dts-v1/;
/plugin/;

/ {{
	qcom,board-id = <{b0:#x} {b1:#x}>;
}};

&soc {{
	dagu,dtbo-stub;
}};
"""


def compile_overlay(dtc: str, board: tuple[int, int], dst: Path, tmp: Path) -> bytes:
    src = tmp / f"{dst.name}.dts"
    src.write_text(STUB_DTS.format(b0=board[0], b1=board[1]), encoding="utf-8")
    subprocess.check_call(
        [dtc, "-@", "-I", "dts", "-O", "dtb", "-o", str(dst), str(src)]
    )
    data = dst.read_bytes()
    if data[:4] != b"\xd0\x0d\xfe\xed":
        raise SystemExit(f"error: dtc output {dst} is not a DTB")
    if b"qcom,board-id" not in data:
        raise SystemExit(f"error: dtc output {dst} lost qcom,board-id")
    if b"__fixups__" not in data:
        raise SystemExit(f"error: dtc output {dst} has no __fixups__ (need -@)")
    return data


def blob_board_id(blob: bytes) -> tuple[int, int]:
    """Read root qcom,board-id from an FDT blob (no external tools)."""
    magic, total, ost, osr, _orsv, _ver, _last, _boot, szstr, _szst = struct.unpack_from(
        ">10I", blob, 0
    )
    if magic != 0xD00DFEED:
        raise SystemExit("error: bad FDT magic in generated overlay")
    off = ost
    tok, = struct.unpack_from(">I", blob, off)
    if tok != 1:
        raise SystemExit("error: FDT missing root node")
    off += 4
    end = blob.index(b"\0", off)
    off = (end + 4) & ~3
    while off < total:
        tok, = struct.unpack_from(">I", blob, off)
        if tok == 2:
            break
        if tok != 3:
            raise SystemExit(f"error: unexpected FDT token {tok:#x}")
        plen, nm = struct.unpack_from(">II", blob, off + 4)
        name = blob[osr + nm : blob.index(b"\0", osr + nm)].decode()
        val = blob[off + 12 : off + 12 + plen]
        if name == "qcom,board-id":
            cells = struct.unpack(f">{plen // 4}I", val)
            return cells[0], cells[1]
        off = (off + 12 + plen + 3) & ~3
    raise SystemExit("error: root qcom,board-id not found")


def build_table(stubs: list[bytes]) -> bytes:
    entries_off = 32
    blob_off = entries_off + 32 * len(stubs)
    entries = bytearray()
    payload = bytearray()
    for blob in stubs:
        pad = (4 - (blob_off % 4)) % 4
        blob_off += pad
        payload.extend(bytes(pad))
        entries.extend(struct.pack(">8I", len(blob), blob_off, 0, 0, 0, 0, 0, 0))
        payload.extend(blob)
        blob_off += len(blob)
    total = 32 + len(entries) + len(payload)
    hdr = struct.pack(
        ">8I", DT_TABLE_MAGIC, total, 32, 32, len(stubs), entries_off, 4096, 0
    )
    img = hdr + bytes(entries) + bytes(payload)
    if len(img) < 4096:
        img += bytes(4096 - len(img))
    return img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--dtc", default="dtc")
    ap.add_argument("--entries", type=int, default=ENTRY_COUNT)
    ap.add_argument("--dagu-index", type=int, default=DAGU_INDEX)
    a = ap.parse_args()

    if not (0 <= a.dagu_index < a.entries):
        raise SystemExit("error: dagu index outside table")

    boards: list[tuple[int, int]] = []
    for i in range(a.entries):
        if i == a.dagu_index:
            boards.append(DAGU_BOARD_ID)
        else:
            # Dummy board-ids that never match dagu's SMEM board id (0x33/0).
            # If ABL ever selected one it would still be a harmless no-op.
            boards.append((0x100 + i, 0x0))

    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        stubs = [
            compile_overlay(a.dtc, board, tdp / f"stub-{i}.dtb", tdp)
            for i, board in enumerate(boards)
        ]

    table = build_table(stubs)

    # Sanity: re-parse our own table and verify every entry + dagu at idx 15.
    magic, total, hdr_sz, ent_sz, count, ent_off, page, _ver = struct.unpack_from(
        ">8I", table, 0
    )
    if magic != DT_TABLE_MAGIC or count != a.entries or total > len(table):
        raise SystemExit("error: generated DTBO table is malformed")
    for i in range(count):
        size, off, *_ = struct.unpack_from(">8I", table, ent_off + i * ent_sz)
        board = blob_board_id(table[off : off + size])
        if board != boards[i]:
            raise SystemExit(f"error: entry {i} board-id mismatch {board}")
    dagu_off = struct.unpack_from(">8I", table, ent_off + a.dagu_index * ent_sz)[1]
    dagu_sz = struct.unpack_from(">8I", table, ent_off + a.dagu_index * ent_sz)[0]
    if blob_board_id(table[dagu_off : dagu_off + dagu_sz]) != DAGU_BOARD_ID:
        raise SystemExit("error: dagu entry board-id wrong")

    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_bytes(table)
    print(
        f"dtbo-stub: {a.out} ({len(table)} bytes, {count} no-op overlays, "
        f"idx {a.dagu_index} board-id <0x{DAGU_BOARD_ID[0]:x} 0x{DAGU_BOARD_ID[1]:x}>)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
