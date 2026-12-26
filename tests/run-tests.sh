#!/usr/bin/env bash
# Anchor Contract v1 test suite. Dependency-free: bash + jq.
# Usage: tests/run-tests.sh    exit 0 = all pass, 1 = at least one failure
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
V="scripts/validate-anchors.sh"
CANON="anchors/frontier-anchors.v1.json"
TMP=".test-tmp"; rm -rf "$TMP"; mkdir -p "$TMP"


pass=0; fail=0
check(){ # check <name> <expected_rc> <actual_rc> <must_contain> <output_file>
  local name="$1" want="$2" got="$3" needle="$4" out="$5"
  if [ "$want" = "$got" ] && grep -qF -- "$needle" "$out"; then
    printf 'PASS %-34s rc=%s and contains %s\n' "$name" "$got" "$needle"; pass=$((pass+1))
  else
    printf 'FAIL %-34s rc=%s (want %s) needle=%s\n' "$name" "$got" "$want" "$needle"
    sed 's/^/     | /' "$out"; fail=$((fail+1))
  fi
}
run(){ bash "$V" "$1" > "$2" 2>&1; echo $?; }

[ -f "$CANON" ] || { echo "FAIL canonical fixture missing: $CANON"; exit 1; }
jq -e . "$CANON" >/dev/null || { echo "FAIL canonical fixture is not valid JSON"; exit 1; }

# T1 canonical baseline: every check passes, admissible
rc=$(run "$CANON" "$TMP/t1"); check T1-canonical-admissible 0 "$rc" "VERDICT ADMISSIBLE" "$TMP/t1"

# T2 required-key enforcement, one row at a time for every key in D3
for key in model board metric value evidence_status range_low range_high as_of sweep_id churn_flag provenance_url label; do
  jq --arg k "$key" 'del(.rows[0][$k])' "$CANON" > "$TMP/missing_$key.json"
  rc=$(run "$TMP/missing_$key.json" "$TMP/t2_$key")
  check "T2-missing-$key" 1 "$rc" "VERDICT REJECTED" "$TMP/t2_$key"
done

# T3 value outside its own published range
jq '.rows[0].value=120' "$CANON" > "$TMP/t3.json"
rc=$(run "$TMP/t3.json" "$TMP/t3"); check T3-value-outside-range 1 "$rc" "value outside its own range" "$TMP/t3"

# T4 same-model drift beyond 5.00 fires a re-anchor recommendation (DeepSeek +6.2)
jq '.rows |= map(if .id=="deepseek-20261225" then .value=85.0 else . end)' "$CANON" > "$TMP/t4.json"
rc=$(run "$TMP/t4.json" "$TMP/t4"); check T4-drift-6.2-reanchor 2 "$rc" "RE-ANCHOR RECOMMENDATION REQUIRED" "$TMP/t4"

# T5 boundary: exactly 5.00 drift must NOT fire (rule is strictly greater than 5)
jq '.rows |= map(if .id=="deepseek-20261225" then .value=83.8 else . end)' "$CANON" > "$TMP/t5.json"
rc=$(run "$TMP/t5.json" "$TMP/t5"); check T5-drift-5.00-boundary 0 "$rc" "delta=5.00 within 5.00" "$TMP/t5"

# T6 undeclared churn: #1 seat changes hands with churn_flag:false
jq '.rows |= map(if .id=="ergo-20261225" then (.value=79.5 | .churn_flag=false) else . end)' "$CANON" > "$TMP/t6.json"
rc=$(run "$TMP/t6.json" "$TMP/t6"); check T6-undeclared-churn 1 "$rc" "undeclared churn on benchlm-open-weight" "$TMP/t6"

# T7 declared churn is admissible (same churn, flag flipped to true)
jq '.rows |= map(if .id=="ergo-20261225" then .value=79.5 else . end)' "$CANON" > "$TMP/t7.json"
rc=$(run "$TMP/t7.json" "$TMP/t7"); check T7-declared-churn-admissible 0 "$rc" "churn declared on benchlm-open-weight" "$TMP/t7"

# T8 evidence vocabulary: a third-party number may never be labelled MEASURED-by-default junk
jq '.rows[0].label="GUESSED"' "$CANON" > "$TMP/t8.json"
rc=$(run "$TMP/t8.json" "$TMP/t8"); check T8-bad-label 1 "$rc" "bad label" "$TMP/t8"

# T9 non-https provenance is refused
jq '.rows[0].provenance_url="http://benchlm.ai/frontier-ai-models"' "$CANON" > "$TMP/t9.json"
rc=$(run "$TMP/t9.json" "$TMP/t9"); check T9-http-provenance 1 "$rc" "without https provenance" "$TMP/t9"

# T10 non-ISO as_of is refused
jq '.rows[0].as_of="Dec 25 2026"' "$CANON" > "$TMP/t10.json"
rc=$(run "$TMP/t10.json" "$TMP/t10"); check T10-non-iso-asof 1 "$rc" "non-ISO as_of" "$TMP/t10"

# T11 invalid JSON is refused, not crashed
printf '{ this is not json' > "$TMP/t11.json"
rc=$(run "$TMP/t11.json" "$TMP/t11"); check T11-invalid-json 1 "$rc" "not valid JSON" "$TMP/t11"

# T12 duplicate row ids are refused
jq '.rows[1].id=.rows[0].id' "$CANON" > "$TMP/t12.json"
rc=$(run "$TMP/t12.json" "$TMP/t12"); check T12-duplicate-ids 1 "$rc" "duplicate row ids" "$TMP/t12"

# T13 doc-code parity: the seats CONTRACT.md prints must be the seats the fixture computes.
# Documentation is part of the proof; a table that drifts from the data is a claim, not a record.
jq -r '.rows | group_by(.board) | .[] | (map(.as_of) | max) as $d | (map(select(.as_of == $d)) | max_by(.value)) | "\(.board)\t\(.model)"' "$CANON" > "$TMP/seats.tsv"
parity_bad=""; parity_n=0
while IFS=$'\t' read -r board model; do
  [ -z "${board:-}" ] && continue
  parity_n=$((parity_n+1))
  grep -qF "\`$board\` | $model" anchors/CONTRACT.md || parity_bad="$parity_bad $board=$model"
done < "$TMP/seats.tsv"
if [ "$parity_n" -eq 0 ]; then
  printf 'FAIL %-34s no seats computed from fixture\n' T13-contract-parity; fail=$((fail+1))
elif [ -z "$parity_bad" ]; then
  printf 'PASS %-34s %s seats match CONTRACT.md\n' T13-contract-parity "$parity_n"; pass=$((pass+1))
else
  printf 'FAIL %-34s CONTRACT.md disagrees with fixture:%s\n' T13-contract-parity "$parity_bad"; fail=$((fail+1))
fi

# T14 the contract must forbid a single-row world #1 and must not contain a MEASURED claim
if grep -q 'no single-row' anchors/CONTRACT.md && ! grep -qE '\| .* \| MEASURED \|' anchors/CONTRACT.md; then
  printf 'PASS %-34s dual-anchor rule present, no MEASURED claim in the table\n' T14-contract-guards; pass=$((pass+1))
else
  printf 'FAIL %-34s dual-anchor rule missing or a MEASURED row claims third-party data\n' T14-contract-guards; fail=$((fail+1))
fi

# ---------------------------------------------------------------------------
# Round 2 (2026-12-26): cases that exist because an external audit of v1 named
# them. Each one was a real false-pass in the shipped script, not a hypothetical.
# ---------------------------------------------------------------------------

# T15 a JSON object with no rows is not an empty pass
printf '{}' > "$TMP/t15.json"
rc=$(run "$TMP/t15.json" "$TMP/t15"); check T15-no-rows-object 1 "$rc" "no .rows array" "$TMP/t15"

# T16 an empty rows array is refused too
printf '{"rows":[]}' > "$TMP/t16.json"
rc=$(run "$TMP/t16.json" "$TMP/t16"); check T16-empty-rows-array 1 "$rc" "no .rows array" "$TMP/t16"

# T17 a string is not a measurement. jq orders strings above numbers, so this used to WIN max_by
# and take the #1 seat without ever being a number.
jq '.rows[0].value="zzz"' "$CANON" > "$TMP/t17.json"
rc=$(run "$TMP/t17.json" "$TMP/t17"); check T17-non-numeric-value 1 "$rc" "non-numeric value" "$TMP/t17"

# T18 the threshold must be applied to the real delta, not to a value pre-rounded to 2dp.
# 78.8 -> 83.804 is a true 5.004 move: v1 printed 5.00 and passed it.
jq '.rows |= map(if .id=="deepseek-20261225" then .value=83.804 else . end)' "$CANON" > "$TMP/t18.json"
rc=$(run "$TMP/t18.json" "$TMP/t18"); check T18-drift-5.004-fires 2 "$rc" "RE-ANCHOR RECOMMENDATION REQUIRED" "$TMP/t18"

# T19 a staircase: two steps of 4.0 with an 8.0 net move. v1 measured consecutive steps only and
# passed it; the contract says drift across two dated sweeps, so the net move must fire.
jq '.rows |= map(if .id=="deepseek-20261221" then .value=74.8 else . end)
    | .rows += [{"id":"deepseek-20261218","model":"DeepSeek V4.1 Flash 1214","board":"benchlm-open-weight","metric":"overall","value":70.8,"evidence_status":"Supported","range_low":69.86,"range_high":87.78,"as_of":"2026-12-18","sweep_id":"TEST","churn_flag":false,"provenance_url":"https://benchlm.ai/best/open-source","label":"REPORTED"}]' \
  "$CANON" > "$TMP/t19.json"
rc=$(run "$TMP/t19.json" "$TMP/t19"); check T19-staircase-net-drift 2 "$rc" "NET 2026-12-18->2026-12-25 delta=8.00" "$TMP/t19"

# T20 a seat that changed hands in the MIDDLE of the series and was held to the end. v1 compared only
# the newest two dates, so the undeclared change at 12-21 was invisible.
jq '.rows |= map(if .id=="ergo-20261225" then .value=79.5 else . end)
    | .rows += [{"id":"deepseek-20261218","model":"DeepSeek V4.1 Flash 1214","board":"benchlm-open-weight","metric":"overall","value":78.0,"evidence_status":"Supported","range_low":69.86,"range_high":87.78,"as_of":"2026-12-18","sweep_id":"TEST","churn_flag":false,"provenance_url":"https://benchlm.ai/best/open-source","label":"REPORTED"},
                {"id":"ergo-20261221","model":"Amazon Ergo","board":"benchlm-open-weight","metric":"overall","value":79.0,"evidence_status":"Estimated","range_low":60.72,"range_high":79.90,"as_of":"2026-12-21","sweep_id":"TEST","churn_flag":false,"provenance_url":"https://benchlm.ai/best/open-source","label":"REPORTED"}]' \
  "$CANON" > "$TMP/t20.json"
rc=$(run "$TMP/t20.json" "$TMP/t20"); check T20-midseries-undeclared-churn 1 "$rc" "undeclared churn on benchlm-open-weight: DeepSeek" "$TMP/t20"

# T21 churn_flag typed as a string is not a declaration
jq '.rows[0].churn_flag="true"' "$CANON" > "$TMP/t21.json"
rc=$(run "$TMP/t21.json" "$TMP/t21"); check T21-churn-flag-string 1 "$rc" "non-boolean churn_flag" "$TMP/t21"

printf '\n%s\n' "-----------------------------------------"
printf 'RESULT %d passed, %d failed, %d total\n' "$pass" "$fail" "$((pass+fail))"
rm -rf "$TMP"
[ "$fail" -eq 0 ] && { echo "SUITE PASS"; exit 0; } || { echo "SUITE FAIL"; exit 1; }
