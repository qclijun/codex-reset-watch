#!/usr/bin/env bash
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

# Codex + Antigravity 全员重置通知：双源交叉验证，单源标注先报、双源确认更新
# （误报会让 Jerel 提前烧额度）。逻辑在 ~/workspace/projects/codex-reset-watch/
# 的 poll.py（Codex）与 antigravity.py（Antigravity），流程见
# ~/workspace/custom-skills/codex-reset-verification/SKILL.md。

mkdir -p "$HATCH_HOOK_STATE_DIR"
export HATCH_HOOK_DRY_RUN="${HATCH_HOOK_DRY_RUN:-0}"
export STATE_FILE="$HATCH_HOOK_STATE_DIR/state.json"
export AG_STATE_FILE="$HATCH_HOOK_STATE_DIR/antigravity-state.json"

codex_result="$(python3 "$HOME/workspace/projects/codex-reset-watch/poll.py")"
ag_result="$(python3 "$HOME/workspace/projects/codex-reset-watch/antigravity.py")"

result="$(CODEX_RESULT="$codex_result" AG_RESULT="$ag_result" python3 - <<'PY'
import json, os
parts = [json.loads(os.environ["CODEX_RESULT"]), json.loads(os.environ["AG_RESULT"])]
wakes = [p for p in parts if p["decision"] == "wake"]
if wakes:
    print(json.dumps({
        "decision": "wake",
        "reason": "；".join(p["reason"] for p in wakes),
        "payload": {"events": [p["payload"] for p in wakes]},
    }, ensure_ascii=False))
else:
    print(json.dumps({
        "decision": "silent",
        "reason": "；".join(p["reason"] for p in parts),
        "payload": {"codex": parts[0]["payload"], "antigravity": parts[1]["payload"]},
    }, ensure_ascii=False))
PY
)"

decision="$(printf '%s' "$result" | python3 -c 'import json,sys; print(json.load(sys.stdin)["decision"])')"
reason="$(printf '%s' "$result" | python3 -c 'import json,sys; print(json.load(sys.stdin)["reason"])')"
payload="$(printf '%s' "$result" | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["payload"], ensure_ascii=False))')"

log "poll" "$payload"
if [ "$decision" = "wake" ]; then
  wake "$reason" "$payload"
else
  silent "$reason" "$payload"
fi
