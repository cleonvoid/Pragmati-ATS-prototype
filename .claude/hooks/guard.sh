#!/usr/bin/env bash
# PreToolUse guard (CLAUDE.md Hard rules): no edit to a migration already on full-app.
input=$(cat)
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0
block() { echo "$1" >&2; exit 2; }

case "$(jq -r '.tool_name' <<<"$input")" in
  Edit|Write|MultiEdit|NotebookEdit)
    path=$(jq -r '.tool_input.file_path // .tool_input.notebook_path // ""' <<<"$input")
    rel=${path#"$(pwd -P)"/}; rel=${rel#"$PWD"/}
    case "$rel" in
      db/migrations/*)
        # local full-app too: it can be ahead of origin (migrations applied on the demo DB but not pushed yet)
        for ref in origin/full-app full-app; do
          if git cat-file -e "$ref:$rel" 2>/dev/null; then
            block "Blocked: $rel is on $ref, so it may have run on a database. Add a new migration instead."
          fi
        done ;;
    esac ;;
esac
exit 0
