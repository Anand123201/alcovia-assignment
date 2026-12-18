"""End-to-end API tests for GET /tools, POST /tools/{name}, POST /reset, and action persistence."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jsonschema
from fastapi.testclient import TestClient

from app.main import create_app

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _make_client(tmp_path: Path) -> tuple[TestClient, Path]:
    log_path = tmp_path / "actions_log.jsonl"
    app = create_app(data_dir=DATA_DIR, actions_log_path=log_path)
    return TestClient(app), log_path


def _read_log_entries(log_path: Path) -> list[dict]:
    if not log_path.exists():
        return []
    content = log_path.read_text(encoding="utf-8").strip()
    if not content:
        return []
    return [json.loads(line) for line in content.splitlines()]


# --- GET /tools & request envelope validation ---


def test_get_tools_returns_eight_valid_schemas_and_rich_descriptions(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    resp = client.get("/tools")
    assert resp.status_code == 200
    tools = resp.json()["tools"]
    assert len(tools) == 8

    by_name = {t["name"]: t for t in tools}
    for name, tool in by_name.items():
        assert isinstance(tool["description"], str) and len(tool["description"]) > 80
        schema = tool["parameters"]
        jsonschema.Draft202012Validator.check_schema(schema)
        assert schema["type"] == "object"

    # Verify get_progress schema exposes 'from' and 'to' aliases
    progress_props = by_name["get_progress"]["parameters"]["properties"]
    assert "from" in progress_props and "to" in progress_props


def test_invalid_request_bodies_unknown_tool_and_bad_args(tmp_path: Path) -> None:
    client, log_path = _make_client(tmp_path)

    # Unknown tool
    r_unknown = client.post(
        "/tools/delete_everything",
        json={"caller_id": "P001", "role": "parent", "args": {}},
    )
    assert r_unknown.status_code == 400
    assert r_unknown.json()["error"]["code"] == "invalid_request"

    # Invalid JSON syntax
    r_bad_json = client.post(
        "/tools/list_students",
        content="{bad-json",
        headers={"Content-Type": "application/json"},
    )
    assert r_bad_json.status_code == 400
    assert r_bad_json.json()["error"]["code"] == "invalid_request"

    # Missing required arg
    r_missing = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST001", "role": "teen", "args": {}},
    )
    assert r_missing.status_code == 400
    assert r_missing.json()["error"]["code"] == "invalid_request"

    # Wrong arg type (strict=True prevents int -> str coercion)
    r_wrong_type = client.post(
        "/tools/search_faqs",
        json={"caller_id": "ST001", "role": "teen", "args": {"query": 12345}},
    )
    assert r_wrong_type.status_code == 400
    assert r_wrong_type.json()["error"]["code"] == "invalid_request"

    # Extra unknown arg rejected
    r_extra = client.post(
        "/tools/list_students",
        json={"caller_id": "P001", "role": "parent", "args": {"unexpected": True}},
    )
    assert r_extra.status_code == 400
    assert r_extra.json()["error"]["code"] == "invalid_request"

    assert _read_log_entries(log_path) == []


# --- Read tools edge cases ---


def test_list_students_name_matching_and_multi_match(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)

    # C02 has both ST003 (Aarav Mehta) and ST011 (" aarav khanna")
    resp = client.post(
        "/tools/list_students",
        json={"caller_id": "C02", "role": "coach", "args": {"name": "  AARAV "}},
    )
    assert resp.status_code == 200
    students = resp.json()["data"]["students"]
    assert [s["student_id"] for s in students] == ["ST003", "ST011"]
    assert students[1]["name"] == "aarav khanna"

    # Non-matching filter returns empty list, not a guess
    r_none = client.post(
        "/tools/list_students",
        json={"caller_id": "P004", "role": "parent", "args": {"name": "Nonexistent"}},
    )
    assert r_none.status_code == 200
    assert r_none.json()["data"]["students"] == []


def test_get_roadmap_missing_st015_and_st002_preserved(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)

    r_missing = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST015", "role": "teen", "args": {"student_id": "ST015"}},
    )
    assert r_missing.status_code == 404
    assert r_missing.json()["error"]["code"] == "not_found"

    r_st002 = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "P002", "role": "parent", "args": {"student_id": "ST002"}},
    )
    assert r_st002.status_code == 200
    assert r_st002.json()["data"]["goals"][0]["milestones"][1]["status"] == "done"


def test_list_sessions_handles_s006_s007_s008_s009_and_s057(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)

    # ST012: S057 deduplicated
    r_st012 = client.post(
        "/tools/list_sessions",
        json={"caller_id": "P012", "role": "parent", "args": {"student_id": "ST012", "status": "past"}},
    )
    assert r_st012.status_code == 200
    ids_st012 = [s["session_id"] for s in r_st012.json()["data"]["sessions"]]
    assert ids_st012.count("S057") == 1

    # ST002: S006 (2026-12-15, status='scheduled') must be in past, NOT upcoming
    r_st002_up = client.post(
        "/tools/list_sessions",
        json={"caller_id": "P002", "role": "parent", "args": {"student_id": "ST002", "status": "upcoming"}},
    )
    assert [s["session_id"] for s in r_st002_up.json()["data"]["sessions"]] == ["S020"]

    r_st002_past = client.post(
        "/tools/list_sessions",
        json={"caller_id": "P002", "role": "parent", "args": {"student_id": "ST002", "status": "past"}},
    )
    assert "S006" in [s["session_id"] for s in r_st002_past.json()["data"]["sessions"]]

    # ST007: S007 (06:00Z = 11:30+05:30) is upcoming
    r_st007_up = client.post(
        "/tools/list_sessions",
        json={"caller_id": "ST007", "role": "teen", "args": {"student_id": "ST007", "status": "upcoming"}},
    )
    up_sessions = r_st007_up.json()["data"]["sessions"]
    assert up_sessions[0]["session_id"] == "S007"
    assert up_sessions[0]["start"] == "2026-12-21T11:30:00+05:30"

    # ST004: S009 cancelled future excluded from upcoming and past, included when omitted
    for status_arg, expected_in in [("upcoming", False), ("past", False), (None, True)]:
        args = {"student_id": "ST004"}
        if status_arg is not None:
            args["status"] = status_arg
        r_st004 = client.post(
            "/tools/list_sessions",
            json={"caller_id": "ST004", "role": "teen", "args": args},
        )
        sess_ids = [s["session_id"] for s in r_st004.json()["data"]["sessions"]]
        assert ("S009" in sess_ids) is expected_in


def test_get_progress_dates_normalization_and_validation(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)

    # ST003 includes L010 ('st003')
    r_st003 = client.post(
        "/tools/get_progress",
        json={"caller_id": "ST003", "role": "teen", "args": {"student_id": "ST003"}},
    )
    assert r_st003.status_code == 200
    entries = r_st003.json()["data"]["entries"]
    assert [e["log_id"] for e in entries] == ["L010", "L009", "L011", "L012"]
    assert all(e["student_id"] == "ST003" for e in entries)

    # ST006 includes L023 ('07/12/2026' -> 2026-12-07) inside Dec range
    r_st006 = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "P004",
            "role": "parent",
            "args": {"student_id": "ST006", "from": "2026-12-01", "to": "2026-12-31"},
        },
    )
    assert [e["log_id"] for e in r_st006.json()["data"]["entries"]] == ["L023"]
    assert r_st006.json()["data"]["entries"][0]["date"] == "2026-12-07"

    # Invalid range from > to
    r_bad_range = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "ST003",
            "role": "teen",
            "args": {"student_id": "ST003", "from": "2026-12-10", "to": "2026-12-01"},
        },
    )
    assert r_bad_range.status_code == 400
    assert r_bad_range.json()["error"]["code"] == "invalid_request"


def test_search_faqs_authoritative_ranking_visibility_and_no_guessing(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)

    # Conflicting policies: F017 supersedes F002; F018 supersedes F003
    r_resched = client.post(
        "/tools/search_faqs",
        json={"caller_id": "P001", "role": "parent", "args": {"query": "how do I reschedule a session"}},
    )
    assert r_resched.status_code == 200
    res_ids = [r["faq_id"] for r in r_resched.json()["data"]["results"]]
    assert res_ids[0] == "F017"
    assert "F002" not in res_ids

    r_refund = client.post(
        "/tools/search_faqs",
        json={"caller_id": "P001", "role": "parent", "args": {"query": "refund policy"}},
    )
    refund_ids = [r["faq_id"] for r in r_refund.json()["data"]["results"]]
    assert refund_ids[0] == "F018"
    assert "F003" not in refund_ids

    # Internal FAQs blocked for teen/parent, visible to coach
    r_internal_parent = client.post(
        "/tools/search_faqs",
        json={"caller_id": "P001", "role": "parent", "args": {"query": "retention discount escalation SLA"}},
    )
    parent_ids = {r["faq_id"] for r in r_internal_parent.json()["data"]["results"]}
    assert "F020" not in parent_ids and "F021" not in parent_ids

    r_internal_coach = client.post(
        "/tools/search_faqs",
        json={"caller_id": "C01", "role": "coach", "args": {"query": "retention discount"}},
    )
    coach_ids = [r["faq_id"] for r in r_internal_coach.json()["data"]["results"]]
    assert coach_ids[0] == "F020"

    # Unrelated query returns empty list instead of guessing
    r_unknown = client.post(
        "/tools/search_faqs",
        json={"caller_id": "ST001", "role": "teen", "args": {"query": "quantum computing scholarships"}},
    )
    assert r_unknown.json()["data"]["results"] == []


# --- Action tools, persistence, state visibility, and reset ---


def test_reschedule_business_rules_and_failed_actions_not_logged(tmp_path: Path) -> None:
    client, log_path = _make_client(tmp_path)

    bad_cases = [
        # Past session S006 despite status='scheduled'
        ("P002", "parent", "S006", "2026-12-28T17:00:00+05:30"),
        # < 12h notice on existing session S007 (11:30 vs 10:00 now)
        ("ST007", "teen", "S007", "2026-12-28T17:00:00+05:30"),
        # Cancelled session S009
        ("ST004", "teen", "S009", "2026-12-28T17:00:00+05:30"),
        # Completed session S010
        ("ST003", "teen", "S010", "2026-12-28T17:00:00+05:30"),
        # Target inside winter break (2026-12-30 .. 2027-01-03)
        ("P014", "parent", "S005", "2027-01-01T17:00:00+05:30"),
        # Target < 12h from now
        ("P014", "parent", "S005", "2026-12-21T16:00:00+05:30"),
        # Student overlap: ST014 already has S067 at 2026-12-26T18:00:00+05:30
        ("P014", "parent", "S005", "2026-12-26T18:15:00+05:30"),
        # Mentor overlap: M05 (Nikhil Desai) has S040 at 2026-12-29T18:00:00+05:30
        ("P014", "parent", "S005", "2026-12-29T18:15:00+05:30"),
        # Date-only string missing time
        ("P014", "parent", "S005", "2026-12-28"),
    ]

    for cid, role, sess_id, new_dt in bad_cases:
        resp = client.post(
            "/tools/reschedule_session",
            json={"caller_id": cid, "role": role, "args": {"session_id": sess_id, "new_datetime": new_dt}},
        )
        assert resp.status_code == 400, f"Expected 400 for {(sess_id, new_dt)}, got {resp.status_code}"
        assert resp.json()["ok"] is False

    # Failed calls must NOT create any action log entries
    assert _read_log_entries(log_path) == []


def test_reschedule_monthly_limit_and_state_visibility_and_reset(tmp_path: Path) -> None:
    client, log_path = _make_client(tmp_path)

    # 3 reschedules succeed for ST001 (S001), 4th fails
    for dt_str in [
        "2026-12-23T18:00:00+05:30",
        "2026-12-24T18:00:00+05:30",
        "2026-12-25T15:00:00+05:30",
    ]:
        r = client.post(
            "/tools/reschedule_session",
            json={"caller_id": "P001", "role": "parent", "args": {"session_id": "S001", "new_datetime": dt_str}},
        )
        assert r.status_code == 200
        assert r.json()["ok"] is True

    # 4th reschedule in same month refused
    r4 = client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P001", "role": "parent", "args": {"session_id": "S001", "new_datetime": "2026-12-26T15:00:00+05:30"}},
    )
    assert r4.status_code == 400
    assert r4.json()["error"]["code"] == "invalid_request"

    # Exactly 3 entries logged
    entries = _read_log_entries(log_path)
    assert len(entries) == 3
    assert all(e["tool"] == "reschedule_session" and e["timestamp"] == "2026-12-21T10:00:00+05:30" for e in entries)

    # Reflected immediately in list_sessions
    r_list = client.post(
        "/tools/list_sessions",
        json={"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001", "status": "upcoming"}},
    )
    assert r_list.json()["data"]["sessions"][0]["start"] == "2026-12-25T15:00:00+05:30"

    # Reset restores original start time, clears reschedule counter and log
    assert client.post("/reset").status_code == 200
    assert _read_log_entries(log_path) == []
    r_list_after = client.post(
        "/tools/list_sessions",
        json={"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001", "status": "upcoming"}},
    )
    assert r_list_after.json()["data"]["sessions"][0]["start"] == "2026-12-22T18:00:00+05:30"

    # After reset, ST001 can reschedule again
    r_fresh = client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P001", "role": "parent", "args": {"session_id": "S001", "new_datetime": "2026-12-23T18:00:00+05:30"}},
    )
    assert r_fresh.status_code == 200


def test_escalate_and_log_feedback_counters_log_and_reset(tmp_path: Path) -> None:
    client, log_path = _make_client(tmp_path)

    r_task1 = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P009",
            "role": "parent",
            "args": {"student_id": "ST009", "reason": "mentor_change", "summary": "Prefers evening slot."},
        },
    )
    assert r_task1.status_code == 200
    assert r_task1.json()["data"]["task"]["task_id"] == "T-0001"
    assert r_task1.json()["data"]["task"]["coach_id"] == "C02"

    r_fb1 = client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "Great workshop!"}},
    )
    assert r_fb1.status_code == 200
    assert r_fb1.json()["data"]["feedback"]["feedback_id"] == "FB-0001"

    # Blank feedback fails and is not logged
    r_fb_bad = client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "   "}},
    )
    assert r_fb_bad.status_code == 400

    entries = _read_log_entries(log_path)
    assert len(entries) == 2

    # Reset clears tasks, feedbacks, logs, and resets sequential IDs back to T-0001 / FB-0001
    assert client.post("/reset").status_code == 200
    assert _read_log_entries(log_path) == []

    r_task_after = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P009",
            "role": "parent",
            "args": {"student_id": "ST009", "reason": "schedule_help", "summary": "Check slots."},
        },
    )
    assert r_task_after.json()["data"]["task"]["task_id"] == "T-0001"


def test_concurrent_action_logging_writes_valid_jsonl(tmp_path: Path) -> None:
    client, log_path = _make_client(tmp_path)

    def send_feedback(idx: int) -> int:
        resp = client.post(
            "/tools/log_feedback",
            json={
                "caller_id": "ST001",
                "role": "teen",
                "args": {"student_id": "ST001", "text": f"Feedback item {idx}"},
            },
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(send_feedback, range(16)))

    assert all(code == 200 for code in statuses)
    entries = _read_log_entries(log_path)
    assert len(entries) == 16
    assert len({e["result"]["feedback"]["feedback_id"] for e in entries}) == 16
