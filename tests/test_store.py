"""Tests for dataset loading, normalization, privacy projections, and state reset."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.store import (
    DataStore,
    format_ist_datetime,
    normalize_match_name,
    to_public_faq,
    to_public_progress,
    to_public_session,
    to_public_student,
)

IST = ZoneInfo("Asia/Kolkata")
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_counts_and_deduplication(tmp_path: Path) -> None:
    store = DataStore(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")
    state = store.state

    assert len(state.students) == 15
    assert len(state.parents) == 15
    assert len(state.coaches) == 3
    assert len(state.roadmaps) == 14
    assert "ST015" not in state.roadmaps
    assert len(state.sessions) == 68
    assert store.baseline.duplicate_session_ids == ("S057",)
    assert len(state.progress_logs) == 57
    assert len(state.faqs) == 24


def test_meta_now_is_sole_timezone_aware_clock(tmp_path: Path) -> None:
    store = DataStore(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")
    expected_now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=IST)

    assert store.now == expected_now
    assert store.now.tzinfo is not None
    assert format_ist_datetime(store.now) == "2026-12-21T10:00:00+05:30"


def test_name_and_student_id_normalization(tmp_path: Path) -> None:
    store = DataStore(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")

    # ST011 has leading whitespace trimmed without altering casing
    st011 = store.state.students["ST011"]
    assert st011.name == "aarav khanna"
    assert normalize_match_name("  Aarav   Khanna ") == normalize_match_name(st011.name)

    # ST013 is paused
    assert store.state.students["ST013"].status == "paused"

    # L010 lowercase 'st003' is normalized to 'ST003'
    l010 = next(log for log in store.state.progress_logs if log.log_id == "L010")
    assert l010.student_id == "ST003"


def test_mixed_progress_dates_parsed_as_dd_mm_yyyy(tmp_path: Path) -> None:
    store = DataStore(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")
    by_id = {log.log_id: log for log in store.state.progress_logs}

    assert by_id["L006"].date == date(2026, 12, 17)
    assert by_id["L023"].date == date(2026, 12, 7)
    assert by_id["L042"].date == date(2026, 11, 9)


def test_session_utc_z_converted_to_ist_and_edge_sessions_preserved(tmp_path: Path) -> None:
    store = DataStore(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")
    sessions = store.state.sessions

    # S007: 2026-12-21T06:00:00Z -> 2026-12-21T11:30:00+05:30
    assert sessions["S007"].start == datetime(2026, 12, 21, 11, 30, 0, tzinfo=IST)
    assert format_ist_datetime(sessions["S007"].start) == "2026-12-21T11:30:00+05:30"

    # S008: 2026-12-20T12:30:00Z -> 2026-12-20T18:00:00+05:30
    assert sessions["S008"].start == datetime(2026, 12, 20, 18, 0, 0, tzinfo=IST)

    # S006 scheduled in past, S009 cancelled in future, S068 during winter break
    assert sessions["S006"].status == "scheduled"
    assert sessions["S006"].start < store.now
    assert sessions["S009"].status == "cancelled"
    assert sessions["S009"].start > store.now
    assert sessions["S068"].start.date() == date(2027, 1, 3)


def test_st002_contradiction_and_st015_absence_preserved(tmp_path: Path) -> None:
    store = DataStore(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")

    # ST002 roadmap milestone remains 'done' while L057 remains verbatim
    st002_rm = store.state.roadmaps["ST002"]
    m2 = st002_rm.goals[0].milestones[1]
    assert m2.milestone_id == "ST002-G1-M2"
    assert m2.status == "done"

    l057 = next(log for log in store.state.progress_logs if log.log_id == "L057")
    assert l057.student_id == "ST002"
    assert "still pending" in l057.text

    # ST015 has no roadmap and no progress logs
    assert "ST015" not in store.state.roadmaps
    assert [log for log in store.state.progress_logs if log.student_id == "ST015"] == []


def test_public_projections_strip_sensitive_fields(tmp_path: Path) -> None:
    store = DataStore(data_dir=DATA_DIR, actions_log_path=tmp_path / "actions_log.jsonl")

    pub_student = to_public_student(store.state.students["ST001"])
    assert set(pub_student.keys()) == {"student_id", "name", "grade", "coach_id", "status"}

    pub_session = to_public_session(store.state.sessions["S010"])
    assert set(pub_session.keys()) == {
        "session_id",
        "student_id",
        "type",
        "mentor_name",
        "start",
        "duration_min",
        "status",
        "summary",
    }

    pub_scheduled = to_public_session(store.state.sessions["S001"])
    assert pub_scheduled["summary"] is None

    pub_progress = to_public_progress(store.state.progress_logs[0])
    assert set(pub_progress.keys()) == {"log_id", "student_id", "date", "text"}

    pub_faq = to_public_faq(store.state.faqs[0])
    assert set(pub_faq.keys()) == {"faq_id", "question", "answer", "updated_at"}


def test_runtime_isolation_and_reset(tmp_path: Path) -> None:
    log_path = tmp_path / "actions_log.jsonl"
    store = DataStore(data_dir=DATA_DIR, actions_log_path=log_path)

    original_start = store.state.sessions["S005"].start
    store.state.sessions["S005"].start = datetime(2027, 2, 1, 17, 0, 0, tzinfo=IST)
    store.append_action_log({"tool": "reschedule_session", "session_id": "S005"})
    assert log_path.read_text(encoding="utf-8").strip() != ""

    # Baseline remains untouched
    assert store.baseline.sessions["S005"].start == original_start

    # Reset restores runtime state and clears actions_log.jsonl
    store.reset()
    assert store.state.sessions["S005"].start == original_start
    assert log_path.read_text(encoding="utf-8") == ""

    # Original file on disk was never modified
    raw_sessions = json.loads((DATA_DIR / "sessions.json").read_text(encoding="utf-8"))
    assert len(raw_sessions) == 69
