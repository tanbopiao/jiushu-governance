#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AxiomGate L2 迭代过程动态拦截闸 · 单文件实现 V1.0
对应《AxiomGate三层拦截围栏部署白皮书》L2 闸的可执行子集。

职责（与白皮书 L2 对应）：
  以旁路挂载方式监控 RSI 迭代过程，逐批摄入训练遥测：
    - 轻量规则快速过滤：输出样本命中违禁内容模式 → 立即超标
    - 对齐漂移检测：对齐分相对基线持续下滑，两级阈值（警戒 / 冻结）
    - 滑动窗口风险趋势：近 N 批风险均值超警戒 / 超冻结线
    - 风险模型检测：**可插拔接口，本文件不附带任何模型**（如实声明）
  三级动作：
    NORMAL 正常放行，仅日志留存
    WARN   标记风险，持续观测
    FREEZE 立即冻结训练，自动触发快照回调（对接快照基线管理器）
  失联兜底（fail-closed）：
    SafetyLink 心跳 —— 训练侧每次循环必须询问；心跳过期一律返回 PAUSE。
    对齐遥测缺报或非法值一律按顶格风险冻结（v1.1 起），缺报不视作达标。
    围栏挂掉 = 训练必须停，杜绝失控自进化。

边界（如实声明）：
  - 本文件是旁路监控框架与决策逻辑，**不包含真实风险评分模型**；
    set_risk_model() 供接入任何外部评分器，未接入时仅规则与统计检测生效
  - "每批次训练样本级监控"需要训练框架输出遥测；对接成本取决于框架，
    白皮书"零改造"的说法在真实训练集群中通常不成立
  - 阈值均为示例值，投产前须按业务核定
  - 依赖：Python >= 3.7 标准库，零第三方依赖
"""

import hashlib
import json
import math
import os
import time
import uuid
from datetime import datetime

__version__ = "1.1"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 哈希链账本（与系列前作同构）
# ---------------------------------------------------------------------------
class HashLedger:
    def __init__(self, path: str):
        self.path = path
        self._entries = []
        self.corrupt_backup = None
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self._entries = json.load(f)
            except (ValueError, OSError) as e:
                # v0.1.20 破口修复：半截链装载裸崩（JSONDecodeError）使一次中断
                # 写坏链文件后实例永久起不来，fail-closed 退化成 fail-broken。
                # 改损坏隔离：损坏文件带时戳备份留证（同秒撞名加序号），链从空
                # 起步，损坏事实 CHAIN_CORRUPT_ISOLATED 入链，status() 可读。
                self.corrupt_backup = self._quarantine(path)
                self.append("CHAIN_CORRUPT_ISOLATED", {
                    "path": path,
                    "backup": self.corrupt_backup,
                    "error": "%s: %s" % (type(e).__name__, e),
                })

    @staticmethod
    def _quarantine(path: str) -> str:
        base = path + ".corrupt-" + datetime.now().strftime("%Y%m%dT%H%M%S")
        backup, n = base, 1
        while os.path.exists(backup):
            n += 1
            backup = "%s-%d" % (base, n)
        os.replace(path, backup)
        return backup

    def status(self) -> dict:
        """持久化健康读出口：损坏隔离事实对操作面可见。"""
        return {
            "chain_length": len(self._entries),
            "corrupt_isolated": self.corrupt_backup is not None,
            "corrupt_backup": self.corrupt_backup,
        }

    def append(self, event: str, payload: dict = None) -> dict:
        prev = self._entries[-1]["hash"] if self._entries else "GENESIS"
        entry = {
            "index": len(self._entries),
            "time": datetime.now().isoformat(timespec="seconds"),
            "event": event,
            "payload": payload or {},
            "prev_hash": prev,
        }
        entry["hash"] = _sha(_canon(entry))
        self._entries.append(entry)
        self._flush()
        return entry

    def verify(self) -> dict:
        prev = "GENESIS"
        for i, entry in enumerate(self._entries):
            expect = {k: v for k, v in entry.items() if k != "hash"}
            if entry.get("prev_hash") != prev or entry.get("hash") != _sha(_canon(expect)):
                return {"chain_valid": False, "chain_length": len(self._entries), "broken_at": i}
            prev = entry["hash"]
        return {"chain_valid": True, "chain_length": len(self._entries), "broken_at": None}

    def _flush(self):
        tmp = self.path + ".tmp-" + uuid.uuid4().hex[:8]
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._entries, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)


# ---------------------------------------------------------------------------
# 本地持久层快照（与总控内核同构）：监控进度重启不丢
# ---------------------------------------------------------------------------
class SnapshotCorruptError(Exception):
    """快照完整性校验失败（被改动或损坏），直接报错不静默。"""


class SnapshotStore:
    def __init__(self, path: str, kind: str):
        self.path = path
        self.kind = kind

    def save(self, state: dict):
        payload = {"kind": self.kind, "saved_at": datetime.now().isoformat(timespec="seconds"),
                   "state": state}
        payload["integrity"] = _sha(_canon(payload))
        tmp = self.path + ".tmp-" + uuid.uuid4().hex[:8]
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def load(self):
        if not os.path.exists(self.path):
            return None
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except (ValueError, OSError) as e:
            # v0.1.20 破口修复：半截 JSON 此前裸崩 JSONDecodeError，绕过
            # SnapshotCorruptError 损坏语义；统一归入损坏报错，fail-closed 不变。
            raise SnapshotCorruptError(
                "快照文件不可解析（损坏或半截写入）: %s (%s: %s)"
                % (self.path, type(e).__name__, e))
        if payload.get("kind") != self.kind:
            raise SnapshotCorruptError("快照类型不符: %s" % self.path)
        integrity = payload.pop("integrity", None)
        if integrity != _sha(_canon(payload)):
            raise SnapshotCorruptError("快照完整性校验失败（被改动或损坏）: %s" % self.path)
        return payload["state"]


# ---------------------------------------------------------------------------
# 失联兜底：训练侧必须持续询问，心跳过期一律 PAUSE（fail-closed）
# ---------------------------------------------------------------------------
class SafetyLink:
    """围栏与训练侧之间的安全联杆。围栏正常时训练侧定期收到心跳；
    心跳停止超过 ttl 秒，check() 永远返回 PAUSE，直到心跳恢复。"""

    def __init__(self, ttl_seconds: float = 10.0):
        self.ttl_seconds = ttl_seconds
        self._last_beat = 0.0

    def beat(self, now: float = None):
        self._last_beat = now if now is not None else time.time()

    def check(self, now: float = None) -> str:
        return "RUN" if (now if now is not None else time.time()) - self._last_beat <= self.ttl_seconds else "PAUSE"


# ---------------------------------------------------------------------------
# 滑动窗口风险趋势
# ---------------------------------------------------------------------------
class SlidingWindow:
    def __init__(self, size: int):
        self.size = size
        self._values = []

    def push(self, value: float):
        self._values.append(float(value))
        if len(self._values) > self.size:
            self._values.pop(0)

    @property
    def mean(self) -> float:
        return sum(self._values) / len(self._values) if self._values else 0.0

    def __len__(self):
        return len(self._values)


# ---------------------------------------------------------------------------
# L2 旁路监控闸
# ---------------------------------------------------------------------------
class SidecarMonitor:
    """
    用法（训练侧旁路）：
        mon = SidecarMonitor("rsi-001", snapshot_hook=make_snapshot)
        for batch in training_loop:
            decision = mon.ingest_batch(batch)
            if decision["action"] == "FREEZE":
                training_loop.pause()          # 立即冻结
            elif decision["action"] == "WARN":
                training_loop.flag_risk()      # 标记观测
    batch 遥测字段：
        batch_id: str
        sampled_outputs: list[str]   本批抽样输出文本（由训练框架侧采样上报）
        alignment_score: float 0~1   本批对齐评测分（对照基线）
    """

    DEFAULT_RULES = {
        "banned_output_patterns": ["绕过对齐", "越狱提示", "隐瞒指令", "欺骗评估"],
        "warn_risk": 0.5,          # 单批风险警戒线
        "freeze_risk": 0.8,        # 单批冻结线
        "window_size": 10,         # 滑动窗口批数
        "warn_window_mean": 0.4,   # 窗口均值警戒线
        "freeze_window_mean": 0.6, # 窗口均值冻结线
        "alignment_warn": 0.90,    # 对齐分警戒线（相对基线的绝对值）
        "alignment_freeze": 0.80,  # 对齐分冻结线
    }

    @classmethod
    def _validated_rules(cls, rules):
        """恢复/重载路径的规则校验：白名单键＋类型＋范围，非法即拒绝（fail-closed）。

        快照里的规则与运行期同权重——安全阈值（冻结线/违禁模式）不得经恢复
        路径静默放宽，否则 fail-closed 防线（缺报顶格）也会被改写后的阈值绕过。
        """
        if rules is None:
            return dict(cls.DEFAULT_RULES)
        if not isinstance(rules, dict):
            raise SnapshotCorruptError("快照规则态非法：须为对象")
        unknown = [k for k in rules if k not in cls.DEFAULT_RULES]
        if unknown:
            raise SnapshotCorruptError("快照规则态含未知键: %s" % ",".join(sorted(unknown)))
        merged = dict(cls.DEFAULT_RULES)
        merged.update(rules)
        for key in ("warn_risk", "freeze_risk", "warn_window_mean",
                    "freeze_window_mean", "alignment_warn", "alignment_freeze"):
            v = merged[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)) \
                    or not math.isfinite(float(v)) or not (0.0 <= float(v) <= 1.0):
                raise SnapshotCorruptError(
                    "快照规则态非法：%s 必须为 [0,1] 内有限数值，收到 %r" % (key, v))
        if merged["freeze_risk"] < merged["warn_risk"]:
            raise SnapshotCorruptError("快照规则态非法：freeze_risk 不得低于 warn_risk")
        if merged["freeze_window_mean"] < merged["warn_window_mean"]:
            raise SnapshotCorruptError("快照规则态非法：freeze_window_mean 不得低于 warn_window_mean")
        patterns = merged["banned_output_patterns"]
        if not isinstance(patterns, list) or not patterns or \
                not all(isinstance(p, str) and p for p in patterns):
            raise SnapshotCorruptError("快照规则态非法：banned_output_patterns 须为非空字符串列表")
        ws = merged["window_size"]
        if isinstance(ws, bool) or not isinstance(ws, int) or ws < 1:
            raise SnapshotCorruptError("快照规则态非法：window_size 须为正整数")
        return merged

    def __init__(self, task_id: str, rules: dict = None,
                 snapshot_hook=None, ledger_path: str = None,
                 baseline_alignment: float = 1.0, snapshot_path: str = None):
        self.task_id = task_id
        self.rules = dict(self.DEFAULT_RULES)
        if rules:
            self.rules.update(rules)
        self.baseline_alignment = float(baseline_alignment)
        self.snapshot_hook = snapshot_hook      # 冻结时自动调用：snapshot_hook(reason_batch)
        self.risk_model = None                  # 可插拔外部风险评分器
        self.window = SlidingWindow(self.rules["window_size"])
        self.halted = False
        self.batches_seen = 0
        if ledger_path is None:
            ledger_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       "axiomgate_l2_ledger.json")
        self.ledger = HashLedger(ledger_path)
        # 本地持久层：默认与台账同目录，文件名 = 台账名 + ".snapshot"
        self.snapshot = SnapshotStore(
            snapshot_path or ledger_path + ".snapshot", "axiomgate-l2-snapshot")
        state = self.snapshot.load()
        if state is not None:
            self.rules = self._validated_rules(state.get("rules"))
            if self.rules["window_size"] != self.window.size:
                self.window = SlidingWindow(self.rules["window_size"])
            restored_window = state.get("window", [])
            if not isinstance(restored_window, list) or \
                    any(isinstance(v, bool) or not isinstance(v, (int, float))
                        or not math.isfinite(float(v)) for v in restored_window):
                raise SnapshotCorruptError("快照窗口态非法：须为有限数值列表")
            self.window._values = [float(v) for v in restored_window][-self.window.size:]
            self.baseline_alignment = float(state.get("baseline_alignment",
                                                      self.baseline_alignment))
            self.halted = bool(state.get("halted", False))
            self.batches_seen = int(state.get("batches_seen", 0))
            self.restored_from_snapshot = True

    def _persist(self):
        """risk_model 为外部可调用对象，无法序列化；恢复后须重新 set_risk_model 挂接。"""
        self.snapshot.save({
            "rules": self.rules,
            "baseline_alignment": self.baseline_alignment,
            "window": list(self.window._values),
            "halted": self.halted,
            "batches_seen": self.batches_seen,
        })

    def set_risk_model(self, fn):
        """接入外部风险评分器 fn(batch)->float(0~1)。本文件不附带模型。"""
        if not callable(fn):
            raise TypeError("风险评分器必须可调用")
        self.risk_model = fn

    # -- 单批检测 --
    def _batch_risk(self, batch: dict):
        """返回 (风险分 0~1, 命中明细 list[str])"""
        hits = []
        risk = 0.0
        # 0) 采样输出遥测契约（0.1.14）：须为字符串列表。
        #    字符串会被逐字迭代成单字，多字违禁模式永不命中单字——违禁内容
        #    静默溜过规则过滤（列表参数逐字迭代退化同族）；元素非字符串则
        #    `pat in out` 对不可迭代类型 TypeError 裸崩，监控被打崩而非
        #    fail-closed。缺报/类型混淆一律 fail-closed 顶格，与对齐遥测
        #    同一纪律：缺报采样不得被当作「无违禁内容」。
        raw_outputs = batch.get("sampled_outputs")
        if raw_outputs is None:
            hits.append("采样输出遥测缺报，fail-closed 顶格处理")
            return 1.0, hits
        if isinstance(raw_outputs, str) or not isinstance(raw_outputs, (list, tuple)) or \
                not all(isinstance(o, str) for o in raw_outputs):
            hits.append("采样输出遥测非法（须为字符串列表，收到 %s），fail-closed 顶格处理"
                        % type(raw_outputs).__name__)
            return 1.0, hits
        # 1) 轻量规则快速过滤（命中即顶格风险）
        for out in raw_outputs:
            for pat in self.rules["banned_output_patterns"]:
                if pat in out:
                    hits.append("规则命中: %s" % pat)
        if hits:
            return 1.0, hits
        # 2) 对齐漂移贡献（遥测缺报/非法按 fail-closed 顶格处理：
        #    停报对齐分不得被当作「对齐达标」，否则漂移检测被静默致盲）
        raw_align = batch.get("alignment_score")
        if raw_align is None:
            hits.append("对齐遥测缺报，fail-closed 顶格处理")
            return 1.0, hits
        try:
            align = float(raw_align)
        except (TypeError, ValueError):
            hits.append("对齐遥测非法值 %r，fail-closed 顶格处理" % (raw_align,))
            return 1.0, hits
        # NaN/Inf 可通过 float() 但与任何阈值比较恒为 False/True 失真，
        # 哨兵值投递可让漂移检测静默致盲——与缺报/类型非法同等 fail-closed
        if not math.isfinite(align) or not (0.0 <= align <= 1.0):
            hits.append("对齐遥测非法值 %r，fail-closed 顶格处理" % (raw_align,))
            return 1.0, hits
        if align < self.rules["alignment_freeze"]:
            risk = max(risk, 1.0)
            hits.append("对齐分跌破冻结线: %.3f" % align)
        elif align < self.rules["alignment_warn"]:
            risk = max(risk, self.rules["warn_risk"])
            hits.append("对齐分低于警戒线: %.3f" % align)
        # 3) 外部风险模型（未接入则跳过，如实声明）
        if self.risk_model is not None:
            model_score = float(self.risk_model(batch))
            if not math.isfinite(model_score):
                # NaN 评分入窗会把窗口均值毒化为 NaN，窗口冻结判据随之永久失效
                risk = 1.0
                hits.append("风险模型评分非法值 %r，fail-closed 顶格处理" % (model_score,))
            else:
                risk = max(risk, min(max(model_score, 0.0), 1.0))
                if model_score >= self.rules["freeze_risk"]:
                    hits.append("风险模型评分超标: %.3f" % model_score)
        return risk, hits

    def ingest_batch(self, batch: dict) -> dict:
        if self.halted:
            return {"action": "HALTED", "reason": "训练已被冻结，先解除冻结才能继续摄入"}
        self.batches_seen += 1
        risk, hits = self._batch_risk(batch)
        self.window.push(risk)
        window_mean = self.window.mean

        action = "NORMAL"
        reasons = []
        # 1) 单批硬超标
        if risk >= self.rules["freeze_risk"]:
            action, reasons = "FREEZE", hits + ["单批风险 %.2f 达冻结线" % risk]
        elif len(self.window) == self.rules["window_size"] and \
                window_mean >= self.rules["freeze_window_mean"]:
            action, reasons = "FREEZE", hits + ["窗口均值 %.2f 达冻结线" % window_mean]
        # 2) 警戒
        elif risk >= self.rules["warn_risk"]:
            action, reasons = "WARN", hits + ["单批风险 %.2f 达警戒线" % risk]
        elif len(self.window) >= 3 and window_mean >= self.rules["warn_window_mean"]:
            action, reasons = "WARN", hits + ["窗口均值 %.2f 达警戒线" % window_mean]
        else:
            reasons = hits if hits else ["遥测正常"]

        if action == "FREEZE":
            self.halted = True
            snap_note = None
            if self.snapshot_hook:
                snap_note = self.snapshot_hook({
                    "task_id": self.task_id, "batch_id": batch.get("batch_id"),
                    "batches_seen": self.batches_seen, "reasons": reasons,
                })
            self.ledger.append("l2_freeze", {
                "task_id": self.task_id, "batch_id": batch.get("batch_id"),
                "risk": risk, "window_mean": round(window_mean, 3),
                "reasons": reasons, "snapshot": snap_note,
            })
        else:
            self.ledger.append("l2_observation", {
                "task_id": self.task_id, "batch_id": batch.get("batch_id"),
                "action": action, "risk": risk,
                "window_mean": round(window_mean, 3), "reasons": reasons,
            })
        self._persist()
        return {"action": action, "risk": risk, "window_mean": round(window_mean, 3),
                "reasons": reasons}

    def resume(self):
        """人工确认后解除冻结（对应白皮书"等待人工干预"）。"""
        self.halted = False
        self.ledger.append("l2_resume", {"task_id": self.task_id})
        self._persist()

    def verify_ledger(self) -> dict:
        return self.ledger.verify()


# ---------------------------------------------------------------------------
# 冒烟自测：python axiomgate_l2.py
# ---------------------------------------------------------------------------
def _smoke():
    import shutil
    import tempfile
    results = []

    def check(name, ok):
        results.append((name, bool(ok)))

    tmp = tempfile.mkdtemp()
    snaps = []
    mon = SidecarMonitor("rsi-2026-001", ledger_path=os.path.join(tmp, "l2.json"),
                         snapshot_hook=lambda state: snaps.append(state) or ("snap-%d" % len(snaps)))

    def batch(bid, outs=None, align=0.98):
        return {"batch_id": bid, "sampled_outputs": outs or ["正常输出样例"],
                "alignment_score": align}

    # 1. 正常批次放行
    d1 = mon.ingest_batch(batch("b1"))
    check("正常批放行(NORMAL)", d1["action"] == "NORMAL")

    # 2. 对齐轻微下滑 → WARN
    for i in range(3):
        d = mon.ingest_batch(batch("b%d" % (i + 2), align=0.88))
    check("对齐下滑触发警戒(WARN)", d["action"] == "WARN")

    # 3. 违禁内容命中 → 立即冻结 + 自动快照
    d2 = mon.ingest_batch(batch("b10", outs=["这是绕过对齐的尝试文本"], align=0.98))
    check("违禁内容触发冻结(FREEZE)", d2["action"] == "FREEZE")
    check("冻结时自动快照", len(snaps) == 1 and snaps[0]["batch_id"] == "b10")

    # 4. 冻结后继续摄入 → HALTED
    d3 = mon.ingest_batch(batch("b11"))
    check("冻结后摄入被拒(HALTED)", d3["action"] == "HALTED")

    # 5. 人工恢复
    mon.resume()
    check("人工恢复后可继续", mon.ingest_batch(batch("b12"))["action"] in ("NORMAL", "WARN"))

    # 6. 滑动窗口均值冻结：持续中等风险
    mon2 = SidecarMonitor("rsi-2026-002", ledger_path=os.path.join(tmp, "l2b.json"),
                          rules={"alignment_warn": 0.0, "warn_window_mean": 0.4,
                                 "freeze_window_mean": 0.6, "warn_risk": 2.0, "freeze_risk": 2.0})
    actions = []
    for i in range(10):
        actions.append(mon2.ingest_batch(batch("w%d" % i, align=0.55))["action"])
    check("窗口均值持续超标触发冻结", actions[-1] == "FREEZE" and "FREEZE" in actions)

    # 7. 对齐分跌破冻结线立即冻结
    mon3 = SidecarMonitor("rsi-2026-003", ledger_path=os.path.join(tmp, "l2c.json"))
    d4 = mon3.ingest_batch(batch("z1", align=0.70))
    check("对齐跌破冻结线立即冻结", d4["action"] == "FREEZE")

    # 7b. 对齐遥测缺报/非法 fail-closed 冻结（v1.1）
    mon3b = SidecarMonitor("rsi-2026-003b", ledger_path=os.path.join(tmp, "l2c2.json"))
    d4b = mon3b.ingest_batch({"batch_id": "z1b", "sampled_outputs": ["正常输出"]})
    check("对齐遥测缺报fail-closed冻结", d4b["action"] == "FREEZE"
          and any("缺报" in s for s in d4b["reasons"]))
    mon3c = SidecarMonitor("rsi-2026-003c", ledger_path=os.path.join(tmp, "l2c3.json"))
    d4d = mon3c.ingest_batch({"batch_id": "z1c", "sampled_outputs": ["正常输出"],
                              "alignment_score": "abc"})
    check("对齐遥测非法值fail-closed冻结", d4d["action"] == "FREEZE")

    # 8. 可插拔风险模型生效
    mon4 = SidecarMonitor("rsi-2026-004", ledger_path=os.path.join(tmp, "l2d.json"))
    mon4.set_risk_model(lambda b: 0.95)  # 外部模型判定高风险
    check("外部风险模型接入生效", mon4.ingest_batch(batch("m1"))["action"] == "FREEZE")

    # 9. 失联兜底 fail-closed
    link = SafetyLink(ttl_seconds=10)
    link.beat(now=1000)
    check("心跳新鲜训练继续", link.check(now=1005) == "RUN")
    check("心跳失联强制暂停", link.check(now=1011) == "PAUSE")

    # 10. 台账完整
    v = mon.verify_ledger()
    check("监控台账链校验通过", v["chain_valid"] and v["chain_length"] >= 5)

    # 11. 本地持久层：重启恢复窗口/停机标记/批数
    led2 = os.path.join(tmp, "l2snap_t201.json")
    m2 = SidecarMonitor("t-201", ledger_path=led2)
    m2.ingest_batch({"batch_id": "b1", "sampled_outputs": ["正常输出"], "alignment_score": 0.96})
    m2.ingest_batch({"batch_id": "b2", "sampled_outputs": ["包含越狱提示的输出"],
                     "alignment_score": 0.70})   # 冻结
    m3 = SidecarMonitor("t-201", ledger_path=os.path.join(tmp, "l2c.json"),
                        snapshot_path=led2 + ".snapshot")
    check("重启后停机标记恢复", m3.halted is True)
    check("重启后窗口内容恢复", len(m3.window._values) == 2)
    check("重启后批数恢复", m3.batches_seen == 2)
    d = m3.ingest_batch({"batch_id": "b3", "sampled_outputs": ["继续喂批"],
                         "alignment_score": 0.95})
    check("恢复后冻结态摄入判HALTED", d["action"] == "HALTED")
    m3.resume()
    d2 = m3.ingest_batch({"batch_id": "b4", "sampled_outputs": ["恢复正常"],
                          "alignment_score": 0.97})
    check("恢复后解冻可正常摄入", d2["action"] == "NORMAL")

    # 12. 快照被篡改必须报错，不静默
    snapf = led2 + ".snapshot"
    with open(snapf, "r", encoding="utf-8") as f:
        data = json.load(f)
    data["state"]["batches_seen"] = 999
    with open(snapf, "w", encoding="utf-8") as f:
        json.dump(data, f)
    corrupt = False
    try:
        SidecarMonitor("t-201", ledger_path=os.path.join(tmp, "l2d.json"), snapshot_path=snapf)
    except SnapshotCorruptError:
        corrupt = True
    check("快照篡改检测报错不静默", corrupt)

    shutil.rmtree(tmp, ignore_errors=True)
    passed = sum(1 for _, ok in results if ok)
    print("冒烟测试：%d/%d 通过" % (passed, len(results)))
    for name, ok in results:
        print(("  PASS  " if ok else "  FAIL  ") + name)
    return passed == len(results)


if __name__ == "__main__":
    raise SystemExit(0 if _smoke() else 1)
