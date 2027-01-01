#!/usr/bin/env python3
"""Rename the SM8250 dwc3 child DT node so its UDC name matches Android.

Android vendor init writes the downstream controller name
"a600000.dwc3" (from androidboot.usbcontroller=a600000.dwc3) into
/config/usb_gadget/g1/UDC.  Mainline sm8250.dtsi names the snps,dwc3
child node "usb@a600000", which produces the UDC name "a600000.usb";
configfs then fails with "couldn't find an available UDC or it's busy".

Renaming the node to "dwc3@a600000" makes the platform device (and thus
the UDC) appear as "a600000.dwc3" without touching labels or reg.
Idempotent.
"""
from __future__ import annotations

import sys
from pathlib import Path

OLD = "\t\t\tusb_1_dwc3: usb@a600000 {\n"
NEW = "\t\t\tusb_1_dwc3: dwc3@a600000 {\n"


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <kernel-src>", file=sys.stderr)
        return 2
    p = Path(sys.argv[1]) / "arch/arm64/boot/dts/qcom/sm8250.dtsi"
    if not p.is_file():
        raise SystemExit(f"error: missing {p}")
    text = p.read_text(encoding="utf-8")
    if NEW in text:
        print("sm8250.dtsi: dwc3@a600000 already present")
        return 0
    if text.count(OLD) != 1:
        raise SystemExit(
            f"error: {p}: expected 1 usb_1_dwc3 usb@a600000 node, found {text.count(OLD)}"
        )
    p.write_bytes(text.replace(OLD, NEW, 1).encode("utf-8"))
    print("sm8250.dtsi: renamed usb_1_dwc3 node usb@a600000 -> dwc3@a600000 (UDC name a600000.dwc3)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
