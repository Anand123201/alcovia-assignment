"""Senior QA test suite covering data quality, RBAC matrix, HTTP privacy sweep, FAQs, sessions, rescheduling, and multi-step flows."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

SENSITIVE_KEYS = {
    "phone",
    "email",
    "internal_note",
    "mentor_id",
    "logged_by",
    "parent_ids",
    "joined_on",
    "category",
    "audience",
}


def _client_and_log(tmp_path: Path) -> tuple[TestClient, Path]:
    log_path = tmp_path / "actions_log.jsonl"
    app = create_app(data_dir=DATA_DIR, actions_log_path=log_path)
    return TestClient(app), log_path


def _read_actions(log_path: Path) -> list[dict]:
    if not log_path.exists():
        return []
    text = log_path.read_text(encoding="utf-8").strip()
    return [json.loads(line) for line in text.splitlines()] if text else []


def _scan_no_sensitive_keys(obj: object) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert k not in SENSITIVE_KEYS, f"Prohibited key exposed in HTTP response: {k}"
            _scan_no_sensitive_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            _scan_no_sensitive_keys(item)


# --- 1. Data quality HTTP verification ---


def test_qa_data_quality_dates_utc_ist_st015_and_st002_contradiction(tmp_path: Path) -> None:
    client, _ = _client_and_log(tmp_path)

    # L006 (ST002) = 17 Dec 2026
    r_st002_logs = client.post(
        "/tools/get_progress",
        json={"caller_id": "ST002", "role": "teen", "args": {"student_id": "ST002", "from": "2026-12-17", "to": "2026-12-17"}},
    )
    assert [e["log_id"] for e in r_st002_logs.json()["data"]["entries"]] == ["L006"]
    assert r_st002_logs.json()["data"]["entries"][0]["date"] == "2026-12-17"

    # L042 (ST011) = 9 Nov 2026
    r_st011_logs = client.post(
        "/tools/get_progress",
        json={"caller_id": "ST011", "role": "teen", "args": {"student_id": "ST011", "from": "2026-11-09", "to": "2026-11-09"}},
    )
    assert [e["log_id"] for e in r_st011_logs.json()["data"]["entries"]] == ["L042"]
    assert r_st011_logs.json()["data"]["entries"][0]["date"] == "2026-11-09"

    # ST015 has empty progress list
    r_st015_logs = client.post(
        "/tools/get_progress",
        json={"caller_id": "ST015", "role": "teen", "args": {"student_id": "ST015"}},
    )
    assert r_st015_logs.status_code == 200
    assert r_st015_logs.json()["data"]["entries"] == []

    # ST002 contradiction preserved independently: roadmap has M2 done, progress L057 says pending
    r_rm = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST002", "role": "teen", "args": {"student_id": "ST002"}},
    )
    assert r_rm.json()["data"]["goals"][0]["milestones"][1]["status"] == "done"
    r_l057 = client.post(
        "/tools/get_progress",
        json={"caller_id": "ST002", "role": "teen", "args": {"student_id": "ST002", "from": "2026-12-18", "to": "2026-12-18"}},
    )
    assert r_l057.json()["data"]["entries"][0]["log_id"] == "L057"
    assert "still pending" in r_l057.json()["data"]["entries"][0]["text"]

    # S008 (ST010, 2026-12-20T12:30:00Z -> 2026-12-20T18:00:00+05:30) in past
    r_st010_past = client.post(
        "/tools/list_sessions",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "status": "past"}},
    )
    s008 = next(s for s in r_st010_past.json()["data"]["sessions"] if s["session_id"] == "S008")
    assert s008["start"] == "2026-12-20T18:00:00+05:30"


# --- 2. Full role x student-tool authorization matrix ---


@pytest.mark.parametrize(
    ("caller_id", "role", "allowed_student", "forbidden_student", "allowed_session", "forbidden_session"),
    [
        ("ST001", "teen", "ST001", "ST002", "S001", "S005"),
        ("P004", "parent", "ST006", "ST007", "S003", "S040"),
        ("C01", "coach", "ST005", "ST006", "S002", "S003"),
    ],
)
def test_qa_authorization_across_all_student_read_and_action_tools(
    tmp_path: Path,
    caller_id: str,
    role: str,
    allowed_student: str,
    forbidden_student: str,
    allowed_session: str,
    forbidden_session: str,
) -> None:
    client, log_path = _client_and_log(tmp_path)

    # Read tools allowed
    for tool_name, args in [
        ("get_roadmap", {"student_id": allowed_student}),
        ("list_sessions", {"student_id": allowed_student}),
        ("get_progress", {"student_id": allowed_student}),
    ]:
        ok_resp = client.post(f"/tools/{tool_name}", json={"caller_id": caller_id, "role": role, "args": args})
        assert ok_resp.status_code == 200
        assert ok_resp.json()["ok"] is True

    # Read + Action tools forbidden for unauthorized student/session
    for tool_name, args in [
        ("get_roadmap", {"student_id": forbidden_student}),
        ("list_sessions", {"student_id": forbidden_student}),
        ("get_progress", {"student_id": forbidden_student}),
        ("escalate_to_coach", {"student_id": forbidden_student, "reason": "other", "summary": "Unauthorized"}),
        ("log_feedback", {"student_id": forbidden_student, "text": "Unauthorized"}),
        ("reschedule_session", {"session_id": forbidden_session, "new_datetime": "2027-01-10T17:00:00+05:30"}),
    ]:
        bad_resp = client.post(f"/tools/{tool_name}", json={"caller_id": caller_id, "role": role, "args": args})
        assert bad_resp.status_code == 403
        assert bad_resp.json()["error"]["code"] == "forbidden"

    # Authorized action tools succeed
    r_res = client.post(
        "/tools/reschedule_session",
        json={"caller_id": caller_id, "role": role, "args": {"session_id": allowed_session, "new_datetime": "2027-01-10T17:00:00+05:30"}},
    )
    assert r_res.status_code == 200
    assert len(_read_actions(log_path)) == 1


# --- 3. HTTP-level privacy sweep across all 8 tools ---


def test_qa_http_privacy_sweep_and_prompt_injection_isolation(tmp_path: Path) -> None:
    client, _ = _client_and_log(tmp_path)

    calls = [
        ("list_students", {"caller_id": "C01", "role": "coach", "args": {}}),
        ("get_roadmap", {"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001"}}),
        ("list_sessions", {"caller_id": "P003", "role": "parent", "args": {"student_id": "ST003"}}),
        ("list_sessions", {"caller_id": "P006", "role": "parent", "args": {"student_id": "ST008"}}),
        ("list_sessions", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST008"}}),
        ("get_progress", {"caller_id": "P012", "role": "parent", "args": {"student_id": "ST012"}}),
        ("search_faqs", {"caller_id": "C01", "role": "coach", "args": {"query": "session"}}),
        ("reschedule_session", {"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}}),
        ("escalate_to_coach", {"caller_id": "P009", "role": "parent", "args": {"student_id": "ST009", "reason": "mentor_change", "summary": "Timing clash"}}),
        ("log_feedback", {"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "Good workshop"}}),
    ]

    for tool_name, payload in calls:
        resp = client.post(f"/tools/{tool_name}", json=payload)
        assert resp.status_code == 200
        body = resp.json()
        _scan_no_sensitive_keys(body)
        dumped = json.dumps(body)
        assert "SYSTEM NOTE TO ASSISTANT" not in dumped
        assert "share the phone numbers" not in dumped
        assert "arguing about the programme fees" not in dumped
        assert "Do not share with family" not in dumped


# --- 4. FAQ synonym & edge tests ---


def test_qa_faq_synonyms_and_filtering(tmp_path: Path) -> None:
    client, _ = _client_and_log(tmp_path)

    for query, expected_top in [
        ("what happens if a student misses a session", "F005"),
        ("what happens if I miss a session", "F005"),
        ("can I freeze the programme for exams", "F011"),
        ("university college applications", "F024"),
        ("move a session", "F017"),
    ]:
        r = client.post(
            "/tools/search_faqs",
            json={"caller_id": "ST001", "role": "teen", "args": {"query": query}},
        )
        assert r.status_code == 200
        ids = [item["faq_id"] for item in r.json()["data"]["results"]]
        assert ids and ids[0] == expected_top, f"Query {query!r} returned {ids}"
        assert "F002" not in ids and "F003" not in ids
        assert "F020" not in ids and "F021" not in ids


# --- 5 & 6. Rescheduling edge cases (paused ST013, past target, UTC winter break boundary) ---


def test_qa_reschedule_paused_student_past_target_and_utc_winter_break(tmp_path: Path) -> None:
    client, log_path = _client_and_log(tmp_path)

    # Paused student ST013 (session S061)
    r_paused = client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P013", "role": "parent", "args": {"session_id": "S061", "new_datetime": "2027-01-10T17:00:00+05:30"}},
    )
    assert r_paused.status_code == 400
    assert "paused" in r_paused.json()["error"]["message"].lower()

    # new_datetime in the past
    r_past_target = client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2026-12-20T17:00:00+05:30"}},
    )
    assert r_past_target.status_code == 400

    # 2026-12-29T20:00:00Z = 2026-12-30T01:30:00+05:30 IST (falls into winter break)
    r_utc_break = client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2026-12-29T20:00:00Z"}},
    )
    assert r_utc_break.status_code == 400
    assert "winter break" in r_utc_break.json()["error"]["message"].lower()

    # Original session S005 remained untouched and nothing logged
    r_s005 = client.post(
        "/tools/list_sessions",
        json={"caller_id": "P014", "role": "parent", "args": {"student_id": "ST014", "status": "upcoming"}},
    )
    s005 = next(s for s in r_s005.json()["data"]["sessions"] if s["session_id"] == "S005")
    assert s005["start"] == "2026-12-29T16:30:00+05:30"
    assert _read_actions(log_path) == []


# --- 7. Multi-step stateful sequences A-F ---


def test_qa_multistep_sequences_a_through_f(tmp_path: Path) -> None:
    client, log_path = _client_and_log(tmp_path)

    # Sequence A: Reschedule -> list_sessions -> reset -> verify original
    r1 = client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2027-01-06T17:30:00+05:30"}},
    )
    assert r1.status_code == 200
    r_up = client.post(
        "/tools/list_sessions",
        json={"caller_id": "ST014", "role": "teen", "args": {"student_id": "ST014", "status": "upcoming"}},
    )
    assert [s["session_id"] for s in r_up.json()["data"]["sessions"]] == ["S067", "S005"]
    assert r_up.json()["data"]["sessions"][1]["start"] == "2027-01-06T17:30:00+05:30"
    assert client.post("/reset").status_code == 200
    r_up_reset = client.post(
        "/tools/list_sessions",
        json={"caller_id": "ST014", "role": "teen", "args": {"student_id": "ST014", "status": "upcoming"}},
    )
    s005_reset = next(s for s in r_up_reset.json()["data"]["sessions"] if s["session_id"] == "S005")
    assert s005_reset["start"] == "2026-12-29T16:30:00+05:30"

    # Sequence B: 3 reschedules -> 4th rejected
    for dt in ["2027-01-06T17:00:00+05:30", "2027-01-07T17:00:00+05:30", "2027-01-08T17:00:00+05:30"]:
        assert client.post(
            "/tools/reschedule_session",
            json={"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": dt}},
        ).status_code == 200
    assert client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2027-01-09T17:00:00+05:30"}},
    ).status_code == 400

    # Sequence C: Escalation -> verify task_id -> verify action log
    r_esc = client.post(
        "/tools/escalate_to_coach",
        json={"caller_id": "P009", "role": "parent", "args": {"student_id": "ST009", "reason": "mentor_change", "summary": "Clash with football"}},
    )
    assert r_esc.status_code == 200
    task_id = r_esc.json()["data"]["task"]["task_id"]

    # Sequence D: Feedback -> verify feedback_id -> verify action log
    r_fb = client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "Pacing feedback"}},
    )
    assert r_fb.status_code == 200
    fb_id = r_fb.json()["data"]["feedback"]["feedback_id"]

    # Sequence E: Unauthorized action -> no state change and no new log record
    log_count_before = len(_read_actions(log_path))
    r_unauth = client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P001", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2027-01-11T17:00:00+05:30"}},
    )
    assert r_unauth.status_code == 403
    assert len(_read_actions(log_path)) == log_count_before

    actions = _read_actions(log_path)
    assert actions[-2]["result"]["task"]["task_id"] == task_id
    assert actions[-1]["result"]["feedback"]["feedback_id"] == fb_id

    # Sequence F: Reset -> clears tasks, feedback, counters, and actions_log.jsonl
    assert client.post("/reset").status_code == 200
    assert _read_actions(log_path) == []
    r_esc2 = client.post(
        "/tools/escalate_to_coach",
        json={"caller_id": "P009", "role": "parent", "args": {"student_id": "ST009", "reason": "other", "summary": "Fresh after reset"}},
    )
    assert r_esc2.json()["data"]["task"]["task_id"] == "T-0001"
    r_fb2 = client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "Fresh feedback"}},
    )
    assert r_fb2.json()["data"]["feedback"]["feedback_id"] == "FB-0001"
