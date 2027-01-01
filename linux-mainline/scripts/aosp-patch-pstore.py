#!/usr/bin/env python3
"""Write ramoops kmsg headers in the pre-6.x format for the 4.19 recovery ROM.

Linux 7.0 stores dmesg records as:

    ====<sec>.<usec>-C\n   (compressed, zlib deflate)
    ====<sec>.<usec>-D\n   (raw)

The 4.19 recovery ROM's pstore/ram parser only understands the old header
without the "-C"/"-D" suffix, so it rejects (and zaps) records written by
this kernel, leaving /sys/fs/pstore empty after restoring the ROM.

We already disable PSTORE_COMPRESS (raw text).  This patch makes the
uncompressed header old-style ("====<sec>.<usec>\n") while keeping the
suffix only for compressed writes (which we never do).  Linux 7.0's own
reader accepts both forms.

Idempotent: skips when the dagu marker is already present.
"""

from __future__ import annotations

import sys
from pathlib import Path

MARKER = "dagu-aosp: legacy ramoops header without -D/-C suffix"

OLD = '''\tlen = scnprintf(hdr, sizeof(hdr),
\t\tRAMOOPS_KERNMSG_HDR "%lld.%06lu-%c\\n",
\t\t(time64_t)record->time.tv_sec,
\t\trecord->time.tv_nsec / 1000,
\t\trecord->compressed ? 'C' : 'D');
'''

NEW = '''\t/* dagu-aosp: legacy ramoops header without -D/-C suffix */
\tif (record->compressed)
\t\tlen = scnprintf(hdr, sizeof(hdr),
\t\t\tRAMOOPS_KERNMSG_HDR "%lld.%06lu-C\\n",
\t\t\t(time64_t)record->time.tv_sec,
\t\t\trecord->time.tv_nsec / 1000);
\telse
\t\tlen = scnprintf(hdr, sizeof(hdr),
\t\t\tRAMOOPS_KERNMSG_HDR "%lld.%06lu\\n",
\t\t\t(time64_t)record->time.tv_sec,
\t\t\trecord->time.tv_nsec / 1000);
'''


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <kernel-src>", file=sys.stderr)
        return 2
    p = Path(sys.argv[1]) / "fs/pstore/ram.c"
    if not p.is_file():
        raise SystemExit(f"error: missing {p}")
    text = p.read_text(encoding="utf-8")
    if MARKER in text:
        print("fs/pstore/ram.c: legacy ramoops header already patched")
        return 0
    if text.count(OLD) != 1:
        raise SystemExit(
            f"error: {p}: expected 1 ramoops_write_kmsg_hdr block, found {text.count(OLD)}"
        )
    p.write_bytes(text.replace(OLD, NEW, 1).encode("utf-8"))
    print("fs/pstore/ram.c: emulated pre-6.x ramoops header for 4.19 pstore reader")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
