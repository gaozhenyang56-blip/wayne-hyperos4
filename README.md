# 小米 6X (`wayne`) HyperOS 4 (Android 17 / SDK 37) 静态分区移植项目

本项目将 **HyperOS 4（Android 17 / SDK 37，`OS4.0.0.17`）** 移植到 **国行小米 6X（`wayne`，Snapdragon 660，60Hz LCD）** 的 **原厂静态 Non-A/B 分区**（`system` ≤ 3 GiB EROFS、`vendor` ≤ 2 GiB 原机 ext4、`boot` ≤ 64 MiB Header v0），无需改动态分区，支持 **TWRP 一体化完整卡刷包** 一步到位刷入。

> **最新正式版里程碑（2026-12-27 · `v1.9` 正式版发布 · 日用级稳定！）**
> - ✅ **一键 TWRP 完整卡刷包 (`wayne-hyperos4-v1.9-twrp-full.zip`, 3.61 GiB)**：单包集成底层固件 (`firmware-update/*`) + `vendor` (HyperOS 2.0.120) + `system.img` (HyperOS 4 EROFS `lz4hc,12`) + `boot-v1.6` (`4.19.325-LKGeek-perf` + 真 SUSFS 1.5.5 + OSS 相机 + MGLRU + 15W)，严格 < 4 GiB 兼容所有 TWRP。
> - ✅ **开机速度提升 3 倍+（4 分 12 秒 → ~80 秒）+ 省 ~150MB 内存**：禁用无 `fs-verity` 内核下会清空缓存的 `odsign`，补齐 `init → odrefresh` SELinux 策略与 8 核首次编译，后续每次开机直接秒加载磁盘 `/data/misc/apexdata/com.android.art/dalvik-cache/arm64/boot.oat`。
> - ✅ **日用丝滑与稳定**：精简会导致 `com.android.phone` 每 14 秒后台 ANR 的 `qcrilmsgtunnel` 与崩溃循环的 `ImsService`（无卡状态栏不闪烁），拦截 vendor 异常后台脚本 `uiboost`，修正被 vendor 覆盖为 `48ms` 的 60Hz SurfaceFlinger 管线，eMMC 5.1 切换 `none` 调度器，默认 `0.5 / 0.5 / 0.5` 动画，完整保留 **HyperOS 4 自定义锁屏** 与控制中心模糊。
> - ✅ **原生 UICC OMAPI (`ISecureElement@1.2`) + EasyEUICC 完全兼容**：原生声明 `android.hardware.se.omapi.uicc` 并挂载带 `SIM1`/`SIM2` 的 VINTF 清单，实测 **EasyEUICC** 可直接打开 `SIM1` 逻辑通道与 ARA-M 权限校验。
> - ✅ **外置 eSIM（5ber / eSTK / 9eSIM 等）根治方案**：定位 SDM660 基带每 17 秒重启根因为 `dog_hb.c:266: Task starvation: lpa, ping: 4`，通过 EFS 写入 `/nv/item_files/modem/uim/lpa/lpa_support`（AP 端模式）永久根治，实测冷重启 `crash_count = 0` 稳驻 4G LTE。
> - ✅ **隐藏环境**：SELinux Enforcing + 真内核级 **SUSFS 1.5.5** + 附带 **AutoHide v1.3 WebUI** 模块（自动隐身 OMAPI/系统挂载、防 `susfs4ksu/config.sh` 清空恢复）。

- **最新正式版下载（推荐）**：[GitHub Releases · `v1.9`](https://github.com/gaozhenyang56-blip/wayne-hyperos4/releases/tag/v1.9)
- **一步一步构建教程与全流程排障实录**：[docs/PORTING_CHRONICLE_AND_BUILD_STEPS.md](docs/PORTING_CHRONICLE_AND_BUILD_STEPS.md)
- **刷机包成分来源清单与刷入指南**：[docs/WAYNE_HYPEROS4_PORT_GUIDE.md](docs/WAYNE_HYPEROS4_PORT_GUIDE.md)
- **历史旧路线归档**：[docs/README_LEGACY_MI8937.md](docs/README_LEGACY_MI8937.md)

---

## 一、刷机包成分来源（致谢与上游基线）

> **特别鸣谢 / 上游来源**：本移植所沿用的原机 HyperOS 2 底包（`vendor` / 底层固件 / DTB 基线）及 SDM660 Linux `4.19.325` 开源内核来源于酷安与 GitHub 开发者 **[LKDenchin](https://github.com/LKDenchin)** 与 **[LKGeek Team](https://github.com/LKGeek-Team)**（内核源码仓库：[LKDenchin/LKG_kernel_sdm660](https://github.com/LKDenchin/LKG_kernel_sdm660)）。

### 1. 来自原机 HyperOS 2（`Hyper.OS.2.0.120.ULKCNXM.zip`）
- **完整 `vendor` 分区（0 字节修改）**与 **`firmware-update/*` 底层固件**：包含全部 SDM660 高通闭源驱动与 HAL（HWC 2.1、Adreno 512 EGL/Vulkan/gralloc、`keymaster@3.0`、`MPSS.AT.3.1-00777-SDM660` 基带与 `ISecureElement@1.2`、OSS 相机、Wi-Fi、蓝牙、音频、传感器等）。
- **原机设备树 DTB & `boot.img` Header v0 骨架**：仅将 `fstab/system` 改为 `erofs,ro`，替换 Android 17 first-stage `/init` 并更新 `os_version` 为 `Android 17.0.0 / 2026-08`。

### 2. 来自原内核（LKGeek Linux `4.19.325`）
- **内核基线**：`4.19.325-LKGeek-perf`（OSS 相机 + MGLRU + 15W PM660 护电感限流 + KernelSU + 真内核级 **SUSFS 1.5.5**），云端构建工作流见 [`.github/workflows/build-lkgeek-4.19-erofs.yml`](.github/workflows/build-lkgeek-4.19-erofs.yml)。
- **核心移植补丁**：EROFS (`lz4hc` + xattr/security)、Android 17 BPF BTF Kinds 14–19 反向移植（[`tools/patch_kernel_419_a17_bpf.py`](tools/patch_kernel_419_a17_bpf.py)）、原生 `NFLOG`。

### 3. 来自供体 HyperOS 4（Redmi Note 11 `spes` `hos4.0.0.17.wpacnxm_a17_spes.zip`）
- 由 [`tools/build_wayne_spes_system.py`](tools/build_wayne_spes_system.py) 合并 `system_a` + `system_ext_a` + `product_a` 为单一 `2.94 GiB` EROFS `system.img`（`-zlz4hc,12`，裁剪 57 个非核心预装目录，保护 16 项关键路径），并内置以下核心修复：
  1. **80s 快速开机修复**：禁用 `init.rc` 中的 `odsign`，在 `plat_sepolicy.cil` 中放行 `init → odrefresh` 域转换，开启 8 核 `boot-dex2oat`，使 `boot.oat` 与 `system_server` 持久落盘；
  2. **原生 UICC OMAPI**：注入 `android.hardware.se.omapi.uicc.xml` 并在 `on post-fs` 挂载 [`config/wayne-vendor-manifest-omapi.xml`](config/wayne-vendor-manifest-omapi.xml)，启用 `ISecureElement@1.2`（`SIM1` / `SIM2`）；
  3. **日常流畅度与稳定性**：精简 `qcrilmsgtunnel`（消除 `com.android.phone` 14s 后台 ANR 循环）、禁用 `org.codeaurora.ims.ImsService`、拦截 `uiboost`、修正 60Hz SurfaceFlinger 管线、eMMC `none` 调度器、6GB LMKD 调优、默认 `0.5/0.5/0.5` 动画；
  4. **图形与框架适配**：`libsurfaceflinger.so` HWC 2.1 `CONFIG_GROUP` 修复、`libhyper_os_flutter.so` Impeller 空指针防崩、`libhwui.so` (32+64 位) `SkiaGL` 补丁、`wayne_bpfload` + `wayne_netd` + `libservice-connectivity_wayne.so` + `libmeminfo.so`、`wayne_lights_service`、关机充电软链 `/system/bin/chargeonlymode -> charger`。

---

## 二、快速刷入（`v1.9` TWRP 一体化完整卡刷包）

从 [Releases · `v1.9`](https://github.com/gaozhenyang56-blip/wayne-hyperos4/releases/tag/v1.9) 下载 3 个分卷及 `SHA256SUMS.txt` 后合并：

```powershell
# Windows CMD / PowerShell 合并并校验
cmd /c copy /b wayne-hyperos4-v1.9-twrp-full.zip.001+wayne-hyperos4-v1.9-twrp-full.zip.002+wayne-hyperos4-v1.9-twrp-full.zip.003 wayne-hyperos4-v1.9-twrp-full.zip
Get-FileHash -Algorithm SHA256 wayne-hyperos4-v1.9-twrp-full.zip
```

```bash
# Linux / macOS / 手机 Termux 合并并校验
cat wayne-hyperos4-v1.9-twrp-full.zip.* > wayne-hyperos4-v1.9-twrp-full.zip
sha256sum wayne-hyperos4-v1.9-twrp-full.zip
```

### TWRP 刷入步骤
1. 提前备份重要数据（建议在 TWRP 中顺手备份 `EFS` / `Boot`）。
2. 将合并好的 `wayne-hyperos4-v1.9-twrp-full.zip` 复制到手机存储，进入 TWRP 直接「安装 (Install)」刷入：
   - **从旧版 HyperOS 4 (v1.6–v1.8) 升级**：直接卡刷，**无需双清**；
   - **从 MIUI / HyperOS 2 / 类原生全新刷入**：刷入后在 TWRP 中「清除 → 格式化 Data 分区（输入 `yes`）」再重启。
3. **首次开机提示**：刷完后第一次开机需运行一次性 `odrefresh` 编译（第一屏会多停 1–2 分钟，总计约 2–3 分钟），此后每次正常重启约 **80 秒**。
4. （可选）在 KernelSU 管理器中刷入附带的 `wayne-hos4-autohide-ksu-module.zip` 启用完整隐藏环境与 WebUI。
5. （外置 eSIM 用户）如使用 5ber / eSTK / 9eSIM 等外置 eSIM 遇到每 17 秒基带重启，请参考 [v1.9 Release 说明](https://github.com/gaozhenyang56-blip/wayne-hyperos4/releases/tag/v1.9) 中的 **EFS `lpa_support` 永久修复步骤**（写入后重启/刷机永久生效）。

---

## 三、仓库核心目录

- `tools/build_wayne_spes_system.py`：合并 `spes` 分区、应用全部系统/OMAPI/开机加速补丁并生成 4.19 兼容 EROFS `system.img`
- `tools/build_wayne_v19_twrp_zip.py`：打包 `v1.9` TWRP 一体化完整卡刷包（固件 + vendor + system + boot）并生成 GitHub 2GB 分卷与 `SHA256SUMS.txt`
- `tools/build_wayne_autohide_module.py`：构建 `AutoHide v1.3` KernelSU 隐藏与 WebUI 模块
- `tools/build_wayne_spes_boot.py`：拼接 4.19 内核 + EROFS DTB + Android 17 ramdisk `init` 生成 `boot.img`
- `tools/patch_kernel_419_a17_bpf.py`：4.19 内核 BTF Kinds 14–19 反向移植与条件 `uname` 补丁脚本
- `config/`：裁剪清单（`spes-trim-manifest.json`）、OMAPI VINTF 清单（`wayne-vendor-manifest-omapi.xml`）、内核配置碎片与兼容矩阵
- `docs/`：移植技术文档与历史归档
