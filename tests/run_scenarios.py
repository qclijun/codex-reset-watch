#!/usr/bin/env python3
"""场景测试：用真实数据 fixture（2026-12-29 抓取并裁剪）验证状态机。

场景：
1. 单源新信号 -> 立即 wake，标注单源未交叉确认
2. 同一信号下一轮仍单源 -> 静默，不重复
3. 第二来源跟上 -> wake 双源确认更新
4. 已确认后 -> 静默
5. 新信号且双源齐 -> 直接双源确认
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STATE = "/tmp/cr-test-state.json"

base = dict(os.environ,
            CR_TIMELINE_URL="file://" + os.path.join(HERE, "timeline.json"),
            CR_FORECAST_URL="file://" + os.path.join(HERE, "forecast.json"),
            CR_TERTIARY_URLS="")


def run(state, whenreset_url):
    with open(STATE, "w") as f:
        json.dump(state, f)
    env = dict(base, STATE_FILE=STATE, CR_WHENRESET_URL=whenreset_url)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "poll.py")],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    with open(STATE) as f:
        return d, json.load(f)


def main():
    tl = json.load(open(os.path.join(HERE, "timeline.json")))
    ids = [e["id"] for e in tl["events"] if e.get("group") in ("reset", "credits")]
    latest = ids[0]

    # 第二来源缺最新记录的版本
    html = open(os.path.join(HERE, "whenreset.html")).read()
    empty = html.replace(f"post-{latest}", "post-999").replace(
        f"status/{latest}", "status/999")
    empty_path = "/tmp/cr-whenreset-empty.html"
    open(empty_path, "w").write(empty)
    full_url = "file://" + os.path.join(HERE, "whenreset.html")
    empty_url = "file://" + empty_path

    fresh = {"seen_ids": ids[1:], "pending": {}, "fail_count": 0, "baseline_done": True}

    d, s = run(dict(fresh), empty_url)
    assert d["decision"] == "wake" and d["payload"]["kind"] == "unconfirmed_single_source", d
    print("1 单源新信号立即通知并标注 OK")

    d, s = run(s, empty_url)
    assert d["decision"] == "silent", d
    print("2 单源不重复通知 OK")

    d, s = run(s, full_url)
    assert d["decision"] == "wake" and d["payload"]["kind"] == "confirmed_reset_event", d
    print("3 第二来源跟上发双源确认 OK")

    d, s = run(s, full_url)
    assert d["decision"] == "silent", d
    print("4 已确认后静默 OK")

    d, s = run(dict(fresh), full_url)
    assert d["decision"] == "wake" and d["payload"]["kind"] == "confirmed_reset_event", d
    print("5 双源齐直接确认 OK")

    print("全部场景通过")


if __name__ == "__main__":
    main()
