# VERIFY.md · jiushu-governance 自验判据清单

> 本仓自验层三件之一。外部用户克隆本仓后运行 `python3 verify.py` 即可逐项核验以下判据，全部 PASS 退出码 0，任一 FAIL 退出码 1。

| 编号 | 维度 | 判据 | 可复跑命令 | 预期 |
|---|---|---|---|---|
| V1 | 运行环境 | Python ≥ 3.8 | `python3 --version` | 版本号 ≥ 3.8 |
| V2 | 仓库结构 | 九枢全链核心模块与测试目录齐备 | `python3 verify.py` | V2 PASS |
| V3 | 全量测试 | 单元测试套件全部通过 | `python3 -m unittest discover -s tests` | OK，无失败 |
| V4 | 零第三方依赖 | 核心模块仅依赖 Python 标准库 | `python3 verify.py` | V4 PASS |
| V5 | 端到端冒烟 | 三层闸门与裁决内核可导入并完成一次最小裁决 | `python3 verify.py` | V5 PASS |

## 判据维护约定

- 判据变更须同步更新 `verify.py` 对应检查项，二者不一致以 `verify.py` 为准；
- 新增判据须可机判、可复跑，不依赖仓库外私有基础设施；
- 任一判据 FAIL 时按 `REWORK_LOG.md` 留痕回炉，修复后复跑归零。
