#!/usr/bin/env bash
# SessionStart hook: print the latest INTENT / SPEC / PLAN and their Status lines.
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0

echo "Where we are (load the workflow skill before starting or resuming a step):"
for kind in intent:INTENT spec:SPEC plan:PLAN roadmap:ROADMAP; do
  dir="docs/${kind%%:*}"
  prefix="${kind##*:}"
  latest=$(ls "$dir"/"$prefix"-*.md 2>/dev/null | sort | tail -n 1)
  if [ -z "$latest" ]; then
    echo "- $prefix: none yet"
  else
    status=$(grep -m 1 '^\*\*Status:\*\*' "$latest" | sed 's/<!--.*-->//')
    echo "- $latest: ${status:-no Status line}"
  fi
done
