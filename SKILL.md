---
name: codex-reset-verification
description: 核验 Codex 全员额度重置消息并通知 Jerel。单源信号立即通知并标注未交叉确认；至少两个独立来源交叉验证后才报告为确认消息。误报会导致 Jerel 提前消耗光额度，准确性优先于速度。触发：Codex 重置通知 hook 唤醒、Jerel 问重置消息是否属实、要求交叉验证重置消息。
---

# Codex 重置消息双源交叉验证

## 为什么

Jerel 会据重置通知提前消耗额度。误报 = 额度白烧且等不到重置。
因此：**单源信号立即通知但明确标注「单源未交叉确认」；没有双源确认，
就不发确认消息**。Jerel 据标注自行决定是否提前消耗。

## 来源（按优先级）

1. **codex-reset.com** 免费 JSON API（无 key，轮询 ≤1 次/分钟，展示须署名
   「数据：[codex-reset.com](https://codex-reset.com/)」）：
   - `GET /api/timeline?locale=zh` — 事件列表（id=帖子 ID、summary、announced_at UTC、
     official_window、announcement_state、observation_result、group reset/credits）
   - `GET /api/forecast?tz=Asia/Shanghai` — official_signal、last_reset_at、概率
   - 注意：announced_at 有时是收录时刻而非发帖时刻（回填事件可差约 1 天）。
2. **whenreset.fyi** 独立存档：`https://www.whenreset.fyi/codex/history`
   每条 `<article class="archive-entry" id="post-<帖子ID>">`，含
   `<time datetime="...Z">`、类型（Scheduled / Reset announcement）、正文、X 链接。
   更新快（2026-12-29 实测与来源 1 同步到分钟级）。
3. **备选第二来源**（来源 2 不可达时）：agentgid.com/limits/resets/codex/、
   ailimit.date/codex-reset 页面中出现同一帖子 ID 或正文核心短语。
   这两家更新慢（小时级），只作替补，不单独触发。
   其他追踪站（codexreset.dev、limitdigest、planyield、okkmax、resetbeacon）
   2026-12-29 实测均滞后数小时至一天，不作验证来源。

X 原帖本机读不了（x.com 403 / 域名策略拦截），不要为读原帖反复重试；
双源存档 + 雪花时间戳即为验证标准。

## 验证规则（全部满足才算确认）

1. **同一帖子 ID** 出现在至少两个独立来源。
2. **正文互相印证**：去 @提及与链接后词集重叠系数 ≥ 0.6
   （whenreset 正文可能带被回复人 @ 前缀，codex-reset summary 可能截断）。
3. **雪花时间戳吻合**：发帖时刻 = `((id>>22)+1288834974657)` 毫秒（地面真值）；
   各来源时间戳与它偏差 ≤2 小时。偏差更大 = 回填/错标，不计入确认。
4. 作者须为 @thsottiaux（Tibo，Codex 负责人）；其他账号的重置说法不算官方宣布。

## 状态机（已在脚本中固化）

实现：`~/workspace/projects/codex-reset-watch/poll.py`，由 hook
`codex-reset-watch` 每 2 分钟调用，状态 `~/hooks/state/state.json`。

- 来源 1 出现新事件/forecast 预告信号 → 入 `pending` 并立即 wake 一次，
  `kind=unconfirmed_single_source`，报告标题标注「单源未交叉确认」，
  说明第二来源尚未跟上、确认后会再发更新，提醒据此消耗有误报风险。
- 每轮用来源 2（不可达时来源 3）按上节规则验证 pending；
  双源确认 → 再 wake 一次 `kind=confirmed_reset_event` 更新，含 verification 明细。
- 同一信号单源只报一次、确认只报一次；始终无第二来源则不再重复。
- 主来源连续失败 12 次（约 24 分钟）→ wake 报通道失效。
- 首次运行只建基线，不补报旧事件。

worker 收到 wake 后仍须亲自直读两来源复核（指令已写入 hook prompt），
脚本验证不替代 worker 复核。

## 时间解析

- 发帖时刻以雪花时间戳为准，换算东八区报告。
- 落地时间：official_window（UTC）优先；否则 summary 原文
  （"by 4pm PST"、"tomorrow"）：today/tomorrow 以发帖时刻的**太平洋日期**为锚。
- Tibo 常年写 PST，按落地日太平洋实际时制换算：冬令时 UTC-8；
  夏令时 UTC-7（2026 年 3/8–11/1）。
- "by/before X" = 最晚落地、可能提前；传播再加 10–15 分钟，保留不确定性。
- 只有日期没有时刻：报窗口范围（如东八区某日 16:00 至次日 15:59），
  不编造确切时刻；「多在太平洋下午落地」类惯例必须标注为推断。
- 换算用 `date` 命令验算，不心算。

## 状态区分

- `announcement_state=hinted/announced` 且落地在未来 = 预告（重点报剩余时长）。
- `observation_result=reset_observed` = 已落地/传播中。
- `group=credits` = banked reset（存入账号、需自己 Settings → Usage 兑换），
  与全员直接重置分开说。
- 全员公开重置 ≠ 已确认到账 Jerel 个人账号；建议 Settings → Usage 或 CLI `/status` 核对。
- Jerel 已明确不要个人账号额度重置提醒（2026-12-29），不要再 offer。

## 报告格式

中文、结论先行：验证状态（双源确认/单源未交叉确认）→ 重置类型 → 发帖时刻（东八区）→
预计落地窗口（东八区）与剩余时长 → summary 原文 → X 原帖链接 →
两个来源链接 → 数据署名 codex-reset.com。

## Antigravity（Gemini）重置（2026-12-29 Jerel 要求加入）

同一套双源规则，宣布者为 Antigravity 负责人 Varun Mohan (@_mohansolo)
等官方账号。实现 `antigravity.py`，与 Codex 共用 hook `codex-reset-watch`
（每 2 分钟双跑，payload 带 service 字段区分），状态
`~/hooks/state/antigravity-state.json`。

来源：
1. **geminireset.com/feed.xml**（RSS）：只收 category=Confirmed reset 与
   Reset promised，guid 含帖子 ID，description 含原帖逐字引用。
2. **venhub.dev/feeds/all.atom**（Atom）：只收 category reset+Gemini，
   内容含原帖链接；公开使用署名 Data from [VenHub](https://venhub.dev)。
   该 feed 只保留近期条目，第二来源确认窗口有限，单源标注更重要。

口径差异：
- Antigravity 重置宣布即已执行/传播中（kind=reset）；kind=promised 是
  承诺稍后重置、落地时刻未定，报告明说未定，不要编造时刻。
- 只重置 Gemini 模型额度，Claude 等其他模型池不在范围内；
  每档补多少官方通常不公布。
- 周刷新时间不变（2026-12-24 起新系统），不用领取，
  Settings → Usage 或 CLI `/usage` 核对到账。
- 先例：2026-12-24 22:51 UTC 圣诞重置、12-28 21:11 UTC 年末再重置，
  均双源可查。
