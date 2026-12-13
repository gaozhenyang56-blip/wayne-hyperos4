# 小米 6X (`wayne`) HyperOS 4 (Android 17 / SDK 37) 静态分区移植项目

本项目将 **HyperOS 4（Android 17 / SDK 37，`OS4.0.0.17`）** 移植到 **国行小米 6X（`wayne`，Snapdragon 660，60Hz LCD）** 的 **原厂静态 Non-A/B 分区**（`system` ≤ 3 GiB EROFS、`vendor` ≤ 2 GiB 原机 ext4、`boot` ≤ 64 MiB Header v0），无需改动态分区，不格式化原机未加密 `/data`。

> **最新里程碑（2026-12-14 · 真机实测完整亮屏进入 HyperOS 4 桌面！）**
> - ✅ **已在国行小米 6X 真机完整点亮并进入 HyperOS 4 桌面与设置（`Mi 6X` / `4.0.0.17.XPACNXM Beta` / `Android 17` / `SDK 37`）**，原机未加密 `/data` 数据（`57.3GB / 64GB`）与应用完整无损保留。
> - ✅ 核心链路全部真机实测打通：Linux 4.19.325 + EROFS `/system` + 原机 ext4 `/vendor` + 43 个 Android 17 APEX + `keymaster-3-0`/`keystore2` + `SurfaceFlinger` + 48 个原生 4.19 BPF + `wayne_netd` + `system_server` + `libhwui.so`（Adreno 512 OpenGL ES 3.2 `SkiaGL`）+ `wayne_lights_service`（物理 LCD 背光亮度调节正常）+ `com.miui.home`（HyperOS 4 Flutter 桌面完整显示）+ WLAN + 基带（`MPSS.AT.3.1-00777-SDM660`）+ 音频。
> - ✅ 已固化修复：**HyperOS 4 Flutter 桌面模糊闪退**（`persist.sys.background_blur_supported=false`）、**插外置 eSIM/基带 SSR 时 `vendor.ss_ramdump` 触发 `ramdump_read()` 对齐异常导致内核 Panic 死机重启**（`persist.vendor.ssr.enable_ramdumps=0` + `stop vendor.ss_ramdump`）、**相机 HAL 0 设备问题**（`libmmcamera2_mct_wayne.so` 22 字节补丁兼容 4.19 `entity.type=0x20000 + group_id`）、**恢复特权版小米应用商店与 Google Play 商店**、**恢复自带 Gboard 输入法**，以及 **6 GB 运存与流畅度优化**（空 `tmpfs` 屏蔽崩溃 1684 次的 `/vendor/app/mi_connect_service`）。
> - 🚧 **下一步（正式版硬化阶段）**：真机验证 `v1.4-full-optimized` 后，将采集运行态 SELinux `avc: denied` 日志、恢复原版 `init.rc`、构建最终正式版 **SELinux Enforcing + `rsuntk-KernelSU` + `SUSFS v2.1.0`（目标通过 Momo 4.4.1）**。

- **完整刷机包下载（`boot` + `system` 分卷 + `SHA256SUMS.txt`）**：[GitHub Releases · `v1.4-full-optimized`](https://github.com/gaozhenyang56-blip/wayne-hyperos4/releases/tag/v1.4-full-optimized)
- **一步一步构建教程与全流程排障实录**：[docs/PORTING_CHRONICLE_AND_BUILD_STEPS.md](docs/PORTING_CHRONICLE_AND_BUILD_STEPS.md)
- **刷机包成分来源清单与刷入指南**：[docs/WAYNE_HYPEROS4_PORT_GUIDE.md](docs/WAYNE_HYPEROS4_PORT_GUIDE.md)
- **历史旧路线归档**：[docs/README_LEGACY_MI8937.md](docs/README_LEGACY_MI8937.md)

---

## 一、刷机包成分来源（明确区分 HyperOS 2、原内核与 HyperOS 4 供体）

> **特别鸣谢 / 上游来源**：本移植所沿用的原机 HyperOS 2 底包（`vendor` / DTB / `boot` 基线）及 SDM660 Linux `4.19.325` 原内核来源于酷安与 GitHub 开发者 **[LKDenchin](https://github.com/LKDenchin)** 与 **[LKGeek Team](https://github.com/LKGeek-Team)**（内核源码仓库：[LKDenchin/LKG_kernel_sdm660](https://github.com/LKDenchin/LKG_kernel_sdm660)）。

### 1. 来自原机 HyperOS 2（`Hyper.OS.2.0.120.ULKCNXM.zip`，来源：酷安 [LKDenchin](https://github.com/LKDenchin) / [LKGeek Team](https://github.com/LKGeek-Team)）
- **整个 `vendor` 分区（0 字节修改，直接沿用原机分区）**：包含全部 SDM660 高通闭源驱动与 HAL：
  - 显示/图形：`android.hardware.graphics.composer@2.1-service`（HWC 2.1）、`vendor.qti.hardware.display.allocator-service`、`vendor.display.color@1.0-service`、Adreno 512 EGL/Vulkan/gralloc、`vendor/etc/displayconfig/display_id_0.xml`
  - 背光/电源：`android.hardware.lights-service.xiaomi_sdm660`（`/sys/class/leds/lcd-backlight/brightness`）、`android.hardware.power-service.xiaomi_sdm660-libperfmgr`、`vendor.qti.esepowermanager@1.1-service`
  - 硬件加密：`android.hardware.keymaster@3.0-service-qti`
  - 通信与外设：高通 RIL/基带接口（`MPSS.AT.3.1-00777-SDM660`）、Wi-Fi、蓝牙、音频、传感器（`qti_sensors_hal`）等
- **原机设备树 DTB**：提取自原机 HyperOS 2 `boot.img`，仅将 `firmware/android/fstab/system` 从 `ext4` 改为 `erofs` 并附加 `ro`。
- **`boot.img` Header v0 骨架与 ramdisk 目录结构**：沿用原机页大小/基址/cmdline 基线，仅替换 Android 17 `spes` first-stage `/init`，并将 Header 偏移 `0x2c` 的 `os_version` 从 `0x1a000167`（Android 13 / 2022-07）改为 `0x220001a8`（Android 17.0.0 / 2026-08），原生修复 `keymaster-3-0` 校验报错。
- **VINTF 设备兼容矩阵基线**：`config/compatibility_matrix.device.wayne-hyperos2.xml`。
- **底层分区完全不碰**：`modem`、`bluetooth`、`dsp`、`modemst1`/`modemst2`/`fsg`/`fsc`、`persist`、`userdata`。

### 2. 来自原内核（LKGeek / Scarlet-X Linux `4.19.325`）
- **内核基线**：LKGeek SDM660 `4.19.325-Scarlet-X-v10.0`（保留 `wayne` 全部硬件驱动），通过 GitHub Actions 云端构建（[`.github/workflows/build-lkgeek-4.19-erofs.yml`](.github/workflows/build-lkgeek-4.19-erofs.yml)）。
- **新增移植补丁**：
  1. **EROFS 支持**（`config/kernel-4.19-lkgeek-erofs.fragment`）：开启 `CONFIG_EROFS_FS` / `LZ4HC` / `XATTR` / `SECURITY`，将 4.71 GB 合并系统压进 2.95 GiB 静态分区。
  2. **BTF Kinds 14–19 反向移植**（[`tools/patch_kernel_419_a17_bpf.py`](tools/patch_kernel_419_a17_bpf.py)）：扩展 `BTF_INFO_KIND` 为 5-bit（`0x1f`），新增支持 `VAR(14)`..`ENUM64(19)`，使 Android 17 `offload.o` 等 BPF 对象的 BTF Map 在 4.19 上原生创建成功。
  3. **进程名条件 `uname` 伪装**（`tools/patch_kernel_419_a17_bpf.py`）与 Bring-up 临时 `force_selinux_permissive` 开关。

### 3. 来自供体 HyperOS 4（Redmi Note 11 `spes` `hos4.0.0.17.wpacnxm_a17_spes.zip`）
- 由 [`tools/build_wayne_spes_system.py`](tools/build_wayne_spes_system.py) 合并 `system_a` + `system_ext_a` + `product_a` 为单一 2.95 GiB EROFS `system.img`（裁剪 47 个预装非核心目录，保护 16 项关键路径），并应用以下 6 项精准补丁：
  1. `libsurfaceflinger.so`（`HWComposer::getAttribute` va `0x398c58`）：4 字节修复 HWC 2.1 `CONFIG_GROUP` 导致无刷新率模式崩溃；
  2. `/system/bin/wayne_bpfload` + `/system/lib64/libnetd_updatablw.so` + `/system/bin/wayne_netd`：在真实 4.19 内核上原生加载全部 48 个 BPF 程序/Map；
  3. `aconfigd.rc`：`on early-init` 挂载 `tmpfs` 到 `/metadata`，解决 `wayne` 无物理 `/metadata` 分区导致 `AdvancedProtectionService` 崩溃；
  4. `/system/lib64/libservice-connectivity_wayne.so`（`post-fs-data` `mount -o bind` 到 `/apex/com.android.tethering/lib64/libservice-connectivity.so`，不动原签名 APEX）：以静默 `eventfd` 绕过 Linux 5.8+ `BPF_MAP_TYPE_RINGBUF` 依赖；
  5. `/system/lib64/libmeminfo.so`：3 个 GPU BPF 显存统计函数返回 `false`，避免 4.19 无 `gpu_mem` BPF Map 触发 `BpfMapRO::abortOnMismatch`；
  6. `build.prop` 设备身份修正为 `MI 6X` / `wayne` / `OS4.0.0.17.XPACNXM`，补齐 FCM 4/5 与 `wayne` 设备 VINTF 矩阵。

---

## 二、快速刷入（TWRP 静态分区）

从 [Releases · `v1.4-full-optimized`](https://github.com/gaozhenyang56-blip/wayne-hyperos4/releases/tag/v1.4-full-optimized) 下载全部文件后合并 `system.img`：

```powershell
# Windows PowerShell 合并并校验
cmd /c copy /b system.img.part00 + system.img.part01 system.img
Get-FileHash -Algorithm SHA256 system.img, boot-510-btf2-diag.img
```

1. TWRP 先备份当前 `Boot`、`System Image`、`Vendor` 与基带分区。
2. 在 TWRP 中仅刷入 **`boot-510-btf2-diag.img` → `Boot`** 与 **`system.img` → `System Image`**（**不要刷 `Vendor`，不要格式化 `Data`**）。
3. 重启到系统（详细说明见 [docs/WAYNE_HYPEROS4_PORT_GUIDE.md](docs/WAYNE_HYPEROS4_PORT_GUIDE.md)）。

---

## 三、仓库核心目录

- `tools/build_wayne_spes_system.py`：合并 `spes` 分区、应用全部系统补丁并生成 4.19 兼容 EROFS `system.img`
- `tools/build_wayne_spes_boot.py`：拼接 4.19 内核 + EROFS DTB + Android 17 ramdisk `init` 生成 `boot.img`
- `tools/patch_kernel_419_a17_bpf.py`：4.19 内核 BTF Kinds 14–19 反向移植与条件 `uname` 补丁脚本
- `.github/workflows/build-lkgeek-4.19-erofs*.yml`：云端编译 LKGeek 4.19.325 EROFS / KernelSU 内核工作流
- `config/`：内核配置碎片、裁剪清单（`spes-trim-manifest.json`）与 VINTF 兼容矩阵
- `docs/`：移植技术文档与历史归档
