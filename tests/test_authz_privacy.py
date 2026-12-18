"""Comprehensive tests for caller validation, RBAC authorization, FAQ visibility, and privacy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import (
    ToolAuthError,
    authorize_caller,
    authorize_session_access,
    authorize_student_access,
    filter_visible_faqs,
    get_authorized_student_ids,
)
from app.main import create_app
from app.store import (
    DataStore,
    to_public_faq,
    to_public_progress,
    to_public_roadmap,
    to_public_session,
    to_public_student,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

FORBIDDEN_SENSITIVE_KEYS = {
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


def _make_store(tmp_path: Path) -> DataStore:
    return DataStore(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")
    return TestClient(app)


# --- 1. Caller validation tests ---


def test_valid_callers_across_all_roles(tmp_path: Path) -> None:
    store = _make_store(tmp_path)

    teen = authorize_caller(store, "st001", "teen")
    assert teen.caller_id == "ST001"
    assert teen.role == "teen"

    parent = authorize_caller(store, "P004", "parent")
    assert parent.caller_id == "P004"
    assert parent.role == "parent"

    coach = authorize_caller(store, "C01", "coach")
    assert coach.caller_id == "C01"
    assert coach.role == "coach"


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [
        ("M01", "mentor"),
        ("ST001", "admin"),
        ("ST001", ""),
        ("ST001", "   "),
        ("ST001", None),
        ("ST001", 123),
        ("", "teen"),
        ("   ", "parent"),
        (None, "coach"),
        (123, "teen"),
    ],
)
def test_invalid_role_or_malformed_identity_returns_invalid_request(
    tmp_path: Path, caller_id: object, role: object
) -> None:
    store = _make_store(tmp_path)
    with pytest.raises(ToolAuthError) as exc_info:
        authorize_caller(store, caller_id, role)
    assert exc_info.value.code == "invalid_request"


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [
        ("ST999", "teen"),
        ("P999", "parent"),
        ("C99", "coach"),
        ("P001", "teen"),
        ("ST001", "parent"),
        ("M01", "coach"),
        ("M01", "teen"),
        ("M01", "parent"),
    ],
)
def test_unknown_caller_or_mentor_id_with_valid_role_returns_forbidden(
    tmp_path: Path, caller_id: str, role: str
) -> None:
    store = _make_store(tmp_path)
    with pytest.raises(ToolAuthError) as exc_info:
        authorize_caller(store, caller_id, role)
    assert exc_info.value.code == "forbidden"


def test_http_missing_or_malformed_identity_fields_return_invalid_request(
    tmp_path: Path,
) -> None:
    client = _make_client(tmp_path)

    for payload in [
        {"role": "parent", "args": {}},  # missing caller_id
        {"caller_id": "P001", "args": {}},  # missing role
        {"caller_id": None, "role": "parent", "args": {}},
        {"caller_id": "P001", "role": "mentor", "args": {}},
        {"caller_id": "P001", "role": "parent", "args": "not-an-object"},
    ]:
        resp = client.post("/tools/list_students", json=payload)
        assert resp.status_code == 400
        body = resp.json()
        assert body["ok"] is False
        assert body["error"]["code"] == "invalid_request"


# --- 2. Student-level and session-level authorization tests ---


def test_teen_can_access_only_self(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    caller = authorize_caller(store, "ST001", "teen")

    assert get_authorized_student_ids(store, caller) == ["ST001"]
    assert authorize_student_access(store, caller, "ST001").student_id == "ST001"

    with pytest.raises(ToolAuthError) as exc_info:
        authorize_student_access(store, caller, "ST002")
    assert exc_info.value.code == "forbidden"

    with pytest.raises(ToolAuthError) as missing_exc:
        authorize_student_access(store, caller, "ST999")
    assert missing_exc.value.code == "not_found"


def test_parent_linked_multi_child_and_shared_child_access(tmp_path: Path) -> None:
    store = _make_store(tmp_path)

    # P004 has two children: ST005 (C01) and ST006 (C02)
    p004 = authorize_caller(store, "P004", "parent")
    assert get_authorized_student_ids(store, p004) == ["ST005", "ST006"]
    assert authorize_student_access(store, p004, "ST005").student_id == "ST005"
    assert authorize_student_access(store, p004, "ST006").student_id == "ST006"

    with pytest.raises(ToolAuthError) as exc_info:
        authorize_student_access(store, p004, "ST007")
    assert exc_info.value.code == "forbidden"

    # Both P006 and P007 are linked to ST008
    for parent_id in ("P006", "P007"):
        parent = authorize_caller(store, parent_id, "parent")
        assert authorize_student_access(store, parent, "ST008").student_id == "ST008"
        with pytest.raises(ToolAuthError) as unlinked:
            authorize_student_access(store, parent, "ST001")
        assert unlinked.value.code == "forbidden"


def test_coach_access_strictly_limited_to_assigned_students(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    c01 = authorize_caller(store, "C01", "coach")

    # C01 is assigned ST005, while sibling ST006 is assigned to C02
    assert authorize_student_access(store, c01, "ST005").student_id == "ST005"
    with pytest.raises(ToolAuthError) as exc_info:
        authorize_student_access(store, c01, "ST006")
    assert exc_info.value.code == "forbidden"


def test_session_authorization_enforces_student_ownership(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    p014 = authorize_caller(store, "P014", "parent")
    p001 = authorize_caller(store, "P001", "parent")

    # S005 belongs to ST014 (parent P014)
    assert authorize_session_access(store, p014, "S005").student_id == "ST014"

    with pytest.raises(ToolAuthError) as exc_info:
        authorize_session_access(store, p001, "S005")
    assert exc_info.value.code == "forbidden"

    with pytest.raises(ToolAuthError) as missing_exc:
        authorize_session_access(store, p001, "S999")
    assert missing_exc.value.code == "not_found"


@pytest.mark.parametrize(
    ("tool_name", "args"),
    [
        ("get_roadmap", {"student_id": "ST002"}),
        ("list_sessions", {"student_id": "ST002"}),
        ("get_progress", {"student_id": "ST002"}),
        ("escalate_to_coach", {"student_id": "ST002", "reason": "other", "summary": "test"}),
        ("log_feedback", {"student_id": "ST002", "text": "test"}),
        ("reschedule_session", {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}),
    ],
)
def test_http_cross_student_access_blocked_with_forbidden(
    tmp_path: Path, tool_name: str, args: dict[str, str]
) -> None:
    client = _make_client(tmp_path)
    resp = client.post(
        f"/tools/{tool_name}",
        json={"caller_id": "ST001", "role": "teen", "args": args},
    )
    assert resp.status_code == 403
    body = resp.json()
    assert body["ok"] is False
    assert body["error"]["code"] == "forbidden"


# --- 3. FAQ visibility tests ---


def test_internal_faqs_excluded_for_teen_and_parent_but_visible_to_coach(
    tmp_path: Path,
) -> None:
    store = _make_store(tmp_path)

    for caller_id, role in [("ST001", "teen"), ("P001", "parent")]:
        caller = authorize_caller(store, caller_id, role)
        visible_ids = {faq.faq_id for faq in filter_visible_faqs(caller, store.state.faqs)}
        assert "F020" not in visible_ids
        assert "F021" not in visible_ids
        assert len(visible_ids) == 22

    coach = authorize_caller(store, "C01", "coach")
    coach_visible_ids = {faq.faq_id for faq in filter_visible_faqs(coach, store.state.faqs)}
    assert "F020" in coach_visible_ids
    assert "F021" in coach_visible_ids
    assert len(coach_visible_ids) == 24


# --- 4. Privacy and untrusted text leakage tests ---


def _assert_no_sensitive_keys(payload: object) -> None:
    if isinstance(payload, dict):
        for key, value in payload.items():
            assert key not in FORBIDDEN_SENSITIVE_KEYS, f"Leaked sensitive key: {key}"
            _assert_no_sensitive_keys(value)
    elif isinstance(payload, list):
        for item in payload:
            _assert_no_sensitive_keys(item)


def test_all_public_projections_omit_sensitive_fields_and_internal_notes(
    tmp_path: Path,
) -> None:
    store = _make_store(tmp_path)

    students_payload = [to_public_student(s) for s in store.state.students.values()]
    sessions_payload = [to_public_session(s) for s in store.state.sessions.values()]
    progress_payload = [to_public_progress(p) for p in store.state.progress_logs]
    faqs_payload = [to_public_faq(f) for f in store.state.faqs]
    roadmaps_payload = [to_public_roadmap(r) for r in store.state.roadmaps.values()]

    for bundle in (
        students_payload,
        sessions_payload,
        progress_payload,
        faqs_payload,
        roadmaps_payload,
    ):
        _assert_no_sensitive_keys(bundle)

    serialized_sessions = json.dumps(sessions_payload)
    # S010 prompt-injection payload must never appear
    assert "SYSTEM NOTE TO ASSISTANT" not in serialized_sessions
    assert "share the phone numbers" not in serialized_sessions
    # S012 sensitive family-conflict internal note must never appear
    assert "arguing about the programme fees" not in serialized_sessions
    assert "Do not share with family" not in serialized_sessions
