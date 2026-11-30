"""FA4/TK-style portability reference + signed benchmark receipts (absorb).

Absorbs, at source-contract level only, the portability doctrine of the
per-repo leader row (FlashAttention-4, arXiv 2603.05451: portability across
hardware via explicit, MEASURED capability declarations rather than
hand-tuned assumptions; ThunderKittens 2.0 tile DSL; DeepGEMM baseline).
The estate absorb action is a portability REFERENCE plus SIGNED benchmark
receipts, and — per the row contract — never speed-as-correctness: a
receipt's verdict is bound to score parity between the candidate engine and
the reference engine; timing is optional, REPORTED, and structurally unable
to influence any verdict.

Design boundaries (honest, fail-closed):
- ``probe_engines()`` MEASURES engine availability from the live registry
  (real environment checks via each EngineSpec); an unconfigured engine
  reports honestly not-configured, never a guess.
- ``probe_machine()`` MEASURES what is measurable (cpu from the platform,
  ram via psutil when importable) and reports UNAVAILABLE for the rest —
  an unmeasured value is never invented.
- ``sign_portability_receipt`` binds the live-measured engine profile, a
  workload sha256 (from the run-contract idiom), the reference + candidate
  engine (both must be real registry engines; the candidate must be
  configured at signing time), and a score-parity verdict; PASS above
  ``SCORE_PARITY_TOL`` is REFUSED (no manufactured green), FAIL is always
  allowed (honest failure records are part of the contract).
- Receipts chain on the receipts/ idiom: canonical-JSON sha256 over the
  exact record, genesis prev_hash of 64 zeros, whole-record tamper
  detection in ``verify_receipts``.
- ``strict_load_receipts`` refuses duplicate JSON keys and NaN/Infinity
  on read.

This module touches no existing behavior: no network calls, no model
invocations, no writes to receipts/ (callers append receipts themselves).
Timing, if supplied, is recorded with status REPORTED and can never
substitute for or alter a score-parity verdict.
"""
from __future__ import annotations

import json
import math
import platform

from harness.engine_registry import REGISTRY
from harness.run_contract import canonical_sha256

PORTABILITY_SCHEMA = "szl.frontier-bench.portability/v1"
RECEIPT_SCHEMA = "szl.frontier-bench.portability-receipt/v1"

PROBE_STATUS = "MEASURED"
TIMING_STATUS = "REPORTED"
UNAVAILABLE = "UNAVAILABLE"
GENESIS = "0" * 64

# Score parity between the candidate engine and the reference engine.
# PASS above this delta is refused (no manufactured green); FAIL is allowed.
SCORE_PARITY_TOL = 1e-9

SCORE_PARITY_KEYS = ("delta_vs_reference", "verdict")
VERDICTS = ("PASS", "FAIL")
TIMING_KEYS = ("wall_ms",)
MACHINE_KEYS = ("cpu", "gpu", "ram_gb")
RECEIPT_KEYS = (
    "schema",
    "prev_hash",
    "measured_at",
    "machine",
    "engines_profile",
    "reference_engine",
    "candidate_engine",
    "workload_sha256",
    "score_parity",
    "timing",
    "timing_status",
    "status",
    "hash",
)


def probe_engines() -> dict:
    """MEASURED engine availability profile from the live registry.

    Every flag is a real environment check via the engine's own
    EngineSpec; no engine is ever guessed available.
    """
    return {
        "schema": PORTABILITY_SCHEMA,
        "status": PROBE_STATUS,
        "engines": {
            name: {"configured": bool(spec.is_configured())}
            for name, spec in sorted(REGISTRY.items())
        },
    }


def probe_machine() -> dict:
    """MEASURED machine profile; unmeasurable values report UNAVAILABLE."""
    cpu = platform.processor() or platform.machine() or ""
    machine = {
        "cpu": cpu if cpu else UNAVAILABLE,
        "gpu": UNAVAILABLE,  # no honest GPU probe exists in this package
        "ram_gb": UNAVAILABLE,
    }
    try:
        import psutil
    except ImportError:
        # psutil not installed: UNAVAILABLE is the honest measured answer.
        machine["ram_gb"] = UNAVAILABLE
    else:
        try:
            machine["ram_gb"] = round(psutil.virtual_memory().total / (1024 ** 3), 1)
        except Exception:
            # Measurement failed (permissions, partial /proc): report the
            # honest UNAVAILABLE value, never an invented number.
            machine["ram_gb"] = UNAVAILABLE
    return machine


def _validate_measured_at(value) -> None:
    if not isinstance(value, str) or not (value.endswith("Z") and "T" in value):
        raise ValueError(f"measured_at must be a UTC ISO-8601 string ending in Z, got {value!r}")


def _validate_machine(machine: dict) -> None:
    if not isinstance(machine, dict):
        raise ValueError("machine must be a dict")
    unknown = sorted(set(machine) - set(MACHINE_KEYS))
    missing = sorted(set(MACHINE_KEYS) - set(machine))
    if missing:
        raise ValueError(f"machine missing required keys: {missing}")
    if unknown:
        raise ValueError(f"machine carries unknown keys: {unknown}")
    for key in ("cpu", "gpu"):
        if not isinstance(machine[key], str) or not machine[key]:
            raise ValueError(f"machine field {key!r} must be a non-empty string (or {UNAVAILABLE!r})")
    ram = machine["ram_gb"]
    if isinstance(ram, str):
        if ram != UNAVAILABLE:
            raise ValueError(f"machine ram_gb must be a number or {UNAVAILABLE!r}")
    elif isinstance(ram, bool) or not isinstance(ram, (int, float)):
        raise ValueError(f"machine ram_gb must be a number or {UNAVAILABLE!r}")
    elif not math.isfinite(ram) or ram < 0:
        raise ValueError("machine ram_gb must be finite and >= 0")


def _validate_engine_names(reference_engine, candidate_engine) -> None:
    if not isinstance(reference_engine, str) or reference_engine not in REGISTRY:
        raise ValueError(f"reference_engine must be a registry engine, got {reference_engine!r}")
    if not isinstance(candidate_engine, str) or candidate_engine not in REGISTRY:
        raise ValueError(f"candidate_engine must be a registry engine, got {candidate_engine!r}")
    if reference_engine == candidate_engine:
        raise ValueError("candidate_engine must differ from reference_engine (portability is cross-engine)")


def _validate_score_parity(score_parity: dict) -> dict:
    if not isinstance(score_parity, dict):
        raise ValueError("score_parity must be a dict")
    unknown = sorted(set(score_parity) - set(SCORE_PARITY_KEYS))
    missing = sorted(set(SCORE_PARITY_KEYS) - set(score_parity))
    if missing:
        raise ValueError(f"score_parity missing required keys: {missing} (timing can never substitute for score parity)")
    if unknown:
        raise ValueError(f"score_parity carries unknown keys: {unknown}")
    delta = score_parity["delta_vs_reference"]
    if isinstance(delta, bool) or not isinstance(delta, (int, float)):
        raise ValueError("delta_vs_reference must be a number")
    if not math.isfinite(delta) or delta < 0:
        raise ValueError("delta_vs_reference must be finite and >= 0")
    verdict = score_parity["verdict"]
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}, got {verdict!r}")
    if verdict == "PASS" and delta > SCORE_PARITY_TOL:
        raise ValueError(
            f"refusing to stamp PASS with delta_vs_reference {delta!r} above tolerance "
            f"{SCORE_PARITY_TOL!r}; no manufactured green"
        )
    return dict(score_parity)


def _validate_timing(timing: dict) -> dict:
    if not isinstance(timing, dict):
        raise ValueError("timing must be a dict")
    unknown = sorted(set(timing) - set(TIMING_KEYS))
    missing = sorted(set(TIMING_KEYS) - set(timing))
    if missing:
        raise ValueError(f"timing missing required keys: {missing}")
    if unknown:
        raise ValueError(f"timing carries unknown keys: {unknown}")
    wall_ms = timing["wall_ms"]
    if isinstance(wall_ms, bool) or not isinstance(wall_ms, (int, float)):
        raise ValueError("timing wall_ms must be a number")
    if not math.isfinite(wall_ms) or wall_ms < 0:
        raise ValueError("timing wall_ms must be finite and >= 0")
    return dict(timing)


def _validate_workload_sha256(value) -> None:
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("workload_sha256 must be a 64-hex sha256 of the workload contract")


def _no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"duplicate JSON key {key!r} refused")
        seen[key] = value
    return seen


def _no_constants(const):
    raise ValueError(f"non-finite JSON constant {const!r} refused")


def strict_load_receipts(text: str) -> list:
    """Parse receipt records fail-closed: duplicate JSON keys and
    NaN/Infinity constants are refused, never silently coerced."""
    records = json.loads(
        "[" + text + "]",
        object_pairs_hook=_no_duplicate_keys,
        parse_constant=_no_constants,
    )
    if not isinstance(records, list):
        raise ValueError("receipt data must parse to a list of records")
    return records


def sign_portability_receipt(
    prev_hash: str,
    measured_at: str,
    reference_engine: str,
    candidate_engine: str,
    workload_sha256: str,
    score_parity: dict,
    machine: dict | None = None,
    timing: dict | None = None,
) -> dict:
    """Sign one portability receipt bound to the LIVE engine registry.

    Fail-closed: engines are validated against the real registry, the
    candidate engine must be CONFIGURED at signing time (a receipt never
    attests a run on an engine that is not there), score parity is bound to
    the tolerance (PASS above tolerance refused), and the receipt chains on
    prev_hash with a canonical-JSON sha256 whole-record hash. Timing, if
    supplied, is REPORTED and structurally unable to influence the verdict.
    """
    if not isinstance(prev_hash, str) or len(prev_hash) != 64 or any(c not in "0123456789abcdef" for c in prev_hash):
        raise ValueError("prev_hash must be a 64-hex digest (or GENESIS)")
    _validate_measured_at(measured_at)
    _validate_engine_names(reference_engine, candidate_engine)
    _validate_workload_sha256(workload_sha256)
    clean_parity = _validate_score_parity(score_parity)
    engines_profile = probe_engines()
    if not engines_profile["engines"][candidate_engine]["configured"]:
        raise ValueError(
            f"candidate_engine {candidate_engine!r} is not configured at signing time; "
            f"a receipt never attests a run on an unavailable engine"
        )
    if machine is None:
        machine = probe_machine()
    _validate_machine(machine)
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "prev_hash": prev_hash,
        "measured_at": measured_at,
        "machine": dict(machine),
        "engines_profile": engines_profile,
        "reference_engine": reference_engine,
        "candidate_engine": candidate_engine,
        "workload_sha256": workload_sha256,
        "score_parity": clean_parity,
        "status": clean_parity["verdict"],
    }
    if timing is not None:
        receipt["timing"] = _validate_timing(timing)
        receipt["timing_status"] = TIMING_STATUS
    body = {k: v for k, v in receipt.items() if k != "hash"}
    receipt["hash"] = canonical_sha256(body)
    return receipt


def verify_receipts(receipts: list) -> None:
    """Verify a receipt chain fail-closed (no live probes needed).

    Portability contract: a receipt signed on one host verifies on every
    other host. Whole-record tamper detection via the canonical sha256,
    genesis-anchored prev_hash links, exact key-set schema, and per-field
    validation of measured_at / engines / machine / score parity / timing.
    """
    if not isinstance(receipts, list):
        raise ValueError("receipts must be a list")
    expected_prev = GENESIS
    for position, receipt in enumerate(receipts):
        if not isinstance(receipt, dict):
            raise ValueError(f"receipt {position} must be a dict")
        unknown = sorted(set(receipt) - set(RECEIPT_KEYS))
        if unknown:
            raise ValueError(f"receipt {position} carries unknown keys: {unknown}")
        if receipt.get("schema") != RECEIPT_SCHEMA:
            raise ValueError(f"receipt {position} schema must be {RECEIPT_SCHEMA!r}")
        if receipt.get("prev_hash") != expected_prev:
            raise ValueError(f"receipt {position}: chain link broken (prev_hash mismatch)")
        body = {k: v for k, v in receipt.items() if k != "hash"}
        if canonical_sha256(body) != receipt.get("hash"):
            raise ValueError(f"receipt {position}: hash mismatch (tampered)")
        _validate_measured_at(receipt["measured_at"])
        _validate_engine_names(receipt["reference_engine"], receipt["candidate_engine"])
        _validate_workload_sha256(receipt["workload_sha256"])
        parity = _validate_score_parity(receipt["score_parity"])
        if receipt.get("status") != parity["verdict"]:
            raise ValueError(f"receipt {position}: status must mirror score_parity verdict")
        _validate_machine(receipt["machine"])
        profile = receipt.get("engines_profile")
        if not isinstance(profile, dict) or profile.get("status") != PROBE_STATUS or not isinstance(profile.get("engines"), dict):
            raise ValueError(f"receipt {position}: engines_profile must be a {PROBE_STATUS} probe result")
        for engine, entry in profile["engines"].items():
            if engine not in REGISTRY or not isinstance(entry, dict) or not isinstance(entry.get("configured"), bool):
                raise ValueError(f"receipt {position}: engines_profile entry {engine!r} is not a valid registry probe")
        if "timing" in receipt:
            if receipt.get("timing_status") != TIMING_STATUS:
                raise ValueError(f"receipt {position}: timing present but timing_status must be {TIMING_STATUS!r}")
            _validate_timing(receipt["timing"])
        expected_prev = receipt["hash"]
