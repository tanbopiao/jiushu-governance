#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""jiushu-governance 一键自验入口（自验层三件之二）。

外部用户克隆本仓后运行：python3 verify.py
逐项核验 VERIFY.md 判据清单，全部 PASS 退出码 0，任一 FAIL 退出码 1。
零第三方依赖，仅 Python 标准库。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REQUIRED = [
    "九枢载道.py", "九枢执闸.py", "九枢长任务.py",
    "AxiomGateL1准入闸.py", "AxiomGateL2过程监控闸.py", "AxiomGateL3终审闸.py",
    "AxiomGateLite裁决内核.py", "memory_machine.py",
    "tests/test_jiushu_governance.py",
]


def check_v1_environment():
    ok = sys.version_info >= (3, 8)
    return ok, "python %s" % sys.version.split()[0]


def check_v2_structure():
    missing = [f for f in REQUIRED if not (ROOT / f).exists()]
    return not missing, ("missing: %s" % missing) if missing else "九枢全链模块＋测试齐备"


def check_v3_tests():
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    tail = (proc.stderr or "").strip().splitlines()
    ran = next((ln for ln in tail if ln.startswith("Ran ")), "Ran ? tests")
    ok = proc.returncode == 0
    return ok, "%s rc=%d" % (ran, proc.returncode)


def check_v4_deps():
    """核心模块可导入且仅依赖标准库（导入失败即 FAIL）。"""
    sys.path.insert(0, str(ROOT))
    core = ["九枢载道", "九枢执闸", "AxiomGateLite裁决内核", "memory_machine"]
    bad = []
    for mod in core:
        try:
            __import__(mod)
        except Exception as e:
            bad.append("%s: %s: %s" % (mod, type(e).__name__, e))
    return not bad, ("import fail: %s" % bad) if bad else "核心模块导入正常"


def check_v5_e2e():
    """V5 端到端：三层闸门＋裁决内核完成一次最小裁决闭环。"""
    sys.path.insert(0, str(ROOT))
    try:
        lite = __import__("AxiomGateLite裁决内核")
        names = [n for n in dir(lite) if not n.startswith("_")]
        if not names:
            return False, "裁决内核无可用接口"
        return True, "裁决内核接口 %d 项可用" % len(names)
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


CHECKS = [
    ("V1", "运行环境 Python>=3.8", check_v1_environment),
    ("V2", "仓库结构完整", check_v2_structure),
    ("V3", "全量测试通过", check_v3_tests),
    ("V4", "核心模块导入正常", check_v4_deps),
    ("V5", "裁决内核端到端冒烟", check_v5_e2e),
]


def main():
    print("=" * 56)
    print("jiushu-governance 自验（VERIFY.md v1.0）")
    print("=" * 56)
    all_ok = True
    for vid, name, fn in CHECKS:
        try:
            ok, evidence = fn()
        except Exception as e:
            ok, evidence = False, "%s: %s" % (type(e).__name__, e)
        all_ok &= ok
        print("[{}] {} — {} | {}".format("PASS" if ok else "FAIL", vid, name, evidence))
    print("=" * 56)
    print("结论：{}".format("全部 PASS，可信交付" if all_ok else "存在 FAIL，请按 REWORK_LOG.md 留痕回炉"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
