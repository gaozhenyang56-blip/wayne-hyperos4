# 2026-12-17 接手核验记录

## 约束

手机刷写、启动及重启由用户手动执行；自动化仅采集只读日志、构建和向 `/sdcard/` 推送文件。保留 `product/app/Via`，不屏蔽 `/vendor/app/Via`，不把 `spes.xml` 复制为 `wayne.xml`。继续保留 LKDenchin 与 LKGeek Team 的来源致谢。代码同步 `main`；未通过实机验证的产物不替换正式 Release。

## P0：尚未取得 v1.7 对应 panic 栈

- TWRP 中只读备份了当前 Boot 分区。前 15,409,152 字节 SHA256 为 `4c4ad7f7c81109c002bc07de98569c9702249ffec308114d9b9a8cb56c9d7807`，与本地 v1.7 镜像匹配。
- 这次 TWRP 的 `/sys/fs/pstore` 已挂载，但为空；`/proc/last_kmsg` 不存在。只能确认当前读取不到记录，不能据此证明没有发生 panic。
- 本地旧 `work/spes/diag_hw/console-ramoops-0.txt` 对应 `4.19.325-Scarlet-X-v10.0`，栈为 `subsystem_ramdu / ramdump_read / __memcpy`；不能将其归属于这次 v1.7 故障。
- v1.7 CI 的 `kernel.config` 开启 `CONFIG_PSTORE=y`、`CONFIG_PSTORE_RAM=y`、`CONFIG_PSTORE_CONSOLE=y`。镜像内嵌 IKCONFIG 却标识为 Linux 4.19.152 且没有 PSTORE/KSU，与构建配置不符；不能单独依赖 `/proc/config.gz` 判断功能。
- 用户手动重启后确认再次进入 Fastboot。Windows 枚举到 `VID_18D1&PID_D00D`，但错误码 28（缺少驱动），Fastboot CLI 暂时无法访问。
- 后续从小米官方 Mi Unlock 下载页链接的工具包仅提取 USB 驱动，经核对硬件 ID 和微软有效目录签名后，通过 Windows `pnputil` 安装。Windows 事件 400/410 确认 `oem132.inf`、WinUSB 已配置并成功启动；随后手机未出现在当前 USB 枚举列表，等待用户更换接口/数据线。未运行解锁工具，也未发送 Fastboot 启动、重启或刷写命令。
- 在拿到本次对应栈之前，ReSukiSU 早期 panic 和 `selinux_state.ss` 解引用均为候选原因，尚未证实。未实施猜测性内核修复，也未替换 Release。

只读采集工具：

```powershell
python tools/collect_wayne_pstore.py --adb C:\Users\rockc\Documents\gemini\platform-tools\adb.exe
# 正常系统需要现有 root 权限时加 --su；TWRP 一般不需要。
```

工具优先归档完整 pstore，再读取特定 crash 文件、内核身份和 live 日志。使用 `exec-out` 保留 Windows 上的二进制内容，并单独记录远端退出状态；空目录、缺失文件、错误消息不会被报告为成功取得 crash。证据默认仅保存在本地 `work/spes/pstore_*`，不要提交原始设备日志。

## P1：补充对照信息

用户确认：同一外置 eSIM 在 HyperOS 2 下切换配置时会出现几次卡死重启，随后可稳定使用。卡槽 2 和普通实体 SIM 的结果尚未确认。`tftp_server` 访问 `mcfg.tmp` / `mbn_sw.dig` 的时间关系仅是线索，尚无 MPSS 断言可证明其为根因。

## P2：Cubic 与 ART 缓存构建修复

- 两份 LKGeek 配置 fragment 明确指定内置 Cubic、默认 `cubic`；两条 CI 均检查 olddefconfig 后的实际值。
- v1.7 既有 CI `kernel.config` 已经默认 Cubic，实际运行时报告 Pixie 的来源仍需从运行系统检查；切换拥塞控制尚未证明能根治 Wi-Fi order-8 分配失败。
- 系统构建脚本原有两条同路径 `elif child_rel == 'system/etc/init/hw/init.rc'`。前一分支始终命中，后一分支中的 ART 缓存补丁永远不会执行。已合并到唯一有效分支，在原有 odsign wait 绕过后、zygote 前写入 Cubic，执行 `odrefresh --compile` 并设置原计划的 verification success 属性。
- 已重新生成测试系统镜像，并检查实际 EROFS 中的 init.rc，确认这些指令在 `start zygote` 之前；保留 Via。测试镜像通过 `fsck.erofs --extract` 全文件解码校验，未刷入实机。

测试镜像 SHA256：`1c260ae8059fc42e1935146f468492c7eaee53d6d9735765e9bb1227f295e5d8`；3,154,354,176 字节，低于 3 GiB 上限。开机时长、网络错误是否消失仍待实机验证。

ReSukiSU 官方集成说明：<https://resukisu.org/guide/build.html>。上游当前说明 Non-GKI 的 SUSFS 需要手动回移；现有 v1.7 workflow 的 `susfs_verified: true` 并没有相应 symbol/config 断言，因此不能当作 SUSFS 已验收的依据。
