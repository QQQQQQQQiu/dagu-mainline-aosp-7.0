#!/usr/bin/env bash
# ============================================================================
# Build an AnyKernel3 zip for Xiaomi Pad 5 Pro 12.4 (dagu) AOSP Android 15
# from the Linux 7.0 + BakaSU kernel Image and DTB.
#
# The zip:
#   * replaces the boot partition kernel with the prepared raw Image
#   * replaces the vendor_boot DTB with the prepared dagu DTB
#   * replaces the DTBO with a 29-entry no-op stub (dagu at idx 15) so
#     ABL's overlay apply succeeds against the mainline DTB (stock CAF
#     overlay fixups do not resolve -> Load Error -> fastboot)
#   * keeps the ROM's boot/vendor_boot ramdisks; vendor_boot cmdline gets
#     the verified dagu bring-up args (panic_warm stripped)
#
# AnyKernel3 is pinned to a known commit.  Output goes to:
#   $DAGU_AOSP_WORK/dist/AnyKernel3_dagu_aosp_7.0_bakasu_<timestamp>.zip
# ============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/env.sh
source "$ROOT/scripts/env.sh"

KERNEL_TAG="${KERNEL_TAG:-v7.0}"
KERNEL_VER="${KERNEL_TAG#v}"
WORK="${DAGU_AOSP_WORK:-$ROOT/out/aosp}"
DIST="$WORK/dist"
AK3_COMMIT="${AK3_COMMIT:-41f04bdb4ee30a44e429c2c1131d5e8bb32b15f1}"
AK3_URL="${AK3_URL:-https://github.com/osm0sis/AnyKernel3.git}"
AK3_WORK="$WORK/anykernel3"
BAKASU_COMMIT="${BAKASU_COMMIT:-e2a78aaaa089afe856797f5606aef766834a5ef3}"

log() { echo "==> $*"; }
die() { echo "错误: $*" >&2; exit 1; }

[ -f "$DIST/Image" ] || die "缺少 $DIST/Image"
[ -f "$DIST/$DTB_NAME" ] || die "缺少 $DIST/$DTB_NAME"

log "预处理 boot Image 与 DTB（ABL text_offset / msm-id / board-id）"
python3 "$ROOT/scripts/aosp-prepare-boot.py" \
	--image "$DIST/Image" \
	--dtb "$DIST/$DTB_NAME" \
	--outdir "$DIST/prepared"

DTC_BIN="${DTC:-}"
if [ -z "$DTC_BIN" ] && [ -n "${KBUILD_OUTPUT:-}" ] && [ -x "$KBUILD_OUTPUT/scripts/dtc/dtc" ]; then
	DTC_BIN="$KBUILD_OUTPUT/scripts/dtc/dtc"
fi
if [ -z "$DTC_BIN" ]; then
	DTC_BIN="$(command -v dtc || true)"
fi
[ -n "$DTC_BIN" ] || die "缺少 dtc（device-tree-compiler）"
log "生成 dagu dtbo-stub（29 条 no-op overlay，idx 15 = board-id 0x33 0）"
python3 "$ROOT/scripts/aosp-make-dtbo-stub.py" \
	--out "$DIST/prepared/dtbo" \
	--dtc "$DTC_BIN"

log "获取 AnyKernel3 @ ${AK3_COMMIT}"
if [ ! -f "$AK3_WORK/tools/ak3-core.sh" ]; then
	rm -rf "$AK3_WORK"
	mkdir -p "$AK3_WORK"
	git -C "$AK3_WORK" init -q
	git -C "$AK3_WORK" remote add origin "$AK3_URL"
	git -C "$AK3_WORK" fetch -q --depth 1 origin "$AK3_COMMIT"
	git -C "$AK3_WORK" checkout -q FETCH_HEAD
else
	log "复用已缓存的 AnyKernel3: $AK3_WORK"
fi

cat > "$AK3_WORK/anykernel.sh" <<EOF
### AnyKernel3 Ramdisk Mod Script for Xiaomi Pad 5 Pro 12.4 (dagu)
### Kernel: Linux ${KERNEL_VER}.0-dagu-aosp (mainline dagu) + BakaSU ${BAKASU_COMMIT:0:8}

### AnyKernel setup
properties() { '
kernel.string=Dagu AOSP Linux ${KERNEL_VER} + BakaSU
do.devicecheck=1
do.modules=0
do.systemless=0
do.cleanup=1
do.cleanuponabort=0
device.name1=dagu
device.name2=22081281AC
device.name3=
device.name4=
device.name5=
supported.versions=
supported.patchlevels=
supported.vendorpatchlevels=
'; } # end properties

### AnyKernel install
## boot files attributes
boot_attributes() {
set_perm_recursive 0 0 755 644 \$RAMDISK/*;
set_perm_recursive 0 0 750 750 \$RAMDISK/init* \$RAMDISK/sbin;
} # end attributes

# boot (kernel) shell variables
BLOCK=boot;
IS_SLOT_DEVICE=1;
RAMDISK_COMPRESSION=auto;
PATCH_VBMETA_FLAG=auto;

# import functions/variables and setup patching - see for reference (DO NOT REMOVE)
. tools/ak3-core.sh;

# boot install: replace kernel in boot partition, keep ROM ramdisk/root patches
dump_boot;

# Back up the stock DTBO before replacing it with the no-op stub (the stock
# ROM's 4.19 kernel needs the CAF overlay back; restore it together with
# boot/vendor_boot when returning to the ROM).
for bdir in /sdcard /data/local/tmp; do
  if [ -d "\$bdir" ] && [ ! -f "\$bdir/dagu-stock-dtbo\$SLOT.img" ]; then
    for ddev in "/dev/block/by-name/dtbo\$SLOT" "/dev/block/bootdevice/by-name/dtbo\$SLOT"; do
      if [ -e "\$ddev" ]; then
        if dd if="\$ddev" of="\$bdir/dagu-stock-dtbo\$SLOT.img" 2>/dev/null; then
          ui_print " " "DTBO backup: \$bdir/dagu-stock-dtbo\$SLOT.img";
          break 2;
        fi;
      fi;
    done;
  fi;
done;

write_boot;

# vendor_boot (DTB) shell variables
BLOCK=vendor_boot;
IS_SLOT_DEVICE=1;
RAMDISK_COMPRESSION=auto;
PATCH_VBMETA_FLAG=auto;

# switch to the vendor_boot partition detected by the automatic AK3 split
reset_ak;

# vendor_boot install: replace DTB (vendor_boot-files/dtb), keep vendor ramdisk
dump_boot;

# Huabin dagu mainline bring-up cmdline (see scripts/build-bootimg.sh):
#  - ABL pre-arms the KPSS watchdog; cpuidle.off=1 avoids CPU6 PSCI idle hang
#  - arm-smmu.disable_bypass=0 keeps QHEE's display stream mapping
#  - clk/pd/regulator_ignore_unused stop late init dropping panel rails
#  - fw_devlink=off matches the verified Linux boot chain
#  - kpti=off matches the verified Linux boot chain
#  - strip reboot=panic_warm so a panic is not bounced straight to fastboot
sed -i -e 's/ reboot=panic_warm//g' -e 's/reboot=panic_warm //g' \
  -e 's/^cmdline=reboot=panic_warm/cmdline=/' "\$SPLITIMG/header" 2>/dev/null || true
patch_cmdline "iommu.strict=" "iommu.strict=0";
patch_cmdline "clk_ignore_unused" "clk_ignore_unused";
patch_cmdline "pd_ignore_unused" "pd_ignore_unused";
patch_cmdline "regulator_ignore_unused" "regulator_ignore_unused";
patch_cmdline "cpuidle.off=" "cpuidle.off=1";
patch_cmdline "arm-smmu.disable_bypass=" "arm-smmu.disable_bypass=0";
patch_cmdline "fw_devlink=" "fw_devlink=off";
patch_cmdline "fw_devlink.sync_state=" "fw_devlink.sync_state=disabled";
patch_cmdline "kpti=" "kpti=off";
patch_cmdline "msm.dpu_use_virtual_planes=" "msm.dpu_use_virtual_planes=1";
# Debug console: DRM_FBDEV_EMULATION + FRAMEBUFFER_CONSOLE are built in, so
# console=tty0 + fbcon renders kernel/panic logs on the L81A panel (same
# recipe as the verified Linux cmdline in scripts/build-bootimg.sh).
# panic=30 keeps a panic trace on screen for 30s before the reset.
patch_cmdline "console=tty0" "console=tty0";
patch_cmdline "fbcon=" "fbcon=font:TER16x32";
# Keep the console at KERN_ERR/WARN: with ignore_loglevel the TWRP recovery
# crash loop after a failed boot floods tty0 and overwrites the previous
# boot's ramoops console record (our only post-mortem log channel).  The
# dagu qseecom compat driver logs at KERN_ERR so its lines stay visible.
sed -i -e 's/ ignore_loglevel//g' -e 's/^ignore_loglevel //' "\$SPLITIMG/header" 2>/dev/null || true;
patch_cmdline "loglevel=" "loglevel=5";
patch_cmdline "audit=" "audit=0";
patch_cmdline "panic=" "panic=30";
# Make sure pstore dumps on every kmsg_dump reason (SHUTDOWN/EMERG too),
# independent of whether bootconfig passed the ROM's copy through.
patch_cmdline "printk.always_kmsg_dump" "printk.always_kmsg_dump=1";
# GPU Zap/SQE/GMU firmware lives in the modem partition mounted by Android
# at /vendor/firmware_mnt/image; default /lib/firmware has none of it.
patch_cmdline "firmware_class.path=" "firmware_class.path=/vendor/firmware_mnt/image";
echo "dagu vendor_boot cmdline: \$(grep '^cmdline=' "\$SPLITIMG/header")";

write_boot;
EOF

cp -f "$DIST/prepared/Image" "$AK3_WORK/Image"
cp -f "$DIST/prepared/dtb" "$AK3_WORK/dtb"
# AnyKernel3 write_boot() calls flash_generic dtbo automatically when a
# file named dtbo/dtbo.img exists in the package root.
cp -f "$DIST/prepared/dtbo" "$AK3_WORK/dtbo"
rm -rf "$AK3_WORK/ramdisk" "$AK3_WORK/patch" "$AK3_WORK/modules"

TIMESTAMP="$(date -u +%Y%m%d_%H%M%S)"
OUT="$DIST/AnyKernel3_dagu_aosp_${KERNEL_VER}_bakasu_${TIMESTAMP}.zip"
rm -f "$OUT"
(
	cd "$AK3_WORK"
	zip -q -r9 "$OUT" META-INF tools anykernel.sh Image dtb dtbo -x '*.git*'
)
(
	cd "$DIST"
	sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256"
)

log "校验 AnyKernel3 zip 结构"
python3 - "$OUT" <<'PY'
import sys, zipfile
from pathlib import Path
z = zipfile.ZipFile(sys.argv[1])
names = set(z.namelist())
for need in ("META-INF/com/google/android/update-binary", "tools/ak3-core.sh",
             "anykernel.sh", "Image", "dtb", "dtbo"):
    if need not in names:
        raise SystemExit(f"error: zip missing {need}")
ak = z.read("anykernel.sh").decode()
for need in ("do.devicecheck=1", "device.name1=dagu", "BLOCK=boot;", "BLOCK=vendor_boot;"):
    if need not in ak:
        raise SystemExit(f"error: anykernel.sh missing {need!r}")
img = z.read("Image")
dtb = z.read("dtb")
if img[56:60] != b"ARM\x64":
    raise SystemExit("error: zip Image is not ARM64")
if dtb[:4] != b"\xd0\x0d\xfe\xed":
    raise SystemExit("error: zip dtb is not FDT")
dtbo = z.read("dtbo")
import struct
magic, total, hdr_sz, ent_sz, cnt, ent_off, page, _ver = struct.unpack_from(">8I", dtbo, 0)
if magic != 0xD7B7AB1E or cnt != 29:
    raise SystemExit(f"error: zip dtbo bad table magic={magic:#x} count={cnt}")
size, off = struct.unpack_from(">II", dtbo, ent_off + 15 * ent_sz)
if dtbo[off:off + 4] != b"\xd0\x0d\xfe\xed":
    raise SystemExit("error: zip dtbo idx15 is not a FDT overlay")
print(f"zip entries: {len(names)}")
print(f"  anykernel.sh: {len(ak)} bytes")
print(f"  Image: {len(img)} bytes (ARM64, prepared text_offset=0x80000)")
print(f"  dtb:   {len(dtb)} bytes (FDT, msm-id/board-id patched)")
print(f"  dtbo:  {len(dtbo)} bytes (table count={cnt}, idx15 size={size})")
for i in sorted(z.infolist(), key=lambda x: x.filename):
    if i.filename in ("Image", "dtb", "dtbo", "anykernel.sh") or i.filename.startswith("META-INF/"):
        print(f"  {i.file_size:>10}  {i.filename}")
PY

log "AnyKernel3 就绪: $OUT ($(du -h "$OUT" | cut -f1))"
log "SHA-256: $(cut -d' ' -f1 "$OUT.sha256")"
