"""Machine-readable tool definitions and JSON schemas for GET /tools."""

from __future__ import annotations

from typing import Any

from app.models import (
    EscalateToCoachArgs,
    GetProgressArgs,
    GetRoadmapArgs,
    ListSessionsArgs,
    ListStudentsArgs,
    LogFeedbackArgs,
    RescheduleSessionArgs,
    SearchFaqsArgs,
)

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "list_students",
        "description": (
            "List students the caller is authorized to view or act for. "
            "Arguments: optional `name` (non-empty string, case-insensitive partial match with trimmed whitespace). "
            "Roles & authorization: `teen` sees only themselves; `parent` sees only their linked children; `coach` sees only their assigned students. "
            "Does not return private fields such as `phone`, `parent_ids`, or `joined_on`. "
            "Clarification rule: if `name` matches multiple students (for example, two students sharing a first name), ask the user to clarify which `student_id` or full name they mean before calling student-specific tools; if zero match, report that no authorized student matched instead of guessing."
        ),
        "parameters": ListStudentsArgs.model_json_schema(by_alias=True),
    },
    {
        "name": "get_roadmap",
        "description": (
            "Retrieve a student's personal goals and milestones with statuses (`done`, `in_progress`, `not_started`) and `due_date`. "
            "Arguments: required `student_id` (string, e.g. 'ST001'). "
            "Roles & authorization: `teen` (self only), `parent` (linked children only), `coach` (assigned students only); unauthorized access returns `forbidden`, unknown IDs return `not_found`. "
            "Business rules: newly onboarded students (such as `ST015`) may not have a roadmap yet, returning `not_found`. "
            "Does not return contact details or progress log entries. "
            "Clarification rule: if the caller is a parent with multiple children or a coach with multiple students and no `student_id` was provided, call `list_students` first and ask the user to confirm the student."
        ),
        "parameters": GetRoadmapArgs.model_json_schema(by_alias=True),
    },
    {
        "name": "list_sessions",
        "description": (
            "List mentor sessions for a student, sorted earliest-first by start time in `Asia/Kolkata` (+05:30). "
            "Arguments: required `student_id` (string); optional `status` ('upcoming', 'past', or omit for all sessions). "
            "Roles & authorization: `teen` (self only), `parent` (linked children only), `coach` (assigned students only). "
            "Business rules: `upcoming` vs `past` is evaluated against the authoritative application clock (`meta.now`), not just the raw status string, so stale past-due scheduled sessions appear in `past` and cancelled future sessions are excluded from `upcoming` and `past` (shown only when `status` is omitted). "
            "Does not return `internal_note` or `mentor_id`; `summary` is `null` when unavailable. "
            "Clarification rule: if the student has multiple upcoming sessions and the user asks to move 'my session', list sessions and ask which `session_id` or date they mean."
        ),
        "parameters": ListSessionsArgs.model_json_schema(by_alias=True),
    },
    {
        "name": "get_progress",
        "description": (
            "Retrieve dated progress log entries for a student, sorted earliest-first. "
            "Arguments: required `student_id` (string); optional `from` and `to` (inclusive `YYYY-MM-DD` date strings, with `from` <= `to`). "
            "Roles & authorization: `teen` (self only), `parent` (linked children only), `coach` (assigned students only). "
            "Business rules: returns an empty `entries` list if the student has no logs in range (e.g. `ST015`). Progress logs are returned verbatim as recorded and are not auto-reconciled with roadmap milestone statuses. "
            "Does not return `logged_by` or private student/coach contact info. "
            "Clarification rule: ask the user if date bounds are ambiguous (for example 'last month' without confirmation) or if `student_id` is unknown."
        ),
        "parameters": GetProgressArgs.model_json_schema(by_alias=True),
    },
    {
        "name": "search_faqs",
        "description": (
            "Search Alcovia programme FAQs for authoritative policy and general programme answers. "
            "Arguments: required `query` (non-empty natural-language string). "
            "Roles & authorization: `teen` and `parent` receive only `audience='all'` FAQs; `coach` receives both `all` and `internal` FAQs (such as coach discount authority and escalation SLA). "
            "Business rules: when older and newer FAQs conflict on the same topic, only the most recently updated authoritative entry is returned. Returns an empty `results` list if no FAQ matches rather than guessing. "
            "Does not return internal metadata fields `category` or `audience`. "
            "Clarification rule: if `results` is empty or the query is too vague, inform the user that no FAQ covers the question or ask them to narrow it."
        ),
        "parameters": SearchFaqsArgs.model_json_schema(by_alias=True),
    },
    {
        "name": "reschedule_session",
        "description": (
            "Move an upcoming scheduled session to a new date and time and record the action in `actions_log.jsonl`. "
            "Arguments: required `session_id` (string, e.g. 'S005') and `new_datetime` (ISO-8601 datetime with time and timezone offset, e.g. '2026-12-28T17:30:00+05:30'). "
            "Roles & authorization: `teen` (own sessions), `parent` (linked children's sessions), `coach` (assigned students' sessions). "
            "Business rules: refuses `paused` students (`ST013`), `completed`/`cancelled` sessions (`S009`), sessions already in the past (`S006`), sessions starting within 12 hours of `meta.now` (`S007`), `new_datetime` within 12 hours of `meta.now`, dates inside the winter break (`2026-12-30` to `2027-01-03` IST inclusive), more than 3 reschedules per student in `meta.now`'s `Asia/Kolkata` calendar month (`2026-12`), or overlaps with another session for the student or mentor. "
            "Does not return `internal_note` or `mentor_id`, and sends no external notifications. "
            "Clarification rule: if the user gives only a date without a time or does not specify which session when multiple upcoming sessions exist, ask for clarification instead of guessing a time."
        ),
        "parameters": RescheduleSessionArgs.model_json_schema(by_alias=True),
    },
    {
        "name": "escalate_to_coach",
        "description": (
            "Create an escalation task assigned to the student's guidance coach and record it in `actions_log.jsonl`. "
            "Arguments: required `student_id` (string), `reason` (non-empty string, e.g. 'mentor_change'), and `summary` (non-empty string explaining the request/context). "
            "Roles & authorization: `teen` (self only), `parent` (linked children only), `coach` (assigned students only). `coach_id` is resolved automatically from the student's record. "
            "Business rules: records the task in runtime state and `actions_log.jsonl`; sends no external email/WhatsApp messages. "
            "Does not return private parent or coach contact fields. "
            "Clarification rule: if the user's reason or details for the escalation are missing, ask them to explain before creating the task."
        ),
        "parameters": EscalateToCoachArgs.model_json_schema(by_alias=True),
    },
    {
        "name": "log_feedback",
        "description": (
            "Record feedback or a complaint about the programme for a student and append it to `actions_log.jsonl`. "
            "Arguments: required `student_id` (string) and `text` (non-empty string). "
            "Roles & authorization: `teen` (self only), `parent` (linked children only), `coach` (assigned students only). "
            "Business rules: stores the feedback in runtime state and `actions_log.jsonl`; sends no external messages. "
            "Does not return private contact fields or internal logs. "
            "Clarification rule: if the feedback text is empty or the target student is unclear for a multi-child parent or coach, ask for clarification."
        ),
        "parameters": LogFeedbackArgs.model_json_schema(by_alias=True),
    },
]


def get_tool_definitions() -> list[dict[str, Any]]:
    """Return tool descriptions and JSON schemas for model discovery."""
    return TOOL_DEFINITIONS
