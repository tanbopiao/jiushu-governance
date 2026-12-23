---
name: jiushu-governance
description: 九枢·智能体进化治理运行时：纯标准库治理运行时——准入闸门、过程监控、终审裁决、哈希链台账、长任务断点续跑，零第三方依赖 Python>=3.7。需要给自治智能体进化加治理闸门时使用。
---

# jiushu-governance

Nine Pivots Governance Runtime — admission gates, live monitoring, final verdict, hash-chained ledgers, and checkpoint-resume for long tasks.

## 何时使用

- 需要给自治智能体进化加准入/监控/终审三道闸
- 需要哈希链台账留痕与断点续跑长任务
- 需要零依赖的治理运行时

## 最小用法

```bash
python3 九枢长任务.py selftest   # 长任务自测（7 项检查全过即部署就绪）
python3 九枢长任务.py submit prod  # 派一个内建慢工件（生产实跑）
python3 九枢长任务.py status      # 查进度
```

## 自检

```bash
python3 九枢长任务.py selftest
```
