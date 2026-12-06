# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/), and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.26] - 2026-12-07

### Fixed

- 账本载入层形状校验（constraint-runtime 0.8.11 载入层同族新形态）：0.1.21 损坏隔离只覆盖「JSON 解析失败」，合法 JSON 但非「条目对象数组」（`{}`、`null`、`42`、`["x"]`）照样放行进内存，HashLedger 初始化取 `len` 或首次 `append` 取 `[-1]["hash"]` 即 TypeError/AttributeError 裸崩（PoC 4/4 坐实，2 例 init 即崩、2 例首次入账即崩）。现载入后校验形状，不符按同款损坏隔离处理：带时戳备份留证、链从空起步、CHAIN_CORRUPT_ISOLATED 入链、status() 可读；隔离前重置内存态，防脏值致隔离入链二次裸崩。
- 复现 4/4 → 0/4；新增回归 2 例（4 形状 subTest ＋完好链零噪音对照），全量 97/97 全绿。

## [0.1.25] - 2026-12-06

### Fixed

- 装载裸崩同族漏修清零四处（「持久化文件装载先于信任根校验」条目漏修面，constraint-runtime 0.8.7 同族）：
  - L3 SnapshotStore.load：半截 JSON 裸崩 JSONDecodeError，现统一转 SnapshotCorruptError（逐字对齐 L2 0.1.20 口径）；
  - L1 RuleSet：rules.json 半截裸崩致准入闸永久起不来零留证，现响亮失败（ValueError）＋时戳备份留证，故意不回退默认规则防 fail-open（静默回退即以默认宽松规则顶替核定规则）；
  - memory_machine.read_events：事件册 JSONL 追加写末行截断即快照/重建/回放全挂且坏行永驻文件，现有效前缀照用、坏行起时戳隔离整个坏文件＋stderr 留痕，原路径由后续追加写重建新文件；
  - memory_machine 快照装载：load_snapshot 半截快照裸崩致 replay 基准路径挂死、指纹校验防线不可达，现转响亮失败（新增 MemoryArchiveError 带路径上下文）；latest_snapshot_before 遍历遇损坏文件跳过留证继续找更早快照（快照只是 replay 重放基点，更长事件重放重建语义仍正确，指纹校验防线不变）。
- 复现 4/4 → 0/4；新增回归 4 例，全量 selftest 95/95 全绿。

## [0.1.24] - 2026-12-06

### Fixed
- 快照双读时钟窗口重放破口：`take_snapshot` 的 `taken_at` 与快照读事件是两次独立的 `now_ts()`——`taken_at` 之后、事件读 `until` 之前落盘的事件既已计入快照状态，`replay` 却从 `since_ts=taken_at` 起重放，窗口内事件被二次施加：非幂等 kind（`_log`）重复累加，`replay` 指纹与 `current_state` 失合，「快照＋事件流可核验重建」闭环被破。现 `current_state` 接受显式 `until_ts`，快照读与 `taken_at` 共用同一时钟读数，快照恰含 `ts ≤ taken_at` 的事件、replay 段零重叠零遗漏。复现 3/3→0/3；新增回归 1 例（91/91 全绿）。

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
