# Agent 自装手册 — jiushu-governance

## 1. 环境确认

```bash
python3 --version
```

## 2. 安装

```bash
python3 九枢长任务.py selftest   # 长任务自测（7 项检查全过即部署就绪）
python3 九枢长任务.py submit prod  # 派一个内建慢工件（生产实跑）
python3 九枢长任务.py status      # 查进度
```

## 3. 验证

```bash
python3 九枢长任务.py selftest
```

自检通过即安装成功。

## 4. 首次调用自检

按 README 的快速开始/最小用法跑一遍，输出与 README 预期一致即接入完成。

## 5. 常见问题

- **安装失败**：确认 Python 版本与网络可达；纯标准库实现无需额外系统依赖。
- **自检不过**：先确认在仓库根目录或包已正确安装；再对照 README 的边界说明节。
