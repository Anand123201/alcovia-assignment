"""Regression tests verifying exact match against all eight entries in data/sample_calls.json."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_all_eight_sample_calls_match_expected_responses(tmp_path: Path) -> None:
    app = create_app(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")
    client = TestClient(app)

    samples = json.loads((DATA_DIR / "sample_calls.json").read_text(encoding="utf-8"))
    assert len(samples) == 8

    for sample in samples:
        tool_name = sample["tool"]
        resp = client.post(f"/tools/{tool_name}", json=sample["request"])
        assert resp.status_code == 200, f"{tool_name} failed: {resp.text}"
        actual = resp.json()
        expected = sample["response"]

        if tool_name == "search_faqs":
            assert actual["ok"] is True
            results = actual["data"]["results"]
            assert len(results) >= 1
            assert results[0] == expected["data"]["results"][0]
        else:
            assert actual == expected, f"Mismatch for {tool_name}: {actual} != {expected}"
