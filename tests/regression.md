# 九枢回归铁律

## 铁律

1. **改动后必须全绿**：任何提交前，`python3 -m unittest discover -s tests -t .` 必须全绿（干净 venv 纯标准库可跑，不依赖 mcp）。
2. **红例不掩盖**：发现红例先修根因，不允许跳过、删除或放宽断言来换绿。
3. **破口即用例**：每次自攻坐实的破口（竞态、越权、契约缺口），必须沉淀为回归用例再收口。
4. **环境受限不算红**：fork 并发等沙箱受限路径不在本套件内，由内嵌 selftest（九枢长任务 `_selftest`）在具备条件的环境覆盖。

## 历史记录

| 日期 | 事件 | 用例 |
|---|---|---|
| 2026-12-04 | v0.1.17：同仓持久化文件装载防线逐口核对（0.1.16 台账 _quarantine 同族漏修）——① 检查点文件本身损坏（半截 JSON/磁盘截断）时 Checkpoint 裸 json.load 裸崩 JSONDecodeError，resume 在父进程入口裸崩零留痕（0.1.9 信任根校验在装载成功之后，装载本身无防线），补装载期 try/except 统一转 CheckpointCorruptError 响亮拒绝；② 台账条目级形状闸只验 task_id，缺 submitted_at 的畸形条目（合法 JSON、过闸）让 status 口裸崩 KeyError（status/reap_stale/resume 直下标 submitted_at/name/status），条目级闸补齐读路径直下标字段，畸形剔除留痕口径与 0.1.16 一致；③ _worker 兜底留痕路径 ledger.get(task_id)[0] 在台账降级为空后 IndexError 被本层 except 吞掉、fail_loud 不可达、任务晾 RUNNING（兜底注释当已留痕同族），改空列表安全守卫，无在案 FAILED 记录一律尝试留痕（复现 repro_jiushu_1843 修复前 4/4 HIT、修复后 0/4）；unittest 66 测（历史 4 例夹具随条目契约补齐字段）＋长任务 selftest 10/10 全绿 | 持久化装载防线回归 4 例 |
| 2026-12-04 | v0.1.16：长任务台账裸 JSON 无损坏处理＋无形状校验——JobLedger._load 直接 json.load，台账损坏（0.1.2 PoC poc_d 两段拼接废 JSON 同款）时 status/submit/resume 全链 JSONDecodeError 裸崩零恢复路径，顶层非 dict、jobs 缺失、条目畸形（字符串混入）同样裸崩或混账（0.1.9 检查点信任根同族未修面：同仓同类持久化文件只修了检查点），工位 update 旧号 KeyError 伪装正常；补 _quarantine 留证降级（损坏件改名 .corrupt-<uuid8> 独立留证后按空台账降级，load_error 属性留痕，不裸崩不静默清空）＋顶层形状闸（须 dict 且含 jobs 列表）＋条目级形状闸（须 dict 且 task_id 为字符串，畸形剔除计数留痕），工位随后 update 旧号 KeyError 响亮失败不伪装正常（复现 repro_jiushu_1443 修复前 3/3 HIT、修复后 0/3）；unittest 62 测＋全组件自测全绿 | 长任务台账回归 1 例 |
| 2026-12-04 | v0.1.15：判据结论与验收裁决脱钩（fail-open）——一期 `run_task`、二期 `run_governed_task`、长任务七步链三处验收报告 verdict 恒为 "ACCEPTED"，`adjudicate` 收集的判据结论（PASS/FAIL）从不回灌终审裁决：判据全 FAIL 照样出 ACCEPTED 报告；二期与长任务晋升先于判据核验（九天玄女/后土晋升先执行、判据块后置）；check 返回 (None, None)（未评估）静默入结论清单。补结论契约（须 PASS/FAIL 二值，未评估/异型结论 ContractViolationError，FAIL 缺证据仍 MissingEvidenceError）＋`criteria_failed` 统一回灌口径＋二期/长任务 criteria 步前移到晋升与 release 之前（复现 repro_jiushu_1043 修复前 6/6 HIT、修复后 0/4）；unittest 61 测＋全组件冒烟＋E2E 全绿 | 判据结论回灌终审回归 4 例 |
| 2026-12-04 | v0.1.14：L2 采样输出遥测类型混淆（`for out in batch.get("sampled_outputs") or []` 不核类型——字符串被逐字迭代成单字，多字违禁模式永不命中单字，违禁内容静默溜过规则过滤判 NORMAL，与 agent-eval-engine 0.3.3 markers/keywords 列表参数逐字迭代退化同族；列表混入非字符串元素时 `pat in out` 对不可迭代类型 TypeError 裸崩，监控被打崩而非 fail-closed；缺报采样被 `or []` 当「无违禁内容」——与 0.1.4 对齐遥测缺报 fail-closed 同族未修面），补采样输出契约：须为字符串列表，缺报/字符串/非字符串元素一律 fail-closed 顶格冻结入账留痕，显式空列表＝本批无采样不受影响（复现 repro_jiushu_0643 修复前 2/2 HIT）；unittest 57 测＋全组件冒烟全绿，复现脚本修复后 0/2 | 采样输出契约回归 5 例 |
| 2026-12-04 | v0.1.13：断点续跑信任无完整性校验的检查点（Checkpoint 落盘为裸 JSON，无 integrity 指纹、无形状校验——同仓 L2/L3 快照均有 integrity 校验，检查点这个断点续跑信任根漏掉；伪造检查点注入 execute/lock/adjudicate/release/criteria 六步后 resume，_worker 对 ckpt.has(step) 无条件信任，六步全跳直接 verify，用伪造数据产出 ACCEPTED 验收报告并锁档进玄圭哈希链，执行步与终审从未发生，复现 repro_jiushu_0343 修复前 2/2 HIT），检查点落盘补完整性指纹（规范化 SHA256，save 时写入、load 时校验），缺指纹（旧格式/被剥离）与指纹失合（篡改/损坏）一律 CheckpointCorruptError fail-closed，形状闸拒 steps 非 dict/events 非 list/resumed_flag 非布尔；unittest 53 测＋全组件冒烟全绿（玄圭冒烟须走 selftest 封闭入口，共享运行态历班残留会污染孤儿叶断言），复现脚本修复后 0 HIT | 检查点完整性回归 2 例 |
| 2026-12-03 | v0.1.12：L3 恢复路径信任基座池成员资格不复核凭证（快照完整性是无密钥 SHA 可重算，伪造 pool 条目＋重算 integrity 后恢复，promote_baseline 直接把从未过审的版本提升为稳定基线——过审凭证 HMAC 签名从未被复核；同族畸形裸崩面：pool 条目为字符串时 promote 裸崩 TypeError、基线缺 scores 键构造期 KeyError 裸崩而非 SnapshotCorruptError），恢复路径补逐条复核（凭证验真且版本对应＋四套件分数 _coerce_score 重验，畸形条目 fail-closed 剔除并 l3_restore_pool_filtered 入账留痕、合法条目不受牵连），基线/池形状非法一律 SnapshotCorruptError；unittest 51 测＋全组件冒烟全绿，复现脚本修复后 REPRO MISS | 池成员资格复核回归 2 例 |
| 2026-12-03 | v0.1.11：L2 快照恢复路径规则态不受入册约束（__init__ 恢复快照时 rules 无校验直接覆盖运行规则，完整性合法但被放宽的快照可把 freeze_risk 抬出值域、违禁模式表清空、漂移冻结线归零——冻结判据整体静默失效，fail-closed 缺报顶格防线也被改写后阈值绕过；与 0.1.10 L1 只读锁同族），恢复路径补白名单键＋类型＋范围校验（阈值 [0,1] 有限、freeze≥warn、违禁模式非空字符串列表、window_size 正整数），窗口态非有限值同拒，非法即 SnapshotCorruptError fail-closed；unittest 49 测＋全组件冒烟全绿，复现脚本修复后 REPRO MISS | 快照恢复规则态校验回归 2 例 |
| 2026-12-03 | v0.1.10：默认规则浅拷贝跨实例污染＋两步解冻绕过只读锁（RuleSet.__init__ 用 dict(DEFAULT_RULES) 浅拷贝，allowed_directions/reward_require 嵌套容器与类级默认共享，任一实例被原地改写即污染类级默认与后续所有默认实例——白名单静默放宽、G2 min_metrics 静默归零唯分数论闸失效；__setattr__ 只护 _data 不护 _frozen，先解冻再替换两步绕过冻结），改 deepcopy 实例隔离＋_frozen 入保护名单；unittest 47 测＋全组件冒烟全绿，复现脚本修复后 REPRO MISS | 规则集隔离与冻结回归 2 例 |
| 2026-12-03 | v0.1.9：G2 唯分数论闸类型混淆 fail-open（metrics 传字符串/字典，len 容器长度冒充指标数绕过唯分数论闸，复现确认单指标申报带毒放行签令牌）；G2 补类型防线（metrics/constraints 须非空字符串列表、human_review 须布尔，fail-closed 拒绝入账）；G4 负风险预算语义非法拒绝（NaN 原本即落拒绝分支）；verify_token 回传 verdict/checks_digest 供消费方比对防跨任务重放（全仓无消费点，属预防性加固）；unittest 45 测＋全组件冒烟全绿，复现脚本修复后 BLOCKED | 准入闸回归 3 例（类型混淆 5 态＋负预算＋令牌消费字段） |
| 2026-12-03 | v0.1.8：任务定义封印复核（submit 不入任务文件哈希，工位中断＋MCP 服务重启后 resume 重载被替换的定义——admit 旧定义放行＋release 换定义过审拼接链），改派发时定义指纹落检查点＋续跑失合 fail-closed 拒绝；文件任务对全文取哈希，进程内任务对治理四字段取哈希；新增 4 例；unittest 42 测＋全组件自测全绿 | 任务定义封印回归 4 例 |
| 2026-12-03 | v0.1.7：NaN 哨兵值绕过阈值比较 fail-open（L3 一票否决被 NaN 分数绕过且可毒化基线、L2 对齐分 NaN 当达标＋风险模型 NaN 毒化窗口），两闸补 isfinite＋[0,1] 校验 fail-closed 入账；顺带补全 0.1.5 二期编排自测隔离残留（JIUSHU_STATE_ROOT 注入晚于 mm 导入，共享事件流被写且断言假红）；unittest 38 测＋全组件自测＋三闸冒烟全绿 | 终审闸分数校验回归 5 例＋监控闸 NaN 2 例 |
| 2026-12-02 | v0.1.6：工位裸崩兜底留痕（步骤内未捕获异常不再零留痕晾 RUNNING 等误标失联，先 fail_loud 记账再退出），长任务 selftest 新增 1 例 10/10；unittest 31 测＋玄圭 14/14＋三闸冒烟全绿 | 长任务 selftest 裸崩兜底例 |
| 2026-12-02 | v0.1.5：自测封闭化（JIUSHU_STATE_ROOT 重定向共享运行态），治长期克隆自测残留假红；污染克隆玄圭 14/14、长任务 9/9，共享态零写入 | 全模块 selftest 隔离验证 |
| 2026-12-02 | v0.1.4：L2 对齐遥测缺报/非法值 fail-closed 顶格冻结（治漂移检测被静默致盲），新增 3 例；unittest 31 测＋三闸冒烟全绿。玄圭/长任务 selftest 在污染克隆中失败属自测非封闭，干净克隆全过，封闭化留下一班 | 过程监控闸回归 3 例 |
| 2026-11-28 | 首建五域回归套件 21 例（裁决内核 8／准入闸 4／记忆机 3／台账 3／长任务台账 3），干净 venv 全绿 | 全部 |
| 2026-11-28 | 沉淀 v0.1.2 自攻破口：锁内取号不撞号、更新越权报错、治理契约缺字段拒收 | 长任务台账 3 例 |
