#!/usr/bin/env bash
# Anchor Contract v1 validator. Dependency-free: bash + jq (jq ships on GitHub runners).
# Usage: validate-anchors.sh <file.json>   exit 0 = admissible, 1 = rejected, 2 = drift/re-anchor required
set -uo pipefail
F="${1:?usage: validate-anchors.sh <file.json>}"
fail=0
say(){ printf '%s %s\n' "$1" "$2"; }

jq -e . "$F" >/dev/null 2>&1 || { say REJECT "not valid JSON: $F"; exit 1; }

# 1. required keys on every row
missing=$(jq -r '[.rows[] | select((has("id") and has("model") and has("board") and has("metric") and has("value") and has("evidence_status") and has("range_low") and has("range_high") and has("as_of") and has("sweep_id") and has("churn_flag") and has("provenance_url") and has("label")) | not) | .id // "UNNAMED"] | .[]' "$F")
if [ -n "$missing" ]; then say REJECT "rows missing required keys: $missing"; fail=1; else say PASS "required keys present on all rows"; fi

# 2. as_of must be an ISO date
bad=$(jq -r '[.rows[] | select(.as_of | test("^[0-9]{4}-[0-9]{2}-[0-9]{2}$") | not) | .id] | .[]' "$F")
if [ -n "$bad" ]; then say REJECT "rows with non-ISO as_of: $bad"; fail=1; else say PASS "as_of is ISO date on all rows"; fi

# 3. provenance must be https
bad=$(jq -r '[.rows[] | select(.provenance_url | startswith("https://") | not) | .id] | .[]' "$F")
if [ -n "$bad" ]; then say REJECT "rows without https provenance: $bad"; fail=1; else say PASS "https provenance on all rows"; fi

# 4. controlled vocabularies
bad=$(jq -r '[.rows[] | select((.label | IN("MEASURED","REPORTED","MODELED","UNKNOWN")) | not) | .id] | .[]' "$F")
if [ -n "$bad" ]; then say REJECT "bad label: $bad"; fail=1; else say PASS "label vocabulary valid"; fi
bad=$(jq -r '[.rows[] | select((.evidence_status | IN("Supported","Estimated","Unknown","Reported")) | not) | .id] | .[]' "$F")
if [ -n "$bad" ]; then say REJECT "bad evidence_status: $bad"; fail=1; else say PASS "evidence_status vocabulary valid"; fi

# 5. unique row ids
dupe=$(jq -r '[.rows[].id] | group_by(.) | map(select(length>1)) | .[] | .[0]' "$F")
if [ -n "$dupe" ]; then say REJECT "duplicate row ids: $dupe"; fail=1; else say PASS "row ids unique"; fi

# 6. range sanity, only where a range is published (0/0 means none published)
bad=$(jq -r '[.rows[] | select((.range_low != 0 or .range_high != 0) and ((.range_low < .value and .value < .range_high) | not)) | .id] | .[]' "$F")
if [ -n "$bad" ]; then say REJECT "value outside its own range: $bad"; fail=1; else say PASS "value inside published range where a range exists"; fi

if [ "$fail" -ne 0 ]; then say VERDICT REJECTED; exit 1; fi

# 7. DRIFT vs CHURN: only same model+board across two sweeps can drift.
jq -r '.rows | group_by([.model,.board]) | .[] | select(length>1) | (sort_by(.as_of)) as $s | range(1; $s|length) as $i | [$s[$i].model, $s[$i].board, ($s[$i-1].as_of), ($s[$i].as_of), ($s[$i].value - $s[$i-1].value)] | @tsv' "$F" > /tmp/fa_drift.tsv 2>/dev/null || true

trig=0
while IFS=$'\t' read -r model board d1 d2 delta; do
  [ -z "${model:-}" ] && continue
  abs=$(awk -v d="$delta" 'BEGIN{d=(d<0)?-d:d; printf "%.2f", d}')
  over=$(awk -v d="$abs" 'BEGIN{print (d>5)?"1":"0"}')
  dfmt=$(awk -v d="$delta" 'BEGIN{printf "%.2f", d}')
  if [ "$over" = "1" ]; then say DRIFT "$model [$board] $d1->$d2 delta=$dfmt exceeds 5.00 -> RE-ANCHOR RECOMMENDATION REQUIRED"; trig=1
  else say PASS  "drift $model [$board] $d1->$d2 delta=$dfmt within 5.00"; fi
done < /tmp/fa_drift.tsv

# 8. churn must be declared. A #1 seat changing hands is CHURN, not drift: it may never
#    be folded into a same-model delta, and the incoming row must carry churn_flag:true.
jq -r '.rows | group_by(.board) | .[]
  | ([.[].as_of] | unique | sort) as $d
  | select(($d|length) >= 2)
  | ($d[-1]) as $cur | ($d[-2]) as $prev
  | (map(select(.as_of == $cur)) | max_by(.value)) as $c
  | (map(select(.as_of == $prev)) | max_by(.value)) as $p
  | select($c.model != $p.model)
  | [$c.board, $p.model, $p.as_of, $c.model, $c.as_of, ($c.churn_flag|tostring)] | @tsv' "$F" > /tmp/fa_churn.tsv 2>/dev/null || true

churn_fail=0
while IFS=$'\t' read -r board pmodel pd cmodel cd flag; do
  [ -z "${board:-}" ] && continue
  if [ "$flag" = "true" ]; then
    say PASS "churn declared on $board: $pmodel ($pd) -> $cmodel ($cd) churn_flag=true"
  else
    say REJECT "undeclared churn on $board: $pmodel ($pd) -> $cmodel ($cd) but churn_flag=$flag (must be true)"
    churn_fail=1
  fi
done < /tmp/fa_churn.tsv
if [ "$churn_fail" -eq 0 ]; then say PASS "churn is declared wherever the #1 seat changed hands"; fi

if [ "$churn_fail" -eq 1 ]; then say VERDICT REJECTED; exit 1; fi

say INFO "CHURN is not drift: a #1 seat changing hands cannot by itself fire the 5-point rule."
if [ "$trig" = "1" ]; then say VERDICT "ADMISSIBLE WITH RE-ANCHOR RECOMMENDATION"; exit 2; fi
say VERDICT ADMISSIBLE; exit 0
