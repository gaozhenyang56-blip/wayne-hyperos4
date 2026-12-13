# 历史归档：小米 6X / wayne HyperOS 4 移植工程（旧 Mi8937 / RDP 离线实验路线）

> 本文件由原仓库根目录 `README.md` 归档而来，记录 2026-10 期间基于 Mi8937 社区供体与旧 RDP 路线的历史离线实验。  
> **最新基于 Redmi Note 11 `spes` HyperOS 4 (Android 17) + 原机 HyperOS 2 `vendor` + LKGeek 4.19.325 内核的真机开机移植说明，请参见仓库根目录 [README.md](../README.md) 与 [docs/WAYNE_HYPEROS4_PORT_GUIDE.md](WAYNE_HYPEROS4_PORT_GUIDE.md)。**

---

**历史交付：原版容量静态分区实验包 `offline-static-20261009` 已公开并保留。目标为国行小米 6X（wayne），不是小米 A2，保持原版静态分区。项目独立，与 Miku UI 无关；历史成果曾采用其第三方样本，来源如实保留，但不能代表用户系统或当前硬件基线。旧 `offline-20261006` 是 RDP 研究产物，不适用于当前设备。没有真机测试或已验证的启动结论。**

更新：2026-10-09（北京时间；[本轮操作记录](operations/2026-10-09.md)，[连接恢复与修复记录](operations/2026-10-08.md)）。

- 静态实验包 Release：[offline-static-20261009](https://github.com/gaozhenyang56-blip/wayne-hyperos4/releases/tag/offline-static-20261009)
- 旧 RDP 实验产物 Release：[offline-20261006](https://github.com/gaozhenyang56-blip/wayne-hyperos4/releases/tag/offline-20261006)
- 静态构建任务：[Actions Run 37817225905](https://github.com/gaozhenyang56-blip/wayne-hyperos4/actions/runs/37817225905)
- 6.x 内核探索记录：[docs/kernel-6.6-experiment.md](kernel-6.6-experiment.md)、[docs/gpu-allocator-stage.md](gpu-allocator-stage.md)、[docs/allocator-implementation.md](allocator-implementation.md)
