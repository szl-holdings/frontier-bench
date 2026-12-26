#!/usr/bin/env bash
# Anchor Contract v1 validator. Dependency-free: bash + jq (jq ships on GitHub runners).
# Usage: validate-anchors.sh <file.json>   exit 0 = admissible, 1 = rejected, 2 = drift/re-anchor required
#
# Hardening round 2 (2026-12-26), after an external audit of v1:
#   1. Every jq query is now a hard gate. In v1 a failing query printed nothing, the loop read "nothing"
#      as "no bad rows", and the file could reach exit 0 with the check never having run. A validator
#      that cannot tell "clean" from "could not look" is worse than no validator.
#   2. Types are enforced, not assumed. jq orders strings above numbers, so `"value": "zzz"` used to win
#      max_by and take a seat without ever being a number.
#   3. Drift is measured on every adjacent dated pair AND net first-to-last, compared unrounded, so a
#      4 + 4 staircase can no longer hide an 8-point move behind the 5.00 threshold.
#   4. Churn is checked at every adjacent dated transition, not only the newest one, so a seat that
#      changed hands mid-series and was reversed cannot slip through undeclared.
set -uo pipefail
F="${1:?usage: validate-anchors.sh <file.json>}"
fail=0
JQERR=$(mktemp 2>/dev/null || echo "/tmp/fa_jq.$$")
trap 'rm -f "$JQERR" "$JQERR.churn" 2>/dev/null' EXIT 2>/dev/null || true

say(){ printf '%s %s\n' "$1" "$2"; }

# listq <program> <pass-label> <fail-prefix>
# Runs a jq program that must print nothing on success. A jq error is a REJECTION, never a pass.
listq(){
  local out
  if ! out=$(jq -r "$1" "$F" 2>"$JQERR"); then
    say REJECT "$2: query failed ($(tail -1 "$JQERR" | cut -c1-120))"
    fail=1; return 1
  fi
  if [ -n "$out" ]; then
    say REJECT "$3: $(printf '%s' "$out" | tr '\n' ' ')"
    fail=1; return 1
  fi
  say PASS "$2"
  return 0
}

jq -e . "$F" >/dev/null 2>&1 || { say REJECT "not valid JSON: $F"; exit 1; }

# 0. The file must carry rows at all. `{}` is valid JSON with nothing to validate; in v1 it was admissible.
if ! jq -e '.rows | type == "array" and length > 0' "$F" >/dev/null 2>&1; then
  say REJECT "no .rows array with at least one row"
  say VERDICT REJECTED
  exit 1
fi
say PASS "rows present: $(jq '.rows | length' "$F")"

# 1. required keys on every row (D3)
listq '[.rows[] | select((has("id") and has("model") and has("board") and has("metric") and has("value") and has("evidence_status") and has("range_low") and has("range_high") and has("as_of") and has("sweep_id") and has("churn_flag") and has("provenance_url") and has("label")) | not) | (.id // "UNNAMED")] | .[]' \
  "required keys present on all rows" "rows missing required keys"

# 2. types, before any value is compared. A string is not a measurement.
listq '[.rows[] | select((.value | type) != "number") | (.id // "UNNAMED")] | .[]' \
  "value is numeric on every row" "rows with a non-numeric value"
listq '[.rows[] | select(((.range_low | type) != "number") or ((.range_high | type) != "number")) | (.id // "UNNAMED")] | .[]' \
  "range bounds are numeric on every row" "rows with a non-numeric range bound"
listq '[.rows[] | select((.churn_flag | type) != "boolean") | (.id // "UNNAMED")] | .[]' \
  "churn_flag is boolean on every row" "rows with a non-boolean churn_flag"
listq '[.rows[] | select((.as_of | type) != "string") | (.id // "UNNAMED")] | .[]' \
  "as_of is a string on every row" "rows with a non-string as_of"

# 3. as_of must be an ISO date
listq '[.rows[] | select(.as_of | test("^[0-9]{4}-[0-9]{2}-[0-9]{2}$") | not) | .id] | .[]' \
  "as_of is ISO date on all rows" "rows with non-ISO as_of"

# 4. provenance must be https
listq '[.rows[] | select(((.provenance_url | type) != "string") or (.provenance_url | startswith("https://") | not)) | .id] | .[]' \
  "https provenance on all rows" "rows without https provenance"

# 5. controlled vocabularies
listq '[.rows[] | select((.label | IN("MEASURED","REPORTED","MODELED","UNKNOWN")) | not) | .id] | .[]' \
  "label vocabulary valid" "bad label"
listq '[.rows[] | select((.evidence_status | IN("Supported","Estimated","Unknown","Reported")) | not) | .id] | .[]' \
  "evidence_status vocabulary valid" "bad evidence_status"

# 6. unique row ids
listq '[.rows[].id] | group_by(.) | map(select(length>1)) | .[] | .[0]' \
  "row ids unique" "duplicate row ids"

# 7. range sanity, only where a range is published (0/0 means none published)
listq '[.rows[] | select((.range_low != 0 or .range_high != 0) and ((.range_low < .range_high) | not)) | .id] | .[]' \
  "published ranges are ordered low < high" "range bounds inverted"
listq '[.rows[] | select((.range_low != 0 or .range_high != 0) and ((.range_low < .value and .value < .range_high) | not)) | .id] | .[]' \
  "value inside published range where a range exists" "value outside its own range"

if [ "$fail" -ne 0 ]; then say VERDICT REJECTED; exit 1; fi

# 8. DRIFT: same model + board, every adjacent dated pair and the net first-to-last move.
#    Rows sharing a date collapse to that date's value (max), so a duplicate date can never reset the
#    comparison, and the delta is compared unrounded (a true 5.004 must fire).
if ! jq -r '
  .rows | group_by([.model,.board]) | .[]
  | .[0].model as $model | .[0].board as $board
  | (group_by(.as_of) | map({date: .[0].as_of, value: (map(.value) | max)}) | sort_by(.date)) as $p
  | if ($p | length) < 2 then empty else
      ([range(1; $p|length) as $i
          | [$model, $board, $p[$i-1].date, $p[$i].date, ($p[$i].value - $p[$i-1].value), "STEP"]]
       + [[$model, $board, $p[0].date, $p[-1].date, (($p[-1].value) - ($p[0].value)), "NET"]])
      | .[] | @tsv
    end
' "$F" > "$JQERR" 2>/dev/null; then
  say REJECT "drift enumeration failed on this file"
  say VERDICT REJECTED
  exit 1
fi

trig=0
while IFS=$'\t' read -r model board d1 d2 delta kind; do
  [ -z "${model:-}" ] && continue
  [ "$kind" = "STEP" ] && [ "$d1" = "$d2" ] && continue
  over=$(awk -v d="$delta" 'BEGIN{ d=(d<0)?-d:d; print (d>5) ? "1" : "0" }')
  dfmt=$(awk -v d="$delta" 'BEGIN{ d=(d<0)?-d:d; printf "%.2f", d }')
  if [ "$over" = "1" ]; then
    say DRIFT "$model [$board] $kind $d1->$d2 delta=$dfmt exceeds 5.00 -> RE-ANCHOR RECOMMENDATION REQUIRED"
    trig=1
  else
    say PASS "drift $model [$board] $kind $d1..$d2 delta=$dfmt within 5.00"
  fi
done < "$JQERR"

# 9. CHURN: every adjacent dated transition, not only the newest one.
if ! jq -r '
  .rows | group_by(.board) | .[]
  | (group_by(.as_of) | map({date: .[0].as_of, seat: max_by(.value)}) | sort_by(.date)) as $p
  | if ($p | length) < 2 then empty else
      [range(1; $p|length) as $i
        | select($p[$i].seat.model != $p[$i-1].seat.model)
        | [$p[$i].seat.board, $p[$i-1].seat.model, $p[$i-1].date, $p[$i].seat.model, $p[$i].date,
           ($p[$i].seat.churn_flag | tostring)]]
      | .[] | @tsv
    end
' "$F" > "$JQERR.churn" 2>/dev/null; then
  say REJECT "churn query failed on this file"
  say VERDICT REJECTED
  exit 1
fi

churn_fail=0
while IFS=$'\t' read -r board pmodel pd cmodel cd flag; do
  [ -z "${board:-}" ] && continue
  if [ "$flag" = "true" ]; then
    say PASS "churn declared on $board: $pmodel ($pd) -> $cmodel ($cd) churn_flag=true"
  else
    say REJECT "undeclared churn on $board: $pmodel ($pd) -> $cmodel ($cd) but churn_flag=$flag (must be true)"
    churn_fail=1
  fi
done < "$JQERR.churn"
if [ "$churn_fail" -eq 0 ]; then say PASS "churn is declared at every seat change"; fi
if [ "$churn_fail" -eq 1 ]; then say VERDICT REJECTED; exit 1; fi

say INFO "CHURN is not drift: a #1 seat changing hands cannot by itself fire the 5-point rule."
if [ "$trig" = "1" ]; then say VERDICT "ADMISSIBLE WITH RE-ANCHOR RECOMMENDATION"; exit 2; fi
say VERDICT ADMISSIBLE; exit 0
