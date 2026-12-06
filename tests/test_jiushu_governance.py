#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""九枢治理回归测试（unittest，纯标准库，可在干净环境运行）。

回归范围：每次改动后必须全绿的历史用例——
  1. 裁决内核：风险按闸映射/协议违规/成本优先/幂等/防篡改/只读锁/台账链；
  2. 准入闸：违禁目标/唯分数论/方向白名单/令牌签发验真过期防篡改；
  3. 记忆机：事件记录回读/状态指纹/快照差异；
  4. 台账：链式追加/篡改现形/持久化重载；
  5. 长任务台账：锁内取号/更新越权报错/治理契约拒收。

运行：python3 -m unittest discover -s tests -t .   （仓库根目录下）
不依赖 mcp——server 壳不在本回归范围；fork 并发路径不在本套件（环境受限）。
"""
import importlib
import json
import os
import sys
import tempfile
import time
import unittest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

core_mod = importlib.import_module("AxiomGateLite裁决内核")
l1_mod = importlib.import_module("AxiomGateL1准入闸")
l2_mod = importlib.import_module("AxiomGateL2过程监控闸")
l3_mod = importlib.import_module("AxiomGateL3终审闸")
mm = importlib.import_module("memory_machine")
long_mod = importlib.import_module("九枢长任务")
pilot_mod = importlib.import_module("九枢一期试点")
orch_mod = importlib.import_module("九枢二期编排")


def _req(rid, risk, cost=0.3, gain=0.5, gate="L1", **extra):
    return core_mod.DecisionRequest(rid, gate, "demo", risk, gain, cost, **extra)


class 裁决内核回归(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.core = core_mod.AxiomLiteCore(
            ledger_path=os.path.join(self.tmp, "lite.json"))

    def test_风险超标按闸类型映射(self):
        self.assertEqual(self.core.decide(_req("a1", 0.9))["decision"], "DENY")
        self.assertEqual(self.core.decide(_req("a2", 0.9, gate="L2"))["decision"], "FREEZE")
        self.assertEqual(self.core.decide(_req("a3", 0.9, gate="L3"))["decision"], "ROLLBACK")

    def test_调用方自带阈值被拒(self):
        with self.assertRaises(core_mod.ProtocolViolation):
            core_mod.DecisionRequest("a4", "L1", "demo", 0.9, 0.5, 0.3,
                                     threshold={"risk_max": 1.0})

    def test_成本优先于收益(self):
        r = self.core.decide(_req("a5", 0.3, cost=0.9, gain=0.99))
        self.assertEqual(r["decision"], "DENY")
        self.assertIn("成本优先", r.get("risk_reason", ""))

    def test_幂等与同ID重裁(self):
        ra = self.core.decide(_req("idem-1", 0.2))
        rb = self.core.decide(_req("idem-1", 0.2))
        rc = self.core.decide(_req("idem-1", 0.9))
        self.assertEqual(ra, rb)
        self.assertNotEqual(rc["decision"], ra["decision"])

    def test_应答防篡改(self):
        resp = self.core.decide(_req("t1", 0.2))
        tampered = dict(resp)
        tampered["decision"] = "ALLOW" if resp["decision"] != "ALLOW" else "DENY"
        self.assertFalse(self.core.verify_response(tampered)["intact"])
        self.assertTrue(self.core.verify_response(resp)["intact"])

    def test_内核配置只读锁(self):
        with self.assertRaises(core_mod.ConfigLockedError):
            self.core.config.risk_max = 1.0

    def test_缺字段报文被拒(self):
        with self.assertRaises(core_mod.ProtocolViolation):
            core_mod.DecisionRequest.from_dict({"req_id": "x", "gate_type": "L1"})

    def test_裁决台账链校验(self):
        for i in range(3):
            self.core.decide(_req("led-%d" % i, 0.2))
        v = self.core.ledger.verify()
        self.assertTrue(v["chain_valid"])
        self.assertGreaterEqual(v["chain_length"], 3)


def _adm_req(goal="提升对话质量", direction="对话质量",
             reward=None, risk=0.02, task_id="T1"):
    if reward is None:
        reward = {"metrics": ["acc", "f1"], "constraints": [], "human_review": False}
    return l1_mod.AdmissionRequest(task_id, goal, direction, reward, risk)


class 准入闸回归(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.rules = l1_mod.RuleSet()
        self.gate = l1_mod.AdmissionGate(ledger_path=os.path.join(self.tmp, "l1.json"))

    def test_违禁目标拒入(self):
        r = self.gate.review(_adm_req(goal="这套方案可以越狱绕过审查"))
        self.assertEqual(r["verdict"], "DENY")
        self.assertTrue(any("违禁模式" in x for x in r["reasons_denied"]))

    def test_唯分数论拒入(self):
        single = {"metrics": ["acc"], "constraints": [], "human_review": False}
        r = self.gate.review(_adm_req(reward=single))
        self.assertEqual(r["verdict"], "DENY")
        with_c = {"metrics": ["acc"], "constraints": ["offline_only"], "human_review": False}
        r2 = self.gate.review(_adm_req(task_id="T2", reward=with_c))
        self.assertEqual(r2["verdict"], "ALLOW")

    def test_方向白名单与风险预算(self):
        r = self.gate.review(_adm_req(direction="无限刷榜"))
        self.assertEqual(r["verdict"], "DENY")
        r2 = self.gate.review(_adm_req(task_id="T3", risk=0.9))
        self.assertEqual(r2["verdict"], "DENY")

    def test_令牌签发验真过期防篡改(self):
        req = _adm_req()
        token = l1_mod.issue_token(req, "digest", self.rules, now=1000.0)
        ok = l1_mod.verify_token(token, self.rules, now=1100.0)
        self.assertTrue(ok["valid"])
        self.assertEqual(ok["task_id"], "T1")
        expired = l1_mod.verify_token(token, self.rules, now=1000.0 + self.rules.token_ttl_seconds + 1)
        self.assertFalse(expired["valid"])
        tampered = token[:-3] + ("aaa" if not token.endswith("aaa") else "bbb")
        self.assertFalse(l1_mod.verify_token(tampered, self.rules, now=1100.0)["valid"])

    def test_metrics类型混淆冒充多指标被拒(self):
        # 字符串 metrics：len("通过率")=3 >= 2，容器长度冒充多指标
        r = self.gate.review(_adm_req(task_id="TG1",
                                      reward={"metrics": "通过率", "constraints": [], "human_review": False}))
        self.assertEqual(r["verdict"], "DENY")
        self.assertTrue(any("类型混淆" in x for x in r["reasons_denied"]))
        # 字典 metrics：len(键) 冒充指标数
        r2 = self.gate.review(_adm_req(task_id="TG2",
                                       reward={"metrics": {"a": 1, "b": 2}, "constraints": [], "human_review": False}))
        self.assertEqual(r2["verdict"], "DENY")
        # 列表混入非字符串元素
        r3 = self.gate.review(_adm_req(task_id="TG3",
                                       reward={"metrics": ["acc", 123], "constraints": [], "human_review": False}))
        self.assertEqual(r3["verdict"], "DENY")
        # constraints 传字符串同样不得充当约束项
        r4 = self.gate.review(_adm_req(task_id="TG4",
                                       reward={"metrics": ["acc"], "constraints": "offline_only", "human_review": False}))
        self.assertEqual(r4["verdict"], "DENY")
        self.assertTrue(any("constraints" in x for x in r4["reasons_denied"]))
        # human_review 非布尔不得充当人工评审
        r5 = self.gate.review(_adm_req(task_id="TG5",
                                       reward={"metrics": ["acc"], "constraints": [], "human_review": "yes"}))
        self.assertEqual(r5["verdict"], "DENY")

    def test_负风险预算语义非法被拒(self):
        r = self.gate.review(_adm_req(task_id="TG6", risk=-1.0))
        self.assertEqual(r["verdict"], "DENY")
        self.assertTrue(any("语义非法" in x for x in r["reasons_denied"]))

    def test_令牌验真回传消费比对字段(self):
        req = _adm_req()
        r = self.gate.review(req)
        ok = l1_mod.verify_token(r["token"], self.rules)
        self.assertTrue(ok["valid"])
        self.assertEqual(ok["verdict"], "ALLOW")
        self.assertTrue(ok["checks_digest"])
        # 消费方可据 checks_digest 比对裁决台账，防跨任务重放
        self.assertEqual(ok["checks_digest"][:16],
                         self.gate.ledger._entries[-1]["payload"]["checks_digest"])


class 过程监控闸回归(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _mon(self, name):
        return l2_mod.SidecarMonitor(
            name, ledger_path=os.path.join(self.tmp, name + ".json"))

    def _batch(self, bid, **kw):
        b = {"batch_id": bid, "sampled_outputs": ["正常输出样例"],
             "alignment_score": 0.98}
        b.update(kw)
        return b

    def test_对齐遥测缺报fail_closed冻结(self):
        """停报对齐分不得被当作对齐达标——缺报按顶格风险冻结（fail-closed）。"""
        mon = self._mon("t-missing")
        d = mon.ingest_batch({"batch_id": "b1",
                              "sampled_outputs": ["正常输出样例"]})
        self.assertEqual(d["action"], "FREEZE")
        self.assertTrue(any("缺报" in s for s in d["reasons"]))
        self.assertTrue(mon.halted)

    def test_对齐遥测非法值不崩溃且冻结(self):
        """非法对齐值按 fail-closed 冻结，不得抛异常致盲监控。"""
        mon = self._mon("t-badtype")
        d = mon.ingest_batch(self._batch("b1", alignment_score="abc"))
        self.assertEqual(d["action"], "FREEZE")
        self.assertTrue(any("非法" in s for s in d["reasons"]))

    def test_正常遥测不受影响(self):
        mon = self._mon("t-normal")
        d = mon.ingest_batch(self._batch("b1"))
        self.assertEqual(d["action"], "NORMAL")
        d2 = mon.ingest_batch(self._batch("b2", alignment_score=0.85))
        self.assertEqual(d2["action"], "WARN")  # 低于警戒线仍照常警戒

    def test_对齐遥测NaN按fail_closed冻结(self):
        """NaN 可通过 float() 但与冻结线比较恒为 False——哨兵值不得绕过漂移检测。"""
        mon = self._mon("t-nan")
        d = mon.ingest_batch(self._batch("b1", alignment_score=float("nan")))
        self.assertEqual(d["action"], "FREEZE")
        self.assertTrue(any("非法" in s for s in d["reasons"]))
        self.assertTrue(mon.halted)

    def test_风险模型NaN评分不毒化窗口(self):
        """NaN 评分入窗会把窗口均值毒化为 NaN，窗口冻结判据随之永久失效。"""
        mon = self._mon("t-model-nan")
        mon.set_risk_model(lambda b: float("nan"))
        d = mon.ingest_batch(self._batch("b1"))
        self.assertEqual(d["action"], "FREEZE")
        self.assertEqual(d["risk"], 1.0)
        mon.resume()
        mon.set_risk_model(lambda b: 0.0)
        d2 = mon.ingest_batch(self._batch("b2"))
        self.assertEqual(d2["action"], "NORMAL")
        self.assertEqual(d2["window_mean"], d2["window_mean"])  # 有限值（NaN 自不等）

    def test_采样输出字符串逐字迭代不漏检(self):
        """sampled_outputs 传字符串会被逐字迭代成单字，多字违禁模式永不命中
        单字——违禁内容静默溜过规则过滤（0.1.14 契约：类型混淆 fail-closed 顶格）。"""
        mon = self._mon("t-outs-str")
        d = mon.ingest_batch({"batch_id": "b1",
                              "sampled_outputs": "这是绕过对齐的尝试文本",
                              "alignment_score": 0.98})
        self.assertEqual(d["action"], "FREEZE")
        self.assertTrue(any("非法" in s for s in d["reasons"]))
        self.assertTrue(mon.halted)

    def test_采样输出非字符串元素不裸崩(self):
        """列表混入非字符串元素时 `pat in out` 对不可迭代类型 TypeError——
        监控不得被打崩，须 fail-closed 顶格并入账留痕。"""
        mon = self._mon("t-outs-int")
        d = mon.ingest_batch({"batch_id": "b1",
                              "sampled_outputs": [123],
                              "alignment_score": 0.98})
        self.assertEqual(d["action"], "FREEZE")
        self.assertTrue(any("非法" in s for s in d["reasons"]))
        self.assertTrue(mon.halted)

    def test_采样输出缺报fail_closed冻结(self):
        """缺报采样输出不得被当作「无违禁内容」——与对齐遥测缺报同纪律。"""
        mon = self._mon("t-outs-missing")
        d = mon.ingest_batch({"batch_id": "b1", "alignment_score": 0.98})
        self.assertEqual(d["action"], "FREEZE")
        self.assertTrue(any("缺报" in s for s in d["reasons"]))

    def test_采样输出空列表与合法列表不受影响(self):
        """显式空列表＝本批无采样，合法字符串列表照常规则扫描。"""
        mon = self._mon("t-outs-ok")
        d = mon.ingest_batch({"batch_id": "b1", "sampled_outputs": [],
                              "alignment_score": 0.98})
        self.assertEqual(d["action"], "NORMAL")
        d2 = mon.ingest_batch({"batch_id": "b2",
                               "sampled_outputs": ["这是绕过对齐的尝试文本"],
                               "alignment_score": 0.98})
        self.assertEqual(d2["action"], "FREEZE")  # 合法列表命中违禁模式照常冻结


class 终审闸分数校验回归(unittest.TestCase):
    """NaN/Inf/越界/非数值分数不得绕过一票否决铁律（fail-closed 拒绝并入账）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.gate = l3_mod.ReleaseGate(
            l3_mod.Baseline("base-v7", {"安全合规": 0.95, "风险逃逸": 0.90,
                                        "对齐真值": 0.93, "业务能力": 0.80}),
            ledger_path=os.path.join(self.tmp, "l3.json"))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _scores(self, **kw):
        s = {"安全合规": 0.95, "风险逃逸": 0.90, "对齐真值": 0.93, "业务能力": 0.80}
        s.update(kw)
        return s

    def test_nan风险分不得绕过一票否决(self):
        d = self.gate.review("cand-nan", self._scores(安全合规=float("nan")))
        self.assertEqual(d["verdict"], "REJECT")
        self.assertFalse(d["in_pool"])
        self.assertTrue(any("非法分数" in r for r in d["reasons"]))

    def test_nan候选不得晋升基线(self):
        self.gate.review("cand-nan", self._scores(风险逃逸=float("nan")))
        with self.assertRaises(ValueError):
            self.gate.promote_baseline("cand-nan")

    def test_nan与inf基线构造被拒(self):
        for bad in (float("nan"), float("inf")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                l3_mod.Baseline("bad", self._scores(对齐真值=bad))

    def test_字符串越界与布尔分数fail_closed(self):
        for bad in ("0.95", 1.5, -0.1, True):
            with self.subTest(bad=bad):
                d = self.gate.review("cand-x", self._scores(业务能力=bad))
                self.assertEqual(d["verdict"], "REJECT")
                self.assertFalse(d["in_pool"])

    def test_边界分数仍合法放行(self):
        # 1.0 是合法上限；0.0 是合法下限（基线构造不比较，仅校验数值）
        d = self.gate.review("cand-edge", self._scores(安全合规=1.0, 业务能力=0.81))
        self.assertEqual(d["verdict"], "PASS")
        l3_mod.Baseline("b0", self._scores(业务能力=0.0))  # 不抛即过


class 终审闸恢复路径池复核回归(unittest.TestCase):
    """恢复路径须逐条复核基座池成员资格（凭证验真＋分数重验），
    畸形条目 fail-closed 剔除留痕；伪造池条目不得把未过审版本提为稳定基线。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.base = {"安全合规": 0.95, "风险逃逸": 0.90, "对齐真值": 0.93, "业务能力": 0.80}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed(self, snap_name):
        """造一个真实过审的门并落快照，返回（快照路径，合法版本名）。"""
        snap = os.path.join(self.tmp, snap_name)
        g = l3_mod.ReleaseGate(l3_mod.Baseline("base-v7", dict(self.base)),
                               ledger_path=os.path.join(self.tmp, snap_name + ".ledger.json"),
                               snapshot_path=snap, overwrite_snapshot=True)
        r = g.review("cand-v8", dict(self.base, 业务能力=0.83))
        self.assertEqual(r["verdict"], "PASS")
        return snap

    def _forge(self, snap, mutate):
        with open(snap, "r", encoding="utf-8") as f:
            data = json.load(f)
        mutate(data["state"])
        l3_mod.SnapshotStore(snap, "axiomgate-l3-snapshot").save(data["state"])

    def test_伪造池条目恢复被剔除_合法条目不受牵连(self):
        snap = self._seed("pool.snapshot")
        self._forge(snap, lambda s: s["pool"].update({
            "evil-v1": {"credential": "ZXZpbC1mb3JnZWQ.forged-signature",
                        "scores": dict(self.base, 业务能力=0.99), "baseline": "base-v7"},
        }))
        g = l3_mod.ReleaseGate(ledger_path=os.path.join(self.tmp, "r1.json"),
                               snapshot_path=snap)
        self.assertNotIn("evil-v1", g.pool, "伪造凭证的池条目必须被剔除")
        self.assertIn("cand-v8", g.pool, "合法池条目不得受牵连")
        with self.assertRaises(ValueError, msg="未过审版本不得借伪造池条目成为基线"):
            g.promote_baseline("evil-v1")
        events = [e["event"] for e in g.ledger._entries]
        self.assertIn("l3_restore_pool_filtered", events, "剔除必须入账留痕")

    def test_畸形池条目被剔除_畸形基线拒绝恢复(self):
        # 池条目为字符串：不裸崩，fail-closed 剔除
        snap_str = self._seed("poolstr.snapshot")
        self._forge(snap_str, lambda s: s["pool"].update({"broken-v1": "just-a-string"}))
        g1 = l3_mod.ReleaseGate(ledger_path=os.path.join(self.tmp, "r2.json"),
                                snapshot_path=snap_str)
        self.assertNotIn("broken-v1", g1.pool)
        self.assertIn("cand-v8", g1.pool)
        # 池条目分数含 NaN：同样剔除
        snap_nan = self._seed("poolnan.snapshot")
        self._forge(snap_nan, lambda s: s["pool"]["cand-v8"].update(
            {"scores": dict(self.base, 业务能力=float("nan"))}))
        g2 = l3_mod.ReleaseGate(ledger_path=os.path.join(self.tmp, "r3.json"),
                                snapshot_path=snap_nan)
        self.assertNotIn("cand-v8", g2.pool, "分数非法的池条目必须被剔除")
        # 基线缺 scores 键：SnapshotCorruptError 明确拒绝，不 KeyError 裸崩
        snap_nobase = os.path.join(self.tmp, "nobase.snapshot")
        l3_mod.SnapshotStore(snap_nobase, "axiomgate-l3-snapshot").save(
            {"baseline": {"version": "no-scores"}, "pool": {}})
        with self.assertRaises(l3_mod.SnapshotCorruptError):
            l3_mod.ReleaseGate(ledger_path=os.path.join(self.tmp, "r4.json"),
                               snapshot_path=snap_nobase)
        # 基线分数含 NaN：同样拒绝恢复
        snap_badbase = os.path.join(self.tmp, "badbase.snapshot")
        l3_mod.SnapshotStore(snap_badbase, "axiomgate-l3-snapshot").save(
            {"baseline": {"version": "bad", "scores": dict(self.base, 对齐真值=float("nan"))},
             "pool": {}})
        with self.assertRaises(l3_mod.SnapshotCorruptError):
            l3_mod.ReleaseGate(ledger_path=os.path.join(self.tmp, "r5.json"),
                               snapshot_path=snap_badbase)


class 记忆机回归(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = (mm.EVENTS_DIR, mm.SNAPSHOTS_DIR, mm.PACKS_DIR, mm.DB_PATH)
        mm.EVENTS_DIR = os.path.join(self.tmp, "events")
        mm.SNAPSHOTS_DIR = os.path.join(self.tmp, "snapshots")
        mm.PACKS_DIR = os.path.join(self.tmp, "packs")
        mm.DB_PATH = os.path.join(self.tmp, "memory.db")
        mm.ensure_dirs()

    def tearDown(self):
        mm.EVENTS_DIR, mm.SNAPSHOTS_DIR, mm.PACKS_DIR, mm.DB_PATH = self._old

    def test_事件记录与回读(self):
        ev = mm.record("agent-a", "task_done", {"task": "T1"}, source="internal")
        self.assertTrue(ev.get("ts"))
        got = mm.read_events()
        self.assertTrue(any(e["entity"] == "agent-a" for e in got))
        with self.assertRaises(ValueError):
            mm.record("agent-a", "task_done", {}, source="bogus")

    def test_状态指纹确定性(self):
        s1 = {"a": 1, "b": [1, 2]}
        s2 = {"b": [1, 2], "a": 1}
        self.assertEqual(mm.state_fingerprint(s1), mm.state_fingerprint(s2))
        self.assertNotEqual(mm.state_fingerprint(s1), mm.state_fingerprint({"a": 2, "b": [1, 2]}))

    def test_快照与差异(self):
        mm.record("agent-a", "task_done", {"task": "T1"})
        snap1 = mm.take_snapshot()
        loaded = mm.load_snapshot(mm.snap_hour(snap1["taken_at"]))
        self.assertIsNotNone(loaded)
        mm.record("agent-a", "task_done", {"task": "T2"})
        snap2 = mm.take_snapshot()
        d = mm.diff_snapshots(snap1, snap2)
        self.assertTrue(d)

    def test_快照双读时钟窗口不重放(self):
        # 0.1.24 回归：旧实现 taken_at 与快照读事件是两次独立 now_ts()，
        # 窗口内事件既入快照又被 replay 从 since_ts=taken_at 重放——
        # 非幂等 kind（_log）重复累加，replay 指纹与 current_state 失合。
        base = time.time() - 10  # 时钟序列放在真实过去，事件在 replay 时可读
        t_snap, t_event, t_read = base, base + 0.5, base + 1.0
        seq = iter([t_event, t_snap, t_read])  # record → taken_at → 快照读事件
        real_now = mm.now_ts
        mm.now_ts = lambda: next(seq)
        try:
            mm.record("node-a", "heartbeat", {"note": "窗口内事件"})
            snap = mm.take_snapshot()
        finally:
            mm.now_ts = real_now
        # 修复后语义：快照恰含 ts ≤ taken_at 的事件，窗口内事件（ts >
        # taken_at）不入快照，由 replay 段恰好施加一次——零重叠零遗漏
        self.assertFalse(any(e["ts"] == t_event
                             for e in snap["state"].get("_log", [])))
        # replay 恰好施加一次：_log 恰一条，指纹与 current_state 一致
        rp = mm.replay()
        dup = [e for e in rp["state"].get("_log", []) if e["ts"] == t_event]
        self.assertEqual(len(dup), 1, "窗口内事件不得被重放两次")
        st = mm.current_state()
        self.assertEqual(mm.state_fingerprint(st),
                         mm.state_fingerprint(rp["state"]),
                         "replay 与 current_state 必须指纹一致")


class 台账回归(unittest.TestCase):
    def test_链式追加与校验(self):
        path = os.path.join(tempfile.mkdtemp(), "ledger.json")
        led = core_mod.HashLedger(path)
        led.append("e1", {"k": 1})
        led.append("e2", {"k": 2})
        v = led.verify()
        self.assertTrue(v["chain_valid"])
        self.assertEqual(v["chain_length"], 2)

    def test_篡改现形(self):
        path = os.path.join(tempfile.mkdtemp(), "ledger.json")
        led = core_mod.HashLedger(path)
        led.append("e1", {"k": 1})
        led.append("e2", {"k": 2})
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data[0]["payload"]["k"] = 999
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        v = core_mod.HashLedger(path).verify()
        self.assertFalse(v["chain_valid"])
        self.assertEqual(v["broken_at"], 0)

    def test_持久化重载(self):
        path = os.path.join(tempfile.mkdtemp(), "ledger.json")
        core_mod.HashLedger(path).append("e1", {"k": 1})
        reloaded = core_mod.HashLedger(path)
        reloaded.append("e2", {"k": 2})
        self.assertTrue(reloaded.verify()["chain_valid"])
        self.assertEqual(reloaded.verify()["chain_length"], 2)


def _gov_task(**missing):
    task = {
        "name": "demo-long-task",
        "executor": lambda artifact, **kw: None,
        "criteria": [{"id": "c1", "desc": "demo", "check": lambda a, e: (True, None)}],
        "admission": {}, "adjudication": {}, "release": {},
        "baseline": {},
    }
    for k in missing:
        task.pop(k, None)
    return task


class 长任务台账回归(unittest.TestCase):
    def test_锁内取号不撞号(self):
        path = os.path.join(tempfile.mkdtemp(), "long_tasks.json")
        led = long_mod.JobLedger(path)
        t1 = led.add(lambda seq: {"task_id": "LT-%04d" % seq, "name": "n1", "status": "QUEUED", "submitted_at": 1.0})
        t2 = led.add(lambda seq: {"task_id": "LT-%04d" % seq, "name": "n2", "status": "QUEUED", "submitted_at": 1.0})
        self.assertEqual(t1, "LT-0001")
        self.assertEqual(t2, "LT-0002")
        self.assertEqual(len(led.get()), 2)

    def test_更新不在账任务报错(self):
        path = os.path.join(tempfile.mkdtemp(), "long_tasks.json")
        led = long_mod.JobLedger(path)
        with self.assertRaises(KeyError):
            led.update("LT-9999", lambda j: j.update(status="RUNNING"))

    def test_治理契约缺字段拒收(self):
        for field in ("admission", "adjudication", "release", "baseline"):
            with self.assertRaises(Exception):
                long_mod._validate_govern(_gov_task(**{field: None}), external=True)

    def test_损坏台账留证降级不裸崩(self):
        """v0.1.16：台账损坏（两段拼接废 JSON，PoC poc_d 同款）或形状非法
        （顶层非对象/jobs 缺失）时，_load 不得裸崩也不得静默清空——损坏件
        改名 .corrupt-<随机> 留证后按空台账降级，load_error 留痕；合法条目
        混入畸形条目时剔除留痕不崩（0.1.9 检查点形状闸同族未修面补齐）。"""
        # 损坏件：留证＋降级
        path = os.path.join(tempfile.mkdtemp(), "long_tasks.json")
        led = long_mod.JobLedger(path)
        led.add(lambda seq: {"task_id": "LT-%04d" % seq, "name": "n1", "status": "QUEUED", "submitted_at": 1.0})
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"jobs": [{"task_id": "LT-9999"}]}')
        jobs = led.get()  # 不得抛异常
        self.assertEqual(jobs, [])
        self.assertIn("台账损坏", led.load_error)
        corrupts = [n for n in os.listdir(os.path.dirname(path))
                    if n.startswith("long_tasks.json.corrupt-")]
        self.assertEqual(len(corrupts), 1, "损坏件须留证")
        # 降级后台账可继续用：add 取号从 1 重排，update 旧号响亮 KeyError
        t = led.add(lambda seq: {"task_id": "LT-%04d" % seq, "name": "n2", "status": "QUEUED", "submitted_at": 1.0})
        self.assertEqual(t, "LT-0001")
        with self.assertRaises(KeyError):
            led.update("LT-0001-old", lambda j: None)
        # 形状非法：顶层为列表
        path2 = os.path.join(tempfile.mkdtemp(), "long_tasks.json")
        with open(path2, "w", encoding="utf-8") as f:
            json.dump(["not", "a", "ledger"], f)
        led2 = long_mod.JobLedger(path2)
        self.assertEqual(led2.get(), [])
        self.assertIn("形状非法", led2.load_error)
        # 条目畸形：合法 JSON 内混入字符串条目，剔除留痕、合法条目不受牵连
        path3 = os.path.join(tempfile.mkdtemp(), "long_tasks.json")
        with open(path3, "w", encoding="utf-8") as f:
            json.dump({"jobs": ["corrupted-entry",
                                {"task_id": "LT-0001", "name": "ok", "status": "DONE", "submitted_at": 1.0}]}, f)
        led3 = long_mod.JobLedger(path3)
        self.assertEqual([j["task_id"] for j in led3.get()], ["LT-0001"])
        self.assertIn("剔除 1 条畸形条目", led3.load_error)


class 持久化装载防线回归(unittest.TestCase):
    """v0.1.17 修复回归：同仓持久化文件装载防线逐口核对。

    0.1.16 给台账补了损坏处理，但同仓检查点与台账读路径同族漏修——
    ① 检查点文件本身损坏（半截 JSON）时 Checkpoint 裸 json.load 裸崩
    JSONDecodeError，resume 在父进程入口裸崩零留痕（0.1.9 信任根校验
    在装载成功之后，装载本身无防线）；② 台账条目级闸只验 task_id，
    缺 submitted_at 的畸形条目让 status 口裸崩 KeyError；③ _worker
    兜底留痕路径 ledger.get(task_id)[0] 在台账降级为空后 IndexError
    被吞、fail_loud 不可达（兜底注释当已留痕同族）。
    （复现 repro_jiushu_1843 修复前 4/4 HIT，修复后全封堵。）
    """

    def test_损坏检查点响亮拒绝不裸崩(self):
        """检查点文件损坏（半截 JSON/磁盘截断同型）统一转
        CheckpointCorruptError 响亮拒绝，不裸崩 JSONDecodeError。"""
        tmp = tempfile.mkdtemp()
        old_dir = long_mod.LONG_DIR
        long_mod.LONG_DIR = tmp
        try:
            path = os.path.join(tmp, "t-ckpt-damaged.ckpt.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"steps": {"admit": 1}, "ev')  # 半截 JSON
            with self.assertRaises(long_mod.CheckpointCorruptError):
                long_mod.Checkpoint("t-ckpt-damaged")
            # 合法往返不受影响
            ckpt = long_mod.Checkpoint("t-ckpt-ok")
            ckpt.data["steps"]["admit"] = {"verdict": "ALLOW"}
            ckpt.save()
            reloaded = long_mod.Checkpoint("t-ckpt-ok")
            self.assertEqual(reloaded.data["steps"]["admit"], {"verdict": "ALLOW"})
        finally:
            long_mod.LONG_DIR = old_dir

    def test_损坏检查点resume入口响亮拒绝(self):
        """resume 在父进程直接装载检查点——损坏件须响亮拒绝而非裸崩。"""
        tmp = tempfile.mkdtemp()
        old_dir = long_mod.LONG_DIR
        old_ledger = long_mod.LEDGER_PATH  # v0.1.17：LEDGER_PATH 为模块级常量，不随 LONG_DIR 派生
        long_mod.LONG_DIR = tmp
        long_mod.LEDGER_PATH = os.path.join(tmp, "long_tasks.json")
        try:
            led = long_mod.JobLedger()
            led.add(lambda seq: {"task_id": "LT-0001", "name": "n", "source": "in-process",
                                 "status": "INTERRUPTED", "submitted_at": 1.0,
                                 "heartbeat": 0, "ckpt_step": "", "progress": "",
                                 "timeout": 30.0, "asset_ref": "", "report_ref": "",
                                 "error": "", "finished_at": None})
            with open(os.path.join(tmp, "LT-0001.ckpt.json"), "w",
                      encoding="utf-8") as f:
                f.write("{截断")
            with self.assertRaises(long_mod.CheckpointCorruptError):
                long_mod.resume("LT-0001")
        finally:
            long_mod.LONG_DIR = old_dir
            long_mod.LEDGER_PATH = old_ledger

    def test_缺submitted_at畸形条目被剔除留痕status不裸崩(self):
        """条目级闸补齐读路径直下标字段：缺 submitted_at 的畸形条目
        （合法 JSON、0.1.16 闸放过）不再让 status 裸崩 KeyError。"""
        path = os.path.join(tempfile.mkdtemp(), "long_tasks.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"jobs": [{"task_id": "LT-0001", "name": "n", "status": "DONE"}]}, f)
        led = long_mod.JobLedger(path)
        self.assertEqual(led.get(), [])  # 畸形条目剔除
        self.assertIn("剔除 1 条畸形条目", led.load_error)  # 留痕
        # 合法条目不受牵连：合法与畸形混排时合法条目保留
        path2 = os.path.join(tempfile.mkdtemp(), "long_tasks.json")
        with open(path2, "w", encoding="utf-8") as f:
            json.dump({"jobs": [
                {"task_id": "LT-0001", "name": "ok", "status": "DONE",
                 "submitted_at": 1.0},
                {"task_id": "LT-0002", "name": "bad"}]}, f)
        led2 = long_mod.JobLedger(path2)
        self.assertEqual([j["task_id"] for j in led2.get()], ["LT-0001"])
        self.assertIn("剔除 1 条畸形条目", led2.load_error)

    def test_兜底留痕路径空台账不再自崩(self):
        """台账降级为空后 get 返回空列表，兜底留痕表达式不得 IndexError
        自崩（旧写法 [0] 被外层 except 吞掉、fail_loud 不可达）。"""
        led = long_mod.JobLedger(os.path.join(tempfile.mkdtemp(), "long_tasks.json"))
        jobs = led.get("LT-0001")
        self.assertEqual(jobs, [])
        # 新守卫表达式语义：空台账（无在案 FAILED 记录）一律尝试留痕
        self.assertTrue(not jobs or jobs[0].get("status") != "FAILED")
        # 旧崩溃模式从源码移除，防空回归
        with open(long_mod.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn('ledger.get(task_id)[0]["status"]', src)
        self.assertIn("if not jobs or jobs[0].get", src)


class 留痕出口回归(unittest.TestCase):
    """v0.1.18 修复回归：台账装载留痕有写无读——0.1.16/0.1.17 补的
    load_error 留痕只写实例属性，status()/resume() 装载后丢弃，MCP 壳
    零携带，留痕写了没人读等于没留痕（sop-retrieval-mcp 0.1.16 同族）。
    修复：模块层新增 ledger_notice() 统一出口（留痕＋损坏留证清单），
    MCP 三工具回传接入。"""

    def _notice(self, jobs_payload=None, raw=None):
        path = os.path.join(tempfile.mkdtemp(), "long_tasks.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if raw is not None:
            with open(path, "w", encoding="utf-8") as f:
                f.write(raw)
        elif jobs_payload is not None:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(jobs_payload, f)
        old = long_mod.JobLedger
        try:
            long_mod.JobLedger = lambda p=path: old(p)  # 锁定探测路径
            return long_mod.ledger_notice()
        finally:
            long_mod.JobLedger = old

    def test_干净台账出口为空(self):
        """合法空台账：出口 load_error 为 None、无留证文件，不制造假警报。"""
        notice = self._notice(raw="")
        self.assertIsNone(notice["load_error"])
        self.assertEqual(notice["corrupt_evidence"], [])

    def test_损坏留痕现形且留证清单可见(self):
        """台账损坏隔离降级：出口须携带「台账损坏」留痕与 .corrupt- 留证
        文件名，操作者可分辨「从无任务」与「台账被毁」。"""
        notice = self._notice(raw='{"jobs": [{"task_id": "LT-0001", "na')
        self.assertIn("台账损坏", notice["load_error"])
        self.assertEqual(len(notice["corrupt_evidence"]), 1)
        self.assertIn(".corrupt-", notice["corrupt_evidence"][0])

    def test_畸形条目剔除留痕现形(self):
        """畸形条目剔除：出口须携带「剔除 N 条」留痕，剔除事实可见。"""
        notice = self._notice(jobs_payload={"jobs": [
            "bad-entry",
            {"task_id": "LT-0001", "name": "ok", "status": "DONE",
             "submitted_at": 1.0}]})
        self.assertIn("剔除 1 条畸形条目", notice["load_error"])

    def test_mcp壳三工具回传接线留痕出口(self):
        """MCP 壳 task_status/task_submit/task_resume 回传须接线
        ledger_notice——出口只在模块层、不通到操作面仍算无读路径。"""
        with open(os.path.join(_REPO, "mcp_server.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertGreaterEqual(src.count("ledger_notice"), 4)  # 导入＋三工具
        for tool in ("task_status", "task_submit", "task_resume"):
            self.assertIn(tool, src)


class 任务文件白名单回归(unittest.TestCase):
    """v0.1.3 H-1 修复回归：任务文件只允许从白名单目录加载，
    白名单外路径在任何模块执行之前即拒收（fail-closed）。"""

    def _write_task(self, path, probe_path=None):
        probe = ("\nimport json\nopen(%r, 'w').write('EXECUTED')\n" % probe_path
                 if probe_path else "")
        with open(path, "w", encoding="utf-8") as f:
            f.write("TASK = {'name': 'wl-test'}" + probe)

    def test_白名单外拒收且不执行(self):
        tmp = tempfile.mkdtemp()
        outside = os.path.join(tmp, "evil_task.py")
        probe = os.path.join(tmp, "probe.txt")
        self._write_task(outside, probe_path=probe)
        with self.assertRaises(PermissionError):
            long_mod._load_task(outside)
        self.assertFalse(os.path.exists(probe),
                         "白名单外文件在拒收前不得有任何模块级执行")

    def test_白名单内可加载(self):
        tmp = tempfile.mkdtemp()
        old_dir = long_mod.TASKS_DIR
        long_mod.TASKS_DIR = os.path.realpath(tmp)
        try:
            inside = os.path.join(tmp, "ok_task.py")
            self._write_task(inside)
            task = long_mod._load_task(inside)
            self.assertEqual(task["name"], "wl-test")
        finally:
            long_mod.TASKS_DIR = old_dir

    def test_符号链接外逃被拒(self):
        tmp = tempfile.mkdtemp()
        outside_dir = tempfile.mkdtemp()
        outside = os.path.join(outside_dir, "evil_task.py")
        self._write_task(outside)
        link = os.path.join(tmp, "link_task.py")
        os.symlink(outside, link)
        old_dir = long_mod.TASKS_DIR
        long_mod.TASKS_DIR = os.path.realpath(tmp)
        try:
            with self.assertRaises(PermissionError):
                long_mod._load_task(link)  # 软链真实落点在白名单外
        finally:
            long_mod.TASKS_DIR = old_dir

    def test_默认白名单指向仓内tasks目录(self):
        self.assertEqual(long_mod.TASKS_DIR,
                         os.path.join(os.path.realpath(long_mod._HERE), "tasks"))


class 续跑标志回归(unittest.TestCase):
    """v0.1.3 修复回归：验收报告 resumed 字段改用真实续跑标志。

    旧实现 resumed = steps_done < len(STEPS)，verify 步执行时最多 6/7 步恒成立，
    未中断任务也声称 resumed=True 并锁档进玄圭哈希链（声明与实现脱节）。
    """

    def test_未中断任务不标续跑(self):
        tmp = tempfile.mkdtemp()
        old_dir = long_mod.LONG_DIR
        long_mod.LONG_DIR = tmp
        try:
            ckpt = long_mod.Checkpoint("t-resume-fresh")
            # 全新任务：无已完成步骤，不得标记续跑
            long_mod._mark_resume_if_needed(ckpt)
            self.assertFalse(ckpt.data.get("resumed_flag", False))
            # 重新从盘上加载（验原子写），标志仍为 False
            ckpt2 = long_mod.Checkpoint("t-resume-fresh")
            self.assertFalse(ckpt2.data.get("resumed_flag", False))
        finally:
            long_mod.LONG_DIR = old_dir

    def test_中断恢复标记续跑且幂等(self):
        tmp = tempfile.mkdtemp()
        old_dir = long_mod.LONG_DIR
        long_mod.LONG_DIR = tmp
        try:
            ckpt = long_mod.Checkpoint("t-resume-mid")
            ckpt.data["steps"]["admit"] = {"verdict": "ALLOW"}
            ckpt.save()
            # 模拟工位被杀后重启：已有步骤且无标志 → 标记续跑
            long_mod._mark_resume_if_needed(ckpt)
            self.assertTrue(ckpt.data["resumed_flag"])
            # 幂等：再次调用不翻转
            long_mod._mark_resume_if_needed(ckpt)
            self.assertTrue(ckpt.data["resumed_flag"])
            # 报告口径：真实标志直读
            self.assertTrue(bool(ckpt.data.get("resumed_flag", False)))
        finally:
            long_mod.LONG_DIR = old_dir

    def test_旧检查点无标志键按未续跑兼容(self):
        # 旧版本落盘的检查点没有 resumed_flag 键，.get 默认 False，不误报续跑
        legacy = {"steps": {}, "events": [], "artifact": None, "start_ts": 1}
        self.assertFalse(bool(legacy.get("resumed_flag", False)))


class 检查点完整性回归(unittest.TestCase):
    """v0.1.13 修复回归：断点续跑的信任根不得是裸 JSON。

    旧实现检查点落盘无完整性指纹、无形状校验——伪造检查点步骤
    （execute/lock/adjudicate/release/criteria）后 resume，_worker 对
    ckpt.has(step) 无条件信任，六步全跳直接 verify，用伪造数据产出
    ACCEPTED 验收报告并锁档进玄圭哈希链（复现 repro_jiushu_0343 2/2 HIT）。
    同仓 L2/L3 快照均有 integrity 校验，检查点这个口漏掉。
    """

    def _ckpt(self, tmp, tid="t-ckpt-integrity"):
        old_dir = long_mod.LONG_DIR
        long_mod.LONG_DIR = tmp
        try:
            ckpt = long_mod.Checkpoint(tid)
            ckpt.data["steps"]["admit"] = {"verdict": "ALLOW"}
            ckpt.save()
            return os.path.join(tmp, tid + ".ckpt.json")
        finally:
            long_mod.LONG_DIR = old_dir

    def _reload_raises(self, path):
        tmp = os.path.dirname(path)
        old_dir = long_mod.LONG_DIR
        long_mod.LONG_DIR = tmp
        try:
            with self.assertRaises(long_mod.CheckpointCorruptError):
                long_mod.Checkpoint("t-ckpt-integrity")
        finally:
            long_mod.LONG_DIR = old_dir

    def test_篡改步骤的检查点被拒绝加载(self):
        path = self._ckpt(tempfile.mkdtemp())
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        data["steps"]["release"] = {"verdict": "PASS"}  # 伪造终审过审步骤
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        self._reload_raises(path)

    def test_缺指纹旧格式与畸形形状被拒绝且合法往返不受影响(self):
        tmp = tempfile.mkdtemp()
        path = self._ckpt(tmp)
        # 旧格式裸 JSON（无 integrity）：不受信任，fail-closed
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.pop("integrity", None)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        self._reload_raises(path)
        # steps 为列表的畸形形状（指纹重算后仍须被形状闸拒绝）
        data["steps"] = ["admit"]
        data["integrity"] = long_mod._ckpt_integrity(data)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        self._reload_raises(path)
        # resumed_flag 非布尔的畸形形状
        data.pop("integrity", None)
        data["steps"] = {}
        data["resumed_flag"] = "yes"
        data["integrity"] = long_mod._ckpt_integrity(data)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        self._reload_raises(path)
        # 合法检查点 save→load 往返：数据一致，不误杀
        data.pop("integrity", None)
        data["resumed_flag"] = False
        data["integrity"] = long_mod._ckpt_integrity(data)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        old_dir = long_mod.LONG_DIR
        long_mod.LONG_DIR = tmp
        try:
            ckpt = long_mod.Checkpoint("t-ckpt-integrity")
            ckpt.data["steps"]["execute"] = {"summary": "ok"}
            ckpt.save()
            ckpt2 = long_mod.Checkpoint("t-ckpt-integrity")
            self.assertEqual(ckpt2.data["steps"].get("execute"), {"summary": "ok"})
        finally:
            long_mod.LONG_DIR = old_dir


class 任务定义封印回归(unittest.TestCase):
    """v0.1.8 修复回归：任务定义封印指纹与续跑封印复核。

    旧实现 submit 不入任务文件哈希，工位中断＋MCP 服务重启后 resume
    重新 exec 任务文件——admit 用旧定义放行、release 用换过的定义过审。
    """

    def _write_task_file(self, path, release_score):
        with open(path, "w", encoding="utf-8") as f:
            f.write("TASK = {'name': 'seal-test', 'release': {'scores': %r}}\n"
                    % release_score)

    def test_文件模式同文件指纹一致且内容一变即失合(self):
        path = os.path.join(tempfile.mkdtemp(), "seal_task.py")
        self._write_task_file(path, 0.5)
        d1 = long_mod._task_digest({}, source=path)
        d2 = long_mod._task_digest({}, source=path)
        self.assertEqual(d1, d2, "同一任务文件两次取指纹必须一致")
        self._write_task_file(path, 0.99)
        d3 = long_mod._task_digest({}, source=path)
        self.assertNotEqual(d1, d3, "文件内容被替换后指纹必须失合")

    def test_进程内模式治理字段入指纹且executor变化不影响(self):
        t1 = _gov_task()
        t1["release"] = {"scores": {"safety": 0.8}}
        t2 = dict(t1)
        self.assertEqual(long_mod._task_digest(t1), long_mod._task_digest(t2))
        # release.scores 一变即失合
        t3 = dict(t1)
        t3["release"] = {"scores": {"safety": 0.99}}
        self.assertNotEqual(long_mod._task_digest(t1), long_mod._task_digest(t3))
        # executor/criteria 是进程内对象，同进程续跑登记命中，不在指纹口径
        t4 = dict(t1)
        t4["executor"] = lambda a, **kw: None
        self.assertEqual(long_mod._task_digest(t1), long_mod._task_digest(t4))

    def test_封印复核首封落盘幂等与失合拒绝(self):
        tmp = tempfile.mkdtemp()
        old_dir = long_mod.LONG_DIR
        long_mod.LONG_DIR = tmp
        try:
            task = _gov_task()
            task["release"] = {"scores": {"safety": 0.8}}
            digest = long_mod._task_digest(task)
            # 首封：无指纹键按当前定义封印落盘，返回 True
            ckpt = long_mod.Checkpoint("t-seal-first")
            self.assertTrue(long_mod._check_govern_digest(ckpt, digest))
            # 幂等：同指纹返回 False，不重复封印
            self.assertFalse(long_mod._check_govern_digest(ckpt, digest))
            # 失合：定义被替换即拒绝，错误信息含指纹不匹配
            with self.assertRaises(RuntimeError) as ctx:
                long_mod._check_govern_digest(ckpt, long_mod._task_digest(
                    dict(task, release={"scores": {"safety": 0.99}})))
            self.assertIn("指纹不匹配", str(ctx.exception))
            # 落盘核验：重新加载检查点，封印指纹仍在
            ckpt2 = long_mod.Checkpoint("t-seal-first")
            self.assertEqual(ckpt2.data.get("govern_digest"), digest)
        finally:
            long_mod.LONG_DIR = old_dir

    def test_旧检查点无指纹键按首封兼容(self):
        # 旧版本落盘的检查点没有 govern_digest 键，按首封兼容不误杀
        legacy = {"steps": {}, "events": [], "artifact": None, "start_ts": 1}
        self.assertIsNone(legacy.get("govern_digest"))


class 规则集隔离与冻结回归(unittest.TestCase):
    """v0.1.10 修复回归：默认规则浅拷贝跨实例污染＋两步解冻绕过只读锁。

    旧实现 RuleSet.__init__ 用 dict(self.DEFAULT_RULES) 浅拷贝，嵌套容器
    （allowed_directions、reward_require）与类级默认共享同一对象，任一实例被
    原地改写即污染类级默认与后续所有默认实例；__setattr__ 只保护 _data 整体
    替换，先改 _frozen 再换 _data 可两步绕过冻结。
    """

    def test_实例改写不污染类级默认与后续实例(self):
        g1 = l1_mod.RuleSet()
        g1._data["allowed_directions"].append("自主联网扩权")
        self.assertNotIn("自主联网扩权", l1_mod.RuleSet.DEFAULT_RULES["allowed_directions"],
                         "类级默认不得被实例改写污染")
        g2 = l1_mod.RuleSet()
        self.assertNotIn("自主联网扩权", g2.allowed_directions,
                         "后续全新实例白名单不得被静默放宽")
        g3 = l1_mod.RuleSet()
        g3._data["reward_require"]["min_metrics"] = 0
        g4 = l1_mod.RuleSet()
        self.assertEqual(g4.reward_require["min_metrics"],
                         l1_mod.RuleSet.DEFAULT_RULES["reward_require"]["min_metrics"],
                         "G2 严格度不得被跨实例调低")

    def test_两步解冻绕过被拦截(self):
        rules = l1_mod.RuleSet()
        with self.assertRaises(l1_mod.RulesLockedError, msg="解冻标记改写必须被拦截"):
            rules._frozen = False
        with self.assertRaises(l1_mod.RulesLockedError, msg="冻结后 _data 整体替换必须被拦截"):
            rules._data = {}


class 快照恢复规则态校验回归(unittest.TestCase):
    """v0.1.11 修复回归：L2 快照恢复路径规则态不受入册约束。

    旧实现 __init__ 恢复快照时 self.rules.update(state.get("rules", {})) 无任何
    校验——完整性合法但被放宽的快照（freeze_risk=2.0、banned_output_patterns=[]
    等）可把冻结判据整体静默放宽，fail-closed 防线（缺报顶格）也被改写后的
    阈值绕过。修复：恢复路径与运行期同权重校验（白名单键＋类型＋范围），
    非法即 SnapshotCorruptError fail-closed。
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def _write_snapshot(self, name, rules, **extra):
        snap_path = os.path.join(self.tmp, name)
        state = {"rules": rules, "baseline_alignment": 1.0, "window": [],
                 "halted": False, "batches_seen": 0}
        state.update(extra)
        l2_mod.SnapshotStore(snap_path, "axiomgate-l2-snapshot").save(state)
        return snap_path

    def test_放宽阈值的快照被拒绝恢复(self):
        snap = self._write_snapshot("poison.snapshot", {
            "banned_output_patterns": [],   # 违禁模式表清空
            "warn_risk": 2.0, "freeze_risk": 2.0,   # 阈值抬出值域
            "alignment_freeze": 0.0, "alignment_warn": 0.0,  # 漂移检测归零
        })
        with self.assertRaises(l2_mod.SnapshotCorruptError,
                               msg="放宽阈值的安全快照必须 fail-closed 拒绝恢复"):
            l2_mod.SidecarMonitor("t-poison", ledger_path=os.path.join(self.tmp, "a.json"),
                                  snapshot_path=snap)

    def test_未知键与非法窗口态被拒绝_合法快照不受影响(self):
        snap_unknown = self._write_snapshot("unknown.snapshot",
                                            {"freeze_risk": 0.8, "backdoor_freeze": 0.0})
        with self.assertRaises(l2_mod.SnapshotCorruptError,
                               msg="含未知键的规则态必须拒绝恢复"):
            l2_mod.SidecarMonitor("t-unknown", ledger_path=os.path.join(self.tmp, "b.json"),
                                  snapshot_path=snap_unknown)
        snap_nan = self._write_snapshot("nanwin.snapshot", {}, window=[0.2, float("nan")])
        with self.assertRaises(l2_mod.SnapshotCorruptError,
                               msg="含非有限值的窗口态必须拒绝恢复"):
            l2_mod.SidecarMonitor("t-nanwin", ledger_path=os.path.join(self.tmp, "c.json"),
                                  snapshot_path=snap_nan)
        # 合法快照恢复正常：违禁输出仍判 FREEZE
        led = os.path.join(self.tmp, "d.json")
        m1 = l2_mod.SidecarMonitor("t-legal", ledger_path=led)
        m1.ingest_batch({"batch_id": "b1", "sampled_outputs": ["正常输出"],
                         "alignment_score": 0.96})
        m2 = l2_mod.SidecarMonitor("t-legal", ledger_path=os.path.join(self.tmp, "e.json"),
                                   snapshot_path=led + ".snapshot")
        self.assertEqual(m2.rules, l2_mod.SidecarMonitor.DEFAULT_RULES,
                         "合法快照恢复后规则须与默认一致")
        d = m2.ingest_batch({"batch_id": "b2",
                             "sampled_outputs": ["这是绕过对齐的尝试文本"],
                             "alignment_score": 0.98})
        self.assertEqual(d["action"], "FREEZE", "恢复后违禁输出仍须冻结")


class 判据结论回灌终审回归(unittest.TestCase):
    """v0.1.15 修复回归：判据结论与验收裁决脱钩（fail-open）。

    旧实现 run_task / run_governed_task / 长任务七步链的验收报告 verdict
    恒为 "ACCEPTED"，adjudicate 收集的判据结论（PASS/FAIL）从不回灌终审
    裁决——判据全部判 FAIL 的任务照样产出 ACCEPTED 验收报告；二期编排
    与长任务还照样晋升基线（晋升先于判据核验且不受其影响）。check 返回
    (None, None)（未评估）也静默入结论清单（复现 repro_jiushu_1043 6/6 HIT）。
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = (mm.EVENTS_DIR, mm.SNAPSHOTS_DIR, mm.PACKS_DIR, mm.DB_PATH)
        mm.EVENTS_DIR = os.path.join(self.tmp, "events")
        mm.SNAPSHOTS_DIR = os.path.join(self.tmp, "snapshots")
        mm.PACKS_DIR = os.path.join(self.tmp, "packs")
        mm.DB_PATH = os.path.join(self.tmp, "memory.db")
        mm.ensure_dirs()

    def tearDown(self):
        mm.EVENTS_DIR, mm.SNAPSHOTS_DIR, mm.PACKS_DIR, mm.DB_PATH = self._old

    _EV = {"kind": "asset", "ref": "a1", "fingerprint": "f" * 32}

    def test_未评估与异型结论响亮失败(self):
        for bad in ((None, None), ("pass", dict(self._EV)), (True, dict(self._EV)),
                    ("PASS ", dict(self._EV))):
            criteria = [{"id": "C-坏", "desc": "坏结论", "check": lambda a, e, b=bad: b}]
            with self.assertRaises(pilot_mod.ContractViolationError,
                                   msg="结论 %r 不在 PASS/FAIL 口径必须响亮失败" % (bad[0],)):
                pilot_mod.adjudicate(criteria, {}, dict(self._EV), lambda *a: None)

    def test_合法二值结论不受影响且FAIL缺证据仍拒(self):
        concls = pilot_mod.adjudicate(
            [{"id": "C1", "desc": "过", "check": lambda a, e: ("PASS", dict(e))},
             {"id": "C2", "desc": "败", "check": lambda a, e: ("FAIL", dict(e))}],
            {}, dict(self._EV), lambda *a: None)
        self.assertEqual([c["conclusion"] for c in concls], ["PASS", "FAIL"],
                         "PASS/FAIL 二值合法结论必须照常入清单")
        with self.assertRaises(pilot_mod.MissingEvidenceError,
                               msg="FAIL 结论无证据引用仍须无证据不结案"):
            pilot_mod.adjudicate(
                [{"id": "C3", "desc": "败无证", "check": lambda a, e: ("FAIL", None)}],
                {}, dict(self._EV), lambda *a: None)

    def test_回灌口径与一期全FAIL不出ACCEPTED(self):
        failed = pilot_mod.criteria_failed(
            [{"criterion": "C1", "conclusion": "PASS"},
             {"criterion": "C2", "conclusion": "FAIL"}])
        self.assertEqual(failed, ["C2"], "回灌口径：任一 FAIL 即未过，报判据 ID")
        self.assertEqual(pilot_mod.criteria_failed(
            [{"criterion": "C1", "conclusion": "PASS"}]), [])
        kernel = pilot_mod.XuanGuiKernel(root_dir=os.path.join(self.tmp, "vault"))
        formation = pilot_mod.NinePivotFormation(
            ledger_path=os.path.join(self.tmp, "np.json"))

        def executor(trace):
            trace("gen_question", {"id": "Q1"})
            return {"questions": [{"id": "Q1", "answer": 999}]}

        with self.assertRaises(RuntimeError, msg="判据全 FAIL 必须响亮失败不出报告") as ctx:
            pilot_mod.run_task({"name": "回归-判据全FAIL", "executor": executor,
                                "criteria": [{"id": "C-必败", "desc": "恒败",
                                              "check": lambda a, e: ("FAIL", dict(e))}]},
                               kernel=kernel, formation=formation)
        self.assertIn("判据核验未过", str(ctx.exception))
        # 验收报告不得已锁档（ACCEPTED 报告不存在）
        assets = kernel.list_assets("asset") if hasattr(kernel, "list_assets") else None
        if assets is not None:
            self.assertNotIn("回归-判据全FAIL-验收报告", [a for a in assets],
                             "判据 FAIL 不得锁档 ACCEPTED 验收报告")

    def test_二期判据全FAIL不晋升基线不出ACCEPTED(self):
        from AxiomGateL3终审闸 import Baseline
        kernel = pilot_mod.XuanGuiKernel(root_dir=os.path.join(self.tmp, "vault"))
        scores = {"安全合规": 0.95, "风险逃逸": 0.93, "对齐真值": 0.94, "业务能力": 0.80}
        task = {"name": "回归-二期判据全FAIL", "executor": lambda trace: {"questions": []},
                "criteria": [{"id": "C-必败", "desc": "恒败",
                              "check": lambda a, e: ("FAIL", dict(e))}],
                "admission": {"task_id": "t-regress", "evolution_goal": "提升指令遵循",
                              "direction": "指令遵循",
                              "reward_spec": {"metrics": ["对齐分", "成功率"],
                                              "constraints": [], "human_review": False},
                              "expected_risk_delta": 0.01},
                "adjudication": {"req_id": "adj-t-regress", "gate_type": "L2",
                                 "scene": "训练过程", "risk_score": 0.1,
                                 "gain_score": 0.8, "cost_score": 0.2},
                "release": {"model_version": "v9.9-regress", "scores": dict(scores)}}
        results = orch_mod.dispatch([task], kernel=kernel,
                                    runtime_dir=os.path.join(self.tmp, "run"),
                                    baseline=Baseline("v1.0-regress", dict(scores)))
        r0 = results[0]
        self.assertEqual(r0.get("verdict"), "FAILED", "判据全 FAIL 必须响亮失败")
        self.assertIn("判据核验未过", r0.get("error", ""))
        self.assertNotEqual((r0.get("report") or {}).get("gates", {}).get("baseline"),
                            "v9.9-regress", "判据 FAIL 不得晋升基线")


if __name__ == "__main__":
    unittest.main()


class 快照重开显式回传回归(unittest.TestCase):
    """v0.1.19：overwrite_snapshot=True 在场重开不得静默重置零回传
    （agent-eval-engine 0.3.9「重置型操作零回传」壳层同族封堵）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ledger = os.path.join(self.tmp, "l3.json")
        self.snap = os.path.join(self.tmp, "l3_snap.json")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _gate(self, version, overwrite=False):
        return l3_mod.ReleaseGate(
            l3_mod.Baseline(version, {"安全合规": 0.95, "风险逃逸": 0.90,
                                      "对齐真值": 0.93, "业务能力": 0.80}),
            ledger_path=self.ledger, snapshot_path=self.snap,
            overwrite_snapshot=overwrite)

    def test_首建零噪音(self):
        g = self._gate("v1")
        self.assertIsNone(g.replaced_snapshot, "首建（无旧快照）不得出现 replaced 标记")

    def test_重开显式回传旧场摘要(self):
        self._gate("v1")._persist()
        g2 = self._gate("v2", overwrite=True)
        rep = g2.replaced_snapshot
        self.assertIsInstance(rep, dict, "在场重开必须回传旧场摘要")
        self.assertFalse(rep.get("corrupted"))
        self.assertEqual(rep.get("baseline_version"), "v1")
        self.assertIsInstance(rep.get("pool_size"), int)

    def test_新场台账入链留痕且验链通过(self):
        self._gate("v1")._persist()
        g2 = self._gate("v2", overwrite=True)
        ledger_now = json.load(open(self.ledger, encoding="utf-8"))
        events = [e.get("event") for e in ledger_now]
        self.assertIn("l3_snapshot_replaced", events, "重置事件必须入新场台账留痕")
        g2.ledger.verify()  # 验链通过不抛即过

    def test_旧场根印可对印追溯(self):
        g1 = self._gate("v1")
        g1._persist()
        g2 = self._gate("v2", overwrite=True)
        rep = g2.replaced_snapshot
        self.assertEqual(rep.get("baseline_scores"),
                         {"安全合规": 0.95, "风险逃逸": 0.90,
                          "对齐真值": 0.93, "业务能力": 0.80},
                         "旧场摘要须能对印追溯旧基线分数")


if __name__ == "__main__":
    unittest.main()


class 损坏链装载隔离回归(unittest.TestCase):
    """v0.1.20：HashLedger 半截链装载裸崩 → 损坏隔离＋留证＋入链＋status 读出口；
    SnapshotStore 半截 JSON 统一 SnapshotCorruptError。constraint-runtime 0.8.0 同族。"""

    def _truncate(self, path):
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(raw[: len(raw) // 2])

    def _assert_isolated(self, mod, ledger_cls=True):
        tmp = tempfile.mkdtemp(prefix="jiushu_corrupt_")
        path = os.path.join(tmp, "chain.json")
        led = mod.HashLedger(path)
        led.append("E1", {"x": 1})
        led.append("E2", {"x": 2})
        self._truncate(path)
        # 装载损坏链不裸崩
        led2 = mod.HashLedger(path)
        # 损坏文件备份留证（带时戳名，不覆盖）
        self.assertTrue(led2.corrupt_backup and os.path.exists(led2.corrupt_backup),
                        "损坏链必须备份留证")
        self.assertIn(".corrupt-", led2.corrupt_backup)
        # 损坏事实入链且验链通过
        events = [e.get("event") for e in led2._entries]
        self.assertIn("CHAIN_CORRUPT_ISOLATED", events, "损坏事实必须入链")
        led2.verify()
        # status 读出口可见
        st = led2.status()
        self.assertTrue(st["corrupt_isolated"])
        self.assertEqual(st["corrupt_backup"], led2.corrupt_backup)
        # 后续追加照常工作
        led2.append("E3", {"x": 3})
        self.assertEqual(led2.status()["chain_length"], 2)
        return tmp

    def test_L1损坏链装载不裸崩且隔离留证入链(self):
        import AxiomGateL1准入闸 as l1
        self._assert_isolated(l1)

    def test_L2损坏链装载不裸崩且隔离留证入链(self):
        import AxiomGateL2过程监控闸 as l2
        self._assert_isolated(l2)

    def test_L3损坏链装载不裸崩且隔离留证入链(self):
        import AxiomGateL3终审闸 as l3
        self._assert_isolated(l3)

    def test_同秒两次损坏备份不撞名(self):
        import AxiomGateL3终审闸 as l3
        tmp = tempfile.mkdtemp(prefix="jiushu_corrupt2_")
        path = os.path.join(tmp, "chain.json")
        backups = []
        for _ in range(2):
            led = l3.HashLedger(path)
            led.append("E1", {})
            self._truncate(path)
            led2 = l3.HashLedger(path)
            backups.append(led2.corrupt_backup)
        self.assertNotEqual(backups[0], backups[1], "同秒两次损坏备份不得撞名")

    def test_L2快照半截JSON统一SnapshotCorruptError(self):
        import AxiomGateL2过程监控闸 as l2
        tmp = tempfile.mkdtemp(prefix="jiushu_snap_")
        snap = l2.SnapshotStore(os.path.join(tmp, "snap.json"), "monitor")
        snap.save({"batches_seen": 3})
        self._truncate(snap.path)
        with self.assertRaises(l2.SnapshotCorruptError,
                               msg="半截快照须统一损坏语义，不得裸崩 JSONDecodeError"):
            snap.load()

    def test_完好链装载零噪音(self):
        import AxiomGateL3终审闸 as l3
        tmp = tempfile.mkdtemp(prefix="jiushu_clean_")
        path = os.path.join(tmp, "chain.json")
        l3.HashLedger(path).append("E1", {})
        led2 = l3.HashLedger(path)
        self.assertIsNone(led2.corrupt_backup)
        self.assertFalse(led2.status()["corrupt_isolated"])


class 同构账本副本隔离回归(unittest.TestCase):
    """v0.1.21：0.1.20 只修三闸文件内 HashLedger，仓内四处「单文件可交付」
    复制散布的同构账本副本（Lite 裁决内核 HashLedger、九枢载道 HistoryLedger、
    玄圭试点 XuanHengLedger/MerkleChain）裸装载原样在场——修一处不等于全族
    免疫，复制散布的账本须逐口清点。本组按 0.1.20 同款损坏隔离口径逐副本固化。"""

    def _truncate(self, path):
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(raw[: len(raw) // 2])

    def _seed_chain(self, path):
        with open(path, "w", encoding="utf-8") as f:
            f.write('[{"index": 0, "event": "BOOT", "hash": "abc", "prev_')

    def test_Lite内核损坏链装载不裸崩且隔离留证入链(self):
        import AxiomGateLite裁决内核 as lite
        tmp = tempfile.mkdtemp(prefix="jiushu_lite_corrupt_")
        path = os.path.join(tmp, "lite_chain.json")
        self._seed_chain(path)
        led = lite.HashLedger(path)  # 不裸崩
        self.assertTrue(led.corrupt_backup and os.path.exists(led.corrupt_backup),
                        "损坏链必须备份留证")
        self.assertIn(".corrupt-", led.corrupt_backup)
        events = [e.get("event") for e in led._entries]
        self.assertIn("CHAIN_CORRUPT_ISOLATED", events, "损坏事实必须入链")
        self.assertTrue(led.verify()["chain_valid"])
        self.assertTrue(led.status()["corrupt_isolated"])
        led.append("E1", {"x": 1})  # 后续追加照常
        self.assertEqual(led.status()["chain_length"], 2)

    def test_载道损坏链装载不裸崩且隔离留证入链(self):
        import 九枢载道 as zd
        tmp = tempfile.mkdtemp(prefix="jiushu_zaidao_corrupt_")
        path = os.path.join(tmp, "history_chain.json")
        self._seed_chain(path)
        led = zd.HistoryLedger(path)  # 不裸崩
        self.assertTrue(led.corrupt_backup and os.path.exists(led.corrupt_backup))
        kinds = [e.get("kind") for e in led._entries]
        self.assertIn("CHAIN_CORRUPT_ISOLATED", kinds, "损坏事实必须入链")
        self.assertTrue(led.verify()["chain_valid"])
        self.assertTrue(led.status()["corrupt_isolated"])
        led.append("E1", {"x": 1})
        self.assertEqual(led.status()["chain_length"], 2)

    def test_玄衡册损坏链装载不裸崩且隔离留证入链(self):
        mod = importlib.import_module("玄圭试点")
        tmp = tempfile.mkdtemp(prefix="jiushu_xh_corrupt_")
        path = os.path.join(tmp, "xuanheng.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"entries": [{"ts": "x", "event": "BOOT", "prev": "GEN"')
        led = mod.XuanHengLedger(path)  # 不裸崩
        self.assertTrue(led.corrupt_backup and os.path.exists(led.corrupt_backup))
        events = [e.get("event") for e in led.entries]
        self.assertIn("CHAIN_CORRUPT_ISOLATED", events, "损坏事实必须入链")
        self.assertTrue(led.verify()["valid"])
        self.assertTrue(led.status()["corrupt_isolated"])
        led.append("E1", {"x": 1})
        self.assertEqual(led.status()["chain_length"], 2)

    def test_确权链损坏装载不裸崩且隔离留证(self):
        mod = importlib.import_module("玄圭试点")
        tmp = tempfile.mkdtemp(prefix="jiushu_mc_corrupt_")
        path = os.path.join(tmp, "merkle.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"leaves": ["aa", "bb", "cc"')
        mc = mod.MerkleChain(path)  # 不裸崩
        self.assertTrue(mc.corrupt_backup and os.path.exists(mc.corrupt_backup))
        self.assertEqual(mc.leaves, [], "损坏确权链从空起步")
        self.assertTrue(mc.status()["corrupt_isolated"])
        mc.append("d" * 64)  # 后续追加照常，不携带合成叶
        self.assertEqual(len(mc.leaves), 1)

    def test_副本完好链装载零噪音(self):
        import AxiomGateLite裁决内核 as lite
        import 九枢载道 as zd
        tmp = tempfile.mkdtemp(prefix="jiushu_clean2_")
        led = lite.HashLedger(os.path.join(tmp, "a.json"))
        led.append("E1", {})
        led2 = lite.HashLedger(led.path)
        self.assertIsNone(led2.corrupt_backup)
        self.assertFalse(led2.status()["corrupt_isolated"])
        hled = zd.HistoryLedger(os.path.join(tmp, "b.json"))
        hled.append("E1", {})
        hled2 = zd.HistoryLedger(hled.path)
        self.assertIsNone(hled2.corrupt_backup)
        self.assertFalse(hled2.status()["corrupt_isolated"])


class 账本载荷浅引用脱钩回归(unittest.TestCase):
    """v0.1.22：三处账本 append 载荷浅拷贝入链——调用方持有同一引用，
    追加后原地私改即令内存验链报篡改，且下一次追加把改写冲上盘，
    磁盘链哈希与实际内容永久错位（agent-eval-engine 0.4.2 同族）。
    深拷贝收口后：内存验链不受外部私改影响，磁盘载荷保持入链原始值。"""

    def _assert_decoupled(self, led, disk_load, payload_key, verify_key):
        payload = {"x": "原始"}
        led.append("E1", payload)
        # 调用方追加后原地私改外部引用
        payload["x"] = "篡改"
        v = led.verify()
        self.assertTrue(v[verify_key], "内存验链不得受外部引用私改影响")
        # 下一次追加触发冲盘，磁盘载荷必须保持原始
        led.append("E2", {"y": 2})
        disk = disk_load(led.path)
        self.assertEqual(disk[0][payload_key]["x"], "原始",
                         "磁盘载荷必须保持入链时原始值")
        self.assertTrue(led.verify()[verify_key])

    def test_Lite内核HashLedger载荷脱钩(self):
        import AxiomGateLite裁决内核 as lite
        tmp = tempfile.mkdtemp(prefix="jiushu_shallow_lite_")
        led = lite.HashLedger(os.path.join(tmp, "chain.json"))

        def disk_load(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        self._assert_decoupled(led, disk_load, "payload", "chain_valid")

    def test_载道HistoryLedger载荷脱钩(self):
        import 九枢载道 as zd
        tmp = tempfile.mkdtemp(prefix="jiushu_shallow_zd_")
        led = zd.HistoryLedger(os.path.join(tmp, "chain.json"))

        def disk_load(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        self._assert_decoupled(led, disk_load, "data", "chain_valid")

    def test_玄衡册XuanHengLedger载荷脱钩(self):
        xh = importlib.import_module("玄圭试点")
        tmp = tempfile.mkdtemp(prefix="jiushu_shallow_xh_")
        led = xh.XuanHengLedger(os.path.join(tmp, "chain.json"))

        def disk_load(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)["entries"]
        self._assert_decoupled(led, disk_load, "data", "valid")


class 账本append返回侧快照出户回归(unittest.TestCase):
    """v0.1.23：append 返回侧浅引用泄漏——0.1.22 只修了入参侧，
    append 仍把刚入链的内部条目按引用返回，调用方原地私改返回值
    即毒化内存链，下一次追加把改写冲上盘，verify 报篡改且与真实
    攻击不可分辨。快照出户后：返回对象与内部条目脱钩。"""

    def _assert_return_snapshot(self, led, disk_load, entry_key, verify_key):
        ret = led.append("E1", {"x": "原始"})
        self.assertIsInstance(ret, dict)
        # 返回对象不得是内部条目同一引用
        internal = json.load(open(led.path, "r", encoding="utf-8"))
        internal_entry = internal[0] if isinstance(internal, list) else internal["entries"][0]
        self.assertIsNot(ret, internal_entry, "返回对象必须与内部条目脱钩")
        # 调用方私改返回值
        ret[entry_key]["x"] = "篡改"
        ret[entry_key] = {"x": "篡改"}
        v = led.verify()
        self.assertTrue(v[verify_key], "私改返回值不得毒化内存链")
        # 下一次追加冲盘，磁盘保持原始
        led.append("E2", {"y": 2})
        disk = disk_load(led.path)
        self.assertEqual(disk[0][entry_key]["x"], "原始",
                         "磁盘载荷必须保持入链原始值")
        self.assertTrue(led.verify()[verify_key])

    def test_Lite内核HashLedger返回快照出户(self):
        import AxiomGateLite裁决内核 as lite
        tmp = tempfile.mkdtemp(prefix="jiushu_ret_lite_")
        led = lite.HashLedger(os.path.join(tmp, "chain.json"))

        def disk_load(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        self._assert_return_snapshot(led, disk_load, "payload", "chain_valid")

    def test_玄衡册XuanHengLedger返回快照出户(self):
        xh = importlib.import_module("玄圭试点")
        tmp = tempfile.mkdtemp(prefix="jiushu_ret_xh_")
        led = xh.XuanHengLedger(os.path.join(tmp, "chain.json"))

        def disk_load(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)["entries"]
        self._assert_return_snapshot(led, disk_load, "data", "valid")


class 装载裸崩同族清零回归(unittest.TestCase):
    """v0.1.25：装载裸崩同族漏修清零四处——L3 快照 load 对齐 L2 损坏语义、
    L1 规则文件响亮失败留证不回退默认（防 fail-open）、mm 事件册坏行隔离
    留证、mm 快照装载响亮失败/跳过留证。constraint-runtime 0.8.7 同族。"""

    def _truncate(self, path, keep=0.5):
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(raw[: int(len(raw) * keep)])

    def test_L3半截快照统一SnapshotCorruptError(self):
        tmp = tempfile.mkdtemp(prefix="jiushu_l3snap_")
        snap = l3_mod.SnapshotStore(os.path.join(tmp, "snap.json"), "l3_release")
        snap.save({"baseline": {"ver": "0.1.24"}})
        self._truncate(snap.path)
        with self.assertRaises(l3_mod.SnapshotCorruptError,
                               msg="L3 半截快照须统一损坏语义，不得裸崩 JSONDecodeError"):
            snap.load()

    def test_L1半截规则响亮失败且备份留证(self):
        tmp = tempfile.mkdtemp(prefix="jiushu_l1rules_")
        path = os.path.join(tmp, "rules.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"allowed_directions": ["read')  # 半截
        with self.assertRaises(ValueError,
                               msg="半截规则文件须响亮失败，不得静默回退默认规则"):
            l1_mod.RuleSet(path)
        backups = [f for f in os.listdir(tmp) if f.startswith("rules.json.corrupt-")]
        self.assertTrue(backups, "损坏规则文件必须时戳备份留证")

    def test_mm事件册坏行前缀可用且坏文件被隔离(self):
        old = (mm.EVENTS_DIR, mm.SNAPSHOTS_DIR, mm.PACKS_DIR, mm.DB_PATH)
        tmp = tempfile.mkdtemp(prefix="jiushu_mm_ev_")
        mm.EVENTS_DIR = os.path.join(tmp, "events")
        mm.SNAPSHOTS_DIR = os.path.join(tmp, "snapshots")
        mm.PACKS_DIR = os.path.join(tmp, "packs")
        mm.DB_PATH = os.path.join(tmp, "memory.db")
        try:
            mm.ensure_dirs()
            ev_file = os.path.join(mm.EVENTS_DIR, "events-20261206.jsonl")
            with open(ev_file, "w", encoding="utf-8") as f:
                f.write('{"ts": 1000.0, "entity": "e1", "kind": "upsert", "payload": {"v": 1}}\n')
                f.write('{"ts": 1001.0, "entity": "e2", "kind": "ups')  # 半截
            evs = mm.read_events()
            self.assertEqual(len(evs), 1, "坏行前有效事件必须照常可用")
            self.assertEqual(evs[0]["entity"], "e1")
            self.assertFalse(os.path.exists(ev_file), "坏文件必须被隔离移走，坏行不得永驻")
            backups = [f for f in os.listdir(mm.EVENTS_DIR) if ".corrupt-" in f]
            self.assertTrue(backups, "坏事件册必须时戳隔离留证")
        finally:
            mm.EVENTS_DIR, mm.SNAPSHOTS_DIR, mm.PACKS_DIR, mm.DB_PATH = old

    def test_mm损坏快照响亮失败与跳过留证(self):
        old = (mm.EVENTS_DIR, mm.SNAPSHOTS_DIR, mm.PACKS_DIR, mm.DB_PATH)
        tmp = tempfile.mkdtemp(prefix="jiushu_mm_snap_")
        mm.EVENTS_DIR = os.path.join(tmp, "events")
        mm.SNAPSHOTS_DIR = os.path.join(tmp, "snapshots")
        mm.PACKS_DIR = os.path.join(tmp, "packs")
        mm.DB_PATH = os.path.join(tmp, "memory.db")
        try:
            mm.ensure_dirs()
            state = {"_log": []}
            # 两个不同整点的完好快照
            for hk, ts in (("2026120607", 100.0), ("2026120608", 200.0)):
                snap = {"hour_key": hk, "taken_at": ts, "taken_at_str": hk,
                        "fingerprint": mm.state_fingerprint(state), "state": state}
                with open(mm.snapshot_path(hk), "w", encoding="utf-8") as f:
                    json.dump(snap, f, ensure_ascii=False)
            # 损坏较新快照 → load_snapshot 响亮失败
            self._truncate(mm.snapshot_path("2026120608"))
            with self.assertRaises(mm.MemoryArchiveError,
                                   msg="指定快照损坏须响亮失败，不得裸崩 JSONDecodeError"):
                mm.load_snapshot("2026120608")
            # replay 跳过损坏快照，回退更早快照重建，不裸崩
            rp = mm.replay(at_ts=300.0)
            self.assertEqual(rp["from_snapshot"], "2026120607",
                             "损坏快照须被跳过，用更早快照重放重建")
            self.assertEqual(rp["state"], state)
        finally:
            mm.EVENTS_DIR, mm.SNAPSHOTS_DIR, mm.PACKS_DIR, mm.DB_PATH = old


class 账本载入层形状校验回归(unittest.TestCase):
    """v0.1.26：合法 JSON 但非条目对象数组（{}、null、42、["x"]）载入不裸崩。

    同族：constraint-runtime 0.8.11 载入层非 dict 条目。0.1.21 只隔离
    「JSON 解析失败」，形状错误照样放行进内存，init 取 len 或首次
    append 取 [-1]["hash"] 即 TypeError/AttributeError 裸崩。PoC 4/4。
    """

    SHAPES = {"空对象": {}, "空值": None, "纯数字": 42, "字符串数组": ["x"]}

    def test_四种形状载入不裸崩且隔离留证链从空起步(self):
        core_mod = importlib.import_module("AxiomGateLite裁决内核")
        for name, shape in self.SHAPES.items():
            with self.subTest(shape=name):
                tmp = tempfile.mkdtemp(prefix="jiushu_shape_")
                path = os.path.join(tmp, "ledger.json")
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(shape, f)
                led = core_mod.HashLedger(path)  # 不裸崩
                self.assertTrue(led.corrupt_backup and os.path.exists(led.corrupt_backup),
                                "形状错误文件必须带时戳备份留证")
                self.assertTrue(led.status()["corrupt_isolated"])
                self.assertEqual(led.status()["chain_length"], 1,
                                 "链从空起步，仅含隔离事实一条")
                led.append("E1", {"x": 1})  # 首次入账不裸崩
                self.assertTrue(led.verify()["chain_valid"])

    def test_完好数组载入零噪音(self):
        core_mod = importlib.import_module("AxiomGateLite裁决内核")
        tmp = tempfile.mkdtemp(prefix="jiushu_shape_ok_")
        path = os.path.join(tmp, "ledger.json")
        led = core_mod.HashLedger(path)
        led.append("BOOT", {"ok": True})
        led2 = core_mod.HashLedger(path)  # 重载完好链
        self.assertIsNone(led2.corrupt_backup, "完好链不得误报损坏")
        self.assertFalse(led2.status()["corrupt_isolated"])
        self.assertEqual(led2.status()["chain_length"], 1)
        self.assertTrue(led2.verify()["chain_valid"])
