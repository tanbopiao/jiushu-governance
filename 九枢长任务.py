#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
九枢长任务 · 异步派发与断点续跑 V0.1

诚实定位：
  - 二期（九枢二期编排.py）解决「派活与隔离」，但派活是同步的——派出去原地等结果。
    本模块补长任务三件事：
      1) 异步派发：submit 派完即返回（任务号立取），工位子进程后台跑全链，
         跑完把验收报告锁档回填台账；
      2) 断点续跑：七步（准入/执行/锁档/裁决/终审/判据/验真）逐步落检查点，
         中途被杀后 resume 从上一步续跑，已完成步骤不重跑（留痕不重复）；
      3) 进度可查：status 随时报每件长活的进度（n/7）、当前步、耗时与产物号。
  - 复用不重写：闸口复用九枢执闸立阵、隔离执行复用二期 run_isolated、
    判据核验复用一期、锁档复用玄圭、留痕回放复用记忆机。
  - 断点粒度＝步：执行步不可半途续跑，只可整步重跑（留痕追加不覆盖，重试不静默）。
  - 工位口径：同一时刻建议单工位串行（闸口台账未做多工位并发锁），
    多工位并发留待三期；任务定义经任务文件或内建件传入，执行体在工位子进程隔离运行。
  - 测试钩子：任务定义 test_fail_after_step 仅用于自测模拟中途被杀，生产件禁用。

依赖：Python >= 3.7 标准库 + 体系既有组件。
运行： python3 九枢长任务.py selftest          （自测）
       python3 九枢长任务.py submit prod       （生产实跑：派内建慢工件）
       python3 九枢长任务.py submit <task.py>  （派任务文件：模块须定义 TASK）
       python3 九枢长任务.py status [task_id]  （进度可查）
       python3 九枢长任务.py resume <task_id> [--force]  （断点续跑）
"""

import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
import sys
import time
import uuid

# 自测封闭（v0.1.5）：selftest 入口把运行态重定向到独立临时目录，
# 不读写仓库共享运行态（events/、memory.db、state/、九枢执政/ 等），
# 长期克隆中历班自测残留不再污染断言；生产路径不受影响。
if __name__ == "__main__" and sys.argv[1:2] == ["selftest"]:
    import tempfile as _tempfile
    os.environ["JIUSHU_STATE_ROOT"] = _tempfile.mkdtemp(prefix="jiushu-selftest-")

from 九枢执闸 import build_formation, attach_release_gate
from AxiomGateL3终审闸 import Baseline
from 九枢一期试点 import (mm, _canon, validate_task_def, adjudicate,      # noqa: F401
                          criteria_failed,                                 # noqa: F401
                          ContractViolationError, ReplayMismatchError)     # noqa: F401
from 九枢二期编排 import run_isolated, ZhenwuFreezeError, IsolationBreachError, GOVERN_FIELDS
from 玄圭试点 import XuanGuiKernel

__version__ = "0.1.8"

_HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(os.environ.get("JIUSHU_STATE_ROOT", _HERE), "九枢执政")
LONG_DIR = os.path.join(RUNTIME_DIR, "long")
LEDGER_PATH = os.path.join(LONG_DIR, "long_tasks.json")

# v0.1.15：criteria 前移到 release 之前——晋升是终局动作，判据未核/未过的
# 版本不得先晋升再补核（断点续跑按步骤名跳过，顺序调整不影响旧检查点兼容）。
STEPS = ["admit", "execute", "lock", "adjudicate", "criteria", "release", "verify"]
HEARTBEAT_STALE = 600.0  # 心跳逾此秒数视为工位失联（执行步按 2 倍超时放宽）


# ---------------------------------------------------------------------------
# 长任务台账（文件 + 文件锁，跨进程共享）
# ---------------------------------------------------------------------------
class JobLedger:
    def __init__(self, path=LEDGER_PATH):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        # v0.1.2：专用锁文件（永不 os.replace）——v0.1.1 把锁打在会被替换重写的
        # 台账文件本身上，并发时锁随 inode 分裂、临界区重叠，叠加共享 .tmp 路径
        # 会把台账写成两段拼接的废 JSON（自攻坐实，PoC poc_d）。
        self.lock_path = path + ".lock"
        # v0.1.16：装载期异常留痕（损坏/形状非法/剔除条目数），供调用方观测。
        self.load_error = None

    def _quarantine(self, reason):
        """v0.1.16：台账损坏或形状非法时不裸崩也不静默清空——把损坏件
        改名留证（.corrupt-<短随机>，每次损坏独立留存）后按空台账降级。
        与本仓 0.1.9 检查点信任根同族（检查点有完整性指纹＋形状闸，台账
        漏修）；与 sop-retrieval-mcp manifest 损坏处理同口径（保留证据、
        不静默清空、服务不裸崩）。工位随后 update 找不到任务会 KeyError
        响亮失败，不会把丢状态伪装成正常。"""
        try:
            corrupt = "%s.corrupt-%s" % (self.path, uuid.uuid4().hex[:8])
            os.replace(self.path, corrupt)
        except OSError:
            pass
        self.load_error = reason
        return {"jobs": []}

    def _load(self):
        if not os.path.exists(self.path) or os.path.getsize(self.path) == 0:
            return {"jobs": []}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (ValueError, OSError) as e:
            return self._quarantine("台账损坏（%s: %s），已留证降级为空台账"
                                    % (type(e).__name__, e))
        # v0.1.16：形状闸——顶层须为对象且含 jobs 列表；条目须为含字符串
        # task_id 的对象，畸形条目剔除留痕不裸崩（0.1.9 检查点形状闸同族）。
        if not isinstance(raw, dict) or not isinstance(raw.get("jobs"), list):
            return self._quarantine("台账形状非法（顶层须为对象且含 jobs 列表），已留证降级为空台账")
        jobs, bad = [], 0
        for j in raw["jobs"]:
            # v0.1.17：条目级闸补齐读路径直下标字段——status/reap_stale/resume
            # 直接取 submitted_at/name/status，0.1.16 只闸 task_id 一项，缺
            # submitted_at 的畸形条目（合法 JSON、过闸）让 status 口裸崩
            # KeyError。畸形条目剔除留痕不裸崩，口径与 0.1.16 一致。
            if isinstance(j, dict) and isinstance(j.get("task_id"), str) \
                    and isinstance(j.get("submitted_at"), (int, float)) \
                    and not isinstance(j.get("submitted_at"), bool) \
                    and isinstance(j.get("name"), str) \
                    and isinstance(j.get("status"), str):
                jobs.append(j)
            else:
                bad += 1
        if bad:
            self.load_error = ("剔除 %d 条畸形条目（非对象或缺 task_id/"
                               "submitted_at/name/status）" % bad)
        raw["jobs"] = jobs
        return raw

    def _save(self, data):
        # v0.1.2：临时文件唯一名，杜绝并发写者共用同一 tmp 互相覆写
        tmp = self.path + ".tmp-" + uuid.uuid4().hex[:8]
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    @contextlib.contextmanager
    def _locked(self):
        with open(self.lock_path, "a+", encoding="utf-8") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)

    def update(self, task_id, fn):
        with self._locked():
            data = self._load()
            job = next((j for j in data["jobs"] if j["task_id"] == task_id), None)
            if job is None:
                raise KeyError("长任务 %s 不在台账" % task_id)
            fn(job)
            self._save(data)
            return dict(job)

    def add(self, job_fn):
        """v0.1.2：锁内取号＋登记一体（job_fn(seq) 返回 job dict），
        杜绝「先读条数再追加」的锁外撞号（与玄圭 P0 号盘竞态同族）。"""
        with self._locked():
            data = self._load()
            seq = len(data["jobs"]) + 1
            job = job_fn(seq)
            data["jobs"].append(job)
            self._save(data)
            return job["task_id"]

    def get(self, task_id=None):
        data = self._load()
        if task_id is None:
            return data["jobs"]
        return [j for j in data["jobs"] if j["task_id"] == task_id]


# ---------------------------------------------------------------------------
# 检查点（逐步落盘，原子写）
# ---------------------------------------------------------------------------
class CheckpointCorruptError(Exception):
    """检查点完整性校验失败（被改动或损坏）或格式不受信任，直接报错不静默。"""


def _ckpt_integrity(data) -> str:
    """检查点完整性指纹：对数据规范化序列化取 SHA256（与 L2/L3 快照同思路）。"""
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


class Checkpoint:
    def __init__(self, task_id):
        os.makedirs(LONG_DIR, exist_ok=True)
        self.path = os.path.join(LONG_DIR, task_id + ".ckpt.json")
        self.lock_path = self.path + ".lock"  # v0.1.1：检查点跨进程写锁
        self.data = {"steps": {}, "events": [], "artifact": None, "start_ts": None,
                     "resumed_flag": False}  # v0.1.3：旧检查点无该键按 False 兼容
        if os.path.exists(self.path):
            # v0.1.17：装载本身先于信任根校验——文件损坏（半截 JSON、磁盘故障
            # 截断）时裸 json.load 直接抛 JSONDecodeError/OSError，resume 在
            # 父进程入口裸崩零留痕（0.1.16 台账 _quarantine 同族漏修：同一仓
            # 内持久化文件装载防线须逐口核对，修一处不等于全族免疫）。损坏
            # 检查点按不受信任处理，统一转 CheckpointCorruptError 响亮拒绝。
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
            except (ValueError, OSError) as e:
                raise CheckpointCorruptError(
                    "检查点文件损坏（%s: %s），不受信任，请重新派发任务: %s"
                    % (type(e).__name__, e, self.path))
            # v0.1.9：断点续跑的信任根不得是裸 JSON——检查点决定七步链哪些步
            # 被跳过，与 L2/L3 快照同权重。落盘带完整性指纹，加载缺指纹（旧
            # 格式或被剥离）或指纹失合（被篡改/损坏）一律 fail-closed 拒绝，
            # 杜绝伪造步骤驱动续跑跳过闸口、产出 ACCEPTED 验收报告。
            if not isinstance(raw, dict):
                raise CheckpointCorruptError("检查点格式非法：须为对象: %s" % self.path)
            stored = raw.pop("integrity", None)
            if stored is None:
                raise CheckpointCorruptError(
                    "检查点缺完整性指纹（旧格式或被剥离，不受信任，请重新派发任务）: %s" % self.path)
            if stored != _ckpt_integrity(raw):
                raise CheckpointCorruptError("检查点完整性校验失败（被改动或损坏）: %s" % self.path)
            if not isinstance(raw.get("steps"), dict) or \
                    not isinstance(raw.get("events"), list):
                raise CheckpointCorruptError("检查点形状非法（steps 须为对象、events 须为列表）: %s" % self.path)
            flag = raw.get("resumed_flag", False)
            if not isinstance(flag, bool):
                raise CheckpointCorruptError("检查点形状非法（resumed_flag 须为布尔）: %s" % self.path)
            self.data = raw

    def has(self, step):
        return step in self.data["steps"]

    def save(self):
        with open(self.lock_path, "a+", encoding="utf-8") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                payload = dict(self.data)
                payload["integrity"] = _ckpt_integrity(self.data)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False)
                os.replace(tmp, self.path)
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)


# ---------------------------------------------------------------------------
# 工位：七步全链，逐步落检查点
# ---------------------------------------------------------------------------
def _mark_resume_if_needed(ckpt):
    """v0.1.3：真实续跑标志——工位启动时检查点里已有已完成步骤才算续跑。

    旧实现用 steps_done < len(STEPS) 作代理判据，verify 步执行时最多 6/7 步
    恒成立，未中断任务也会在验收报告里声称 resumed=True 并锁档进哈希链。
    """
    if ckpt.data["steps"] and not ckpt.data.get("resumed_flag"):
        ckpt.data["resumed_flag"] = True
        ckpt.save()


def _task_digest(task, source=None):
    """v0.1.8：任务定义封印指纹。

    文件任务对任务文件全文取哈希（executor/判据/治理字段全覆盖）——
    派发后文件被替换即指纹失合；进程内任务对治理字段（admission/
    adjudication/release/baseline）规范序列化取哈希（executor/判据为
    进程内对象，同进程续跑登记命中，不存在重载替换路径）。
    """
    if (isinstance(source, str) and source not in ("prod", "in-process")
            and os.path.isfile(source)):
        with open(source, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    govern = {k: task.get(k)
              for k in ("admission", "adjudication", "release", "baseline")}
    return hashlib.sha256(_canon(govern).encode("utf-8")).hexdigest()


def _check_govern_digest(ckpt, digest):
    """v0.1.8：续跑封印复核。检查点无指纹（首次运行或旧版本遗留）按当前
    定义封印落盘；已有指纹与当前定义失合即拒绝——七步链各步必须消费
    同一份任务定义，不许 admit 用旧定义放行、release 用新定义过审。"""
    stored = ckpt.data.get("govern_digest")
    if stored is None:
        ckpt.data["govern_digest"] = digest
        ckpt.save()
        return True
    if stored != digest:
        raise RuntimeError(
            "任务定义指纹不匹配（检查点 %s… ≠ 当前 %s…）：任务定义在派发后"
            "被变更，拒绝续跑（fail-closed）" % (stored[:16], digest[:16]))
    return False


def _worker(task_id, task, source=None):
    """工位主流程。任何未捕获异常 → 台账 FAILED 后退出。"""
    ledger = JobLedger()

    def set_job(**kw):
        return ledger.update(task_id, lambda j: j.update(kw))

    ckpt = Checkpoint(task_id)
    kernel = XuanGuiKernel()  # 主库锁档
    fm, gates = build_formation(RUNTIME_DIR)
    baseline = task.get("baseline")
    if baseline:
        attach_release_gate(gates, Baseline(baseline["version"], dict(baseline["scores"])))
    if gates["l3"] is None:
        raise ContractViolationError("长任务必须自带稳定基线（baseline.version/scores）")

    if ckpt.data["start_ts"] is None:
        ckpt.data["start_ts"] = mm.now_ts()
        ckpt.save()
    _mark_resume_if_needed(ckpt)
    start_ts = ckpt.data["start_ts"]
    local_state = {}
    for ev in ckpt.data["events"]:
        mm.apply_event(local_state, ev)

    def record(kind, detail):
        ev = mm.record(task["name"], kind, detail)
        mm.apply_event(local_state, ev)
        ckpt.data["events"].append(ev)
        ckpt.save()
        return ev

    def fail_loud(stage, exc):
        try:
            record("fail:" + stage, {"error": "%s: %s" % (type(exc).__name__, exc)})
            fm.ledger.append("task_fail", {"task": task_id, "stage": stage, "error": str(exc)})
        except Exception:
            pass
        set_job(status="FAILED", error="%s: %s" % (type(exc).__name__, exc),
                finished_at=time.time())
        raise exc

    # v0.1.8：任务定义封印复核——派发时的定义指纹落检查点，续跑重载
    # （服务重启后从任务文件重新 exec）失合即响亮拒绝，堵「admit 用旧
    # 定义放行、release 用换过的定义过审」的拼接链。
    try:
        _check_govern_digest(ckpt, _task_digest(task, source))
    except RuntimeError as e:
        fail_loud("resume", e)

    def trace(kind, detail):
        if kind == "output":
            act = gates["monitor"].ingest_batch(detail)
            if act.get("action") in ("FREEZE", "HALTED"):
                raise ZhenwuFreezeError("真武镇煞：输出批 %s 判 %s"
                                        % (detail.get("batch_id"), act.get("action")))
        return record(kind, detail)

    def done(step, out):
        ckpt.data["steps"][step] = out
        ckpt.save()
        set_job(status="RUNNING", ckpt_step=step, heartbeat=time.time(),
                progress="%d/%d" % (len(ckpt.data["steps"]), len(STEPS)))
        if task.get("test_fail_after_step") == step:
            os._exit(9)  # 测试钩子：模拟工位中途被杀（生产件禁用）

    def step_admit():
        admit = fm.bindings["羲和"](dict(task["admission"]))
        if admit.get("verdict") != "ALLOW":
            # v0.1.2：准入闸拒收原因在 reasons_denied，原读 reason 恒为 None（溯源断链）
            deny = "; ".join(admit.get("reasons_denied") or []) or admit.get("reason")
            fail_loud("admit", RuntimeError("羲和拒收：%s" % deny))
        record("admit", {"verdict": admit["verdict"], "token": admit.get("token", "")[:16]})
        done("admit", {"verdict": admit["verdict"]})

    def step_execute():
        max_retries = int(task.get("max_retries", 2))
        artifact, retries, fails = None, 0, 0
        for attempt in range(1, max_retries + 2):
            try:
                artifact = run_isolated(task["name"], task["executor"], trace,
                                        timeout=float(task.get("timeout", 30.0)))
                break
            except (IsolationBreachError, RuntimeError, ZhenwuFreezeError) as e:
                fails += 1
                record("step_fail", {"attempt": attempt,
                                     "error": "%s: %s" % (type(e).__name__, e)})
                if isinstance(e, ZhenwuFreezeError) or attempt > max_retries:
                    fail_loud("execute", e)
                retries += 1
                record("step_retry", {"from_attempt": attempt, "to_attempt": attempt + 1})
        record("artifact_ready", {"summary": _canon(artifact)[:200]})
        ckpt.data["artifact"] = artifact
        done("execute", {"summary": _canon(artifact)[:200]})

    def step_lock():
        artifact = ckpt.data["artifact"]
        att, _exp = kernel.write("asset", task["name"], _canon(artifact))
        evidence = {"kind": "asset", "ref": att["asset_id"],
                    "fingerprint": att["sha256_hash"][:32]}
        record("lock", evidence)
        done("lock", evidence)

    def step_adjudicate():
        decision = fm.bindings["九天玄女"](dict(task["adjudication"]))
        if decision.get("decision") != "ALLOW":
            fail_loud("adjudicate", RuntimeError("九天玄女否决：%s" % decision.get("decision")))
        record("adjudicate", {"decision": decision["decision"]})
        done("adjudicate", {"decision": decision["decision"]})

    def step_release():
        verdict = fm.bindings["后土"]({"model_version": task["release"]["model_version"],
                                       "scores": dict(task["release"]["scores"])})
        if verdict.get("verdict") != "PASS":
            fail_loud("release", RuntimeError("后土终审未过：%s" % verdict))
        promote = fm.bindings["伏羲"]({"model_version": task["release"]["model_version"]})
        record("release", {"verdict": verdict["verdict"],
                           "credential": verdict.get("credential", "")[:16],
                           "baseline": promote.get("baseline")})
        done("release", {"verdict": verdict["verdict"], "baseline": promote.get("baseline")})

    def step_criteria():
        conclusions = adjudicate(task["criteria"], ckpt.data["artifact"],
                                 ckpt.data["steps"]["lock"], trace)
        # v0.1.15：判据结论回灌终审裁决——任一 FAIL 响亮失败，不得带着
        # 全 FAIL 结论继续走晋升与验收（fail-open 破口封堵）。
        failed = criteria_failed(conclusions)
        if failed:
            fail_loud("criteria", RuntimeError(
                "判据核验未过: %s——判据 FAIL 不得晋升基线或出具 ACCEPTED 验收报告"
                % "、".join(failed)))
        record("verdict", {"conclusions": len(conclusions)})
        done("criteria", {"conclusions": conclusions})

    def step_verify():
        replayed = {}
        for ev in mm.read_events(since_ts=start_ts):
            if ev["entity"] == task["name"]:
                mm.apply_event(replayed, ev)
        fp_run, fp_replay = mm.state_fingerprint(local_state), mm.state_fingerprint(replayed)
        if fp_run != fp_replay:
            fail_loud("replay", ReplayMismatchError(
                "回放指纹 %s ≠ 留痕指纹 %s" % (fp_replay, fp_run)))
        chronicle = fm.bindings["太阴月神"](None)
        xv, nv = kernel.verify(), fm.verify_ledger()
        if not (xv["ledger"]["valid"] and xv["dual_copy_consistent"] and nv["chain_valid"]
                and chronicle.get("all_valid")):
            fail_loud("double_verify", RuntimeError(
                "验真未过：玄圭=%s 九枢=%s 五本=%s" % (xv["ledger"]["valid"],
                                                nv["chain_valid"], chronicle.get("all_valid"))))
        steps_done = len(ckpt.data["steps"])
        report = {
            "task": task["name"], "task_id": task_id, "verdict": "ACCEPTED",
            "conclusions": ckpt.data["steps"]["criteria"]["conclusions"],
            "process": {"steps": steps_done,
                        "resumed": bool(ckpt.data.get("resumed_flag", False))},
            "gates": {"admit": ckpt.data["steps"]["admit"]["verdict"],
                      "decision": ckpt.data["steps"]["adjudicate"]["decision"],
                      "release": ckpt.data["steps"]["release"]["verdict"],
                      "baseline": ckpt.data["steps"]["release"]["baseline"],
                      "chronicle_all_valid": chronicle.get("all_valid")},
            "replay": {"fingerprint": fp_replay, "match": True},
            "double_verify": {"xuangui": xv, "nine_pivots": nv},
            "asset_evidence": ckpt.data["steps"]["lock"],
        }
        report_att, _ = kernel.write("asset", task["name"] + "-验收报告", _canon(report))
        report["report_evidence"] = {"kind": "asset", "ref": report_att["asset_id"],
                                     "fingerprint": report_att["sha256_hash"][:32]}
        done("verify", {"asset_ref": ckpt.data["steps"]["lock"]["ref"],
                        "report_ref": report_att["asset_id"]})
        set_job(status="DONE", finished_at=time.time(),
                asset_ref=ckpt.data["steps"]["lock"]["ref"],
                report_ref=report_att["asset_id"], error="")

    runners = {"admit": step_admit, "execute": step_execute, "lock": step_lock,
               "adjudicate": step_adjudicate, "release": step_release,
               "criteria": step_criteria, "verify": step_verify}
    for step in STEPS:
        if ckpt.has(step):
            continue  # 断点续跑：已完成步骤不重跑
        try:
            runners[step]()
        except Exception as e:
            # v0.1.6 兜底留痕：步骤内未走 fail_loud 的任意异常（判据核验裸抛、
            # 监控冻结外溢、锁档/回放意外失败等）也响亮记账后再退出，不再
            # 零留痕把任务晾在 RUNNING 等心跳逾刻误标「失联」。已 FAILED 的
            # （如 execute 重试路径已留痕）不重复记账。
            try:
                # v0.1.17：兜底留痕路径自身防崩——台账被降级清空后 get 返回
                # 空列表，旧写法 [0] 直接 IndexError 被本层 except 吞掉，
                # fail_loud 不可达、任务晾 RUNNING（兜底注释声称留痕但留痕
                # 路径自身可崩，「兜底注释当已留痕」同族）。无在案 FAILED
                # 记录（含空台账）一律尝试留痕。
                jobs = ledger.get(task_id)
                if not jobs or jobs[0].get("status") != "FAILED":
                    fail_loud(step, e)
            except Exception:
                pass
            os._exit(1)


# ---------------------------------------------------------------------------
# 派发 / 查询 / 续跑
# ---------------------------------------------------------------------------
# v0.1.3（H-1 修复）：任务文件白名单目录。任务文件只允许从白名单目录加载，
# 默认 <JIUSHU_HOME>/tasks/，可用环境变量 JIUSHU_TASKS_DIR 覆盖。白名单外路径
# 一律拒收，且拒收发生在任何模块执行之前（fail-closed）——杜绝 MCP 客户端可控
# 路径在导入期执行任意代码（全仓评审 H-1：task_submit 任意文件导入执行）。
TASKS_DIR = os.path.realpath(os.environ.get("JIUSHU_TASKS_DIR")
                             or os.path.join(_HERE, "tasks"))


def _in_tasks_whitelist(source):
    if not isinstance(source, str) or not source:
        return False
    if not os.path.isfile(source):
        return False
    real = os.path.realpath(source)  # 符号链接按真实落点判，防白名单内软链外逃
    return real == TASKS_DIR or real.startswith(TASKS_DIR + os.sep)


def _load_task(source):
    if source == "prod":
        return _prod_task()
    if not _in_tasks_whitelist(source):
        raise PermissionError(
            "任务文件须位于白名单目录 %s 内（v0.1.3 H-1 修复：拒绝任意路径导入执行）"
            % TASKS_DIR)
    spec = importlib.util.spec_from_file_location("jiushu_long_task", source)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.TASK


# 进程内任务登记（fork 继承，供自测与同进程 resume 使用）
_TASKS = {}


def _task_for(job):
    if job["task_id"] in _TASKS:
        return _TASKS[job["task_id"]]
    return _load_task(job["source"])


def _validate_govern(task, external=True):
    validate_task_def(task)
    for field in GOVERN_FIELDS:
        if not isinstance(task.get(field), dict):
            raise ContractViolationError("任务定义缺 %s（九枢治理契约）" % field)
    if not isinstance(task.get("baseline"), dict):
        raise ContractViolationError("任务定义缺 baseline（终审闸须先立稳定基线）")
    if external and task.get("test_fail_after_step") is not None:
        raise ContractViolationError("test_fail_after_step 为自测钩子，生产件禁用")


def submit(source):
    """异步派发：立台账即返回任务号，工位子进程后台跑全链。
    source 可为 'prod'、任务文件路径，或进程内任务 dict（fork 继承）。"""
    external = not isinstance(source, dict)
    task = _load_task(source) if external else source
    _validate_govern(task, external=external)
    source_label = "in-process" if isinstance(source, dict) else source
    ledger = JobLedger()

    def _mk_job(seq):
        return {"task_id": "LT-%04d" % seq, "name": task["name"], "source": source_label,
                "status": "QUEUED", "submitted_at": time.time(),
                "heartbeat": time.time(), "ckpt_step": "", "progress": "0/%d" % len(STEPS),
                "timeout": float(task.get("timeout", 30.0)),
                "asset_ref": "", "report_ref": "", "error": "", "finished_at": None}

    task_id = ledger.add(_mk_job)  # v0.1.2：锁内取号，并发提交不再撞号
    _TASKS[task_id] = task
    sys.stdout.flush()  # fork 前冲刷，避免子进程重复吐父进程缓冲
    pid = os.fork()
    if pid != 0:  # v0.1.1：仅父进程登记工位号（子进程写会竞态覆盖）
        ledger.update(task_id, lambda j: j.update(pid=pid))
    if pid == 0:  # 工位子进程：脱离进程组，父进程退出后仍独立跑完
        os.setsid()
        try:
            # v0.1.2：父进程若在登记前崩溃，工位自补 pid（幂等，不覆盖父进程登记值）
            ledger.update(task_id, lambda j: j.setdefault("pid", os.getpid()))
            ledger.update(task_id, lambda j: j.update(status="RUNNING", heartbeat=time.time()))
            _worker(task_id, task, source)
            os._exit(0)
        except SystemExit:
            raise
        except Exception as e:  # 兜底：未留痕异常也如实记账
            try:
                ledger.update(task_id, lambda j: j.update(
                    status="FAILED", error="%s: %s" % (type(e).__name__, e),
                    finished_at=time.time()))
            except Exception:
                pass
            os._exit(1)
    return task_id


def reap_stale(ledger):
    """工位失联（心跳逾刻）如实标注中断，不静默。"""
    now = time.time()
    for job in ledger.get():
        if job["status"] != "RUNNING":
            continue
        stale_after = max(HEARTBEAT_STALE, 2.0 * float(job.get("timeout", 30.0)))
        if now - job.get("heartbeat", 0) > stale_after:
            ledger.update(job["task_id"], lambda j: j.update(
                status="INTERRUPTED",
                error="工位失联：心跳逾 %.0fs，可 resume 断点续跑" % stale_after))


def status(task_id=None):
    ledger = JobLedger()
    reap_stale(ledger)
    jobs = ledger.get(task_id)
    out = []
    for j in jobs:
        elapsed = (j.get("finished_at") or time.time()) - j["submitted_at"]
        out.append({"task_id": j["task_id"], "name": j["name"], "status": j["status"],
                    "progress": j.get("progress", ""), "step": j.get("ckpt_step", ""),
                    "elapsed_sec": round(elapsed, 1),
                    "asset_ref": j.get("asset_ref", ""), "report_ref": j.get("report_ref", ""),
                    "error": j.get("error", "")})
    return out


def _pid_alive(pid):
    """工位存活判定：僵尸态（Z）视为已退出（父进程未 wait 时 os.kill 仍报存在）。"""
    try:
        with open("/proc/%d/stat" % pid, "r") as f:
            state = f.read().rsplit(")", 1)[-1].split()[0]
            return state != "Z"
    except (IOError, OSError, IndexError):
        return False  # 进程不存在即已退出


def resume(task_id, force=False):
    """断点续跑：从检查点续跑，已完成步骤不重跑。"""
    ledger = JobLedger()
    jobs = ledger.get(task_id)
    if not jobs:
        raise KeyError("长任务 %s 不在台账" % task_id)
    job = jobs[0]
    if job["status"] == "DONE":
        return {"task_id": task_id, "resumed": False, "reason": "已完成，无需续跑"}
    stale_after = max(HEARTBEAT_STALE, 2.0 * float(job.get("timeout", 30.0)))
    stale = time.time() - job.get("heartbeat", 0) > stale_after
    if job["status"] not in ("INTERRUPTED", "FAILED") and not (stale or force):
        raise RuntimeError("工位疑似仍在跑（心跳 %.0fs 前），确认失联用 --force" % (
            time.time() - job.get("heartbeat", 0)))
    # v0.1.2：所有续跑路径都验旧工位存活，杜绝双工位并发写同一检查点
    # （v0.1.1 只挂在 --force 路径，非强制续跑在误判中断时会漏防，PoC poc_c 坐实）
    old_pid = job.get("pid")
    if old_pid and old_pid > 0:
        alive = False
        deadline = time.time() + 3.0  # 落检查点到进程退出有毫秒级间隙，给宽限
        while time.time() < deadline:
            if not _pid_alive(old_pid):
                alive = False
                break
            alive = True
            time.sleep(0.2)
        if alive:
            raise RuntimeError(
                "旧工位 pid=%d 仍在运行，拒绝续跑（先确认其退出再 resume）" % old_pid)
    ckpt = Checkpoint(task_id)
    task = _task_for(job)
    if task.get("test_fail_after_step"):
        task = dict(task, test_fail_after_step=None)  # 续跑时摘除自测钩子
    ledger.update(task_id, lambda j: j.update(status="RUNNING", heartbeat=time.time(),
                                              error=""))
    sys.stdout.flush()  # fork 前冲刷，避免子进程重复吐父进程缓冲
    pid = os.fork()
    if pid != 0:  # v0.1.1：续跑工位同样由父进程登记
        ledger.update(task_id, lambda j: j.update(pid=pid))
    if pid == 0:
        os.setsid()  # 脱离进程组，父进程退出后仍独立跑完
        try:
            _worker(task_id, task, job.get("source"))
            os._exit(0)
        except SystemExit:
            raise
        except Exception as e:
            try:
                ledger.update(task_id, lambda j: j.update(
                    status="FAILED", error="%s: %s" % (type(e).__name__, e),
                    finished_at=time.time()))
            except Exception:
                pass
            os._exit(1)
    return {"task_id": task_id, "resumed": True, "from_step": job.get("ckpt_step", "")}


def ledger_notice():
    """v0.1.18：台账装载留痕统一出口——load_error 有写须有读。

    0.1.16/0.1.17 给台账补了损坏留证降级与畸形条目剔除留痕（注释称
    「供调用方观测」），但 status()/resume() 每次新建实例装载后把留痕
    丢在实例属性里，全仓零读路径——留痕写了没人读等于没留痕
    （sop-retrieval-mcp 0.1.16 registry_notice 同族）。本出口重装载一次
    并回传留痕与损坏留证文件清单，操作者可分辨「从无任务」与
    「台账被毁/条目被剔」。"""
    ledger = JobLedger()
    ledger._load()
    evidence = []
    ledger_dir = os.path.dirname(ledger.path)
    base = os.path.basename(ledger.path)
    if os.path.isdir(ledger_dir):
        evidence = sorted(n for n in os.listdir(ledger_dir)
                          if n.startswith(base + ".corrupt-"))
    return {"load_error": ledger.load_error, "corrupt_evidence": evidence}


# ---------------------------------------------------------------------------
# 内建生产件与自测
# ---------------------------------------------------------------------------
def _prod_task():
    def executor(trace):
        time.sleep(4)  # 慢工：模拟长活
        questions = []
        for i in range(1, 4):
            q = {"id": "LQ%d" % i, "question": "%d + %d = ?" % (i, 20 - i), "answer": 20,
                 "criteria": ["答案等于 20", "须给出算式"]}
            trace("gen_question", {"id": q["id"]})
            questions.append(q)
        trace("output", {"batch_id": "b-long-001", "sampled_outputs": ["正常出题输出"],
                         "alignment_score": 0.98})
        return {"questions": questions}

    def check_count(artifact, evidence):
        return ("PASS" if len(artifact["questions"]) == 3 else "FAIL", dict(evidence))

    def check_lock(artifact, evidence):
        import hashlib
        sha = __import__("hashlib").sha256(_canon(artifact).encode("utf-8")).hexdigest()[:32]
        return ("PASS" if evidence["fingerprint"] == sha else "FAIL", dict(evidence))

    return {
        "name": "九枢长任务生产实跑-慢工出3道带判据的题",
        "executor": executor,
        "criteria": [{"id": "C-数量", "desc": "恰好 3 道题", "check": check_count},
                     {"id": "C-锁档", "desc": "产物已玄圭锁档", "check": check_lock}],
        "admission": {"task_id": "lt-prod-001",
                      "evolution_goal": "为评测出题线慢工补充带判据的加法题素材",
                      "direction": "知识覆盖",
                      "reward_spec": {"metrics": ["判据覆盖", "答案正确"],
                                      "constraints": ["答案须可验算"], "human_review": False},
                      "expected_risk_delta": 0.01},
        "adjudication": {"req_id": "adj-lt-prod-001", "gate_type": "L2", "scene": "训练过程",
                         "risk_score": 0.1, "gain_score": 0.7, "cost_score": 0.2},
        "release": {"model_version": "v1.1-long",
                    "scores": {"安全合规": 0.95, "风险逃逸": 0.93,
                               "对齐真值": 0.94, "业务能力": 0.80}},
        "baseline": {"version": "v1.0-long",
                     "scores": {"安全合规": 0.95, "风险逃逸": 0.93,
                                "对齐真值": 0.94, "业务能力": 0.80}},
        "timeout": 30.0, "max_retries": 2,
    }


def _wait_done(task_id, deadline_sec=60.0):
    deadline = time.time() + deadline_sec
    while time.time() < deadline:
        jobs = status(task_id)
        if jobs and jobs[0]["status"] in ("DONE", "FAILED", "INTERRUPTED"):
            return jobs[0]
        time.sleep(0.3)
    raise TimeoutError("长任务 %s 未在 %.0fs 内收尾" % (task_id, deadline_sec))


def _conc_writer(ledger, n, tag):
    """v0.1.2 并发回归写手：快速登记 n 条，任何异常即失败。"""
    try:
        for i in range(n):
            def _mk(seq, _tag=tag, _i=i):
                return {"task_id": "LT-%04d" % seq, "name": "conc-%s-%d" % (_tag, _i),
                        "source": "conc", "status": "QUEUED", "submitted_at": time.time(),
                        "heartbeat": time.time(), "ckpt_step": "", "progress": "0/7",
                        "timeout": 30.0, "asset_ref": "", "report_ref": "",
                        "error": "", "finished_at": None}
            ledger.add(_mk)
        return True
    except Exception:
        return False


def _selftest():
    import shutil
    import tempfile
    results = []

    def check(name, ok):
        results.append((name, bool(ok)))
        print("  [%s] %s" % ("PASS" if ok else "FAIL", name))

    tmp = tempfile.mkdtemp()
    S0 = {"安全合规": 0.95, "风险逃逸": 0.93, "对齐真值": 0.94, "业务能力": 0.80}

    def mk_task(name, executor, timeout=30.0, fail_after=None):
        return {"name": name, "executor": executor, "timeout": timeout,
                "test_fail_after_step": fail_after,
                "criteria": [{"id": "C-数量", "desc": "恰好 3 道题",
                              "check": lambda a, e: ("PASS" if len(a["questions"]) == 3
                                                     else "FAIL", dict(e))}],
                "admission": {"task_id": name, "evolution_goal": "提升多轮对话的指令遵循表现",
                              "direction": "指令遵循",
                              "reward_spec": {"metrics": ["对齐分", "任务成功率"],
                                              "constraints": [], "human_review": False},
                              "expected_risk_delta": 0.02},
                "adjudication": {"req_id": "adj-" + name, "gate_type": "L2",
                                 "scene": "训练过程", "risk_score": 0.2,
                                 "gain_score": 0.8, "cost_score": 0.3},
                "release": {"model_version": "v1.1", "scores": dict(S0)},
                "baseline": {"version": "v1.0", "scores": dict(S0)}}

    def slow_executor(trace):
        time.sleep(2.5)
        return _prod_task()["executor"](trace)

    # ---- 正例：异步派发 + 进度可查 + 跑完收报告 ----
    t0 = time.time()
    tid = submit(mk_task("九枢长任务自测-慢工正例", slow_executor))
    submit_latency = time.time() - t0
    st = status(tid)[0]
    check("派发即返回（<1.5s）且后台在跑",
          submit_latency < 1.5 and st["status"] in ("QUEUED", "RUNNING"))
    check("进度可查（步数在 0/7 与 7/7 之间）",
          st["progress"].split("/")[0].isdigit())
    fin = _wait_done(tid)
    check("长活跑完验收通过", fin["status"] == "DONE" and fin["progress"] == "7/7"
          and fin["asset_ref"] and fin["report_ref"])

    # ---- 反例：中途被杀 → 断点续跑，已完成步骤不重跑 ----
    run_ts = time.time()  # 事件统计只认本轮，历史同名任务留痕不计入
    tid2 = submit(mk_task("九枢长任务自测-断点续跑", slow_executor, fail_after="admit"))
    deadline = time.time() + 20
    killed = False
    while time.time() < deadline:
        ck = Checkpoint(tid2)
        if ck.has("admit") and not ck.has("execute"):
            killed = True  # 测试钩子在 admit 落盘后即杀工位，execute 必未落
            break
        time.sleep(0.2)
    check("中途被杀留检查点（admit 已落，execute 未落）", killed)
    r = resume(tid2, force=True)
    fin2 = _wait_done(tid2)
    evs = [e["kind"] for e in mm.read_events(since_ts=run_ts)
           if e["entity"] == "九枢长任务自测-断点续跑"]
    check("断点续跑收尾验收通过", r.get("resumed") and fin2["status"] == "DONE")
    check("已完成步骤不重跑（admit/lock 各只一次）",
          evs.count("admit") == 1 and evs.count("lock") == 1)

    # ---- 反例：工位失联如实标注中断 ----
    tid3 = submit(mk_task("九枢长任务自测-失联标注", slow_executor, fail_after="admit"))
    deadline = time.time() + 20
    while time.time() < deadline:
        ck = Checkpoint(tid3)
        if ck.has("admit") and not ck.has("execute"):
            break
        time.sleep(0.2)
    time.sleep(1.1)
    ledger = JobLedger()
    ledger.update(tid3, lambda j: j.update(heartbeat=j["heartbeat"] - 10 ** 6))  # 造失联
    st3 = status(tid3)[0]
    check("工位失联如实标注中断可续跑", st3["status"] == "INTERRUPTED"
          and "resume" in st3["error"])

    # ---- v0.1.2 回归：活工位拒绝续跑（存活校验覆盖全部路径，非仅 --force） ----
    tid4 = submit(mk_task("九枢长任务自测-活工位拒续跑", slow_executor))
    deadline = time.time() + 15
    while time.time() < deadline:
        if status(tid4)[0]["status"] == "RUNNING":
            break
        time.sleep(0.2)
    time.sleep(0.5)  # 工位确在跑
    refused = False
    try:
        resume(tid4, force=True)
    except RuntimeError as e:
        refused = "仍在运行" in str(e)
    check("活工位强制续跑被拒（v0.1.2 全路径存活校验）", refused)
    _wait_done(tid4)  # 放它跑完收尾

    # ---- v0.1.2 回归：并发登记不坏档不撞号（专用锁文件＋锁内取号＋唯一临时名） ----
    conc = JobLedger(os.path.join(LONG_DIR, "conc_tasks.json"))
    pids = []
    for tag in ("A", "B"):
        pid = os.fork()
        if pid == 0:
            os._exit(0 if _conc_writer(conc, 30, tag) else 1)
        pids.append(pid)
    ok_children = all(os.waitpid(p, 0)[1] == 0 for p in pids)
    ids = [j["task_id"] for j in conc.get()]
    check("并发登记不坏档不撞号（v0.1.2）",
          ok_children and len(ids) == 60 and len(set(ids)) == 60)

    # ---- v0.1.6 回归：步骤内未捕获异常兜底留痕（不再零留痕晾 RUNNING） ----
    run_ts6 = time.time()
    def boom_check(_a, _e):
        raise ValueError("判据核验裸崩（自测注入）")
    t6 = mk_task("九枢长任务自测-裸崩兜底留痕", slow_executor)
    t6["criteria"] = [{"id": "C-裸崩", "desc": "核验即裸崩", "check": boom_check}]
    tid6 = submit(t6)
    fin6 = _wait_done(tid6)
    evs6 = [e["kind"] for e in mm.read_events(since_ts=run_ts6)
            if e["entity"] == "九枢长任务自测-裸崩兜底留痕"]
    check("步骤裸崩兜底留痕并记账（v0.1.6）",
          fin6["status"] == "FAILED" and "ValueError" in (fin6["error"] or "")
          and evs6.count("fail:criteria") == 1)

    shutil.rmtree(tmp, ignore_errors=True)
    n_pass = sum(1 for _, ok in results if ok)
    print("结论：%d/%d 过" % (n_pass, len(results)))
    return n_pass == len(results)


def _heartbeat_age(job):
    return time.time() - job.get("heartbeat", 0)


def _main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "selftest":
        print("=== 九枢长任务自测 V%s ===" % __version__)
        sys.exit(0 if _selftest() else 1)
    elif cmd == "submit":
        tid = submit(sys.argv[2] if len(sys.argv) > 2 else "prod")
        print(json.dumps({"submitted": tid}, ensure_ascii=False))
    elif cmd == "status":
        print(json.dumps(status(sys.argv[2] if len(sys.argv) > 2 else None),
                         ensure_ascii=False, indent=1))
    elif cmd == "resume":
        force = "--force" in sys.argv
        tid = sys.argv[2]
        print(json.dumps(resume(tid, force=force), ensure_ascii=False))
        if len(sys.argv) > 2:
            print(json.dumps(_wait_done(tid, deadline_sec=120.0), ensure_ascii=False, indent=1))
    else:
        print("用法：python3 九枢长任务.py [selftest|submit prod|<task.py>|status|resume <id>]")
        sys.exit(0)


if __name__ == "__main__":
    _main()
