# EVIDENCE · 声称即对账

## 声称即对账表

| 产品声称 | 证据类型 | 如何复现 | 预期结果 |
| --- | --- | --- | --- |
| 三道闸（准入/监控/终审）＋裁决内核 | 功能实测 | python3 九枢长任务.py selftest | 7 项检查全过，闸门链路被覆盖 |
| 哈希链台账与断点续跑 | 功能实测 | submit prod 后 status 查进度，中断后重入 | 台账链完整，任务可续跑 |
| 零第三方依赖，Python>=3.7 | 环境实测 | 低版本 Python 环境跑 selftest | 正常运行 |

> 定性声称以文档审读与结构核对为准；可跑命令以本机重跑为准。

## 一键复现

```bash
python3 九枢长任务.py selftest   # 长任务自测（7 项检查全过即部署就绪）
python3 九枢长任务.py selftest
```

## 回链

维护者站点与成果总册：[huodouai.com](https://huodouai.com)
