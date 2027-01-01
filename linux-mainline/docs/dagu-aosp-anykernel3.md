# dagu AOSP Android 15 + BakaSU（Linux 7.0 主线，AnyKernel3）

本页说明如何把 `dagu-mainline-aosp-7.0` 的主线 Linux 7.0 dagu 硬件适配，
打包成可刷入 AOSP Android 15 ROM 的 AnyKernel3 内核包（内置 BakaSU）。

> 硬件侧直接复用 Huabin1010 已真机验证的 dagu 适配（L81A 120Hz DSC 面板、
> Himax 触控、双 KTZ8866、双 BQ27Z561、BQ2597x / P9418 充电、CS35L41 音频、
> Wi-Fi/BT、Adreno/Venus、摄像头、PS5169、Nanosic 键盘等），
> 本仓库仅新增 Android 内核配置、BakaSU manual hooks 与 AnyKernel3 打包。

## 一键构建（GitHub Actions）

工作流：**Build Dagu AOSP 7.0 AK3 (BakaSU)**
（`.github/workflows/build-dagu-aosp-ak3.yml`）

- 推送 `main` 或手动 `workflow_dispatch` 触发；
- 依赖 `gcc-aarch64-linux-gnu` + `ccache`；
- 源码使用 Linux **v7.0** 官方 tarball（SHA-256 固定
  `bb7f6d80b387c757b7d14bb93028fcb90f793c5c0d367736ee815a100b3891f0`）；
- BakaSU 固定在提交 `e2a78aaaa089afe856797f5606aef766834a5ef3`；
- AnyKernel3 固定在提交 `41f04bdb4ee30a44e429c2c1131d5e8bb32b15f1`；
- 产物 artifact 包含：
  - `AnyKernel3_dagu_aosp_7.0_bakasu_<UTC时间>.zip` 及 `.sha256`
  - `config-7.0.0-dagu-aosp`、`kernelrelease.txt`
  - `Image`、`sm8250-xiaomi-dagu.dtb`、`prepared/SHA256SUMS.txt`

## 已验证的 CI 构建（2027-01-01）

- 最新工作流 run：`53096211280`（提交 `07048a7`）全部步骤成功；
- artifact：`dagu-aosp-7.0-bakasu-ak3-11`（约 114 MB），内含
  `AnyKernel3_dagu_aosp_7.0_bakasu_20270101_054814.zip`（约 31 MB），
  SHA-256 `11afb7ec3e1b72ed69bdd42316d04d780fd9331ce3aa49f79d86c23c2573a0fb`；
- zip 根目录：`anykernel.sh`、`Image`（ARM64，prepared `text_offset=0x80000`）、
  `dtb`（197830 B，带 `__symbols__`）、`dtbo`（8384 B，`0xD7B7AB1E` 表，29 条，
  idx 15 为 `qcom,board-id = <0x33 0>` 的 no-op overlay）；
- `kernelrelease` = `7.0.0-dagu-aosp`；BakaSU `v1.0.0-e2a78aaa`
  （version code 35365，manual hook 模式）；
- 配置确认：`CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y`、`CONFIG_QCOM_WDT=y`、
  `CONFIG_KSU=y`、`CONFIG_KSU_MANUAL_HOOK=y`、`CONFIG_LSM="selinux,bpf"`、
  `CONFIG_ANDROID_BINDER_IPC=y`、`CONFIG_ANDROID_BINDERFS=y`、
  `CONFIG_DMABUF_HEAPS* =y`、`CONFIG_FS_ENCRYPTION=y`、`CONFIG_F2FS_FS=y`、
  `CONFIG_EROFS_FS=y`、`CONFIG_DM_VERITY=y`、`CONFIG_USB_CONFIGFS_F_FS=y`、
  `CONFIG_ZRAM_DEF_COMP="lz4"`、`CONFIG_BLK_INLINE_ENCRYPTION_FALLBACK=y`。

### 真机刷入诊断（2027-01-01）

#### 第一次（12:46，包 `20270101_035311`）

用 KernelSU 管理器刷入后：logo 显示约 2 秒后直接进入 fastboot；刷回
`boot_b`/`vendor_boot_b` 备份可正常开机。日志显示：

- AK3 正确识别 `boot_b` / `vendor_boot_b`（A/B 槽位 B，boot header v3）；
- `repack` 后 boot KERNEL_SZ 从 57.8 MB 变为 81.9 MB、vendor_boot DTB
  从 1.61 MB 变为 197 KB；
- 原始 cmdline 含 `reboot=panic_warm`，且缺少 dagu 主线 bring-up 参数；
- `dagu.fragment` 为 Linux ramdisk 关闭了 `WATCHDOG_HANDLE_BOOT_ENABLED`。

据此做的修复（`486a3aa`）：AOSP 配置强制
`CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y`，AK3 在 vendor_boot `dump_boot`
后去掉 `reboot=panic_warm` 并追加主线 bring-up 参数
（`iommu.strict=0`、`clk_ignore_unused`、`pd_ignore_unused`、
`regulator_ignore_unused`、`cpuidle.off=1`、
`arm-smmu.disable_bypass=0`、`fw_devlink=off`、
`fw_devlink.sync_state=disabled`、`kpti=off`、
`msm.dpu_use_virtual_planes=1`）。

#### 第二次（13:23，包 `20270101_051059`）—— 同样现象

日志确认 cmdline 已正确改好并写入 `vendor_boot_b`，但仍然是 logo 约 2 秒
后回 fastboot，且恢复 ROM 后 `/sys/fs/pstore` 为空（没有任何内核日志，
说明内核很可能根本没被跳转进去）。

**根因是 DTBO**（见 [dagu-dtbo-abl.md](dagu-dtbo-abl.md)）：这台 ABL
在从 `vendor_boot` 取出 base DTB 后，**必须**把 `dtbo` 分区里的一条
overlay apply 上去，选不中或 apply 失败都算 Load Error，不跳内核直接回
fastboot（约 3 秒）。之前两次刷入只改了 `boot` 与 `vendor_boot`，
`dtbo` 分区仍是 ROM 原厂的 29 条 CAF overlay 表：其中 idx 15 的 dagu
overlay 有大量针对下游（4.19）节点的 `__fixups__`，而我们的主线 DTB
（虽然已用 `-@` 编译、带 `__symbols__`）没有这些节点，libufdt apply
失败 → ABL 弹回 fastboot。

修复：
1. 新增 `scripts/aosp-make-dtbo-stub.py`：用 `dtc -@` 生成 29 条 no-op
   overlay（`&soc { dagu,dtbo-stub; }`），第 15 条 `qcom,board-id =
   <0x33 0>`，其余为不会匹配本机的占位 board-id；保证 ABL 仍选中
   idx 15、`androidboot.dtbo_idx` 与原厂一致。
2. `scripts/aosp-pack-ak3.sh` 在打包时生成 `dtbo`（表 magic
   `0xD7B7AB1E`，29 条），随 zip 一起放入。任何 AnyKernel3 的
   `write_boot()` 会发现包根的 `dtbo` 并自动
   `flash_generic dtbo` 写入 `dtbo_b`。
3. 刷写前 anykernel.sh 会把当前 `dtbo_b` 备份到
   `/sdcard/dagu-stock-dtbo_b.img`（失败则 `/data/local/tmp/`），
   日志会打印 `DTBO backup: ...`。

> **回刷 4.19 ROM 时必须同时恢复 dtbo_b**：ROM 的 `vendor_boot` base DTB
> 依赖原厂 dtbo overlay 才能正常启动。恢复方法（有 root）：
> `dd if=/sdcard/dagu-stock-dtbo_b.img of=/dev/block/by-name/dtbo_b`
> 或 fastboot 刷回自己的 `dtbo_b` 备份。只恢复 `boot_b`/`vendor_boot_b`
> 而保留 stub dtbo 时，4.19 可能同样无法启动或硬件异常。


#### 第四次（14:39，包 `20270101_061233`）—— 屏幕日志 + ramoops

- 屏幕能看到内核日志但不到 1 秒就重启回 fastboot；说明 `panic=30`
  没起作用（不是普通 panic 延时重启），更像硬件看门狗复位或其他直接
  reboot 路径，需读日志确认；
- 恢复 ROM 后在 `/sys/fs/pstore/console-ramoops-0` 拿到了记录，但内容
  是乱码（只有前 4 KB 且字符被打乱）：Linux 7.0 默认
  `CONFIG_PSTORE_COMPRESS=y`（zlib deflate），4.19 recovery ROM 的 pstore
  无法正确解码。
- 修复（`26310f6`）：AOSP 配置关闭 `CONFIG_PSTORE_COMPRESS`
  （`# CONFIG_PSTORE_COMPRESS is not set`，并在构建校验里断言未开启），
  让 ramoops 直接存明文；`PSTORE_DEFAULT_KMSG_BYTES` 受 `CONFIG_EXPERT`
  保护保持 10240（kmsg_dump_get_buffer 存的是日志尾部 10 KB，足够看崩溃点）。


#### 第五次（15:16，包 `20270101_065341`，关闭 pstore 压缩）

现象与第四次相同（企鹅 + 滚屏一闪而过重启），且 `/sys/fs/pstore` 里
**完全没有文件**。原因：Linux 7.0 的 ramoops kmsg 头写的是
`====<sec>.<usec>-D\n`（或 `-C`），4.19 recovery ROM 的 pstore/ram 只认
旧格式 `====<sec>.<usec>\n`，解析失败后会把 dmesg 记录 zap 掉。

修复（`f9d1a6d`）：
1. `scripts/aosp-patch-pstore.py`：在 source 阶段把 7.0
   `fs/pstore/ram.c` 改成对未压缩记录输出旧式头（7.0 自己的 reader
   两种格式都认）；
2. `aosp-prepare-boot.py`：给 ramoops DT 节点加 `max-reason = <5>`，
   让 SHUTDOWN/EMERG 也触发 dump（默认只有 OOPS/PANIC）；
3. AK3 cmdline 追加 `printk.always_kmsg_dump=1`。
构建 run `53106183317`（artifact `dagu-aosp-7.0-bakasu-ak3-14`），包
`AnyKernel3_dagu_aosp_7.0_bakasu_20270101_072424.zip`，SHA-256
`27f071e463d71aa0b5a215efa1d08f89c779d866a46d1bbcb35f9278e6a320e3`；
已确认 DTB ramoops 节点 `max-reason=(5)`。

> 若这次仍无法启动：恢复三个分区后，确认日志里是否出现
> `DTBO backup:` 以及 AK3 是否真的执行了 `flash_generic dtbo`（会打印
> `/dev/block/by-name/dtbo_b`）；以及 root 下 `cat /proc/cmdline` 里
> `androidboot.dtbo_idx` 的值，反馈给我继续定位。

#### 第三次（13:59，包 `20270101_054814`）—— 内核已被跳转

刷入带 DTBO stub 的包后现象变化：
`logo(2s) -> 花屏一闪 -> 黑屏(3s) -> logo(1s) -> fastboot`。

- 日志确认 `DTBO backup: /sdcard/dagu-stock-dtbo_b.img` 已执行，
  `dtbo_b` 写入 8384 字节 stub，`vendor_boot_b` 的 DTB/cmdline 也正确；
- 说明 ABL 这次成功 apply 了 no-op overlay 并跳进了内核（花屏=内核显示控制器
  init/接管 framebuffer），约 3 秒后 panic/崩溃复位回 fastboot；
- 恢复原 ROM 后的 `/proc/cmdline` 显示 `androidboot.dtbo_idx=0`（这个
  AOSP ROM 的 dtbo 与 HyperOS dump 不同，dagu 条目在 idx 0），但不影响我们
  stub 按 board-id 匹配 idx 15 被选中。

下一步（`6d6966d`）：在 vendor_boot cmdline 追加
`console=tty0 fbcon=font:TER16x32 ignore_loglevel loglevel=8 panic=30`。
AOSP 配置已内建 `DRM_FBDEV_EMULATION` 与 `FRAMEBUFFER_CONSOLE`，与 Huabin
Linux 启动参数相同，内核日志和 panic trace 会直接显示在 L81A 面板上并停留
30 秒，便于拍照/抄回定位。另可同时查看 `/sys/fs/pstore/`
（本次内核确实运行过，ramoops 可能留下 `console-ramoops-0`）。



#### 第六/七次（16:01 之后）—— 内核已进入 Android 用户态，30s 后被看门狗复位

用户提取的 `log1601.txt` 显示：主线 7.0 已成功启动 Android init 第二阶段
（约 27s 时 `init: starting service 'vendor.qcom_audio'...`、
`hwservicemanager` pid 295、`ueventd` 等），随后在约 30s 处**无 panic
输出地突然复位**——正是 `qcom-wdt-early-dagu.c` 在 `early_initcall`
设定的 30s BITE 到期（watchdog core / Android 侧没能及时接管喂狗）。

日志还暴露后续要处理的用户态问题（先让系统能存活再看）：
- `vendor.qcom_audio` 反复以 255 退出（主线音频接口与 vendor HAL 不匹配）；
- `android.hardware.health@2.0::IHealth/default` 缺失；
- `ueventd` 对 `/sys/class/leds/vibrator/*` 写入失败并反复重启。

修复（`4f9ee98`）：在 `overlays/linux/drivers/watchdog/qcom-wdt-early-dagu.c`
中保留 early ioremap，用定时器每 10s 写 `WDT_RST` 喂狗（bring-up 期间
绕过 30s 咬合，待 /dev/watchdog 交接正常后再移除）。构建 run
`53110900236`（artifact `dagu-aosp-7.0-bakasu-ak3-15`），包
`AnyKernel3_dagu_aosp_7.0_bakasu_20270101_081026.zip`，SHA-256
`ec5d4b58476d0874f426ff2a300f8e56469d345eea8ab0e0818f852996a0193e`；
Image 已确认含 `dagu_wdt_ping` / `dagu_kick_abl_wdt` / `qcom_wdt_probe`。


#### 第八次（16:24，包 `20270101_081026`）—— 看门狗修复生效，系统存活 >179s

照片 `IMG_20270101_162429.jpg` 时间戳到 179s，系统持续运行并刷 Android
init/ueventd 日志，说明 30s 看门狗复位已解决。照片中暴露的新问题：

- USB gadget configfs 失败：`UDC core: g1: couldn't find an available UDC
  or it's busy`。Android 用下游控制器名 `a600000.dwc3`
  （`androidboot.usbcontroller=a600000.dwc3`），而主线 `sm8250.dtsi`
  节点名 `usb@a600000` 生成 UDC 名 `a600000.usb`，名字对不上；
- GPU 固件加载失败：`Direct firmware load for qcom/a650_sqe.fw failed
  with error -2`（默认 /lib/firmware 无此文件）；
- 未开启 `CONFIG_BOOT_CONFIG`：ABL 通过 bootconfig 传入的
  `androidboot.*`（serialno、slot_suffix、vbmeta、hwversion 等）没有
  进入 `/proc/bootconfig`，Android init 缺 `ro.boot.*` 属性；
- 用户态：`vendor.qcom_audio` 反复 255、`health@2.0` 缺失、ueventd 写
  `/sys/class/leds/vibrator/*` 权限失败、SELinux avc denied。

修复（`6bfa296` + `81ad882`）：
1. `scripts/aosp-patch-dts.py`：source 阶段把 sm8250.dtsi 的
   `usb_1_dwc3: usb@a600000` 改名为 `dwc3@a600000`，使 UDC 名为
   `a600000.dwc3`，匹配 ROM 的 USB configfs 脚本；
2. `config/dagu-aosp.fragment`：开启 `CONFIG_BOOT_CONFIG=y` 和
   `CONFIG_BOOT_CONFIG_FORCE=y`（并在构建校验断言）；
3. AK3 cmdline 追加 `firmware_class.path=/vendor/firmware_mnt/image`。

构建 run `53114858636`（artifact `dagu-aosp-7.0-bakasu-ak3-17`），包
`AnyKernel3_dagu_aosp_7.0_bakasu_20270101_085651.zip`，SHA-256
`243dd822c41d2721f5d6470eefb1f46c6398dbdaed89d4634dbb6cea7976063e`；
已验证 DTB 含 `dwc3@a600000` 且无 `usb@a600000`，配置含
BOOT_CONFIG/FORCE。


#### 第九次（17:15，包 `20270101_085651`）—— 稳定日志其实来自 recovery 模式

用户说明"要像进 recovery 一样按音量+才能看到稳定跑码"：照片里出现
`init: processing action ... from (/init.recovery.usb.rc)`，即这些稳定日志
是 **recovery ramdisk + 主线内核**，正常开机仍是"闪屏跑码→黑屏→fastboot"。

照片中 UDC 仍然报 `UDC core: g1: couldn't find an available UDC or it's busy`：
原因是 `dagu.fragment` 为 Linux ramdisk 控制台内置了 `CONFIG_USB_G_SERIAL=y`，
这个 legacy gadget 在启动时就绑定第一个 UDC，Android/recovery 的 configfs
自然拿不到（"... or it's busy"）。recovery 里
`qcom/a650_sqe.fw` 仍 -2 属预期（recovery 未挂载
`/vendor/firmware_mnt`，正常开机才会用到该路径）。

修复（`5cf2732`）：AOSP fragment 设置 `# CONFIG_USB_G_SERIAL is not set`
并在构建校验里断言，让 configfs 能接管 UDC（预期 recovery/正常开机都会
出现 adb）。构建 run `53118737957`（artifact `dagu-aosp-7.0-bakasu-ak3-18`），
包 `AnyKernel3_dagu_aosp_7.0_bakasu_20270101_093421.zip`，SHA-256
`655c2e5f10a40e48948ddd6e1ab7374a7b42f4914f3f262ffd4a511484bbed7d`。


#### 第十次（17:5x，包 `20270101_093421`）—— recovery 下 adb 打通，定位 soc@0 路径问题

关闭 `g_serial` 后 recovery 里 `adb shell` 可用（`uname -a` =
`7.0.0-dagu-aosp`）。`/sys/class/udc/a600000.dwc3` 存在，
`/config/usb_gadget/g1` 已由 init 建立。

`dmesg`/`ls /dev/block` 显示：UFS 分区 `sda1…sda65` 正常、uevent 带
`PARTNAME`，但 `/dev/block/by-name` 不存在，且
`init: wait for '/dev/block/platform/soc/1d84000.ufshc' timed out`
（`/init.recovery.qcom.rc:37`）。根因：主线 `sm8250.dtsi` 把 SoC 节点叫
`soc@0`，UFS 平台设备路径变成 `/devices/platform/soc@0/...`，ueventd 的
by-name 链接落到 `platform/soc@0/...`，而 Android 的
`androidboot.boot_devices=soc/1d84000.ufshc` 和 recovery rc 都在等
`platform/soc/...`，于是 `/dev/block/by-name/super`、`metadata` 找不到，
第一阶段挂载失败（即 `couldn't load property file '/system/build.prop'` 的
前因）。

dmesg 还确认：面板 `panel-xiaomi-dagu-l81a` probe 成功、`fb0: msmdrmfb`、
Himax HX83121 触控 `1600x2560` 正常、Nanosic 键盘/鼠标枚举、
healthd 读到 `bq2597x-master` 电量；GPU/BT/ath11k/regulatory.db 固件在
recovery 下 -2 属预期；音频 `soundwire: unable to get iface clock`、
`snd-sm8250: MultiMedia1: error getting cpu dai name`（LPASS 时钟缺失，后续
处理）；pstore 目录为空（正常开机那次未留下 kmsg dump）。

修复（`d0f4b63`）：`scripts/aosp-patch-dts.py` 同时把 `soc@0` 改名为 `soc`，
并把 qcom dts 里 `/soc@0/` 绝对路径引用改为 `/soc/`（仓库 dagu dts 同步
修改）。构建 run `53122704695`（artifact `dagu-aosp-7.0-bakasu-ak3-19`），
包 `AnyKernel3_dagu_aosp_7.0_bakasu_20270101_100347.zip`，SHA-256
`74072c72e6b4fd9813777f58462fb0d58dde352537472fd461b9209758cdadd5`；
已验证 DTB 根节点为 `soc`。

> 为适配 fresh v7.0 树，本 fork 对上游重叠补丁做了两处兼容处理：
> `scripts/aosp-prepatch.py` 预先应用 `apply-overlays.sh` 中顺序靠后的
> VFE 提频补丁（上游脚本先检查其结果）；`apply-overlays.sh` 中
> `dagu_ipp_errrec` 的陈旧检查改为警告（该符号在 fresh 树没有被任何补丁
> 写入 csidgen）。AOSP 配置同时关闭主线 CAMSS/Venus（Android 使用自己的
> vendor HAL，且 `camss-vfe-480.c` 引用了未定义的
> `dagu_csid_trace_report()`）。zram 后端显式选 LZ4；另外打开
> `BLK_INLINE_ENCRYPTION_FALLBACK`，在没有可用 inline crypto 硬件时由
> crypto API 回退，以便 fscrypt 继续工作。

## 本地构建

```bash
cd linux-mainline
sudo ./scripts/setup-deps.sh          # 安装 gcc-aarch64-linux-gnu / pahole / fdtput 等
./scripts/aosp-build.sh all           # fetch -> source -> config -> kernel -> pack
```

可分段运行便于排错：

```bash
./scripts/aosp-build.sh fetch
./scripts/aosp-build.sh source        # apply-dts + apply-overlays + BakaSU + manual hooks
./scripts/aosp-build.sh config        # arm64 defconfig + dagu 产品 fragments + dagu-aosp.fragment
./scripts/aosp-build.sh kernel        # Image + sm8250-xiaomi-dagu.dtb
./scripts/aosp-build.sh pack          # 生成 AnyKernel3 zip
```

常用环境变量：

| 变量 | 默认 | 说明 |
|------|------|------|
| `DAGU_AOSP_WORK` | `linux-mainline/out/aosp` | 构建工作目录（dist 在其下） |
| `DAGU_AOSP_CC` | `aarch64-linux-gnu-gcc` | 可设 `ccache aarch64-linux-gnu-gcc` |
| `JOBS` | `nproc` | 并行任务数 |
| `BAKASU_COMMIT` | 见上 | BakaSU 提交（默认已固定） |
| `AK3_COMMIT` | 见上 | AnyKernel3 提交（默认已固定） |

产物位置：`linux-mainline/out/aosp/dist/`。

## 做了什么

1. **硬件适配不变**：照常执行 `apply-dts.sh` 与 `apply-overlays.sh`，
   使用 `dagu.fragment`、`dagu-usb.fragment`、`dagu-display.fragment`、
   `dagu-geni-i2c/spi-experiment.fragment`、`dagu-net.fragment`、
   `dagu-bpf.fragment`。
2. **Android 配置**：最后合并 `config/dagu-aosp.fragment`，补齐
   - Binder（`ANDROID_BINDER_IPC` / `BINDERFS` / `binder,hwbinder,vndbinder`）
   - SELinux（`SECURITY_SELINUX`、`AUDIT`、`BPF_LSM`，默认 LSM 列表含 `selinux`）
   - BakaSU：`KSU=y`、`KSU_MANUAL_HOOK=y`、`KALLSYMS_ALL=y`，关闭
     `AUTO_SETUID_HOOK` / `AUTO_INITRC_HOOK`（Linux ≥ 6.8 必须手动）
   - Android 图形/存储/内存：`SYNC_FILE`、`DMABUF_HEAPS`（system/CMA）、
     `DM_VERITY`、`DM_CRYPT`、`FS_ENCRYPTION`（inline crypt）、
     `F2FS`、`EROFS`（含压缩）、`FUSE`、`QUOTA`、`MEMCG`、`PSI`、
     `CGROUP_BPF`、`ZRAM(LZ4)`、`SECCOMP_FILTER`、`IO_URING`
   - USB gadget FunctionFS（`USB_CONFIGFS_F_FS`，adbd/MTP 走 configfs）
3. **BakaSU manual hooks**（`scripts/aosp-bakasu-hooks.py`，幂等）：
   - `fs/stat.c`：`newfstatat` / `newfstat` / `fstat64` / `fstatat64`
   - `fs/exec.c`：Linux 7.0+ 的 `CLASS(bprm)` 版本 `do_execveat_common`
     （把提前 `return` 改为 `goto out_ret`，确保 post-hook 总执行）
   - `fs/open.c`（`faccessat`）、`kernel/reboot.c`（`reboot`）
   - `fs/read_write.c`（`read`）、`kernel/sys.c`（`__sys_setresuid`）
   - 静态 SELinux 导出因 `KALLSYMS_ALL=y` 跳过；编译期
     `manual_hook_check.mk` 会检查每个 hook 是否存在
4. **AnyKernel3**（`scripts/aosp-pack-ak3.sh`）：
   - `Image` 按板子 ABL 需要预处理为 `text_offset=0x80000` 布局并清零内嵌
     FDT magic（复用 `build-bootimg.sh` 的验证逻辑）
   - `dtb` 写入根节点 `qcom,msm-id = <0x164 0x20001>`、
     `qcom,board-id = <0 0>`
   - zip 内提供 `Image`（boot 内核）与 `dtb`（vendor_boot DTB），
     `anykernel.sh` 校验 `ro.product.device=dagu`（或 `22081281AC`），
     保留 ROM 原有 boot/vendor_boot ramdisk、cmdline 与 root 补丁

## 刷入

1. 下载 artifact 里的 `AnyKernel3_dagu_aosp_7.0_bakasu_*.zip`；
2. 先备份当前可用的 `boot` / `vendor_boot`（或确认能线刷恢复）；
3. 用支持 AnyKernel3 的 Recovery（如 TWRP/OrangeFox）刷入 zip；
   - 自动识别当前 slot；
   - 替换 **boot** 分区内核与 **vendor_boot** 分区 DTB；
   - 若设备名不是 `dagu`/`22081281AC` 会中止；
4. 首次启动可能较慢（首次启动 kernel + SELinux 加载）。BakaSU 需要安装
   对应版本的管理器 APK（BakaSU Manager）。

## 重要提醒与已知限制

- **这是主线内核跑 AOSP 用户态，不是 4.19 厂商内核**。ROM 的 vendor HAL
  通常按 4.19 高通内核接口编写：
  - 触控走标准 evdev input，预期可用；
  - 电量/充电走标准 `power_supply`，部分可用；
  - **显示合成（HWC）、音频、相机 HAL 依赖高通内核私有接口**，可能黑屏、
    无声或相机不可用，需要在 ROM/HAL 侧继续适配（例如 `drm_hwcomposer`）。
  本构建首先验证「能启动到 Android、ADB 可用、触控/背光正常」。
- AOSP 的 **metadata encryption（`dm-default-key`）** 驱动不在主线 7.0 中；
  如果该 ROM 的 fstab 使用 metadata encryption，首次开机可能无法挂载
  `/data`。需要时后续补 `dm-default-key`（待确认 ROM fstab）。
- BakaSU 是内核态 root，**会替换掉原 ROM 4.19 内核里的 BakaSU**；本包已内置
  BakaSU，无需再刷其它 root 补丁。
- 模块：主线 7.0 的 dagu 驱动全部内建（`venus` 等仍按原 Linux 配置为模块，
  未打进 zip）。ROM 原 `/vendor/lib/modules`（4.19 编译）无法在 7.0 上加载，
  如有 init 报模块加载失败属正常现象，不影响内建驱动。
- AK3 不会修改 cmdline；如需要调试参数，可在 fastboot 临时 `-c` 或自行改
  boot 镜像的 cmdline。
