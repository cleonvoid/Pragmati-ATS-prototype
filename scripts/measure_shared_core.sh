#!/usr/bin/env bash
# Measures how much of the app is shared by both clients and how much is client-specific.
# Method (README, "Shared core vs client config"): a file is CLIENT-SPECIFIC if it sits in a client's adapter folder,
# is the tenant config, is the Silico theme, or is the Bench ERP inbound adapter. Everything else under app/ is SHARED.
# The simulators (app/sims) are outside systems, not part of the product, so they are left out.
# Counts: Python files, Python lines (non-blank), HTML templates, HTTP routes. Run: scripts/measure_shared_core.sh
set -euo pipefail
cd "$(dirname "$0")/.."

is_client() {  # path -> exit 0 when client-specific
  case "$1" in
    app/adapters/carbon_bank/*|app/adapters/silico/*|app/config/tenants.py|app/web/static/silico-theme.css|app/adapters/inbound/erp_events.py) return 0 ;;
    *) return 1 ;;
  esac
}

py=$(find app -name '*.py' -not -path 'app/sims/*' -not -path '*/__pycache__/*' | sort)
tpl=$(find app/web/templates -name '*.html' | sort)
css=$(find app/web/static -maxdepth 1 -name '*.css' | sort)

row() {  # label shared client
  awk -v l="$1" -v s="$2" -v c="$3" 'BEGIN { printf "| %-34s | %6d | %6d | %5.1f%% |\n", l, s, c, 100 * s / (s + c) }'
}

echo "| Measure                            | Shared | Client | Shared % |"
echo "| ---------------------------------- | -----: | -----: | -------: |"
fs=0; fc=0; ls=0; lc=0; rs=0; rc=0
for f in $py; do
  n=$(grep -c . "$f" || true)
  r=$(grep -cE '^@router\.(get|post|put|delete|patch)' "$f" || true)
  if is_client "$f"; then fc=$((fc+1)); lc=$((lc+n)); rc=$((rc+r)); else fs=$((fs+1)); ls=$((ls+n)); rs=$((rs+r)); fi
done
row "Python files" $fs $fc
row "Python lines (non-blank)" $ls $lc
row "HTTP routes" $rs $rc
ts=0; tc=0; for f in $tpl; do if is_client "$f"; then tc=$((tc+1)); else ts=$((ts+1)); fi; done
row "HTML templates" $ts $tc
cs=0; cc=0; for f in $css; do if is_client "$f"; then cc=$((cc+1)); else cs=$((cs+1)); fi; done
row "CSS files" $cs $cc
