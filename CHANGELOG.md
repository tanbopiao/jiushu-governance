# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/), and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.22] - 2026-12-05

### Fixed
- 三处账本副本（Lite裁决内核 HashLedger、九枢载道 HistoryLedger、玄圭试点 XuanHengLedger）append 载荷浅引用入链：调用方追加后原地私改即令内存验链报篡改，且下一次追加把改写冲上盘，磁盘链哈希与实际内容永久错位（agent-eval-engine 0.4.2 同族）。三处统一深拷贝收口，复现 3/3→0/3；新增回归 3 例。

## [0.1] - 2026-11-26

### Added
- 九枢全链十件：载道（宪章与台账）、执闸（九枢绑闸）、羲和 L1 准入、真武 L2 监控、后土 L3 终审、女娲自愈、玄圭锁档、太阴验链、一期/二期运行件。
- 长任务模式：异步派发、断点续跑、进度可查。
- 社区标准件：CONTRIBUTING、CODE_OF_CONDUCT、SECURITY。
