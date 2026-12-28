"""frontier-bench API — honest engine-bench surface.

Serves generic engine assertions without authenticating their measurement claims.
Nonempty input remains UNVERIFIED, including caller-declared MEASURED rows.
Valid empty input is EMPTY_HONEST; unreadable or malformed input is UNAVAILABLE.
"""
import json
import math
import os
import time

from fastapi import FastAPI

PLANE = "engine"
MAX_RESULTS_BYTES = 4 * 1024 * 1024
MAX_JSON_DEPTH = 32
MAX_JSON_NODES = 100_000
RESULTS = os.environ.get("RESULTS_PATH", "site/results.json")

app = FastAPI(title="frontier-bench", version="0.1.0")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number")
    return number


def _check_json(value, depth=0, budget=None):
    # Validate before response serialization, including fields later projected out.
    if budget is None:
        budget = [MAX_JSON_NODES]
    budget[0] -= 1
    if depth > MAX_JSON_DEPTH or budget[0] < 0:
        raise ValueError("JSON structure exceeds limits")
    if isinstance(value, str):
        # Python accepts unpaired surrogate escapes; the UTF-8 response cannot.
        value.encode("utf-8")
    elif isinstance(value, list):
        for item in value:
            _check_json(item, depth + 1, budget)
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_json(key, depth + 1, budget)
            _check_json(item, depth + 1, budget)


def load_rows():
    try:
        with open(RESULTS, "rb") as f:
            raw = f.read(MAX_RESULTS_BYTES + 1)
        if len(raw) > MAX_RESULTS_BYTES:
            raise ValueError("result file exceeds limit")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_float=_finite_float, parse_constant=_finite_float)
        _check_json(data)
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise ValueError("invalid result collection")
        if type(data.get("count")) is not int or data["count"] != len(data["results"]):
            raise ValueError("result count mismatch")
        if not isinstance(data.get("generated_at"), str) or not data["generated_at"].strip():
            raise ValueError("missing generation time")
        rows = []
        for row in data["results"]:
            if not isinstance(row, dict) or row.get("plane") not in ("engine", "retrieval", "quant"):
                raise ValueError("invalid result row")
            if row["plane"] == PLANE:
                # This endpoint has no authenticated admission boundary. Neither
                # local-file presence, a digest, nor caller truth flags add one.
                assertion = {key: row[key] for key in (
                    "plane", "machine", "measured_at", "method", "metrics", "receipt"
                ) if key in row}
                assertion["status"] = "UNVERIFIED"
                rows.append(assertion)
        return rows, data["generated_at"], "UNVERIFIED" if rows else "EMPTY_HONEST"
    except (OSError, ValueError, RecursionError, OverflowError):
        return [], None, "UNAVAILABLE"


@app.get("/healthz")
def healthz():
    return {"status": "ok", "plane": PLANE, "ts": _now()}


@app.get("/api/results")
def results():
    rows, generated_at, state = load_rows()
    return {
        "plane": PLANE,
        "state": state,
        "authenticity": "UNVERIFIED",
        "results_are_measured_only": False,
        "generated_at": generated_at,
        "count": len(rows),
        "results": rows,
        "served_at": _now(),
    }
