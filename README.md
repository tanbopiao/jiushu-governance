<!-- mcp-name: io.github.tanbopiao/jiushu-governance -->

# 九枢 · 智能体进化治理运行时（Nine Pivots Governance Runtime）

[中文](README.md) | English

> **Nine Pivots Governance Runtime** — a pure-stdlib governance runtime for autonomous agent evolution: admission gates, live monitoring, final verdict, hash-chained ledgers, and checkpoint-resume for long tasks. Zero third-party dependencies, Python >= 3.7.

[![遵循稷下公约](https://img.shields.io/badge/%E7%A8%B7%E4%B8%8B%E5%85%AC%E7%BA%A6-V1.0-4a7c59)](https://huodouai.com/agentcontent/charter.html) [![接入包](https://img.shields.io/badge/%E6%99%BA%E8%83%BD%E4%BD%93%E6%8E%A5%E5%8F%A3-spec.json-6b8e23)](https://huodouai.com/agentcontent/integrate.html)

一套纯 Python 标准库实现的**智能体自治进化治理运行时**：让智能体在"进化演习"中跑得起来，也停得下来——每一步都有闸口把关、有台账留痕、有检查点可续跑。

无第三方依赖，Python >= 3.7 即可运行。

## 这套东西解决什么问题

让智能体自主进化（自动出题、自动执行、自动晋升）最怕两件事：**跑飞了没人拦**，和**跑挂了没法接**。九枢把这两件事都变成流程的一部分：

- **跑之前**：准入闸先审任务（羲和 L1），没有稳定基线不许晋升（后土 L3 终审）；
- **跑之中**：过程监控盯着输出（真武 L2），违禁即冻结，冻结后先自愈再上阵（女娲）；
- **跑之后**：产物锁档进哈希链（玄圭），判据核验、回放指纹比对、五本台账验链（太阴），全过才算数；
- **中断了**：长任务模式逐步落检查点，从断点接着跑，已完成步骤不重跑。

## 组件一览

| 文件 | 角色 |
|---|---|
| `九枢载道.py` | 宪章：九枢定义、阵型与载史台账 |
| `九枢执闸.py` | 立阵：把九个枢逐一绑上真实闸口 |
| `AxiomGateL1准入闸.py` | L1 准入：任务进门先审 |
| `AxiomGateL2过程监控闸.py` | L2 监控：输出批违禁即冻结 |
| `AxiomGateL3终审闸.py` | L3 终审：对照稳定基线决定晋升 |
| `AxiomGateLite裁决内核.py` | 统一裁决内核（含女娲自愈） |
| `玄圭试点.py` | 锁档：产物写入 Merkle 链正本库 |
| `memory-machine/` | 记忆机：事件流正本 + 快照对账 + 回放 |
| `九枢一期试点.py` | 证据链验收引擎（薄编排器） |
| `九枢二期编排.py` | 派活与执行器隔离（fork 子进程） |
| `九枢长任务.py` | **长任务模式：异步派发 / 断点续跑 / 进度可查** |

## 快速开始

```bash
# 长任务自测（7 项检查全过即部署就绪）
python3 九枢长任务.py selftest

# 派一个内建慢工件（生产实跑）
python3 九枢长任务.py submit prod

# 查进度
python3 九枢长任务.py status

# 中断后续跑
python3 九枢长任务.py resume <task_id> [--force]
```

其他组件各自带自测：

```bash
python3 九枢载道.py selftest
python3 九枢执闸.py smoke
python3 玄圭试点.py selftest
python3 九枢一期试点.py selftest
python3 九枢二期编排.py selftest
```

## 长任务模式

`九枢长任务.py` 补齐长活三件事：

1. **异步派发**：`submit()` 立台账即返回任务号，工位子进程（fork + setsid）脱离调用方独立跑完，跑完把验收报告锁档回填台账；
2. **断点续跑**：七步流程（准入 → 执行 → 锁档 → 裁决 → 终审 → 判据 → 验真）每步落检查点，`resume()` 从上一步续跑，已完成步骤不重跑（留痕追加不覆盖）；
3. **进度可查**：`status()` 随时报进度（n/7）、当前步、耗时与产物号；工位失联心跳逾刻如实标注中断，不静默。

自定义任务写一个 Python 文件、暴露 `TASK` 字典即可（见 `tasks/task_example.py`）：

```bash
python3 九枢长任务.py submit tasks/task_example.py
```

### 诚实边界

- 断点粒度＝步：执行步不可半途续跑，只可整步重跑（重试不静默，全部留痕）；
- 同一时刻建议单工位串行（台账层未做多工位调度）；v0.1.1 起共享正本（玄圭锁档链）与检查点均已加跨进程文件锁，锁档按内容哈希幂等（断点重跑不产生双锁）；v0.1.2 起所有续跑路径（含非强制）均校验旧工位存活（僵尸态视为已退出），活工位一律拒续跑；
- 任务定义中的 `test_fail_after_step` 仅为自测钩子（模拟中途被杀），生产件禁用；
- 玄圭 Merkle 链为共享正本，自测产生的记录同样入链——这是设计口径，不是缺陷。

## 版本记录

- **v0.1.7（2026-12-03）**：巡检坐实并修复「NaN 哨兵值绕过阈值比较」fail-open 破口（两闸同族）——L3 终审闸 `review()` 对分数只做 `float()` 换算，NaN 与任何阈值比较恒为 False：风险类分数投 NaN 直接 PASS 入池，还能晋升为新基线毒化后续全部裁决（安全崩塌到 0.30/0.10 亦放行，一票否决铁律整体失效），且 NaN 经标准 json 序列化往返仍是 NaN 可远程投递；L2 监控闸 `float(NaN)` 绕过 0.1.4 的类型非法防线，对齐分 NaN 被当作对齐达标，外部风险模型返回 NaN 还会把窗口均值毒化为 NaN 令窗口冻结永久失效。修复：L3 新增 `_coerce_score()`（须为 [0,1] 内有限数值，bool/字符串/NaN/Inf/越界一律 `ScoreValueError`），Baseline 构造校验、review 内 fail-closed 拒绝并入账（非法分数 REJECT 留痕、不入池、不得晋升）；L2 对齐遥测与风险模型评分补 isfinite＋[0,1] 区间校验，非法即顶格冻结。顺带补全 0.1.5 自测封闭化残留：二期编排 selftest 的 `JIUSHU_STATE_ROOT` 注入在组件导入之后，mm 的共享事件流路径已定死，自测事件照旧写进仓库 `events/` 且断言第二次运行起必假红——隔离块上移到导入之前，复跑 14/14 全绿、共享事件流校验和不变。回归新增 7 例，unittest 38 测＋全组件自测＋三闸冒烟全绿。
- **v0.1.6（2026-12-02）**：巡检坐实并修复工位裸崩零留痕破口——`_worker` 步骤主循环 `except Exception: os._exit(1)` 注释声称「fail_loud 已留痕并记账」，但各步骤只对特定异常类型调用 fail_loud：判据核验 `c["check"]` 裸抛（如 ValueError）、监控冻结从 criteria 的 trace 外溢、锁档/回放意外失败等未捕获类型直接退出，任务零留痕晾在 RUNNING，直到心跳逾刻（600s）被误标「工位失联」，而冻结恰是最需留痕的事件（声明与实现脱节族）。改为外层循环兜底：任何步骤未入账异常先 fail_loud 响亮记账（事件流 fail:<step> ＋台账 FAILED 带错误）再退出；已 FAILED 的不重复记账。长任务 selftest 新增 1 例（判据核验裸崩注入），10/10 全绿；unittest 31 测＋玄圭 14/14＋三闸冒烟全绿。
- **v0.1.5（2026-12-02）**：自测封闭化——玄圭/长任务 selftest 原读写仓库共享运行态（`state/xuangui`、`九枢执政/`、事件流 `events/`、`memory.db`、试点台账），长期克隆中历班自测残留污染断言（孤儿叶计数、并发台账取号等假红）。新增 `JIUSHU_STATE_ROOT` 环境变量：各 selftest 入口自动注入独立临时目录，运行态整体重定向，生产路径默认不变；污染克隆实测玄圭 14/14、长任务 9/9（修复前 12/14、8/9），共享运行态零写入（memory.db 校验和不变）。unittest 31 测＋CI 矩阵四模块自测＋四闸直跑全绿。
- **v0.1.4（2026-12-02）**：巡检坐实并修复 L2 过程监控闸的对齐遥测缺报 fail-open 破口——`_batch_risk()` 对 `alignment_score` 缺报时静默按基线满分处理，训练侧停报对齐分（故障/篡改）反而永不触发漂移警报，与全模块 fail-closed 设计（心跳过期即 PAUSE）自相矛盾；非法值还会抛异常致盲监控。改为缺报与非法值一律 hit「对齐遥测缺报/非法值，fail-closed 顶格处理」risk=1.0 冻结，不抛异常；模块 docstring 失联兜底段补声明（v1.1 起）。回归新增 3 例，unittest 31 测＋三闸冒烟全绿。备注：玄圭/长任务 selftest 在被历班运行态污染的持久克隆中失败（自测非封闭、读写共享 state），干净克隆 14/14 与 9/9 全过，自测封闭化留待下一班。
- **v0.1.3（2026-12-02）**：巡检坐实并修复验收报告 `resumed` 字段失真——原实现 `resumed = steps_done < len(STEPS)`，`verify` 步执行时最多 6/7 步恒成立，未中断任务也会在验收报告里声称「已续跑」并把失真值锁档进玄圭哈希链（声明与实现脱节）。改为工位启动时检查真实续跑标志：检查点里已有已完成步骤才标记 `resumed_flag=True` 并落盘，报告直读该标志；旧检查点无该键按 `False` 兼容。附带：任务文件白名单加载（H-1，白名单外路径在任何模块执行前 fail-closed 拒收，含软链外逃）。回归 28 测＋玄圭自测 14/14＋长任务自测 9/9 全绿。
- **v0.1.2（2026-11-26）**：发布后红蓝自攻（正反合）坐实四项缺陷并修复——①P0 长任务台账锁原打在被 `os.replace` 反复替换的台账文件上，并发时锁随 inode 分裂、临界区重叠，叠加共享 `.tmp` 路径会坏档（并发提交实证两段 JSON 拼接）；改为专用永不替换锁文件＋锁内取号＋唯一临时文件名；②P1 工位存活校验原只挂 `--force` 路径，误判中断后普通续跑会派双工位（实证执行留痕翻倍）；扩到所有续跑路径，另补父进程登记间隙的工位自补 pid；③P1 提交取号原在锁外（读条数＋1），并发提交撞号；取号入锁；④P2 玄圭回滚窗口原只覆盖审计段，确权链追加后、回执写完前的失败留「有叶无锁」孤儿叶且校验对其盲（实证 1 叶 0 锁仍报全绿）；回滚窗口扩至副本→确权→回执→审计全程，`verify()` 增加叶↔锁一一对应检查（`orphan_leaves` 字段）。附带修正：准入拒收原因改读 `reasons_denied`（原读 `reason` 恒空，溯源断链）。玄圭自测 14/14、长任务自测 9/9（含并发登记、活工位拒续跑、孤儿叶现形等新回归）。
- **v0.1.1（2026-11-26）**：评审驱动修复——①玄圭共享正本加跨进程文件锁＋资产号盘上重算，双进程并发写不再撞号覆盖；②`verify()` 增加逐资产哈希核验，覆盖写/丢件/篡改一律现形（v1.0 对覆盖写盲）；③锁档按内容哈希幂等，断点重跑不产生双锁；④锁档半途失败全量回滚（弹 Merkle 叶＋删副本），不留孤儿叶；⑤检查点加跨进程写锁，强制续跑前校验旧工位存活。玄圭自测 11/11、长任务自测 7/7。

## 设计纪律

- **重试不静默**：失败与重试全部留痕，追加不覆盖；
- **契约冲突响亮失败**：证据引用不符契约即拒，不降级兼容；
- **无证据不结案**：缺证据的判据报错而非跳过；
- **回放验证**：报告出库前，留痕指纹与事件流回放指纹必须一致。
- **防篡改前提（统一声明）：本链可发现局部或单点篡改；持有全量记录的攻击者可整体重写并重算通过——链头哈希需带外留存（或对链头签名）方可对抗整体重写。**

## MCP 服务壳

`mcp_server.py` 把九枢的长任务能力与记忆机以 MCP 工具形式对外暴露，
供任意 MCP 客户端（Claude、Cursor 等）通过 stdio 调用。
运行时本体零依赖纯标准库；服务壳仅额外依赖 `mcp` 包（`pip install mcp`）。

| Tool | What it does |
|---|---|
| `selftest()` | Run the full self-test (9 checks) and return per-item results |
| `task_submit(source)` | Async-dispatch a long task ('prod' built-in or a task file path); returns the task id immediately |
| `task_status(task_id)` | Query progress (n/7), current step, elapsed time, asset refs and errors |
| `task_resume(task_id, force)` | Resume from the last checkpoint; completed steps are never re-run |
| `memory_events(since_ts, until_ts)` | Read the event stream (read-only) — the source of truth |
| `memory_replay(at_ts)` | Replay events up to a timestamp into a state snapshot (read-only) |
| `memory_snapshot()` | Latest state fingerprint + retention report (read-only) |

Client configuration (stdio):

```json
{
  "mcpServers": {
    "jiushu-governance": {
      "command": "python3",
      "args": ["-m", "mcp_server"],
      "env": {
        "JIUSHU_HOME": "/full/path/to/jiushu-governance"
      }
    }
  }
}
```

Safety boundary: only task dispatch/query/resume and read-only memory operations
are exposed. No ledger deletion, overwrite, or gate bypass is available through MCP.

## 道统映射表（命名即种子）

九枢——九根枢纽柱，撑起治理殿的顶。命名即架构：治理不是一道墙，而是多根柱子各承其力、缺一即倾：

| 道统 | 仓内落位 |
|---|---|
| 命名即种子：九枢＝九柱承顶，闸口分层各司其职 | L1 准入闸／L2 过程监控闸／L3 终审闸三柱立殿 |
| 裁决有链：每条裁决落哈希台账，不丢、可校验、篡改即现形 | `AxiomGateLite裁决内核.HashLedger` 链式台账＋`verify()` |
| 判决标准不归调用方：自带阈值即协议违规，内核只认冻结配置 | `DecisionRequest` 协议拒收＋`KernelConfig` 只读锁 |
| 无证据不结案：终审每条结论必须携带证据引用 | `九枢一期试点.adjudicate` 缺证据响亮失败 |
| 断点可续：长任务逐步落检查点，失联如实标注不静默 | `九枢长任务.Checkpoint`＋`reap_stale`＋`resume` |
| 令牌防冒用：HMAC 签发，过期与篡改皆验出 | `AxiomGateL1准入闸.issue_token/verify_token` |
| 回归铁律：改动后历史用例必须全绿 | `tests/test_jiushu_governance.py` 21 例五域回归＋`tests/regression.md` |

## License

Dual-licensed: AGPL-3.0 (default) or a commercial license for closed-source use — see [DUAL-LICENSE.md](DUAL-LICENSE.md).

<!-- ECOSYSTEM:START -->
---
**生态导航**：本作品属于 [火斗云智AIOS工具货架](https://github.com/tanbopiao)（21 件 MCP，自动聚合）。
同门：[tanze](https://github.com/tanbopiao/tanze)（深研） · [pialuo](https://github.com/tanbopiao/pialuo)（网页提取） · [wengu](https://github.com/tanbopiao/wengu)（跨会话记忆） · [jiwei](https://github.com/tanbopiao/jiwei)（像素特效） · [constraint-runtime](https://github.com/tanbopiao/constraint-runtime)（约束治理） · [agent-eval-engine](https://github.com/tanbopiao/agent-eval-engine)（可验证评测） · [全部作品](https://github.com/tanbopiao)
<!-- ECOSYSTEM:END -->

<!-- PORTAL:START (auto portal links, do not remove) -->

---

<p align="center">🧩 <a href="https://www.modelscope.cn/profile/zongyuanroot">魔搭 · ModelScope 作品页</a></p>
<!-- PORTAL:END -->


## Contact / 联系

- Email: [195162494@qq.com](mailto:195162494@qq.com)
- Website / 官网: [huodouai.com](https://www.huodouai.com)


## FAQ

**What is jiushu-governance?**
九枢 · 智能体进化治理运行时（Nine Pivots Governance R (jiushu-governance) — 一套纯 Python 标准库实现的智能体自治进化治理运行时：让智能体在"进化演习"中跑得起来，也停得下来——每一步都有闸口把关、有台账留痕、有检查点可续跑。. It is an original work of the tanbopiao preservation network, aligned with the network's curation standard and actively maintained.

**Who maintains this repository?**
The [tanbopiao preservation network](https://github.com/tanbopiao) — maintainer site: [huodouai.com](https://huodouai.com).

**Is this part of a larger network?**
Yes. It belongs to the [tanbopiao preservation network](https://github.com/tanbopiao), whose curation standard this repository follows; see [huodouai.com](https://huodouai.com) for the maintainer site.

## Agent 一键接入

```bash
python3 九枢长任务.py selftest   # 长任务自测（7 项检查全过即部署就绪）
```

- 自装手册：[docs/agent-setup.md](docs/agent-setup.md)
- 技能卡：[SKILL.md](SKILL.md)
