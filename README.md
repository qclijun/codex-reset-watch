# codex-reset-watch

Codex 全员额度重置通知：双源交叉验证，单源先报并标注、双源确认后再更新。

误报代价很高（会据通知提前消耗光额度），所以规则是：

- **单源信号立即通知一次，明确标注「单源未交叉确认」**；
- 至少两个独立来源出现同一帖子 ID、正文互相印证、雪花时间戳吻合后，
  再发一条「双源确认」更新；
- 同一信号单源与确认各只报一次，不重复刷屏。

## 来源

1. [codex-reset.com](https://codex-reset.com/) 免费 JSON API
   （`/api/timeline` + `/api/forecast`，无 key，轮询 ≤1 次/分钟，展示须署名）
2. [whenreset.fyi](https://www.whenreset.fyi/codex/history) 独立存档
   （含帖子 ID、UTC 时间、正文）
3. 备选第二来源：agentgid.com、ailimit.date（更新慢，只作替补）

验证规则、时间解析（太平洋日期锚、PST/PDT 实际时制、雪花时间戳）、
报告格式见 [SKILL.md](SKILL.md)。

## 文件

- `poll.py` — 轮询与验证状态机，输出一行 JSON
  （`{"decision": "wake"|"silent", "reason": ..., "payload": {...}}`）。
  状态文件由环境变量 `STATE_FILE` 指定；URL 可用 `CR_TIMELINE_URL` /
  `CR_FORECAST_URL` / `CR_WHENRESET_URL` / `CR_TERTIARY_URLS` 覆盖（测试用）。
- `hook.sh` — Muse hook 包装脚本（每 2 分钟轮询，wake 时唤醒 worker
  直读两来源复核后报告）。路径按本机 `~/workspace/projects/codex-reset-watch/`
  写死，迁移时改这一行。
- `SKILL.md` — 技能文档：验证标准、状态机、时间解析、报告格式。
- `tests/` — 真实数据 fixture（2026-12-29 抓取裁剪）与场景测试。

## 运行

```bash
STATE_FILE=/tmp/state.json python3 poll.py
python3 tests/run_scenarios.py   # 五个场景全过才算正常
```

首次运行只建基线、不补报旧事件。主来源连续失败 12 次（约 24 分钟）
才报告通道失效。

数据：[codex-reset.com](https://codex-reset.com/)
