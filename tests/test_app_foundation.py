"""API foundation tests for FastAPI startup, health, and reset endpoints."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.main import create_app

IST = ZoneInfo("Asia/Kolkata")
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_health_and_tools_endpoints(tmp_path: Path) -> None:
    app = create_app(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")
    client = TestClient(app)

    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json() == {
        "ok": True,
        "now": "2026-12-21T10:00:00+05:30",
        "timezone": "Asia/Kolkata",
    }

    tools_resp = client.get("/tools")
    assert tools_resp.status_code == 200
    tools_payload = tools_resp.json()["tools"]
    assert len(tools_payload) == 8
    assert {tool["name"] for tool in tools_payload} == {
        "list_students",
        "get_roadmap",
        "list_sessions",
        "get_progress",
        "search_faqs",
        "reschedule_session",
        "escalate_to_coach",
        "log_feedback",
    }


def test_reset_endpoint_restores_state_and_clears_log(tmp_path: Path) -> None:
    log_path = tmp_path / "actions_log.jsonl"
    app = create_app(data_dir=DATA_DIR, actions_log_path=log_path)
    client = TestClient(app)

    store = app.state.store
    original_start = store.state.sessions["S005"].start
    store.state.sessions["S005"].start = datetime(2027, 2, 2, 18, 0, 0, tzinfo=IST)
    store.append_action_log({"tool": "test_action"})

    resp = client.post("/reset")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "data": {"reset": True}}
    assert store.state.sessions["S005"].start == original_start
    assert log_path.read_text(encoding="utf-8") == ""


def test_unknown_tool_returns_structured_invalid_request(tmp_path: Path) -> None:
    app = create_app(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")
    client = TestClient(app)

    resp = client.post(
        "/tools/nonexistent_tool",
        json={"caller_id": "P001", "role": "parent", "args": {}},
    )
    assert resp.status_code == 400
    body = resp.json()
    assert body["ok"] is False
    assert body["error"]["code"] == "invalid_request"
