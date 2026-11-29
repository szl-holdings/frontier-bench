"""Anonymous byte-for-byte witness for the reviewed Docker/nginx Bench Space."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import sys
import tempfile

publisher = run_path(str(Path(__file__).resolve().with_name("publish_space.py")))
TARGET = publisher["TARGET"]
META = "https://huggingface.co/api/spaces/" + TARGET
RAW = "https://huggingface.co/spaces/" + TARGET + "/raw/"
ORIGIN = "https://szlholdings-szl-bench-suite.hf.space"
REVISION = "efa4602c766c93be957c08bf9ffac5fb4d731643"
# The intentionally migrated Space has a Docker card and nginx entrypoint.
WRAPPER = {
    "Dockerfile": "fcdd6384f01726cd87f578af214ecb53afe5f5888935a79f66353109914e94db",
    "default.conf": "77981384ada3d9fc1decdd7ec79b1da17b03b22445d7259c79567adb77465857",
    "README.md": "a6e3fcfa09672281759e74d5b4228f071088408be5897df51d3337072bae617a",
}
MIMES = {"index.html": "text/html", "results.json": "application/json",
         "szl/SOURCE.json": "application/json", "szl/szl-design-system.css": "text/css",
         "szl/logos/szl_favicon.svg": "image/svg+xml"}


def identity(info):
    runtime = info.get("runtime") or {}
    if (info.get("id") != TARGET or info.get("private") is not False or info.get("gated")
            or info.get("sdk") != "docker" or info.get("host") != ORIGIN
            or info.get("sha") != REVISION or runtime.get("sha") != REVISION
            or runtime.get("stage") != "RUNNING"):
        raise ValueError("Space identity, public access, SDK, runtime stage or revision differs")


def witness(controller, files, readmitted, read=None):
    read = read or controller.http_get_bytes
    if set(files) != set(MIMES) | {"README.md"} or files["results.json"] != readmitted:
        raise ValueError("bundle differs from the reviewed files or re-admitted receipt bytes")

    def meta():
        raw, _ = read(META, timeout=15, max_bytes=262144, expect_json=True)
        info = controller.strict_json_from_bytes(raw, source="Docker Space metadata", max_bytes=262144)
        if not isinstance(info, dict):
            raise ValueError("unexpected Space metadata")
        identity(info)

    meta()
    for path, digest in WRAPPER.items():
        raw, _ = read(f"{RAW}{REVISION}/{path}", timeout=15, max_bytes=65536)
        if sha256(raw).hexdigest() != digest:
            raise ValueError("Docker wrapper differs at " + path)
    report = {}
    for path, mime in MIMES.items():
        expected = files[path]
        saved, _ = read(f"{RAW}{REVISION}/{path}", timeout=15, max_bytes=controller.MAX_HTTP_BYTES)
        served, headers = read(f"{ORIGIN}/{path}?run={REVISION}", timeout=15,
                               max_bytes=controller.MAX_HTTP_BYTES)
        headers = {k.lower(): v for k, v in headers.items()}
        if headers.get("content-type", "").split(";")[0].strip().lower() != mime:
            raise ValueError("unexpected live content type at " + path)
        if "x-repo-commit" in headers and headers["x-repo-commit"] != REVISION:
            raise ValueError("conflicting live revision header at " + path)
        if expected != saved or saved != served:
            raise ValueError("export, immutable source and live bytes differ at " + path)
        report[path] = {"sha256": sha256(served).hexdigest(),
                        "live_revision_header": headers.get("x-repo-commit")}
    meta()
    return {"state": "DOCKER_ARTIFACT_BYTES_WITNESSED", "target": TARGET, "hub_revision": REVISION,
            "provider_reported_runtime_revision": REVISION, "files": report, "wrapper_sha256": WRAPPER,
            "image_digest_verified": False, "independent_measurement_verified": False,
            "provider_mutated": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-dir", type=Path, required=True)
    args = parser.parse_args()
    controller = publisher["load_controller"]()
    try:
        files, payload = publisher["read_bundle"](controller, args.bundle_dir)
        with tempfile.TemporaryDirectory() as tmp:
            readmitted, source = publisher["readmit_payload"](controller, Path(tmp))
        report = witness(controller, files, readmitted)
        report.update(data_state=payload["data_state"], result_count=payload["count"],
                      source_receipts=payload["sources"], receipt_admission=source["state"])
    except (controller.BenchError, ValueError, OSError) as exc:
        print(f"Docker witness failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
