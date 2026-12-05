# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/), and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.23] - 2026-12-05

### Fixed
- 账本 append 返回侧浅引用泄漏：0.1.22 只修了入参侧，HashLedger 与 XuanHengLedger 的 append 仍把刚入链的内部条目按引用返回，调用方原地私改返回值即毒化内存链，下一次追加把改写冲上盘，verify 报篡改且与真实攻击不可分辨（读出口浅引用族第六落点）。两处统一 deepcopy 快照出户，复现 4/4→0/4；新增回归 2 例。

## [0.1.22] - 2026-12-05

### Fixed
- 三处账本副本（Lite裁决内核 HashLedger、九枢载道 HistoryLedger、玄圭试点 XuanHengLedger）append 载荷浅引用入链：调用方追加后原地私改即令内存验链报篡改，且下一次追加把改写冲上盘，磁盘链哈希与实际内容永久错位（agent-eval-engine 0.4.2 同族）。三处统一深拷贝收口，复现 3/3→0/3；新增回归 3 例。

## [0.1] - 2026-11-26

### Added
- 九枢全链十件：载道（宪章与台账）、执闸（九枢绑闸）、羲和 L1 准入、真武 L2 监控、后土 L3 终审、女娲自愈、玄圭锁档、太阴验链、一期/二期运行件。
- 长任务模式：异步派发、断点续跑、进度可查。
- 社区标准件：CONTRIBUTING、CODE_OF_CONDUCT、SECURITY。
