#!/usr/bin/env bash
# Hosted demo (docs/deploy/RUNBOOK.md, 2.2 and 7.1): checks .env.prod before `dc up --build -d`. Prints key NAMES and a status, never a
# secret's value (only the AI flags and the two caps, which are not secrets, are shown). Exit 1 if anything is wrong.
# On the server, from the checkout, after `git pull` (so .env.prod.example is the new one):  scripts/check_env_prod.sh
# Try it anywhere against the example (every secret reads PLACEHOLDER):          scripts/check_env_prod.sh .env.prod.example
set -uo pipefail
cd "$(dirname "$0")/.."
envf=${1:-.env.prod}
[ -f "$envf" ] || { echo "no $envf"; exit 1; }
bad=0
keys() { grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "$1" | cut -d= -f1 | sort -u; }
value() { grep -E "^$1=" "$envf" | tail -1 | sed -E "s/^[^=]*=//; s/^'([^']*)'.*/\1/; s/^\"([^\"]*)\".*/\1/"; }  # the last line wins, as in Compose

mode=$(stat -c %a "$envf" 2>/dev/null || stat -f %Lp "$envf")
[ "$mode" = 600 ] || { echo "mode $mode (want 600)"; bad=1; }
missing=$(comm -23 <(keys .env.prod.example) <(keys "$envf"))
[ -z "$missing" ] || { echo "missing from $envf:"; echo "$missing" | sed 's/^/  /'; bad=1; }
extra=$(comm -13 <(keys .env.prod.example) <(keys "$envf") | grep -vx OPENROUTER_API_KEY)  # the key: the AI section below
[ -z "$extra" ] || { echo "not in the example (fine if you added it on purpose):"; echo "$extra" | sed 's/^/  /'; }

echo "--- secrets (values never printed)"
for key in $(keys .env.prod.example); do
  case $key in *PASSWORD|*SECRET|*_KEY|SITE_LOGIN_HASH) ;; *) continue ;; esac
  grep -qE "^$key=" "$envf" || continue  # already listed as missing
  v=$(value "$key")
  if   [ -z "$v" ]; then s=EMPTY
  elif printf %s "$v" | grep -qiE 'change-?me|dev_only|dev-only|dummy|replace\.with|placeholder|example'; then s=PLACEHOLDER
  elif [ "${#v}" -lt 16 ]; then s=SHORT
  elif [ "$key" = SITE_LOGIN_HASH ] && ! [[ $v =~ ^scrypt:[0-9a-f]{32}:[0-9a-f]{128}$ ]]; then s=NOT_A_SCRYPT_HASH
  else s=ok; fi
  [ "$s" = ok ] || bad=1
  printf '%-30s %s\n' "$key" "$s"
done

echo "--- AI flags"
for pair in AI_SCORING=sim DEMO_INSPECTOR=1; do
  key=${pair%=*}; want=${pair#*=}; got=$(value "$key")
  if [ "$got" = "$want" ]; then echo "$key=$got"; else echo "$key=$got (want $want)"; bad=1; fi
done
# Live AI (SPEC-22 FR-22-01, 11): sim needs no key and no caps; live needs a real key and both caps in range.
usd() { printf %s "$1" | grep -qE '^[0-9]+(\.[0-9]{1,2})?$'; }
le() { awk -v a="$1" -v b="$2" 'BEGIN { exit !(a + 0 <= b + 0) }'; }  # a <= b
pos() { awk -v a="$1" 'BEGIN { exit !(a + 0 > 0) }'; }
live=$(value AI_SCORING_LIVE); has_key=$(grep -qE '^OPENROUTER_API_KEY=' "$envf" && echo 1 || echo 0)
case $live in
  ""|0)
    echo "AI_SCORING_LIVE=${live:-unset} (sim: no key, no caps needed)"
    if [ "$has_key" = 1 ]; then echo "OPENROUTER_API_KEY: present, unused: remove it (warning)"; else echo "OPENROUTER_API_KEY: absent"; fi ;;
  1)
    echo "AI_SCORING_LIVE=1 (live)"
    k=$(value OPENROUTER_API_KEY)
    if   [ "$has_key" = 0 ]; then s=MISSING
    elif [ -z "$k" ]; then s=EMPTY
    elif printf %s "$k" | grep -qiE 'change-?me|dev_only|dev-only|dummy|replace\.with|placeholder|example'; then s=PLACEHOLDER
    elif [ "${#k}" -lt 16 ]; then s=SHORT
    else s=ok; fi
    unset k
    [ "$s" = ok ] || bad=1
    printf '%-30s %s\n' OPENROUTER_API_KEY "$s"
    total=$(value SCORING_CAP_USD); daily=$(value SCORING_DAILY_CAP_USD)
    if usd "$total" && pos "$total" && le "$total" 5.00; then echo "SCORING_CAP_USD=$total"
    else echo "SCORING_CAP_USD=${total:-unset} (want above 0 and at most 5.00)"; bad=1; fi
    if usd "$daily" && pos "$daily" && usd "$total" && le "$daily" "$total"; then echo "SCORING_DAILY_CAP_USD=$daily"
    else echo "SCORING_DAILY_CAP_USD=${daily:-unset} (want above 0 and at most SCORING_CAP_USD)"; bad=1; fi ;;
  *) echo "AI_SCORING_LIVE=$live (want 0 or 1)"; bad=1 ;;
esac

echo "--- Caddyfile"
grep -q 'delete q' Caddyfile && echo "query-string log filter (delete q): present" || { echo "query-string log filter: MISSING"; bad=1; }
logs=$(grep -E '^[[:space:]]*log([[:space:]]|$)' Caddyfile)
case $logs in
  *log\ default*) [ "$(printf '%s\n' "$logs" | wc -l)" -eq 1 ] && echo "log directives: only 'log default' (no access log)" || { echo "log directives: more than one:"; echo "$logs"; bad=1; } ;;
  *) echo "log directives: unexpected:"; echo "$logs"; bad=1 ;;
esac

[ "$bad" = 0 ] && echo "RESULT: ok" || { echo "RESULT: fix the lines above"; exit 1; }
