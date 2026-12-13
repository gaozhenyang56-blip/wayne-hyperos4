# 小米 6X (`wayne`) 移植 HyperOS 4 (Android 17) 完整构建教程与排障实录

本文档按**从零构建到真机跑通 `sys.boot_completed=1`** 的真实顺序，完整记录如何一步一步做出适用于国行小米 6X（`wayne`，Snapdragon 660，原厂静态 Non-A/B 分区）的 HyperOS 4（Android 17 / SDK 37）刷机包，以及真机调试过程中遇到的**每一个核心报错、根因分析与精准修复方法**。

> **上游鸣谢**  
> 本移植所沿用的原机 HyperOS 2 底包（`vendor` / DTB / `boot` 基线）以及 SDM660 Linux `4.19.325` 原内核来源于酷安与 GitHub 开发者 **[LKDenchin](https://github.com/LKDenchin)** 与 **[LKGeek Team](https://github.com/LKGeek-Team)**（内核源码：[LKDenchin/LKG_kernel_sdm660](https://github.com/LKDenchin/LKG_kernel_sdm660)）。  
> Android 17 / HyperOS 4 系统供体来自 Redmi Note 11 (`spes`) `hos4.0.0.17.wpacnxm_a17_spes.zip`。

---

## 一、整体架构与分区规划

国行小米 6X 原厂为静态 Non-A/B 分区：
- `boot`：≤ 64 MiB（Android Boot Image Header v0，页大小 4096）
- `system`：≤ 3 GiB（`3,221,225,472` 字节，改用 Linux 4.19 兼容 EROFS `lz4hc,12`）
- `vendor`：≤ 2 GiB（**100% 沿用原机 HyperOS 2 ext4 分区，0 字节修改**）
- `userdata`：保留原机未加密 `/data`（刷机不格式化）

### 为什么能把 4.71 GB 的 `spes` 三分区塞进 3 GiB？
1. 通过 `config/spes-trim-manifest.json` 裁剪 47 个可移除预装目录（第三方推广、可下载组件等），并强制校验 16 项关键系统路径完整保留；
2. 将 `system_a.img` + `system_ext_a.img` + `product_a.img` 合并为单个目录树（保留完整 UID/GID、mode、软链接与 `security.selinux` xattr）；
3. 用 `mkfs.erofs -zlz4hc,12`（传统 4.19 兼容格式）压缩，最终输出 **2.95 GiB**（距 3 GiB 上限还有 **55.64 MiB** 余量）。

---

## 二、前置安全备份（强烈建议）

刷机前在 TWRP 中完成三项备份并拉回电脑校验 SHA256：
1. **TWRP 整分区备份**：`boot`、`system_image`、`vendor`；
2. **基带 / EFS / `persist` 底层备份**：`modemst1`、`modemst2`、`fsg`、`fsc`、`persist`；
3. **升级前 `/data` 核心状态备份**：`/data/system*`、`/data/misc/keystore`，并给 `/data/adb/modules/*` 全部加上 `disable` 标记防止旧 Root 模块干扰首启。

---

## 三、一步一步构建刷机包

### 步骤 1：云端编译 Linux 4.19.325 EROFS + BTF 14–19 内核
- 工作流：[`.github/workflows/build-lkgeek-4.19-erofs.yml`](../.github/workflows/build-lkgeek-4.19-erofs.yml)
- 核心配置碎片：[`config/kernel-4.19-lkgeek-erofs.fragment`](../config/kernel-4.19-lkgeek-erofs.fragment)（开启 `CONFIG_EROFS_FS=y`、`CONFIG_EROFS_FS_ZIP=y`、`CONFIG_EROFS_FS_XATTR=y`、`CONFIG_EROFS_FS_POSIX_ACL=y`、`CONFIG_EROFS_FS_SECURITY=y`）
- 内核源码补丁：[`tools/patch_kernel_419_a17_bpf.py`](../tools/patch_kernel_419_a17_bpf.py)
  - 扩展 `BTF_INFO_KIND` 掩码至 5-bit（`0x1f`），反向移植 BTF Kinds 14–19（`VAR`、`DATASEC`、`FLOAT`、`DECL_TAG`、`TYPE_TAG`、`ENUM64`）；
  - 加入按进程名条件 `uname` 兼容与 Bring-up 临时 `force_selinux_permissive` 选项。
- 云端构建产物：`Image.gz-dtb`（实测已通过 Run `49042979386`）。

### 步骤 2：构建 `boot.img`
使用 [`tools/build_wayne_spes_boot.py`](../tools/build_wayne_spes_boot.py)：
1. 以原机 HyperOS 2 `boot.img` 的 Header v0 参数与 ramdisk 骨架为基底；
2. 替换内核为步骤 1 编译的 `Image.gz-dtb`；
3. 自动修补内核尾部拼接的 `wayne` DTB：将 `/firmware/android/fstab/system` 的 `fsmgr_flags`/`type` 从 `ext4` 改为 `erofs` + `ro`（`vendor` 维持 `ext4`）；
4. 将 ramdisk `/init` 替换为 Android 17 `spes` 的 first-stage init；
5. 将 `boot.img` Header 偏移 `0x2c`（44 字节处）的 `os_version` 修改为 **`0x220001a8`**（Android 17.0.0 / 安全补丁 2026-08），与 `system/build.prop` 严格一致。

### 步骤 3：构建合并 EROFS `system.img`
准备 `work/spes/{system_a.img, system_ext_a.img, product_a.img}` 及提取自 `com.android.tethering.capex` 的修补组件后，执行：
```powershell
python tools/build_wayne_spes_system.py `
  --spes-dir work/spes `
  --output artifacts/experimental/spes-v1/system.img
```
脚本会自动完成：三分区流式合并 → 47 个目录裁剪 → 16 项关键路径保护检查 → 全部二进制/属性/rc 精准补丁 → 调用 `mkfs.erofs --tar=f -zlz4hc,12` 生成 2.95 GiB `system.img` 并输出 JSON 构建报告与 SHA256。

---

## 四、真机排障全记录（问题现象 → 根因 → 精准解法）

### 问题 1：开机 0.91 秒第一屏立刻重启
- **现象**：首次重打包新内核后，开机不到 1 秒即重启。
- **根因**：直接替换了 `Image.gz-dtb` 但遗漏了对新内核尾部 DTB 的 `ext4 → erofs` 修补，first-stage init 试图按 `ext4` 挂载 EROFS 分区失败。
- **解决**：统一通过 `build_wayne_spes_boot.py` 的 `patch_dtb_system_fstab_to_erofs` 修补 DTB，立即通过 first-stage mount。

### 问题 2：Android 17 BPF 对象在 4.19 内核上 BTF 校验失败
- **现象**：`netbpfload` 加载 `offload.o` 时内核拒绝 BTF，报错无法创建 BTF Map。
- **根因**：现代 Clang 编译的 Android 17 BPF 对象包含 Linux 5.x/6.x 才引入的 BTF Kinds 14–19（`VAR`..`ENUM64`），且 4.19 原生 `BTF_INFO_KIND` 仅 4-bit（`0x0f`）。
- **解决**：在 [`tools/patch_kernel_419_a17_bpf.py`](../tools/patch_kernel_419_a17_bpf.py) 中把 `BTF_INFO_KIND` 拓宽为 5-bit（`0x1f`）并补全 Kinds 14–19 的类型长度与校验放行，`offload.o` 全部 9 个 BTF Map 原生创建成功。

### 问题 3：伪装 `5.10.226` 反而导致 `netbpfload` / `netd` 找不到 5.10 BPF Helper
- **现象**：把内核版本号伪装成 `5.10.226` 后，`netbpfload` 试图加载 `$5_10` 变体 BPF 程序（调用 4.19 没有的 helper `107/125/131/132/133`），且 `netd` 强求 5.10 独有的 `prog_netd_cgroupsockrelease_inet_release`。
- **根因**：Android 17 的 `offload.o`/`netd.o`/`clatd.o` **依然保留了原生 `$4_19_t`/`$4_14`/`$4_9` BPF 程序**！只有看到真实 `4.19.325` 时才会选用它们。
- **解决**：
  - 从 `com.android.tethering.capex` 提取 `netbpfload` 另存为 `/system/bin/wayne_bpfload`（进程名非 `netbpfload`，因此读到真实 `4.19.325`），仅修补 5 处分支指令（跳过 25Q2/25Q4/26Q4 版本硬中止、`st_dev` 检查及 `max_api` 上限）；
  - 提取 `libnetd_updatable.so` 另存为 `/system/lib64/libnetd_updatablw.so`（同 20 字节 SONAME），跳过 `< 5.4.0` 硬中止；
  - 生成 `/system/bin/wayne_netd`（改 `DT_NEEDED` 指向 `libnetd_updatablw.so`）。
  - **结果**：真实 4.19 内核原生加载全部 **48 个 BPF 程序/Map** 及 `mainline_done`，`wayne_netd` 稳定运行！

### 问题 4：`netd` `StrictController` 报 `NFLOG revision 0 not supported`
- **现象**：`wayne_netd` 初始化防火墙规则时 `iptables` 报内核不支持 `NFLOG`。
- **根因**：当前 4.19 内核配置未启用 `CONFIG_NETFILTER_XT_TARGET_NFLOG`。
- **解决**：Bring-up 阶段在 `wayne_netd` 中临时将 `-A %s -j NFLOG --nflog-group 0` 替换为等长注释 `# %s ...`；正式版内核配置碎片将直接开启 `CONFIG_NETFILTER_XT_TARGET_NFLOG=y` + `CONFIG_NETFILTER_NETLINK_LOG=y`。

### 问题 5：`keymaster-3-0` 报 `resp->status: -38 (KM_ERROR_INVALID_ARGUMENT)`
- **现象**：`android.hardware.keymaster@3.0-service-qti` 启动失败，阻塞 `keystore2` 与 `earlyBootEnded`。
- **根因**：原机 `boot.img` Header 偏移 `0x2c` 的 `os_version` 仍是旧版 `0x1a000167`（Android 13 / 2022-07），与 `system/build.prop` 中的 `Android 17 / 2026-08-01` 不一致，高通 TZ `keymaster64 TA` 的 `configure()` 直接拒签。
- **解决**：将 `boot.img` Header `os_version` 精准改为 `0x220001a8`（Android 17.0.0 / 2026-08），`keymaster-3-0` 与 `keystore2` **零报错原生运行**。

### 问题 6：`SurfaceFlinger` 报 `No matching frame rate modes` 崩溃
- **现象**：开机无动画，`SurfaceFlinger` 循环崩溃。
- **根因**：`wayne` 的老 HWC 2.1 对 Android 17（HWC 2.4）新增的 `Attribute::CONFIG_GROUP` 查询返回 `BAD_CONFIG (1)`，`HWComposer::getAttribute` 将其转成 `-1`，导致刷新率选择器过滤掉所有显示模式。
- **解决**：对 `system_ext/lib64/libsurfaceflinger.so` 的 `HWComposer::getAttribute`（va `0x398c58`）做 **4 字节精准补丁**（`movn w0, #0` → `movz w0, #0`，缺省返回组 `0`）。同时清理 `product/etc/build.prop` 中 `spes` 的 90Hz/120Hz 配置。**结果**：`SurfaceFlinger` 0 报错运行，**动态小米与 HyperOS 4 开机动画成功点亮！**

### 问题 7：小米 `hypsys_system` (`BootMonitor`) 触发自动回滚进 Recovery
- **现象**：调试阶段连续启动超时 5 次后，开机 20.6 秒被 `BootMonitor` 强行执行 `sys.powerctl=reboot,recovery`。
- **解决**：Bring-up 期间在 `hypsys_system.rc` 临时禁用，每次测试前清理 `/cache/mqsas/*`（正式版恢复原版）。

### 问题 8：`AdvancedProtectionService` 崩溃导致 `system_server` 重启
- **现象**：`system_server` 走到 `startOtherServices` 95% 处抛出 `IllegalArgumentException: Invalid feature flag: android.security.aapm_feature_disable_insecure_wifi_autojoin`，全部 Aconfig 包返回 `ERROR_PACKAGE_NOT_FOUND`。
- **根因**：`wayne` 没有独立物理 `/metadata` 分区，根目录下的 `/metadata` 位于只读 EROFS 上，`aconfigd` 无法创建 `/metadata/aconfig/*`。
- **解决**：在 `system/etc/init/aconfigd.rc` 的 `on early-init` 最前插入 `mount tmpfs tmpfs /metadata mode=0755,uid=0,gid=0` 与 `restorecon /metadata`。**结果**：`/metadata/aconfig/{boot,flags}` 正常生成，彻底通过。

### 问题 9：`ConnectivityService` 依赖 Linux 5.8+ BPF Ringbuf 触发 `SIGABRT`
- **现象**：`system_server` 走到 `StartConnectivityService` 时，`LocalNetEventHandler::GetRingbuf()` 打开 `/sys/fs/bpf/netd_shared/map_netd_local_net_note_op_ringbuf` 失败并调用 `abort()`。
- **根因**：`BPF_MAP_TYPE_RINGBUF` 是 Linux 5.8 引入的特性，4.19 内核不存在；且该库位于已签名的 `com.android.tethering.capex` 内。
- **解决**：不重签原版 APEX，提取并修补 `/system/lib64/libservice-connectivity_wayne.so`：
  - 将 `nativeGetLocalNetAccessRingbufFd`（`0xdfdc..0xdfec`）5 条指令改为调用 `eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK)` 返回合法静默 FD（0 事件、0 CPU 占用）；
  - 将同库另一个 5.8 Ringbuf 入口 `LoopbackEventHandler::Start`（`0x120fc`）与 `Stop`（`0x12380`）安全跳过；
  - 在 `post-fs-data` 阶段用 `mount -o bind` 挂载到 `/apex/com.android.tethering/lib64/libservice-connectivity.so`。
  - **结果**：`ConnectivityService` 100% 通关！

### 问题 10：`libmeminfo.so` 读取 GPU BPF Map 触发 `BpfMapRO::abortOnMismatch`
- **现象**：`com.android.systemui`、`com.android.phone`、`com.miui.home` 均已拉起，但 `ActivityManager` 后台调用 `ReadProcessGpuUsageKb` 时因 4.19 无 `gpu_mem` BPF Map 触发 `abort()` 杀掉 `system_server`。
- **解决**：在 `tools/build_wayne_spes_system.py` 中将 `/system/lib64/libmeminfo.so` 的 3 个 GPU BPF 函数（`ReadPerProcessGpuMem` `0x015194`、`ReadProcessGpuUsageKb` `0x015d18`、`ReadGpuTotalUsageKb` `0x015f88`）补丁为 `mov w0, #0; ret`（返回 `false` 跳过统计）。
- **结果**：**真机首次完整跑通 `sys.boot_completed=1`！**

### 问题 11（已解决）：`SystemUI` 在 Adreno 512 上强走 Vulkan 导致 0 帧黑屏 + HWC 2.1 合成器问题
- **现象**：`sys.boot_completed=1` 后 `dumpsys gfxinfo com.android.systemui` 显示 `Pipeline=Skia (Vulkan)`、`Total frames rendered: 0`，日志报 `HWUI: SkSurfaces::WrapAndroidHardwareBuffer failed` / `VulkanSurface::dequeueNativeBuffer called with an invalid surface!`，同时 `SurfaceFlinger` 报 `trackPendingFrame: Invalid present fence`。
- **根因**：
  1. 骁龙 660 的老 Adreno 512 Vulkan 1.0 驱动缺少 Android 17 HWUI 所需的 `AHardwareBuffer` 扩展；
  2. `libhwui.so` 中的 `Properties::overrideRenderPipelineType`（`0x977998`）会无视 `debug.hwui.renderer=skiagl`，在 `ro.hwui.use_vulkan` 未显式为 `false` 时强行把 `sRenderPipelineType` 覆写为 `SkiaVulkan (1)`；
  3. HWC 2.1 叠加层与小米 `ScreenFadeAnim` / 硬件模糊不兼容。
- **解决**：
  - 保留 `/vendor/lib64/hw/vulkan.adreno.so` 不动（保证 Flutter 与游戏兼容），改为在 `/system/lib64/libhwui.so` 中做精准 3 指令补丁：`0x5e1614` 返回 `std::optional<bool>(false)`（`0x100`），`0x977998` 改为 `ret`，彻底让 HWUI 走 **Adreno 512 硬件 OpenGL ES 3.2 (`SkiaGL`)**；
  - 开启 `debug.sf.vsync_reactor_ignore_present_fences=1`、`debug.sf.latch_unsignaled=1`、关闭 `hwblur`/`fade.screen`/`use_color_management`，并在 `boot_completed=1` 时调用 `service call SurfaceFlinger 1008 i32 1` 强制 GPU 合成。
- **结果**：`com.android.systemui` 立刻切为 `Pipeline=Skia (OpenGL)`、`Total frames rendered: 37`，实时截屏成功渲染出清晰 1080×2160 HyperOS 4 锁屏与「设置 / 关于手机」！

### 问题 12（已解决）：物理 LCD 背光始终为 `0`（屏幕液晶已出图但背光不亮）
- **现象**：锁屏和设置界面已在 `screencap` 中清晰显示，`PhotonicModulator` 也已下发 `mActualBacklight=0.305`，但 `/sys/class/leds/lcd-backlight/brightness` 始终为 `0`。
- **根因**：
  1. `dumpsys display` 抓到 `LightImpl{mId=0, mLastColor=116}`——`spes` HyperOS 4 的 `LightsManagerImpl.brightnessToColor()` 按 `DeviceFeature.BACKLIGHT_BIT` 发出高位 **`alpha = 0x00`** 的原始亮度整数（如 `0x00000074` = `116`）；
  2. `wayne` 原机 `vendor` 的 `/vendor/bin/hw/android.hardware.lights-service.xiaomi_sdm660` 在偏移 `0x03b14` 检查 `alpha != 0xFF` 后，把 `R/G/B` 全部乘以 `alpha (0)`，导致**任何亮度乘以 0 都变成 `0`**！
- **解决**：
  - 对 33 KB 的 `wayne_lights_service` 在 `0x03b14..0x03b20` 做 4 指令精准补丁：当 `w12 (alpha) == 0` 时保留 `w0 = 0x30` 并直接跳转 `0x03b64`，将 `w9 (0..255)` 按 `brightness * 4095 / 255` 线性映射输出至 `/sys/class/leds/lcd-backlight/brightness`；
  - 在 `tools/build_wayne_spes_system.py` 中为 `/system/bin/wayne_lights_service` 设置与 `vendor_file_contexts` 完全一致的 SELinux 标签 **`u:object_r:hal_light_default_exec:s0`**（注意：若误用 `system_file` 会被 `init` 拒绝拉起导致看门狗重启），并在 `post-fs` 阶段无损 `mount -o bind` + `restart vendor.light`。
- **结果**：物理 LCD 背光立刻点亮（实测 `578 / 4095`），亮度调节恢复正常，真机清晰显示中文「设置 / 我的设备 / Android 17」！

### 问题 13（已解决）：HyperOS 4 Flutter 桌面（`com.miui.home`）返回桌面闪退循环加载
- **现象**：设置和锁屏完全正常，但返回桌面时 `com.miui.home` 闪退回设置，崩溃栈位于 `/vendor/lib64/hw/vulkan.adreno.so (vkEndCommandBuffer)` 或 `Impeller (OpenGLES)` 的 `SaveLayerBackdropOp`。
- **根因**：HyperOS 4 桌面内置的 Flutter 引擎（`libhyper_os_flutter.so`）在绘制实时高斯模糊背景（`SaveLayerBackdropOp`）时触发 Adreno 512 驱动异常。
- **解决**：设置 **`persist.sys.background_blur_supported=false`**（关闭不兼容的实时桌面高斯模糊），并固化至 `system/build.prop`。
- **结果**：**`com.miui.home` 桌面瞬间稳定点亮（0 崩溃）**，HyperOS 4 光环壁纸、实时天气小部件、全部原机应用图标与文件夹完整呈现！

### 问题 14（已解决）：插外置 eSIM 卡触发基带 SSR 时整机内核 Panic 死机重启
- **现象**：插入外置 eSIM 实体卡后，`modem` 触发一次子系统复位（`Fatal error on the modem`），随后手机直接卡死并反复内核 Panic 重启（`sys.boot.reason = kernel_panic,fatal_exception`）。
- **根因**：从 `/sys/fs/pstore/console-ramoops-0` 抓到完整崩溃栈：`subsys0 (modem)` 本身配置为 `restart_level=RELATED`（正常应仅热重启基带而不重启手机），但系统开启了 `persist.vendor.ssr.enable_ramdumps=1` 并运行了高通调试进程 `vendor.ss_ramdump`（`/vendor/bin/subsystem_ramdump`）。基带复位时该进程读取 `/dev/ramdump_modem`，在内核 `ramdump_read+0x390/0x640 -> __memcpy+0x124/0x240` 中对未对齐的 `ioremap` 设备内存地址 `0xffffff8012b00015` 触发 **ARM64 对齐异常（`ESR=0x96000021`）**，导致 `Kernel panic - not syncing: Fatal exception` 整机重启！
- **解决**：在 `tools/build_wayne_spes_system.py` 中写入 `persist.vendor.ssr.enable_ramdumps=0`，并在 `wayne_bringup_log.rc` 的 `post-fs-data` 及 `on property:init.svc.vendor.ss_ramdump=running` 中强制 `stop vendor.ss_ramdump`，彻底杜绝基带 SSR 引发整机内核 Panic。

### 问题 15（已解决）：相机无法连接（`Number of camera devices: 0`）
- **现象**：`cameraserver` 与 32 位 `vendor.camera-provider-2-4` 正常运行，内核 `v4l-subdev0..20`（`ISPIF / VFE / CPP / SENSOR_INIT`）均存在且权限为 `system:camera`，但 `mm-camera` 报 `sensor_init_probe: opening: `、`no ispif/isp subdev found!!!`、`no cpp device found`，最终 `QCamera2Factory: 0 camera devices detected!`。
- **根因**：反汇编 `/vendor/lib/libmmcamera2_mct.so` 的 `mct_util_match_subdev_type`（文件偏移 `0x1e1e4`，22 字节 Thumb-2）以及 `libmmcamera2_iface_modules.so` 调用点后发现：
  - `wayne` 原机 `vendor` 相机库按 Linux 4.4 格式传入 `expected_type = 0x10f00 | group_id`（如 `0x10f02` ISPIF、`0x10f03` VFE、`0x10f09` CPP、`0x10f0e` SENSOR_INIT）并与 `entity.type` 精确相等比较；
  - 而 LKGeek 4.19 内核返回的是 Linux 4.19 标准格式：`entity.type = 0x20000`（`MEDIA_ENT_F_V4L2_SUBDEV_UNKNOWN`），子设备类型放在独立的 `entity.group_id`（`2/3/9/14`）中，导致所有子设备匹配恒返回 `0`！
- **解决**：
  - 将 `mct_util_match_subdev_type` 原地替换为精准 22 字节 Thumb-2 指令：当 `entity.type == 0x20000`（`lsrs r2, r1, #17` 非零）时比较 `entity.group_id == (expected_type & 0xFF)`，其余情况（如 `video0` `0x10001`）保持 `entity.type == expected_type`；
  - 打包为 `/system/lib/libmmcamera2_mct_wayne.so`（SELinux 标签 `u:object_r:vendor_file:s0`），在 `post-fs` 阶段无损 `mount -o bind` 至 `/vendor/lib/libmmcamera2_mct.so` 并 `restart vendor.camera-provider-2-4`（不改动原机 `/vendor` 分区）。

---

## 五、正式版路线图

- **已同步改进**：在 `config/spes-trim-manifest.json` 恢复 `product/app/LatinImeGoogle`（Gboard 输入法），避免首次开机无输入法可用。
- **正式版路线图**：
  1. 真机实测相机（前后摄预览/拍照/录像）、外置 eSIM/实体 SIM、蓝牙、指纹、声音与快充；
  2. 收集完整运行态 `avc: denied` 日志，编写零 `neverallow` 违规的最小 SELinux 规则；
  3. 恢复 100% 原版 `init.rc` 与 `hypsys_system.rc`，移除临时诊断脚本；
  4. 使用 `.github/workflows/build-lkgeek-4.19-erofs-resukisu.yml` 构建最终正式版内核（`SELinux Enforcing` + `CONFIG_NETFILTER_XT_TARGET_NFLOG=y` + `rsuntk-KernelSU` + `SUSFS v2.1.0`），目标通过 Momo 4.4.1 环境检测。
