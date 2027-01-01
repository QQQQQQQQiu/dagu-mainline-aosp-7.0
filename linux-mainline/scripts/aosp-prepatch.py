#!/usr/bin/env python3
"""Pre-apply an out-of-order patch from apply-overlays.sh on a fresh 7.0 tree.

apply-overlays.sh's "dagu: camnoc_axi_src clamp" section (around line 3694)
expects the "dagu: raise VFE clock instead of EBUSY" patch, but that patch's
own section appears later (around line 4832).  On a fresh v7.0 tarball the
first section aborts.  Pre-apply the later section here; when
apply-overlays.sh reaches it, its marker is already present and it skips.

Idempotent: if the marker is already in camss-vfe.c this does nothing.
"""

from __future__ import annotations

import sys
from pathlib import Path

OLD = """\t\t\trate = clk_get_rate(clock->clk);
\t\t\tif (rate < min_rate)
\t\t\t\treturn -EBUSY;
"""

NEW = """\t\t\trate = clk_get_rate(clock->clk);
\t\t\tif (rate >= min_rate)
\t\t\t\tcontinue;

\t\t\t/*
\t\t\t * dagu: raise VFE clock instead of EBUSY.
\t\t\t * clk_rcg2_shared_ops parks IFE at 350 MHz; CSID
\t\t\t * used to clk_set_rate(vfe0, freq[0]) on top.
\t\t\t * PIX needs the 576 MHz bin for 560 MHz CSI.
\t\t\t */
\t\t\tfor (j = 0; j < clock->nfreqs; j++)
\t\t\t\tif (min_rate < clock->freq[j])
\t\t\t\t\tbreak;
\t\t\tif (j == clock->nfreqs) {
\t\t\t\tdev_err(vfe->camss->dev,
\t\t\t\t\t"dagu %s get=%lu min=%llu too high\\n",
\t\t\t\t\tclock->name, rate, min_rate);
\t\t\t\treturn -EBUSY;
\t\t\t}

\t\t\t{
\t\t\t\tlong new_rate;
\t\t\t\tint set_ret;

\t\t\t\tnew_rate = clk_round_rate(clock->clk,
\t\t\t\t\t\t\t  clock->freq[j]);
\t\t\t\tif (new_rate < 0)
\t\t\t\t\treturn -EINVAL;
\t\t\t\tset_ret = clk_set_rate(clock->clk, new_rate);
\t\t\t\tif (set_ret < 0)
\t\t\t\t\treturn set_ret;
\t\t\t\tdev_info(vfe->camss->dev,
\t\t\t\t\t "dagu %s raise %lu -> %ld (min=%llu)\\n",
\t\t\t\t\t clock->name, rate, new_rate, min_rate);
\t\t\t}
"""

CLAMP_NEEDLE = """\t\t\tif (j == clock->nfreqs) {
\t\t\t\tdev_err(vfe->camss->dev,
\t\t\t\t\t"dagu %s get=%lu min=%llu too high\\n",
\t\t\t\t\tclock->name, rate, min_rate);
\t\t\t\treturn -EBUSY;
\t\t\t}
"""


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <kernel-src>", file=sys.stderr)
        return 2
    p = Path(sys.argv[1]) / "drivers/media/platform/qcom/camss/camss-vfe.c"
    if not p.is_file():
        raise SystemExit(f"error: missing {p}")
    text = p.read_text(encoding="utf-8")
    if "dagu: raise VFE clock instead of EBUSY" in text:
        print("camss-vfe.c: raise-VFE prepatch already present")
    else:
        if text.count(OLD) != 1:
            raise SystemExit(
                f"error: {p}: expected 1 VFE EBUSY block, found {text.count(OLD)}"
            )
        text = text.replace(OLD, NEW, 1)
        p.write_bytes(text.encode("utf-8"))
        print("camss-vfe.c: pre-applied raise-VFE block (apply-overlays order fix)")
    if CLAMP_NEEDLE not in p.read_text(encoding="utf-8"):
        raise SystemExit("error: camss-vfe.c still lacks clamp needle")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
