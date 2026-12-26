# Anchor Contract v1

Status: **binding as of 2026-12-25** (owner-adopted in `frontier-bench#58`, comment 8072516414).
Scope: every leader row this estate publishes about frontier models. Reference implementation:
`scripts/validate-anchors.sh` + `tests/run-tests.sh`. Machine-checked fixture: `anchors/frontier-anchors.v1.json`.

Nothing in this contract asserts that any model was executed. Third-party board numbers are
**REPORTED**, never **MEASURED**, until weights are run on estate rails.

## D1. The #1 seat is a DUAL ANCHOR

Three boards, three seats, no single "world #1" row. The open-weight seat is the leader of the
two-row series in D2, so it appears here once, as a seat, and never as a "best model" claim:

| board | current #1 | value | as_of |
| --- | --- | --- | --- |
| `benchlm-frontier` | GPT-6.3 Astra | 95.2 (90.5-99.9) | 2026-12-25 |
| `lmarena-agent` | Claude Fable 5.2 | 1448 elo | 2026-12-21 |
| `benchlm-open-weight` | DeepSeek V4.1 Flash 1214 | 78.8 (69.88-87.80) | 2026-12-25 |

A single-row "world #1" claim is only allowed when both boards agree, or when their intervals
do not overlap. They currently disagree, so **no single-row claim is admissible**.

## D2. The open-weight slot is a two-row series

The open-weight position is never one row:

- **leader**: DeepSeek V4.1 Flash 1214, 78.8 (69.88-87.80) on `benchlm-open-weight`
- **incumbent under test**: Kimi K3.1 Pro, 70.1 (65.32-74.96), advisory only

Kimi never gates estate work. It is recorded so the delta is visible, not so it can veto.

## D3. Row schema (all thirteen keys are mandatory)

| key | rule |
| --- | --- |
| `id` | unique, stable, `model-YYYYMMDD` style |
| `model` | exact vendor spelling |
| `board` | controlled name, one seat per board per date |
| `metric` | what the number actually measures |
| `value` | number as published, no rescaling |
| `evidence_status` | `Supported` \| `Estimated` \| `Unknown` \| `Reported` |
| `range_low`, `range_high` | published interval, or `0`/`0` when none is published |
| `as_of` | ISO date of the snapshot, never the date of writing |
| `sweep_id` | the sweep that captured it (`LAP231-LEADERSWEEP8` etc.) |
| `churn_flag` | `true` on any row that took a seat from another model |
| `provenance_url` | `https://` only, primary source |
| `label` | `MEASURED` \| `REPORTED` \| `MODELED` \| `UNKNOWN` |

`value` must sit strictly inside its own published interval when an interval exists.

## D4. DRIFT is not CHURN

This distinction is the whole point of the contract. It exists because of a real error:
on 2026-12-21 a +8.5 and a +7.6 were reported as drift, and both were **cross-model** changes
(the #1 seat changing hands), not movement by any single model.

- **DRIFT** = the same `model` + `board` across two dated sweeps, absolute change **> 5.00**.
  Fires an explicit re-anchor recommendation (validator exit `2`). A drift of exactly `5.00`
  does not fire; the rule is strictly greater than.
- **CHURN** = a different model takes the seat. It never fires the 5-point rule, and the
  incoming row must carry `churn_flag: true`. Undeclared churn is a validation failure
  (exit `1`), because a silent seat swap is how a cross-model delta gets laundered into drift.

## D5. Forge matrix is comparison-only, four ways

Weight-mirror routes are out of scope for v1. The matrix compares, it does not publish weights.

## D6. Every comparison names its prior

No comparison may cite a figure without naming the prior `sweep_id` and its date. The
2026-11-19 baseline (Claude Fable 5.2 92.8 Estimated #1, GPT-6.2 Astra 89.6 Nov 17,
Kimi K3.1 Pro open weights since 2026-11-04) is **archival only** and must never be presented
as current.

## Admission test for a new model row

A model is admitted only when a **primary** source carries it: the vendor blog, the vendor
API docs, or a Hub repo under the vendor org. Secondary aggregators are not sufficient.
Application to Kimi K3.2 Flash: reported Dec 21-22 by secondary hubs only, absent from
`moonshot.ai` blog (latest is K3.1 Pro, 2026-10-24) and from the Hub, therefore **parked,
not admitted**. Refresh trigger: vendor primary or Hub repo appears.

## Exit codes

| code | meaning |
| --- | --- |
| `0` | admissible |
| `1` | rejected (schema, vocabulary, range, provenance, undeclared churn) |
| `2` | admissible with a mandatory re-anchor recommendation (same-model drift > 5.00) |

## Evidence status discipline

`Supported` means a primary source states it. `Estimated` means the board itself flags it as an
estimate. `Reported` means a third party said it and no estate run backs it. Nothing in this
repository may be labelled `MEASURED` unless weights were executed here.
