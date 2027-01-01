#!/usr/bin/env bash
# ============================================================================
# Build Xiaomi Pad 5 Pro 12.4 (dagu) AOSP Android 15 kernel on mainline Linux
# 7.0, with BakaSU integrated, and pack an AnyKernel3 zip.
#
# Stages (run individually for CI visibility, or "all"):
#   fetch   download/extract Linux 7.0, clone pinned BakaSU
#   source  apply dagu DTS + overlays, integrate BakaSU + manual hooks
#   config  arm64 defconfig + dagu product fragments + dagu-aosp.fragment
#   kernel  build Image + sm8250-xiaomi-dagu.dtb
#   pack    prepare boot Image/DTB and build AnyKernel3 zip
# ============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/env.sh
source "$ROOT/scripts/env.sh"

STAGE="${1:-all}"
JOBS="${JOBS:-$(nproc)}"
KERNEL_TAG="${KERNEL_TAG:-v7.0}"
KERNEL_VER="${KERNEL_TAG#v}"
WORK="${DAGU_AOSP_WORK:-$ROOT/out/aosp}"
KBUILD_OUTPUT="$WORK/kbuild"
KERNEL_SRC="${DAGU_AOSP_KERNEL_SRC:-${KERNEL_SRC}}"
DIST="$WORK/dist"
TARBALL="$WORK/linux-${KERNEL_VER}.tar.xz"
TARBALL_URL="${DAGU_KERNEL_TARBALL_URL:-https://cdn.kernel.org/pub/linux/kernel/v${KERNEL_VER%%.*}.x/linux-${KERNEL_VER}.tar.xz}"
TARBALL_SHA256="${DAGU_KERNEL_TARBALL_SHA256:-bb7f6d80b387c757b7d14bb93028fcb90f793c5c0d367736ee815a100b3891f0}"
BAKASU_REPO="${BAKASU_REPO:-https://github.com/Baka-SU/BakaSU.git}"
BAKASU_COMMIT="${BAKASU_COMMIT:-e2a78aaaa089afe856797f5606aef766834a5ef3}"
BAKASU_DIR="$KERNEL_SRC/KernelSU"

CC="${DAGU_AOSP_CC:-${CROSS_COMPILE}gcc}"
export KERNEL_SRC KBUILD_OUTPUT CROSS_COMPILE ARCH

log() { echo "==> $*"; }
die() { echo "错误: $*" >&2; exit 1; }

git_safe() { git -c safe.directory='*' "$@"; }

stage_fetch() {
	mkdir -p "$WORK" "$KBUILD_OUTPUT" "$DIST"

	if [ ! -f "$KERNEL_SRC/Makefile" ]; then
		if [ ! -s "$TARBALL" ]; then
			log "下载 Linux ${KERNEL_VER} 源码: ${TARBALL_URL}"
			rm -f "${TARBALL}.part"
			curl -fL --retry 8 --retry-all-errors -C - \
				-o "${TARBALL}.part" "$TARBALL_URL"
			mv -f "${TARBALL}.part" "$TARBALL"
		else
			log "复用已缓存的源码包: $TARBALL"
		fi
		echo "${TARBALL_SHA256}  ${TARBALL}" | sha256sum -c -
		log "解压 Linux ${KERNEL_VER} 到 $KERNEL_SRC"
		rm -rf "$KERNEL_SRC"
		mkdir -p "$KERNEL_SRC"
		tar -xJf "$TARBALL" --strip-components=1 -C "$KERNEL_SRC"
	else
		log "复用已解压的内核源码: $KERNEL_SRC"
	fi

	grep -q "^VERSION = ${KERNEL_VER%%.*}$" "$KERNEL_SRC/Makefile" \
		|| die "内核源码 Makefile 主版本不是 ${KERNEL_VER%%.*}"
	grep -q "^PATCHLEVEL = ${KERNEL_VER#*.}$" "$KERNEL_SRC/Makefile" \
		|| die "内核源码 Makefile 次版本不是 ${KERNEL_VER#*.}"

	log "获取 BakaSU @ ${BAKASU_COMMIT}"
	if [ ! -d "$BAKASU_DIR/.git" ]; then
		rm -rf "$BAKASU_DIR"
		# Full clone on purpose: BakaSU's Kbuild counts commits for KSU_VERSION
		# and would run "git fetch --unshallow" during make on a shallow repo.
		git clone -q "$BAKASU_REPO" "$BAKASU_DIR"
	fi
	git_safe -C "$BAKASU_DIR" checkout -q "$BAKASU_COMMIT"
	[ "$(git_safe -C "$BAKASU_DIR" rev-parse HEAD)" = "$BAKASU_COMMIT" ] \
		|| die "BakaSU 未停在固定提交 $BAKASU_COMMIT"
	[ "$(git_safe -C "$BAKASU_DIR" rev-parse --is-shallow-repository)" = "false" ] \
		|| die "BakaSU 是 shallow clone，Kbuild 会在编译时尝试联网"
	log "源码就绪: $KERNEL_SRC"
}

stage_source() {
	[ -d "$KERNEL_SRC" ] || die "先运行 $0 fetch"
	[ -d "$BAKASU_DIR/kernel" ] || die "缺少 BakaSU/kernel，先运行 $0 fetch"

	log "应用 dagu 设备树"
	bash "$ROOT/scripts/apply-dts.sh"

	log "预处理 overlay 顺序依赖（fresh 7.0 树）"
	python3 "$ROOT/scripts/aosp-prepatch.py" "$KERNEL_SRC"

	log "应用 dagu overlay 驱动与内核补丁"
	bash "$ROOT/scripts/apply-overlays.sh"

	log "打 ramoops 旧格式头补丁（供 4.19 recovery ROM 读取 pstore）"
	python3 "$ROOT/scripts/aosp-patch-pstore.py" "$KERNEL_SRC"

	log "修正 dwc3 DT 节点名（让 UDC 名为 a600000.dwc3，匹配 ROM 的 USB configfs 脚本）"
	python3 "$ROOT/scripts/aosp-patch-dts.py" "$KERNEL_SRC"

	log "打 qcom_scm 原始 QSEECOM 调用补丁（供 /dev/qseecom 兼容驱动使用）"
	python3 "$ROOT/scripts/aosp-patch-qcom-scm.py" "$KERNEL_SRC"

	log "恢复 UFS_IOCTL_QUERY(0x5388)（供 vendor librpmb 初始化 RPMB）"
	python3 "$ROOT/scripts/aosp-patch-ufs-ioctl.py" "$KERNEL_SRC"

	log "移植 dm-default-key 与 fscrypt/f2fs skip 钩子（Android 元数据加密 /data）"
	python3 "$ROOT/scripts/aosp-patch-dm-default-key.py" "$KERNEL_SRC"

	log "适配 SM8250 TZ ES CE_TYPE ICE 密钥编程（wrappedkey_v0 硬件包裹密钥）"
	python3 "$ROOT/scripts/aosp-patch-ice-legacy.py" "$KERNEL_SRC"

	log "接入 BakaSU 内核模块"
	ln -sfn ../KernelSU/kernel "$KERNEL_SRC/drivers/kernelsu"
	[ -f "$KERNEL_SRC/drivers/kernelsu/Kconfig" ] \
		|| die "drivers/kernelsu 符号链接无效"

	if ! grep -q 'kernelsu' "$KERNEL_SRC/drivers/Makefile"; then
		printf '\nobj-$(CONFIG_KSU) += kernelsu/\n' >>"$KERNEL_SRC/drivers/Makefile"
	fi

	python3 - "$KERNEL_SRC/drivers/Kconfig" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text()
needle = 'drivers/kernelsu/Kconfig'
if needle not in s:
    idx = s.rfind('endmenu')
    if idx < 0:
        raise SystemExit(f"{p}: endmenu not found")
    s = s[:idx] + 'source "drivers/kernelsu/Kconfig"\n' + s[idx:]
    p.write_text(s)
    print("patched drivers/Kconfig")
else:
    print("drivers/Kconfig already patched")
PY

	log "打入 BakaSU 7.0+ manual hooks"
	python3 "$ROOT/scripts/aosp-bakasu-hooks.py" "$KERNEL_SRC"
	log "内核源码准备完成"
}

stage_config() {
	[ -d "$KERNEL_SRC" ] || die "先运行 $0 fetch"
	[ -L "$KERNEL_SRC/drivers/kernelsu" ] || die "先运行 $0 source"
	mkdir -p "$KBUILD_OUTPUT" "$DIST"

	local make_cfg=(make -C "$KERNEL_SRC" O="$KBUILD_OUTPUT" ARCH=arm64
		CROSS_COMPILE="$CROSS_COMPILE")

	log "生成 arm64 defconfig"
	"${make_cfg[@]}" defconfig

	# Same product fragment order as scripts/build-kernel.sh (full desktop
	# hardware config), then the AOSP additions last.
	local frag
	for frag in \
		dagu.fragment \
		dagu-usb.fragment \
		dagu-display.fragment \
		dagu-geni-i2c-experiment.fragment \
		dagu-geni-spi-experiment.fragment \
		dagu-net.fragment \
		dagu-bpf.fragment \
		dagu-aosp.fragment
	do
		log "合并 config/$frag"
		"$KERNEL_SRC/scripts/kconfig/merge_config.sh" -m -O "$KBUILD_OUTPUT" \
			"$KBUILD_OUTPUT/.config" "$ROOT/config/$frag"
	done

	log "olddefconfig"
	"${make_cfg[@]}" olddefconfig

	local cfg="$KBUILD_OUTPUT/.config"
	local missing=()
	require_y() {
		grep -q "^$1=y$" "$cfg" || missing+=("$1=y")
	}
	require_not_set() {
		# .config spells unset bools as "# CONFIG_FOO is not set".
		grep -q "^# $1 is not set$" "$cfg" || missing+=("$1=n")
	}
	require_not_y() {
		# Choice members / hidden bools may be absent entirely (or "# ... is not set").
		if grep -q "^$1=y$" "$cfg"; then
			missing+=("$1!=y")
		fi
	}
	require_y CONFIG_KSU
	require_y CONFIG_KSU_MANUAL_HOOK
	require_y CONFIG_KSU_MANUAL_HOOK_AUTO_INPUT_HOOK
	require_y CONFIG_KALLSYMS_ALL
	require_not_y CONFIG_KSU_TRACEPOINT_HOOK
	require_not_y CONFIG_KSU_MANUAL_HOOK_AUTO_SETUID_HOOK
	require_not_y CONFIG_KSU_MANUAL_HOOK_AUTO_INITRC_HOOK

	require_y CONFIG_ANDROID_BINDER_IPC
	require_y CONFIG_ANDROID_BINDERFS
	require_y CONFIG_SECURITY_SELINUX
	require_y CONFIG_SECURITY_SELINUX_DEVELOP
	require_y CONFIG_BPF_LSM
	if ! grep -q '^CONFIG_LSM=.*selinux' "$cfg"; then
		missing+=("CONFIG_LSM 含 selinux")
		echo "debug: BakaSU/LSM related config:" >&2
		grep -E '^(CONFIG_LSM=|# CONFIG_LSM|CONFIG_KSU|CONFIG_KALLSYMS_ALL|CONFIG_BPF_LSM|CONFIG_SECURITY_SELINUX)' "$cfg" >&2 || true
	fi

	require_y CONFIG_SYNC_FILE
	require_y CONFIG_DMABUF_HEAPS
	require_y CONFIG_DMABUF_HEAPS_SYSTEM
	require_y CONFIG_DMABUF_HEAPS_CMA
	require_y CONFIG_DM_VERITY
	require_y CONFIG_DM_CRYPT
	require_y CONFIG_DM_DEFAULT_KEY
	require_y CONFIG_QCOM_INLINE_CRYPTO_ENGINE
	require_y CONFIG_BLK_INLINE_ENCRYPTION
	require_y CONFIG_FS_ENCRYPTION
	require_y CONFIG_F2FS_FS
	require_y CONFIG_EROFS_FS
	require_y CONFIG_EROFS_FS_ZIP
	require_y CONFIG_FUSE_FS
	require_y CONFIG_QUOTA
	require_y CONFIG_QFMT_V2
	require_y CONFIG_MEMCG
	require_y CONFIG_PSI
	require_y CONFIG_CGROUP_BPF
	require_y CONFIG_USER_NS
	require_y CONFIG_ZRAM
	require_y CONFIG_ZRAM_BACKEND_LZ4
	require_y CONFIG_ZRAM_DEF_COMP_LZ4
	require_y CONFIG_BLK_INLINE_ENCRYPTION
	require_y CONFIG_BLK_INLINE_ENCRYPTION_FALLBACK
	require_y CONFIG_SECCOMP_FILTER
	require_y CONFIG_USB_F_FS
	require_y CONFIG_USB_CONFIGFS_F_FS
	require_y CONFIG_CHR_DEV_SG
	require_y CONFIG_DAGU_ION_COMPAT
	require_y CONFIG_DAGU_QSEECOM_COMPAT
	require_not_y CONFIG_USB_G_SERIAL
	require_y CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED
	require_y CONFIG_QCOM_WDT
	require_y CONFIG_BOOT_CONFIG
	require_y CONFIG_PSTORE_RAM
	require_y CONFIG_PSTORE_CONSOLE
	require_not_y CONFIG_PSTORE_COMPRESS
	require_y CONFIG_COMPAT

	# Hardware side must remain the verified dagu setup.
	require_y CONFIG_DRM_MSM
	require_y CONFIG_DRM_PANEL_XIAOMI_DAGU_L81A
	require_y CONFIG_BACKLIGHT_KTZ8866
	require_y CONFIG_TOUCHSCREEN_HIMAX_DAGU
	require_y CONFIG_CHARGER_BQ2597X_DAGU
	require_y CONFIG_CHARGER_PM8150B_DAGU
	require_y CONFIG_CHARGER_P9418_DAGU
	require_y CONFIG_BATTERY_XIAOMI_DUAL_FG
	require_y CONFIG_SND_SOC_SM8250
	require_y CONFIG_ATH11K_PCI

	if [ "${#missing[@]}" -ne 0 ]; then
		printf '配置缺失或不符合预期:\n' >&2
		printf '  - %s\n' "${missing[@]}" >&2
		die "内核配置校验失败"
	fi

	cp -f "$cfg" "$DIST/config-7.0.0-dagu-aosp"
	if [ -f "$KBUILD_OUTPUT/include/config/kernel.release" ]; then
		cp -f "$KBUILD_OUTPUT/include/config/kernel.release" "$DIST/kernelrelease.txt"
	fi
	log "配置就绪: $DIST/config-7.0.0-dagu-aosp"
}

stage_kernel() {
	[ -f "$KBUILD_OUTPUT/.config" ] || die "先运行 $0 config"
	mkdir -p "$DIST"

	log "编译 Linux ${KERNEL_VER} Image + dtbs (jobs=$JOBS, CC=$CC)"
	make -C "$KERNEL_SRC" O="$KBUILD_OUTPUT" ARCH=arm64 \
		CROSS_COMPILE="$CROSS_COMPILE" CC="$CC" -j"$JOBS" Image dtbs

	local img="$KBUILD_OUTPUT/arch/arm64/boot/Image"
	local dtb="$KBUILD_OUTPUT/arch/arm64/boot/dts/qcom/$DTB_NAME"
	[ -f "$img" ] || die "未生成 $img"
	[ -f "$dtb" ] || die "未生成 $dtb"
	[ -f "$KBUILD_OUTPUT/vmlinux" ] || die "未生成 vmlinux"

	cp -f "$img" "$DIST/Image"
	cp -f "$dtb" "$DIST/$DTB_NAME"
	cp -f "$KBUILD_OUTPUT/.config" "$DIST/config-7.0.0-dagu-aosp"
	if [ -f "$KBUILD_OUTPUT/include/config/kernel.release" ]; then
		cp -f "$KBUILD_OUTPUT/include/config/kernel.release" "$DIST/kernelrelease.txt"
	fi
	python3 - "$DIST/Image" "$DIST/$DTB_NAME" <<'PY'
import sys
from pathlib import Path
img = Path(sys.argv[1]).read_bytes()
dtb = Path(sys.argv[2]).read_bytes()
if img[56:60] != b"ARM\x64":
    raise SystemExit("error: Image is not an ARM64 Image")
if dtb[:4] != b"\xd0\x0d\xfe\xed":
    raise SystemExit("error: DTB has no FDT magic")
print(f"Image: {len(img)} bytes, ARM64; DTB: {len(dtb)} bytes, FDT ok")
PY
	log "内核编译完成: $DIST/Image ($(du -h "$DIST/Image" | cut -f1)), $DIST/$DTB_NAME"
}

stage_pack() {
	[ -f "$DIST/Image" ] || die "缺少 $DIST/Image，先运行 $0 kernel"
	[ -f "$DIST/$DTB_NAME" ] || die "缺少 $DIST/$DTB_NAME，先运行 $0 kernel"
	bash "$ROOT/scripts/aosp-pack-ak3.sh"
}

case "$STAGE" in
	fetch) stage_fetch ;;
	source) stage_source ;;
	config) stage_config ;;
	kernel) stage_kernel ;;
	pack) stage_pack ;;
	all)
		stage_fetch
		stage_source
		stage_config
		stage_kernel
		stage_pack
		;;
	*)
		echo "用法: $0 [fetch|source|config|kernel|pack|all]" >&2
		exit 2
		;;
esac
