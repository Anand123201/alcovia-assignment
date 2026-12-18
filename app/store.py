"""Data loading, normalization, and runtime state management for Alcovia tools."""

from __future__ import annotations

import copy
import json
import threading
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.models import (
    CoachRecord,
    FaqRecord,
    GoalRecord,
    MetaConfig,
    MilestoneRecord,
    ParentRecord,
    ProgressLogRecord,
    PublicFaq,
    PublicProgressEntry,
    PublicSession,
    PublicStudent,
    RoadmapRecord,
    SessionRecord,
    StudentRecord,
)

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DEFAULT_ACTIONS_LOG = Path(__file__).resolve().parent.parent / "actions_log.jsonl"


def normalize_id(value: str) -> str:
    """Normalize entity IDs (e.g. 'st003' -> 'ST003') for consistent lookup."""
    return value.strip().upper()


def normalize_display_name(value: str) -> str:
    """Trim surrounding whitespace without altering a person's name casing."""
    return value.strip()


def normalize_match_name(value: str) -> str:
    """Normalize a name for trimmed, whitespace-collapsed, case-insensitive matching."""
    return " ".join(value.strip().split()).casefold()


def parse_mixed_date(value: str) -> date:
    """Parse YYYY-MM-DD or DD/MM/YYYY date strings into a date object."""
    cleaned = value.strip()
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        pass
    try:
        return datetime.strptime(cleaned, "%d/%m/%Y").date()
    except ValueError as exc:
        raise ValueError(f"Unsupported date format: {value!r}") from exc


def parse_ist_datetime(value: str) -> datetime:
    """Parse an ISO-8601 timestamp (including 'Z') and convert to Asia/Kolkata."""
    cleaned = value.strip()
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def format_ist_datetime(dt: datetime) -> str:
    """Format a datetime in Asia/Kolkata ISO-8601 format (+05:30)."""
    return dt.astimezone(IST).isoformat()


@dataclass(frozen=True)
class DatasetBaseline:
    """Immutable normalized snapshot loaded directly from the read-only data directory."""

    meta: MetaConfig
    students: dict[str, StudentRecord]
    parents: dict[str, ParentRecord]
    coaches: dict[str, CoachRecord]
    roadmaps: dict[str, RoadmapRecord]
    sessions: dict[str, SessionRecord]
    session_order: tuple[str, ...]
    duplicate_session_ids: tuple[str, ...]
    progress_logs: tuple[ProgressLogRecord, ...]
    faqs: tuple[FaqRecord, ...]


@dataclass
class RuntimeState:
    """Mutable runtime copy used by tools and restored cleanly by POST /reset."""

    meta: MetaConfig
    students: dict[str, StudentRecord]
    parents: dict[str, ParentRecord]
    coaches: dict[str, CoachRecord]
    roadmaps: dict[str, RoadmapRecord]
    sessions: dict[str, SessionRecord]
    session_order: list[str]
    progress_logs: list[ProgressLogRecord]
    faqs: list[FaqRecord]
    tasks: list[dict[str, Any]] = field(default_factory=list)
    feedbacks: list[dict[str, Any]] = field(default_factory=list)
    reschedule_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    task_counter: int = 0
    feedback_counter: int = 0


class DataStore:
    """Loads read-only JSON datasets, normalizes records, and manages runtime state."""

    def __init__(
        self,
        data_dir: Path | None = None,
        actions_log_path: Path | None = None,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
        self.actions_log_path = (
            Path(actions_log_path) if actions_log_path is not None else DEFAULT_ACTIONS_LOG
        )
        self._lock = threading.RLock()
        self._baseline = self._load_baseline()
        self._state = self._build_runtime_state()

    @property
    def lock(self) -> threading.RLock:
        """Return re-entrant lock protecting runtime mutations and action log writes."""
        return self._lock

    @property
    def baseline(self) -> DatasetBaseline:
        """Return the immutable baseline snapshot."""
        return self._baseline

    @property
    def state(self) -> RuntimeState:
        """Return the active mutable runtime state."""
        return self._state

    @property
    def now(self) -> datetime:
        """Return the sole source of current time from meta.json in Asia/Kolkata."""
        return self._state.meta.now

    def reset(self) -> None:
        """Restore mutable runtime state from the original baseline and clear actions_log.jsonl."""
        with self._lock:
            self._state = self._build_runtime_state()
            self.actions_log_path.parent.mkdir(parents=True, exist_ok=True)
            self.actions_log_path.write_text("", encoding="utf-8")

    def append_action_log(self, entry: dict[str, Any]) -> None:
        """Append a single complete JSON line to actions_log.jsonl safely under lock."""
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with self._lock:
            self.actions_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.actions_log_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()

    def _read_json(self, filename: str) -> Any:
        path = self.data_dir / filename
        return json.loads(path.read_text(encoding="utf-8"))

    def _load_baseline(self) -> DatasetBaseline:
        raw_meta = self._read_json("meta.json")
        meta = MetaConfig(
            now=parse_ist_datetime(raw_meta["now"]),
            timezone=raw_meta.get("timezone", "Asia/Kolkata"),
            note=raw_meta.get("note", ""),
        )

        students: dict[str, StudentRecord] = {}
        for row in self._read_json("students.json"):
            sid = normalize_id(row["student_id"])
            students[sid] = StudentRecord(
                student_id=sid,
                name=normalize_display_name(row["name"]),
                grade=int(row["grade"]),
                coach_id=normalize_id(row["coach_id"]),
                parent_ids=[normalize_id(pid) for pid in row.get("parent_ids", [])],
                status=row["status"].strip().lower(),
                joined_on=parse_mixed_date(row["joined_on"]),
                phone=row["phone"],
            )

        parents: dict[str, ParentRecord] = {}
        for row in self._read_json("parents.json"):
            pid = normalize_id(row["parent_id"])
            parents[pid] = ParentRecord(
                parent_id=pid,
                name=normalize_display_name(row["name"]),
                student_ids=[normalize_id(sid) for sid in row.get("student_ids", [])],
                phone=row["phone"],
                email=row["email"],
            )

        coaches: dict[str, CoachRecord] = {}
        for row in self._read_json("coaches.json"):
            cid = normalize_id(row["coach_id"])
            coaches[cid] = CoachRecord(
                coach_id=cid,
                name=normalize_display_name(row["name"]),
                email=row["email"],
                student_ids=[normalize_id(sid) for sid in row.get("student_ids", [])],
            )

        roadmaps: dict[str, RoadmapRecord] = {}
        for row in self._read_json("roadmaps.json"):
            sid = normalize_id(row["student_id"])
            goals = [
                GoalRecord(
                    goal_id=g["goal_id"],
                    title=g["title"],
                    milestones=[
                        MilestoneRecord(
                            milestone_id=m["milestone_id"],
                            title=m["title"],
                            status=m["status"],
                            due_date=parse_mixed_date(m["due_date"]),
                        )
                        for m in g.get("milestones", [])
                    ],
                )
                for g in row.get("goals", [])
            ]
            roadmaps[sid] = RoadmapRecord(
                student_id=sid,
                updated_at=parse_mixed_date(row["updated_at"]),
                goals=goals,
            )

        sessions: dict[str, SessionRecord] = {}
        session_order: list[str] = []
        duplicate_session_ids: list[str] = []
        for row in self._read_json("sessions.json"):
            sess_id = normalize_id(row["session_id"])
            if sess_id in sessions:
                # Deduplicate repeated session rows (e.g. S057) while keeping the first record.
                duplicate_session_ids.append(sess_id)
                continue
            summary_raw = row.get("summary_for_family")
            summary_clean = summary_raw if summary_raw else None
            sessions[sess_id] = SessionRecord(
                session_id=sess_id,
                student_id=normalize_id(row["student_id"]),
                mentor_id=normalize_id(row["mentor_id"]),
                mentor_name=normalize_display_name(row["mentor_name"]),
                type=row["type"],
                start=parse_ist_datetime(row["start"]),
                duration_min=int(row["duration_min"]),
                status=row["status"].strip().lower(),
                internal_note=row.get("internal_note"),
                summary_for_family=summary_clean,
            )
            session_order.append(sess_id)

        progress_logs: list[ProgressLogRecord] = []
        for row in self._read_json("progress_logs.json"):
            progress_logs.append(
                ProgressLogRecord(
                    log_id=normalize_id(row["log_id"]),
                    student_id=normalize_id(row["student_id"]),
                    date=parse_mixed_date(row["date"]),
                    text=row["text"],
                    logged_by=normalize_id(row["logged_by"]),
                )
            )

        faqs: list[FaqRecord] = []
        for row in self._read_json("faqs.json"):
            faqs.append(
                FaqRecord(
                    faq_id=normalize_id(row["faq_id"]),
                    question=row["question"],
                    answer=row["answer"],
                    category=row["category"].strip().lower(),
                    updated_at=parse_mixed_date(row["updated_at"]),
                    audience=row["audience"].strip().lower(),
                )
            )

        return DatasetBaseline(
            meta=meta,
            students=students,
            parents=parents,
            coaches=coaches,
            roadmaps=roadmaps,
            sessions=sessions,
            session_order=tuple(session_order),
            duplicate_session_ids=tuple(duplicate_session_ids),
            progress_logs=tuple(progress_logs),
            faqs=tuple(faqs),
        )

    def _build_runtime_state(self) -> RuntimeState:
        b = self._baseline
        return RuntimeState(
            meta=b.meta,
            students={k: copy.deepcopy(v) for k, v in b.students.items()},
            parents={k: copy.deepcopy(v) for k, v in b.parents.items()},
            coaches={k: copy.deepcopy(v) for k, v in b.coaches.items()},
            roadmaps={k: copy.deepcopy(v) for k, v in b.roadmaps.items()},
            sessions={k: copy.deepcopy(v) for k, v in b.sessions.items()},
            session_order=list(b.session_order),
            progress_logs=[copy.deepcopy(x) for x in b.progress_logs],
            faqs=[copy.deepcopy(x) for x in b.faqs],
        )


# --- Public projection helpers (strip private and internal-only fields) ---


def to_public_student(record: StudentRecord) -> dict[str, Any]:
    """Project a StudentRecord to public fields only (no phone, parent_ids, joined_on)."""
    return PublicStudent(
        student_id=record.student_id,
        name=record.name,
        grade=record.grade,
        coach_id=record.coach_id,
        status=record.status,
    ).model_dump()


def to_public_session(record: SessionRecord) -> dict[str, Any]:
    """Project a SessionRecord to public fields only (no internal_note or mentor_id)."""
    return PublicSession(
        session_id=record.session_id,
        student_id=record.student_id,
        type=record.type,
        mentor_name=record.mentor_name,
        start=format_ist_datetime(record.start),
        duration_min=record.duration_min,
        status=record.status,
        summary=record.summary_for_family if record.summary_for_family else None,
    ).model_dump()


def to_public_progress(record: ProgressLogRecord) -> dict[str, Any]:
    """Project a ProgressLogRecord to public fields only (no logged_by)."""
    return PublicProgressEntry(
        log_id=record.log_id,
        student_id=record.student_id,
        date=record.date.isoformat(),
        text=record.text,
    ).model_dump()


def to_public_faq(record: FaqRecord) -> dict[str, Any]:
    """Project a FaqRecord to public fields only (no category or audience)."""
    return PublicFaq(
        faq_id=record.faq_id,
        question=record.question,
        answer=record.answer,
        updated_at=record.updated_at.isoformat(),
    ).model_dump()


def to_public_roadmap(record: RoadmapRecord) -> dict[str, Any]:
    """Project a RoadmapRecord to the exact response structure expected by get_roadmap."""
    return {
        "student_id": record.student_id,
        "updated_at": record.updated_at.isoformat(),
        "goals": [
            {
                "goal_id": goal.goal_id,
                "title": goal.title,
                "milestones": [
                    {
                        "milestone_id": m.milestone_id,
                        "title": m.title,
                        "status": m.status,
                        "due_date": m.due_date.isoformat(),
                    }
                    for m in goal.milestones
                ],
            }
            for goal in record.goals
        ],
    }
