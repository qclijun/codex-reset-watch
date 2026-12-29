#!/usr/bin/env python3
"""Antigravity (Gemini) 全员额度重置通知轮询：双源交叉验证。

与 Codex 侧同一规则（见 SKILL.md）：单源信号立即通知并标注
「单源未交叉确认」；两独立来源同帖子 ID + 正文印证 + 雪花时间戳吻合后，
再发「双源确认」更新；同一信号各只报一次。

来源：
1. geminireset.com/feed.xml（RSS，含 Confirmed reset 与 Reset promised，
   guid 含帖子 ID，正文为原帖逐字引用）
2. venhub.dev/feeds/all.atom（Atom，category reset+Gemini，内容含原帖链接；
   公开使用请署名 Data from VenHub https://venhub.dev）

宣布者为 Antigravity 负责人 Varun Mohan (@_mohansolo) 等官方账号。
重置只覆盖 Gemini 模型额度，周刷新时间不变（2026-12-24 起的新系统）。

输出一行 JSON：{"decision": "wake"|"silent", "reason": ..., "payload": {...}}
状态文件由环境变量 AG_STATE_FILE 指定。URL 可用环境变量覆盖（测试用 file://）。
"""
import html as html_mod
import json
import os
import re
import sys
import time
from email.utils import parsedate_to_datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from poll import fetch, snowflake_ts, text_agrees, TIMESTAMP_TOLERANCE_SECS

FEED1_URL = os.environ.get("AG_FEED1_URL", "https://geminireset.com/feed.xml")
FEED2_URL = os.environ.get("AG_FEED2_URL", "https://venhub.dev/feeds/all.atom")
STATE_FILE = os.environ.get("AG_STATE_FILE", "")
DRY = os.environ.get("HATCH_HOOK_DRY_RUN") == "1"
FAIL_WAKE_AT = 12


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


def clean(text):
    text = html_mod.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def parse_geminireset(xml):
    """返回 {post_id: {ts, kind, title, text, url}}，只收重置与重置承诺。"""
    records = {}
    for m in re.finditer(r"<item>(.*?)</item>", xml, flags=re.S):
        b = m.group(1)
        cat = re.search(r"<category>([^<]*)</category>", b)
        if not cat or cat.group(1) not in ("Confirmed reset", "Reset promised"):
            continue
        guid = re.search(r"<guid[^>]*>[^<]*:(\d+)</guid>", b)
        pub = re.search(r"<pubDate>([^<]*)</pubDate>", b)
        title = re.search(r"<title>([^<]*)</title>", b)
        desc = re.search(r"<description>(.*?)</description>", b, flags=re.S)
        if not (guid and pub and desc):
            continue
        pid = guid.group(1)
        # 正文在引号内逐字引用，取最长引文段
        body = clean(desc.group(1))
        quoted = re.findall(r"[“\"](.+?)[”\"]", body, flags=re.S)
        text = max(quoted, key=len) if quoted else body
        records[pid] = {
            "ts": parsedate_to_datetime(pub.group(1)).timestamp(),
            "kind": "promised" if cat.group(1) == "Reset promised" else "reset",
            "title": clean(title.group(1)) if title else "",
            "text": text,
            "url": f"https://x.com/_mohansolo/status/{pid}",
        }
    return records


def parse_venhub(atom):
    """返回 {post_id: {ts, text}}，只收 category reset+Gemini。"""
    records = {}
    for m in re.finditer(r"<entry>(.*?)</entry>", atom, flags=re.S):
        b = m.group(1)
        cats = re.findall(r'<category term="([^"]+)"', b)
        if "reset" not in cats or "Gemini" not in cats:
            continue
        pid_m = re.search(r"x\.com/\w+/status/(\d+)", html_mod.unescape(b))
        upd = re.search(r"<updated>([^<]*)</updated>", b)
        content = re.search(r'<content[^>]*>(.*?)</content>', b, flags=re.S)
        if not (pid_m and upd and content):
            continue
        from poll import parse_iso
        ts = parse_iso(upd.group(1))
        if ts is None:
            continue
        records[pid_m.group(1)] = {"ts": ts, "text": clean(content.group(1))}
    return records


def main():
    now = time.time()
    state = load_state() or {"seen_ids": [], "pending": {}, "fail_count": 0,
                             "baseline_done": False}
    try:
        primary = parse_geminireset(fetch(FEED1_URL))
        assert primary
    except Exception as e:
        state["fail_count"] = state.get("fail_count", 0) + 1
        save_state(state)
        if state["fail_count"] == FAIL_WAKE_AT:
            print(json.dumps({"decision": "wake",
                              "reason": "geminireset.com feed 连续 12 次拉取失败（约 24 分钟），Antigravity 重置通知暂时失效",
                              "payload": {"kind": "fetch_failure", "service": "antigravity",
                                          "fail_count": FAIL_WAKE_AT,
                                          "error": str(e)[:200]}}, ensure_ascii=False))
        else:
            print(json.dumps({"decision": "silent",
                              "reason": f"antigravity primary fetch failed ({state['fail_count']})",
                              "payload": {}}, ensure_ascii=False))
        return

    if not state.get("baseline_done"):
        state.update({"seen_ids": list(primary), "pending": {},
                      "fail_count": 0, "baseline_done": True})
        save_state(state)
        print(json.dumps({"decision": "silent", "reason": "antigravity baseline established",
                          "payload": {"events": len(primary)}}, ensure_ascii=False))
        return

    seen = set(state.get("seen_ids") or [])
    pending = state.setdefault("pending", {})
    for pid, rec in primary.items():
        if pid not in seen and pid not in pending:
            pending[pid] = {"first_seen": now, "event": dict(rec, id=pid)}
    state["seen_ids"] = list(primary)[:200]
    state["fail_count"] = 0

    if not pending:
        save_state(state)
        print(json.dumps({"decision": "silent", "reason": "no antigravity candidates",
                          "payload": {}}, ensure_ascii=False))
        return

    second, second_error = {}, None
    try:
        second = parse_venhub(fetch(FEED2_URL))
    except Exception as e:
        second_error = str(e)[:200]

    confirmed, unconfirmed_due = [], []
    for pid, item in list(pending.items()):
        if item.get("notified_confirmed"):
            continue
        ev = item["event"]
        truth = snowflake_ts(pid)
        checks = {"post_id": pid, "snowflake_ts": truth, "sources": ["geminireset.com"]}
        if abs(ev["ts"] - truth) > TIMESTAMP_TOLERANCE_SECS:
            checks["primary_timestamp_anomaly_secs"] = int(ev["ts"] - truth)
        rec = second.get(pid)
        if rec and text_agrees(ev["text"], rec["text"]) \
                and abs(rec["ts"] - truth) <= TIMESTAMP_TOLERANCE_SECS:
            checks["sources"].append("venhub.dev")
            checks["second_source"] = {"text": rec["text"], "ts": rec["ts"]}
        if len(checks["sources"]) >= 2 and "primary_timestamp_anomaly_secs" not in checks:
            item["notified_confirmed"] = True
            item["confirmed_at"] = now
            confirmed.append({"event": ev, "verification": checks})
        elif not item.get("notified_single"):
            item["notified_single"] = True
            item["single_notified_at"] = now
            unconfirmed_due.append({"event": ev, "verification": checks})

    for pid in [p for p, it in pending.items() if now - it["first_seen"] > 7 * 86400]:
        del pending[pid]
    save_state(state)

    def label(items):
        return "; ".join((i["event"].get("title") or i["event"]["text"])[:80]
                         for i in items[:2])

    if confirmed:
        reason = "Antigravity 重置双源确认：" + label(confirmed)
        if unconfirmed_due:
            reason += "；另有单源未交叉确认信号：" + label(unconfirmed_due)
        print(json.dumps({"decision": "silent" if DRY else "wake",
                          "reason": ("[dry-run would wake] " if DRY else "") + reason,
                          "payload": {"kind": "confirmed_reset_event", "service": "antigravity",
                                      "confirmed": confirmed, "unconfirmed": unconfirmed_due,
                                      "dry_run": DRY}}, ensure_ascii=False))
    elif unconfirmed_due:
        reason = "Antigravity 重置单源信号（未交叉确认，注明单源）：" + label(unconfirmed_due)
        print(json.dumps({"decision": "silent" if DRY else "wake",
                          "reason": ("[dry-run would wake] " if DRY else "") + reason,
                          "payload": {"kind": "unconfirmed_single_source",
                                      "service": "antigravity",
                                      "unconfirmed": unconfirmed_due,
                                      "second_source_error": second_error,
                                      "dry_run": DRY}}, ensure_ascii=False))
    else:
        print(json.dumps({"decision": "silent",
                          "reason": f"{len(pending)} antigravity candidate(s) pending confirmation",
                          "payload": {"pending_ids": list(pending),
                                      "second_source_error": second_error}},
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
