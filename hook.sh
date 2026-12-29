#!/usr/bin/env bash
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

# Codex 全员重置通知：双源交叉验证后才唤醒（误报会让 Jerel 提前烧额度）。
# 逻辑在 ~/workspace/projects/codex-reset-watch/poll.py，流程见
# ~/workspace/custom-skills/codex-reset-verification/SKILL.md。
# 来源1 codex-reset.com API；来源2 whenreset.fyi 独立存档；单源信号只 pending。

mkdir -p "$HATCH_HOOK_STATE_DIR"
export STATE_FILE="$HATCH_HOOK_STATE_DIR/state.json"
export HATCH_HOOK_DRY_RUN="${HATCH_HOOK_DRY_RUN:-0}"

result="$(python3 "$HOME/workspace/projects/codex-reset-watch/poll.py")"

decision="$(printf '%s' "$result" | python3 -c 'import json,sys; print(json.load(sys.stdin)["decision"])')"
reason="$(printf '%s' "$result" | python3 -c 'import json,sys; print(json.load(sys.stdin)["reason"])')"
payload="$(printf '%s' "$result" | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["payload"], ensure_ascii=False))')"

log "poll" "$payload"
if [ "$decision" = "wake" ]; then
  wake "$reason" "$payload"
else
  silent "$reason" "$payload"
fi
