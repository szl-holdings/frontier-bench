from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

MODULE = run_path(str(Path(__file__).resolve().parents[1] / "tools/verify_docker_space.py"))
verify = MODULE["witness"]
REV = MODULE["REVISION"]


class DockerWitnessTests(unittest.TestCase):
    def setUp(self):
        self.files = {n: n.encode() for n in MODULE["MIMES"]}
        self.files["README.md"] = b"static source template"
        self.wrapper = {"Dockerfile": b"sample recipe", "default.conf": b"sample config",
                        "README.md": b"docker card"}
        self.info = {"id": MODULE["TARGET"], "host": MODULE["ORIGIN"], "private": False,
                     "gated": False, "sdk": "docker", "sha": REV,
                     "runtime": {"sha": REV, "stage": "RUNNING"}}
        self.metas = 0
        self.last = None
        self.overrides = {}
        self.controller = SimpleNamespace(
            MAX_HTTP_BYTES=4000000,
            strict_json_from_bytes=lambda raw, **kwargs: json.loads(raw),
        )

    def read(self, url, **kwargs):
        if url in self.overrides:
            return self.overrides[url]
        if url == MODULE["META"]:
            self.metas += 1
            return json.dumps(self.last if self.metas == 2 and self.last else self.info).encode(), {}
        if url.startswith(MODULE["RAW"] + REV + "/"):
            name = url.split(REV + "/", 1)[1]
            return self.wrapper[name] if name in self.wrapper else self.files[name], {}
        pre = MODULE["ORIGIN"] + "/"
        self.assertTrue(url.startswith(pre) and url.endswith("?run=" + REV))
        name = url[len(pre):].split("?")[0]
        return self.files[name], {"Content-Type": MODULE["MIMES"][name], "etag": "opaque"}

    def run_check(self, results=None):
        pins = {k: sha256(v).hexdigest() for k, v in self.wrapper.items()}
        with patch.dict(MODULE["WRAPPER"], pins, clear=True):
            return verify(self.controller, self.files,
                          self.files["results.json"] if results is None else results, self.read)

    def test_witness_with_no_revision_header_is_limited_to_artifacts(self):
        result = self.run_check()
        self.assertEqual(self.metas, 2)
        self.assertEqual(len(result["files"]), 5)
        self.assertIsNone(result["files"]["results.json"]["live_revision_header"])
        self.assertFalse(result["image_digest_verified"])
        self.assertFalse(result["independent_measurement_verified"])

    def test_reject_moved_or_wrong_runtime_sdk_or_space(self):
        for key, val in [("sha", "a"*40), ("runtime", {"stage":"RUNNING","sha":"b"*40}),
                         ("sdk", "static"), ("private",True), ("gated",True), ("host","https://example.org")]:
            with self.subTest(key=key):
                self.metas = 0
                self.last = {**self.info, key:val}
                with self.assertRaisesRegex(ValueError, "identity"):
                    self.run_check()

    def test_reject_different_bytes_artifacts_or_headers(self):
        root = MODULE["ORIGIN"] + "/results.json?run=" + REV
        raw = MODULE["RAW"] + REV + "/"
        for url, val in [(raw+"default.conf", (b"other", {})),
                         (raw+"results.json", (b"other", {})),
                         (root, (b"other", {"Content-Type":"application/json"})),
                         (root, (self.files["results.json"], {"Content-Type":"text/html"})),
                         (root, (self.files["results.json"], {"Content-Type":"application/json","X-Repo-Commit":"wrong"}))]:
            with self.subTest(url=url, val=val):
                self.overrides = {url:val}
                with self.assertRaises(ValueError):
                    self.run_check()
        with self.assertRaisesRegex(ValueError, "re-admitted"):
            self.run_check(b"other receipts")
