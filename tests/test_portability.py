"""Portability receipt tests.  No network, model, GPU, or provider writes."""
from __future__ import annotations

import copy
import json
import os
import sys
import unittest
import unittest.mock as mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import portability as port  # noqa: E402
from harness.engine_registry import REGISTRY  # noqa: E402

SHA64 = "a" * 64
MEASURED_AT = "2026-11-30T21:30:00Z"


def _sign(**overrides):
    args = dict(
        prev_hash=port.GENESIS,
        measured_at=MEASURED_AT,
        reference_engine="vllm",
        candidate_engine="sglang",
        workload_sha256=SHA64,
        score_parity={"delta_vs_reference": 0.0, "verdict": "PASS"},
    )
    args.update(overrides)
    return port.sign_portability_receipt(**args)


def _configured(extra=None):
    env = {"SGLANG_ENDPOINT": "http://127.0.0.1:1", "TGI_ENDPOINT": "http://127.0.0.1:2", "VLLM_ENDPOINT": "http://127.0.0.1:3"}
    if extra:
        env.update(extra)
    return mock.patch.dict(os.environ, env, clear=False)


class TestProbes(unittest.TestCase):
    def test_probe_engines_measured(self):
        profile = port.probe_engines()
        self.assertEqual(profile["schema"], port.PORTABILITY_SCHEMA)
        self.assertEqual(profile["status"], "MEASURED")
        self.assertEqual(sorted(profile["engines"]), sorted(REGISTRY))
        for entry in profile["engines"].values():
            self.assertIsInstance(entry["configured"], bool)

    def test_probe_machine_measured(self):
        machine = port.probe_machine()
        self.assertIsInstance(machine["cpu"], str)
        self.assertTrue(machine["cpu"])
        self.assertEqual(machine["gpu"], port.UNAVAILABLE)  # no honest GPU probe
        ram = machine["ram_gb"]
        self.assertTrue(
            ram == port.UNAVAILABLE or (isinstance(ram, float) and ram > 0),
            msg="ram is UNAVAILABLE (psutil absent) or a measured positive float",
        )

    def test_probe_machine_ram_measured_when_psutil_importable(self):
        try:
            import psutil  # noqa: F401
        except ImportError:
            self.skipTest("psutil not installed; UNAVAILABLE is the honest value")
        machine = port.probe_machine()
        self.assertIsInstance(machine["ram_gb"], float)
        self.assertGreater(machine["ram_gb"], 0)


class TestSigning(unittest.TestCase):
    def test_sign_receipt_green_path(self):
        with _configured():
            receipt = _sign()
        self.assertEqual(receipt["prev_hash"], port.GENESIS)
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(len(receipt["hash"]), 64)
        self.assertTrue(receipt["engines_profile"]["engines"]["sglang"]["configured"])
        port.verify_receipts([receipt])

    def test_chain_continuity_cross_engines(self):
        with _configured():
            first = _sign(candidate_engine="sglang")
            second = _sign(
                prev_hash=first["hash"],
                candidate_engine="tgi",
                score_parity={"delta_vs_reference": 1e-12, "verdict": "PASS"},
            )
        self.assertEqual(second["prev_hash"], first["hash"])
        self.assertEqual(first["candidate_engine"], "sglang")
        self.assertEqual(second["candidate_engine"], "tgi")
        port.verify_receipts([first, second])

    def test_unconfigured_candidate_refused(self):
        # No SGLANG_ENDPOINT in the environment -> candidate not configured.
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SGLANG_ENDPOINT", None)
            with self.assertRaises(ValueError):
                _sign()

    def test_unknown_engine_refused(self):
        with _configured():
            with self.assertRaises(ValueError):
                _sign(candidate_engine="cosmic")

    def test_same_engine_refused(self):
        with _configured():
            with self.assertRaises(ValueError):
                _sign(reference_engine="sglang")

    def test_forged_workload_sha_refused(self):
        with _configured():
            with self.assertRaises(ValueError):
                _sign(workload_sha256="xyz")

    def test_delta_above_tolerance_refused(self):
        with _configured():
            with self.assertRaises(ValueError):
                _sign(score_parity={"delta_vs_reference": 1.0, "verdict": "PASS"})

    def test_fail_verdict_allowed(self):
        with _configured():
            receipt = _sign(score_parity={"delta_vs_reference": 1.0, "verdict": "FAIL"})
        self.assertEqual(receipt["status"], "FAIL")
        port.verify_receipts([receipt])

    def test_nonfinite_delta_refused(self):
        with _configured():
            for bad in (float("nan"), float("inf")):
                with self.assertRaises(ValueError):
                    _sign(score_parity={"delta_vs_reference": bad, "verdict": "FAIL"})

    def test_measured_at_required_and_utc(self):
        with _configured():
            with self.assertRaises(ValueError):
                _sign(measured_at="not-a-time")
            with self.assertRaises(ValueError):
                _sign(measured_at="2026-11-30T21:30:00+01:00")

    def test_bad_machine_refused(self):
        with _configured():
            with self.assertRaises(ValueError):
                _sign(machine={"cpu": "", "gpu": port.UNAVAILABLE, "ram_gb": port.UNAVAILABLE})

    def test_bad_prev_hash_refused(self):
        with _configured():
            with self.assertRaises(ValueError):
                _sign(prev_hash="0" * 63)


class TestTimingNeverGates(unittest.TestCase):
    def test_timing_reported_and_not_gating(self):
        with _configured():
            receipt = _sign(timing={"wall_ms": 12.5})
        self.assertEqual(receipt["timing_status"], "REPORTED")
        self.assertEqual(receipt["score_parity"]["verdict"], "PASS")
        self.assertEqual(receipt["status"], "PASS")
        port.verify_receipts([receipt])
        tampered = copy.deepcopy(receipt)
        tampered["timing"]["wall_ms"] = 0.001
        with self.assertRaises(ValueError):
            port.verify_receipts([tampered])

    def test_speed_as_correctness_guard_timing_never_substitutes(self):
        with _configured():
            with self.assertRaises(ValueError):
                _sign(score_parity={"delta_vs_reference": 1.0}, timing={"wall_ms": 1.0})


class TestVerification(unittest.TestCase):
    def test_tamper_detected_whole_record(self):
        with _configured():
            receipt = _sign()
        tampered = copy.deepcopy(receipt)
        tampered["score_parity"]["delta_vs_reference"] = 0.5
        with self.assertRaises(ValueError):
            port.verify_receipts([tampered])

    def test_genesis_prev_required(self):
        with _configured():
            receipt = _sign()
        forged = copy.deepcopy(receipt)
        forged["prev_hash"] = "b" * 64
        from harness.run_contract import canonical_sha256

        forged["hash"] = canonical_sha256({k: v for k, v in forged.items() if k != "hash"})
        with self.assertRaises(ValueError):
            port.verify_receipts([forged])

    def test_unknown_receipt_key_refused(self):
        with _configured():
            receipt = _sign()
        receipt["overclock"] = True
        with self.assertRaises(ValueError):
            port.verify_receipts([receipt])

    def test_status_must_mirror_verdict(self):
        with _configured():
            receipt = _sign()
        receipt["status"] = "FAIL"
        with self.assertRaises(ValueError):
            port.verify_receipts([receipt])

    def test_engines_profile_forged_entry_refused(self):
        with _configured():
            receipt = _sign()
        receipt["engines_profile"]["engines"]["cosmic"] = {"configured": True}
        with self.assertRaises(ValueError):
            port.verify_receipts([receipt])

    def test_verify_needs_no_live_engines(self):
        # Portability: a receipt verifies even when no engine is configured
        # on the verifying host (profiles are records, not live claims).
        with _configured():
            receipt = _sign()
        with mock.patch.dict(os.environ, {}, clear=False):
            for name, spec in REGISTRY.items():
                os.environ.pop(spec.endpoint_env, None)
            port.verify_receipts([receipt])


class TestStrictLoad(unittest.TestCase):
    def test_strict_load_parses_valid_receipt(self):
        with _configured():
            receipt = _sign()
        line = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
        loaded = port.strict_load_receipts(line)
        self.assertEqual(loaded, [receipt])

    def test_strict_load_refuses_duplicate_keys(self):
        with _configured():
            receipt = _sign()
        line = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
        dup = line[:-1] + ',"status":"PASS"}'
        with self.assertRaises(ValueError):
            port.strict_load_receipts(dup)

    def test_strict_load_refuses_nan_constants(self):
        with self.assertRaises(ValueError):
            port.strict_load_receipts('{"x": NaN}')
        with self.assertRaises(ValueError):
            port.strict_load_receipts('{"x": Infinity}')


if __name__ == "__main__":
    unittest.main()
