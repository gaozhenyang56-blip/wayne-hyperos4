# 小米 6X (`wayne`) HyperOS 4 (Android 17 / SDK 37) 静态分区移植说明

更新时间：2026-12-14  
目标机型：国行小米 6X（`wayne`，Snapdragon 660，60Hz LCD，原厂静态 Non-A/B 分区）  
当前实测里程碑：**已在真机 `wayne`（序列号 `1e80d51b`）完整点亮物理屏幕并进入 HyperOS 4 桌面与设置**（`Mi 6X` / `Android 17` / `SDK 37` / `4.0.0.17.XPACNXM Beta`），`SurfaceFlinger`、`keymaster-3-0`/`keystore2`、48 个原生 4.19 BPF、`wayne_netd`、`system_server`、`com.android.systemui`（`Skia (OpenGL)`）、`wayne_lights_service`（LCD 背光正常）、`com.miui.home`（HyperOS 4 Flutter 桌面完整显示）、WLAN、基带/SIM、音频全部打通，原机未加密 `/data` 数据（`57.3GB / 64GB`）无损保留。

> [!NOTE]
> **当前阶段说明（Bring-up 已亮屏进桌面，下一步进入安全硬化正式版）**
> 1. 此前 `v1.2-bringup-booted` 的黑屏与物理背光归零问题均已彻底解决（见 [PORTING_CHRONICLE_AND_BUILD_STEPS.md](PORTING_CHRONICLE_AND_BUILD_STEPS.md) 问题 11–13：`libhwui.so` 3 指令 `SkiaGL` 补丁、`wayne_lights_service` 4 指令 `alpha=0` 背光修复 + `hal_light_default_exec` 标签、`persist.sys.background_blur_supported=false` 修复 Flutter 桌面模糊崩溃）。
> 2. 当前测试内核仍处于临时 `SELinux Permissive` 模式，正式版将切换为 `SELinux Enforcing` + `rsuntk-KernelSU` + `SUSFS v2.1.0` 并发布更新版 Release。
> 3. **刷机前务必备份**：建议在 TWRP 备份 `boot`、`system_image`、`vendor` 及基带分区（`modemst1`/`modemst2`/`fsg`/`fsc`/`persist`）和 `/data/system*`。

---

## 一、刷机包成分与来源清单（明确区分 HyperOS 2 / 原内核 / HyperOS 4 供体）

> [!NOTE]
> **上游来源与鸣谢**：本移植所沿用的小米 6X 原机 HyperOS 2 底包（`vendor` / DTB / `boot` 基线）以及 SDM660 Linux `4.19.325` 内核源码来源于酷安与 GitHub 开发者 **[LKDenchin](https://github.com/LKDenchin)** 与 **[LKGeek Team](https://github.com/LKGeek-Team)**（内核仓库：[LKDenchin/LKG_kernel_sdm660](https://github.com/LKDenchin/LKG_kernel_sdm660)）。

本移植方案坚持 **“原厂静态分区 + 零改动原机 `vendor` + 最小化精准补丁”**，各部分来源如下：

### 1. 来自原机 HyperOS 2（`Hyper.OS.2.0.120.ULKCNXM.zip`）的部分

| 组件 / 分区 | 使用方式 | 具体内容与作用 |
| --- | --- | --- |
| **`vendor` 分区（完整保留，0 字节修改）** | 直接沿用手机上原有的 HyperOS 2 ext4 静态 `vendor` 分区（≤ 2 GiB） | 包含全部 SDM660 硬件抽象层（HAL）、闭源驱动与设备配置：<br>• **显示/图形**：`android.hardware.graphics.composer@2.1-service`（HWC 2.1）、`vendor.qti.hardware.display.allocator-service`、`vendor.display.color@1.0-service`、Adreno 512 EGL/Vulkan/gralloc、`vendor/etc/displayconfig/display_id_0.xml`<br>• **背光/电源**：`android.hardware.lights-service.xiaomi_sdm660`（控制 `/sys/class/leds/lcd-backlight/brightness`）、`android.hardware.power-service.xiaomi_sdm660-libperfmgr`、`vendor.qti.esepowermanager@1.1-service`<br>• **硬件加密**：`android.hardware.keymaster@3.0-service-qti`（与 Android 17 `keystore2` 原生握手）<br>• **通信/传感/外设**：高通 RIL（基带 `MPSS.AT.3.1-00777-SDM660`）、Wi-Fi、蓝牙、音频、`qti_sensors_hal` 等全部原机 HAL |
| **原机设备树 DTB** | 从原机 HyperOS 2 `boot.img` 内核尾部提取，经 `tools/build_wayne_spes_boot.py` 仅修改 1 处 fstab 属性后重新拼接 | 保留 `wayne` 全部硬件设备树节点，仅把 `firmware/android/fstab/system` 的挂载类型从 `ext4` 改为 `erofs` 并附加 `ro` 标志，使 4.19 内核在 first-stage init 直接挂载 EROFS `/system` |
| **`boot.img` Header v0 骨架与参数** | 沿用原机 HyperOS 2 `boot.img` 的页大小（4096）、内核/ramdisk/tags 基址、cmdline 基线与 ramdisk 目录结构 | 仅将 ramdisk 中的 `/init` 替换为 Android 17 `spes` 的 first-stage init，并将 `boot.img` Header 偏移 `0x2c` 的 `os_version` 从 `0x1a000167`（Android 13 / 2022-07）更新为 `0x220001a8`（Android 17.0.0 / 2026-08），严格匹配 `system/build.prop` 以原生修复 `keymaster-3-0` 的 `-38` 报错 |
| **VINTF 设备兼容矩阵基线** | `config/compatibility_matrix.device.wayne-hyperos2.xml` | 声明原机 `vendor` 实际提供的 HAL 清单，供 Android 17 `libvintf` 校验通过 |
| **其他未动分区** | 完全不刷写 | `modem`、`bluetooth`、`dsp`、`modemst1`/`modemst2`/`fsg`/`fsc`、`persist`、`userdata`（保留原机未加密数据） |

### 2. 来自原内核（LKGeek / Scarlet-X Linux `4.19.325`）的部分与新增补丁

| 项目 | 来源 / 脚本 | 具体内容与作用 |
| --- | --- | --- |
| **基础内核源码** | LKGeek SDM660 `4.19.325-Scarlet-X-v10.0`（GitHub Actions 云端构建 Run `49042979386`） | 保留小米 6X（SDM660）全部原厂与社区维护驱动（SoC、LCD/MDSS、NVT 触控、PM660/PM660L 电源与背光、音频、Wi-Fi、基带 IPC、传感器等） |
| **EROFS 文件系统支持** | `config/kernel-4.19-lkgeek-erofs.fragment` | 开启 `CONFIG_EROFS_FS=y`、`CONFIG_EROFS_FS_ZIP=y`、`CONFIG_EROFS_FS_XATTR=y`、`CONFIG_EROFS_FS_POSIX_ACL=y`、`CONFIG_EROFS_FS_SECURITY=y`，支持将 4.71 GB 的合并系统压缩进 2.95 GiB 静态分区 |
| **BTF Kinds 14–19 反向移植** | `tools/patch_kernel_419_a17_bpf.py` | 将 `BTF_INFO_KIND` 掩码从 4-bit 扩展至 5-bit（`0x1f`），新增对 `VAR(14)`、`DATASEC(15)`、`FLOAT(16)`、`DECL_TAG(17)`、`TYPE_TAG(18)`、`ENUM64(19)` 的支持，使 Android 17 `offload.o` 等现代 BPF 对象的全部 BTF Map 在 4.19 内核上原生创建成功 |
| **按进程名条件 `uname` 伪装** | `tools/patch_kernel_419_a17_bpf.py` | 针对原生 `bpfloader`/`netbpfload`/`netd` 进程名提供 `5.10.226` 版本号兼容接口；而本包实际通过 `wayne_bpfload`/`wayne_netd` 以真实 `4.19.325` 加载原生 4.19 BPF 程序，避免触发 5.10 独有 BPF helper |
| **Bring-up 临时开关** | `.github/workflows/build-lkgeek-4.19-erofs.yml` | 当前实验内核开启 `force_selinux_permissive=true` 以便首启抓取日志；正式版将关闭该开关，改用 `.github/workflows/build-lkgeek-4.19-erofs-resukisu.yml` 构建 `SELinux Enforcing` + `rsuntk-KernelSU` + `SUSFS v2.1.0` + `CONFIG_NETFILTER_XT_TARGET_NFLOG=y` |

### 3. 来自供体 HyperOS 4（Redmi Note 11 `spes` `hos4.0.0.17.wpacnxm_a17_spes.zip`）的部分与精准补丁

通过 `tools/build_wayne_spes_system.py` 将 `spes` 的 `system_a.img` + `system_ext_a.img` + `product_a.img` 合并为单一静态分区 EROFS `system.img`（`lz4hc,12`，Linux 4.19 兼容格式，2.95 GiB，距 3 GiB 上限余量 55.64 MiB；按 `config/spes-trim-manifest.json` 裁剪 47 个可移除预装目录，校验保留 16 项核心路径），并应用以下精准补丁：

1. **设备身份与 VINTF 矩阵**：
   - `system/build.prop`、`system_ext/etc/build.prop`、`product/etc/build.prop` 修正设备名为 `wayne` / `MI 6X` / `OS4.0.0.17.XPACNXM`。
   - 注入 `compatibility_matrix.4.xml`、`compatibility_matrix.5.xml` 与 `compatibility_matrix.device.xml`（源自 `wayne` HyperOS 2）。
2. **`SurfaceFlinger` HWC 2.1 `ConfigGroup` 4 字节修复**：
   - `system_ext/lib64/libsurfaceflinger.so`（`HWComposer::getAttribute` va `0x398c58`：`movn w0, #0` → `movz w0, #0`）：当 HWC 2.1 对 HWC 2.4 `Attribute::CONFIG_GROUP` 返回 `BAD_CONFIG` 时返回 `0` 而非 `-1`，彻底解决 `No matching frame rate modes` 崩溃并点亮开机动画。
3. **原生 Linux 4.19 BPF 与 `netd` 链路**：
   - 从 `com.android.tethering.capex` 提取并最小化修补 `/system/bin/wayne_bpfload` 与 `/system/lib64/libnetd_updatablw.so`，同时生成链接 `libnetd_updatablw.so` 的 `/system/bin/wayne_netd`（并临时注释 NFLOG 规则直至正式内核开启 `CONFIG_NETFILTER_XT_TARGET_NFLOG`），实现在真实 `4.19.325` 内核上原生加载全部 **48 个** BPF 程序与 Map（含 `offload.o`、`netd.o`、`clatd.o`、`dscpPolicy.o` 及 `mainline_done`）。
4. **无物理 `/metadata` 分区适配（`aconfigd`）**：
   - 修改 `system/etc/init/aconfigd.rc`，在 `on early-init` 最前挂载可写 `tmpfs` 到 `/metadata` 并创建 `/metadata/bootstat`，解决 `wayne` 无独立 `/metadata` 硬件分区导致 `aconfigd` 无法写入旗标存储、进而 `AdvancedProtectionService` 崩溃的问题。
5. **`ConnectivityService` Linux 5.8+ BPF Ringbuf 兼容（不动原签名 APEX）**：
   - 修补 `/system/lib64/libservice-connectivity_wayne.so`：将 `nativeGetLocalNetAccessRingbufFd` 的 5 条指令替换为 `eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK)` 返回合法静默 FD，同时跳过 `LoopbackEventHandler::Start/Stop`；在 `wayne_bringup_log.rc` 的 `on post-fs-data` 阶段通过 `mount -o bind` 覆盖 `/apex/com.android.tethering/lib64/libservice-connectivity.so`，无需重签 `com.android.tethering.capex`。
6. **`libmeminfo.so` GPU BPF 显存统计兼容**：
   - 修补 `/system/lib64/libmeminfo.so` 的 `ReadPerProcessGpuMem`（`0x015194`）、`ReadProcessGpuUsageKb`（`0x015d18`）、`ReadGpuTotalUsageKb`（`0x015f88`）为 `mov w0, #0; ret`（返回 `false`），避免 4.19 无 `gpu_mem` BPF Map 时 `ActivityManager` 触发 `BpfMapRO::abortOnMismatch()` 杀死 `system_server`。

---

## 二、镜像下载、合并与刷入方式（Release `v1.2-bringup-booted`）

由于 GitHub Release 单文件上限为 2 GiB，2.95 GiB 的 `system.img` 按字节拆分为两个分卷（`system.img.part00` + `system.img.part01`），与 `boot-510-btf2-diag.img` 及 `SHA256SUMS.txt` 一同发布在 Release 中：

### 1. 合并 `system.img` 并校验 SHA256

**Windows PowerShell：**
```powershell
cmd /c copy /b system.img.part00 + system.img.part01 system.img
Get-FileHash -Algorithm SHA256 system.img, boot-510-btf2-diag.img
```

**Linux / macOS：**
```bash
cat system.img.part00 system.img.part01 > system.img
sha256sum -c SHA256SUMS.txt
```

### 2. TWRP 刷入步骤（仅限原厂静态分区 `wayne` + 现有 HyperOS 2 `vendor`）

1. 在 TWRP 中先备份当前 `Boot`、`System Image`、`Vendor` 及基带分区。
2. 将校验无误的 `boot-510-btf2-diag.img` 与合并后的 `system.img` 复制到手机 `/sdcard/`。
3. 在 TWRP 选择 **Install → Install Image**：
   - 将 `boot-510-btf2-diag.img` 刷入 **`Boot`** 分区；
   - 将 `system.img` 刷入 **`System Image`** 分区；
   - **不要刷写 `Vendor`、`Modem` 或格式化 `Data`**（直接沿用原机 HyperOS 2 `vendor`）。
4. 刷完点击 **Reboot → System**。

---

## 三、下一步计划

1. **修复亮屏显示与背光**：定位 `sys.boot_completed=1` 之后 `DisplayPowerState` / `ScreenFadeAnim` 遮罩及 `LightImpl` 背光未下发问题，使锁屏与 HyperOS 4 桌面正常点亮显示。
2. **正式版安全硬化（目标通过 Momo 4.4.1）**：
   - 恢复 100% 原版 `/system/etc/init/hw/init.rc` 与 `hypsys_system.rc`，移除临时 `wayne_bringup_log.rc`；
   - 将 `os_version = 0x220001a8` 固化到 `tools/build_wayne_spes_boot.py`；
   - 内核开启 `CONFIG_NETFILTER_XT_TARGET_NFLOG=y` + `CONFIG_NETFILTER_NETLINK_LOG=y`，关闭 `force_selinux_permissive`，基于实机 `avc: denied` 补充最小合规 SELinux 规则；
   - 集成 `rsuntk-KernelSU` + `SUSFS v2.1.0` 并在 `SELinux Enforcing` 模式下实机验收。
