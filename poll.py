#!/usr/bin/env python3
"""Codex 全员重置通知轮询：双源交叉验证后才唤醒。

误报代价：Jerel 会据通知提前消耗额度，误报 = 额度白烧。因此：
- 单一来源出现新事件立即 wake 一次，明确标注「单源未交叉确认」。
- 至少两个独立来源出现同一帖子 ID、且正文互相印证后，再 wake 一次
  「双源确认」更新；始终无第二来源则不再重复通知。
- 帖子 ID 的雪花时间戳是发帖时刻的地面真值；来源时间戳与它偏差 >2 小时
  视为数据异常，不计入确认（防回填/错标时间）。

来源：
1. codex-reset.com 免费 JSON API（/api/timeline + /api/forecast，展示须署名）
2. whenreset.fyi/codex/history（独立存档，含 X 帖子链接与 UTC 时间）
3. 备选（第二来源不可达时）：agentgid.com / ailimit.date 页面中出现同一帖子
   ID 或正文核心短语，只作第二来源的替补，不单独触发。

输出一行 JSON：{"decision": "wake"|"silent", "reason": ..., "payload": {...}}
状态文件由环境变量 STATE_FILE 指定。URL 可用环境变量覆盖（测试用 file://）。
"""
import json
import os
import re
import subprocess
import sys
import time

UA = "jerel-codex-reset-notifier/1.0 (personal Muse agent)"
TIMELINE_URL = os.environ.get("CR_TIMELINE_URL", "https://codex-reset.com/api/timeline?locale=zh")
FORECAST_URL = os.environ.get("CR_FORECAST_URL", "https://codex-reset.com/api/forecast?tz=Asia/Shanghai")
WHENRESET_URL = os.environ.get("CR_WHENRESET_URL", "https://www.whenreset.fyi/codex/history")
TERTIARY_URLS = [u for u in os.environ.get(
    "CR_TERTIARY_URLS",
    "https://agentgid.com/limits/resets/codex/ https://ailimit.date/codex-reset",
).split() if u]
STATE_FILE = os.environ.get("STATE_FILE", "")
DRY = os.environ.get("HATCH_HOOK_DRY_RUN") == "1"
TIMESTAMP_TOLERANCE_SECS = 2 * 3600
FAIL_WAKE_AT = 12  # 主来源连续失败约 24 分钟才报通道失效


def fetch(url):
    r = subprocess.run(
        ["curl", "--fail", "--silent", "--show-error", "--max-time", "15",
         "-H", f"User-Agent: {UA}", url],
        capture_output=True, text=True, timeout=30)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(f"fetch failed: {url} rc={r.returncode}")
    return r.stdout


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return None


def save_state(s):
    if DRY:
        return
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


def snowflake_ts(post_id):
    """X 帖子 ID 内嵌发帖时刻（毫秒），地面真值。"""
    return ((int(post_id) >> 22) + 1288834974657) / 1000.0


def parse_iso(s):
    if not s:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def norm_words(text):
    text = re.sub(r"https?://\S+", " ", text or "")
    text = re.sub(r"@\w+", " ", text)
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def text_agrees(a, b):
    """两来源正文是否互相印证：词集重叠系数 >= 0.6（短句取包含关系）。"""
    wa, wb = norm_words(a), norm_words(b)
    if not wa or not wb:
        return False
    inter = len(wa & wb)
    return inter / min(len(wa), len(wb)) >= 0.6


def parse_whenreset(html_text):
    """返回 {post_id: {"ts": epoch, "kind": str, "text": str}}。
    页面结构：<article class="archive-entry" id="post-<id>">
      <header><time datetime="...Z">...</time> <span>Scheduled</span></header>
      <h3>@thsottiaux</h3><p>正文</p>...</article>"""
    import html as html_mod
    records = {}
    for m in re.finditer(
            r'<article class="archive-entry" id="post-(\d+)">(.*?)</article>',
            html_text, flags=re.S):
        pid, block = m.group(1), m.group(2)
        tm = re.search(r'datetime="([^"]+)"', block)
        kind_m = re.search(r"</time></a>\s*<span>([^<]+)</span>", block)
        body_m = re.search(r"<h3>@thsottiaux</h3>\s*<p>(.*?)</p>", block, flags=re.S)
        if not (tm and body_m):
            continue
        ts = parse_iso(tm.group(1))
        if ts is None:
            continue
        body = html_mod.unescape(re.sub(r"<[^>]+>", " ", body_m.group(1)))
        records[pid] = {"ts": ts,
                        "kind": kind_m.group(1).strip() if kind_m else "",
                        "text": re.sub(r"\s+", " ", body).strip()}
    return records


def main():
    now = time.time()
    state = load_state() or {"seen_ids": [], "pending": {}, "fail_count": 0,
                             "signal_sig": None, "baseline_done": False}

    # ---- 来源 1：codex-reset.com ----
    try:
        timeline = json.loads(fetch(TIMELINE_URL))
        forecast = json.loads(fetch(FORECAST_URL))
        events = timeline["events"]
        assert isinstance(events, list) and events
    except Exception as e:
        state["fail_count"] = state.get("fail_count", 0) + 1
        save_state(state)
        if state["fail_count"] == FAIL_WAKE_AT:
            print(json.dumps({"decision": "wake",
                              "reason": "codex-reset.com API 连续 12 次拉取失败（约 24 分钟），重置通知暂时失效",
                              "payload": {"kind": "fetch_failure", "service": "codex", "fail_count": FAIL_WAKE_AT,
                                          "error": str(e)[:200]}}, ensure_ascii=False))
        else:
            print(json.dumps({"decision": "silent",
                              "reason": f"primary fetch failed ({state['fail_count']})",
                              "payload": {}}, ensure_ascii=False))
        return

    relevant = [e for e in events if e.get("group") in ("reset", "credits")]
    signal = forecast.get("official_signal") or {}
    signal_id = str(signal.get("tweet_id") or "")

    if not state.get("baseline_done"):
        state.update({"seen_ids": [e["id"] for e in relevant], "pending": {},
                      "fail_count": 0, "baseline_done": True})
        save_state(state)
        print(json.dumps({"decision": "silent", "reason": "baseline established",
                          "payload": {"events": len(relevant)}}, ensure_ascii=False))
        return

    seen = set(state.get("seen_ids") or [])
    pending = state.setdefault("pending", {})

    # 新事件入 pending（不直接通知）
    for e in relevant:
        if e["id"] not in seen and e["id"] not in pending:
            pending[e["id"]] = {
                "first_seen": now, "notified": False,
                "event": {k: e.get(k) for k in
                          ("id", "type", "group", "summary", "url", "announced_at",
                           "effective_at", "official_window", "announcement_state",
                           "observation_result", "scope")},
            }
    # forecast 预告信号若不在 timeline，也作为候选入 pending
    if signal_id and signal_id not in seen and signal_id not in pending:
        pending[signal_id] = {
            "first_seen": now, "notified": False,
            "event": {"id": signal_id, "group": "reset",
                      "summary": signal.get("summary"),
                      "url": signal.get("url"),
                      "announced_at": signal.get("at"),
                      "official_window": signal.get("window"),
                      "announcement_state": "hinted",
                      "observation_result": "unknown", "scope": None},
        }

    state["seen_ids"] = [e["id"] for e in relevant][:200]
    state["fail_count"] = 0

    if not pending:
        save_state(state)
        print(json.dumps({"decision": "silent", "reason": "no pending candidates",
                          "payload": {"last_reset_at": forecast.get("last_reset_at")}},
                         ensure_ascii=False))
        return

    # ---- 来源 2：whenreset.fyi ----
    second = {}
    second_error = None
    try:
        second = parse_whenreset(fetch(WHENRESET_URL))
    except Exception as e:
        second_error = str(e)[:200]

    # ---- 来源 3（备选）：页面含同一帖子 ID 或核心短语 ----
    tertiary_text = ""
    if not second:
        for u in TERTIARY_URLS:
            try:
                tertiary_text += fetch(u) + "\n"
            except Exception:
                pass

    confirmed, unconfirmed_due = [], []
    for pid, item in list(pending.items()):
        if item.get("notified_confirmed"):
            continue
        ev = item["event"]
        truth = snowflake_ts(pid)
        checks = {"post_id": pid, "snowflake_ts": truth, "sources": []}

        # 来源 1 自洽性：announced_at 与雪花时间偏差
        ann = parse_iso(ev.get("announced_at"))
        if ann is not None and abs(ann - truth) > TIMESTAMP_TOLERANCE_SECS:
            checks["primary_timestamp_anomaly_secs"] = int(ann - truth)
        checks["sources"].append("codex-reset.com")

        # 来源 2 印证：同 ID + 正文一致 + 时间戳与雪花时间吻合
        rec = second.get(pid)
        if rec and text_agrees(ev.get("summary"), rec["text"]) \
                and abs(rec["ts"] - truth) <= TIMESTAMP_TOLERANCE_SECS:
            checks["sources"].append("whenreset.fyi")
            checks["second_source"] = {"kind": rec["kind"], "text": rec["text"],
                                       "ts": rec["ts"]}
        elif tertiary_text and (pid in tertiary_text or
                                (ev.get("summary") and
                                 " ".join(sorted(norm_words(ev["summary"]))[:4]) in
                                 " ".join(sorted(norm_words(tertiary_text))))):
            checks["sources"].append("tertiary-page")

        if len(checks["sources"]) >= 2 and "primary_timestamp_anomaly_secs" not in checks:
            item["notified_confirmed"] = True
            item["confirmed_at"] = now
            confirmed.append({"event": ev, "verification": checks})
        elif not item.get("notified_single"):
            # 单源先通知一次并标注未交叉确认；确认后再发双源确认更新
            item["notified_single"] = True
            item["single_notified_at"] = now
            unconfirmed_due.append({"event": ev, "verification": checks,
                                    "pending_hours": round((now - item["first_seen"]) / 3600, 1)})

    # 清理超过 7 天的 pending
    for pid in [p for p, it in pending.items() if now - it["first_seen"] > 7 * 86400]:
        del pending[pid]
    save_state(state)

    forecast_slim = {
        "probabilities": {k: (forecast.get("probabilities") or {}).get(k)
                          for k in ("rounded_24h", "rounded_48h")},
        "official_signal": signal or None,
        "last_reset_at": forecast.get("last_reset_at"),
        "updated_at": forecast.get("updated_at"),
    }
    if confirmed:
        reason = "Codex 重置双源确认：" + "; ".join(
            (c["event"].get("summary") or "")[:80] for c in confirmed[:2])
        if unconfirmed_due:
            reason += "；另有单源未交叉确认信号：" + "; ".join(
                (c["event"].get("summary") or "")[:80] for c in unconfirmed_due[:2])
        print(json.dumps({"decision": "silent" if DRY else "wake",
                          "reason": ("[dry-run would wake] " if DRY else "") + reason,
                          "payload": {"kind": "confirmed_reset_event", "service": "codex",
                                      "confirmed": confirmed,
                                      "unconfirmed": unconfirmed_due,
                                      "forecast": forecast_slim, "dry_run": DRY}},
                         ensure_ascii=False))
    elif unconfirmed_due:
        reason = "Codex 重置单源信号（未交叉确认，注明单源）：" + "; ".join(
            (c["event"].get("summary") or "")[:80] for c in unconfirmed_due[:2])
        print(json.dumps({"decision": "silent" if DRY else "wake",
                          "reason": ("[dry-run would wake] " if DRY else "") + reason,
                          "payload": {"kind": "unconfirmed_single_source", "service": "codex",
                                      "unconfirmed": unconfirmed_due,
                                      "second_source_error": second_error,
                                      "forecast": forecast_slim, "dry_run": DRY}},
                         ensure_ascii=False))
    else:
        print(json.dumps({"decision": "silent",
                          "reason": f"{len(pending)} candidate(s) pending second-source confirmation",
                          "payload": {"pending_ids": list(pending),
                                      "second_source_error": second_error}},
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
