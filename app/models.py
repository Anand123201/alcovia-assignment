"""Pydantic models for normalized internal records, public projections, and API envelopes."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["teen", "parent", "coach"]
ErrorCode = Literal["forbidden", "not_found", "invalid_request", "needs_clarification"]


class MetaConfig(BaseModel):
    """Application clock and timezone configuration loaded from meta.json."""

    model_config = ConfigDict(frozen=True)

    now: datetime
    timezone: str
    note: str = ""


class StudentRecord(BaseModel):
    """Normalized internal student record (contains sensitive fields not for public output)."""

    student_id: str
    name: str
    grade: int
    coach_id: str
    parent_ids: list[str]
    status: str
    joined_on: date
    phone: str


class ParentRecord(BaseModel):
    """Normalized internal parent record (contains private contact details)."""

    parent_id: str
    name: str
    student_ids: list[str]
    phone: str
    email: str


class CoachRecord(BaseModel):
    """Normalized internal coach record."""

    coach_id: str
    name: str
    email: str
    student_ids: list[str]


class MilestoneRecord(BaseModel):
    """Single roadmap milestone."""

    milestone_id: str
    title: str
    status: str
    due_date: date


class GoalRecord(BaseModel):
    """Roadmap goal grouping multiple milestones."""

    goal_id: str
    title: str
    milestones: list[MilestoneRecord]


class RoadmapRecord(BaseModel):
    """Student roadmap containing goals and milestones."""

    student_id: str
    updated_at: date
    goals: list[GoalRecord]


class SessionRecord(BaseModel):
    """Normalized internal session record."""

    session_id: str
    student_id: str
    mentor_id: str
    mentor_name: str
    type: str
    start: datetime
    duration_min: int
    status: str
    internal_note: str | None = None
    summary_for_family: str | None = None


class ProgressLogRecord(BaseModel):
    """Normalized internal progress log entry."""

    log_id: str
    student_id: str
    date: date
    text: str
    logged_by: str


class FaqRecord(BaseModel):
    """Normalized internal FAQ entry."""

    faq_id: str
    question: str
    answer: str
    category: str
    updated_at: date
    audience: str


# --- Public output projections (strictly omit sensitive/internal-only fields) ---


class PublicStudent(BaseModel):
    """Student fields safe for list_students responses."""

    student_id: str
    name: str
    grade: int
    coach_id: str
    status: str


class PublicSession(BaseModel):
    """Session fields safe for list_sessions and reschedule_session responses."""

    session_id: str
    student_id: str
    type: str
    mentor_name: str
    start: str
    duration_min: int
    status: str
    summary: str | None = None


class PublicProgressEntry(BaseModel):
    """Progress log fields safe for get_progress responses."""

    log_id: str
    student_id: str
    date: str
    text: str


class PublicFaq(BaseModel):
    """FAQ fields safe for search_faqs responses."""

    faq_id: str
    question: str
    answer: str
    updated_at: str


# --- HTTP tool request and response envelopes ---


class ToolRequest(BaseModel):
    """Standard request envelope for POST /tools/<tool_name>."""

    caller_id: str
    role: str
    args: dict[str, Any] = Field(default_factory=dict)


class ToolError(BaseModel):
    """Standard error payload when ok=false."""

    code: ErrorCode
    message: str


def ok_response(data: dict[str, Any]) -> dict[str, Any]:
    """Build a standard success response matching ASSIGNMENT.md."""
    return {"ok": True, "data": data}


def error_response(code: ErrorCode, message: str) -> dict[str, Any]:
    """Build a standard error response matching ASSIGNMENT.md."""
    return {"ok": False, "error": {"code": code, "message": message}}


# --- Tool argument schemas (shared by validation and GET /tools JSON Schema) ---


class ListStudentsArgs(BaseModel):
    """Arguments for list_students."""

    model_config = ConfigDict(extra="forbid", strict=True)

    name: str | None = Field(
        default=None,
        description="Optional case-insensitive name filter (partial substring match).",
    )


class GetRoadmapArgs(BaseModel):
    """Arguments for get_roadmap."""

    model_config = ConfigDict(extra="forbid", strict=True)

    student_id: str = Field(
        ...,
        description="Student ID (e.g. 'ST001').",
    )


class ListSessionsArgs(BaseModel):
    """Arguments for list_sessions."""

    model_config = ConfigDict(extra="forbid", strict=True)

    student_id: str = Field(
        ...,
        description="Student ID (e.g. 'ST001').",
    )
    status: Literal["upcoming", "past"] | None = Field(
        default=None,
        description="Optional filter: 'upcoming', 'past', or omit for all sessions.",
    )


class GetProgressArgs(BaseModel):
    """Arguments for get_progress."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, strict=True)

    student_id: str = Field(
        ...,
        description="Student ID (e.g. 'ST012').",
    )
    from_date: str | None = Field(
        default=None,
        alias="from",
        description="Optional inclusive start date in YYYY-MM-DD format.",
    )
    to_date: str | None = Field(
        default=None,
        alias="to",
        description="Optional inclusive end date in YYYY-MM-DD format.",
    )


class SearchFaqsArgs(BaseModel):
    """Arguments for search_faqs."""

    model_config = ConfigDict(extra="forbid", strict=True)

    query: str = Field(
        ...,
        description="Natural-language search query about the Alcovia programme.",
    )


class RescheduleSessionArgs(BaseModel):
    """Arguments for reschedule_session."""

    model_config = ConfigDict(extra="forbid", strict=True)

    session_id: str = Field(
        ...,
        description="Session ID to reschedule (e.g. 'S005').",
    )
    new_datetime: str = Field(
        ...,
        description="New start date and time in ISO-8601 format with timezone (e.g. '2026-12-28T17:30:00+05:30').",
    )


class EscalateToCoachArgs(BaseModel):
    """Arguments for escalate_to_coach."""

    model_config = ConfigDict(extra="forbid", strict=True)

    student_id: str = Field(
        ...,
        description="Student ID (e.g. 'ST009').",
    )
    reason: str = Field(
        ...,
        description="Short escalation category or reason (e.g. 'mentor_change', 'schedule_conflict').",
    )
    summary: str = Field(
        ...,
        description="Clear summary of the issue and any relevant context for the coach.",
    )


class LogFeedbackArgs(BaseModel):
    """Arguments for log_feedback."""

    model_config = ConfigDict(extra="forbid", strict=True)

    student_id: str = Field(
        ...,
        description="Student ID (e.g. 'ST010').",
    )
    text: str = Field(
        ...,
        description="Feedback or complaint text to record.",
    )
