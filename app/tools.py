"""Implementations and centralized dispatch for the eight Alcovia assistant tools."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ValidationError

from app.auth import (
    CallerContext,
    ToolAuthError,
    authorize_caller,
    authorize_session_access,
    authorize_student_access,
    filter_visible_faqs,
    get_authorized_student_ids,
)
from app.models import (
    EscalateToCoachArgs,
    FaqRecord,
    GetProgressArgs,
    GetRoadmapArgs,
    ListSessionsArgs,
    ListStudentsArgs,
    LogFeedbackArgs,
    RescheduleSessionArgs,
    SearchFaqsArgs,
    error_response,
    ok_response,
)
from app.store import (
    IST,
    DataStore,
    format_ist_datetime,
    normalize_match_name,
    to_public_faq,
    to_public_progress,
    to_public_roadmap,
    to_public_session,
    to_public_student,
)

WINTER_BREAK_START = date(2026, 12, 30)
WINTER_BREAK_END = date(2027, 1, 3)
RESCHEDULE_NOTICE_HOURS = 12
MAX_RESCHEDULES_PER_MONTH = 3

FAQ_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "at",
        "be",
        "can",
        "do",
        "does",
        "for",
        "from",
        "get",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "my",
        "of",
        "on",
        "or",
        "the",
        "there",
        "to",
        "what",
        "when",
        "where",
        "who",
        "with",
        "you",
    }
)

FAQ_SYNONYMS: dict[str, str] = {
    "rescheduling": "reschedule",
    "rescheduled": "reschedule",
    "reschedules": "reschedule",
    "move": "reschedule",
    "postpone": "reschedule",
    "sessions": "session",
    "workshops": "workshop",
    "payments": "payment",
    "pay": "payment",
    "refunds": "refund",
    "holidays": "break",
    "holiday": "break",
    "vacation": "break",
    "duration": "long",
    "minutes": "minute",
    "siblings": "sibling",
    "brother": "sibling",
    "sister": "sibling",
    "paused": "pause",
    "freeze": "pause",
    "escalations": "escalation",
    "discounts": "discount",
    "universities": "university",
    "college": "university",
    "colleges": "university",
    "certificates": "certificate",
    "reports": "report",
    "coaches": "coach",
    "mentors": "mentor",
    "parents": "parent",
    "students": "student",
    "hours": "hour",
    "days": "day",
    "fees": "fee",
    "program": "programme",
    "misses": "miss",
    "missed": "miss",
    "exams": "exam",
    "applications": "application",
    "installments": "instalment",
    "instalments": "instalment",
    "tracked": "track",
    "tracking": "track",
}


class ToolExecutionError(Exception):
    """Domain validation or business rule refusal mapped to a standard error envelope."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _parse_args(model_cls: type[BaseModel], raw_args: dict[str, Any]) -> Any:
    """Validate raw tool arguments using the tool's strict Pydantic schema."""
    try:
        return model_cls.model_validate(raw_args)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in err['loc']) or 'args'}: {err['msg']}"
            for err in exc.errors()
        )
        raise ToolExecutionError("invalid_request", f"Invalid arguments: {details}") from exc


def _parse_iso_date_strict(value: str, field_name: str) -> date:
    """Parse a strict YYYY-MM-DD date argument."""
    cleaned = value.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        raise ToolExecutionError(
            "invalid_request",
            f"'{field_name}' must be a valid YYYY-MM-DD date.",
        )
    try:
        return date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ToolExecutionError(
            "invalid_request",
            f"'{field_name}' is not a valid calendar date: {value!r}.",
        ) from exc


def _parse_reschedule_datetime(value: str) -> datetime:
    """Parse a full ISO-8601 datetime string (requiring a time component) in Asia/Kolkata."""
    cleaned = value.strip()
    if not cleaned or ("T" not in cleaned.upper() and " " not in cleaned):
        raise ToolExecutionError(
            "invalid_request",
            "new_datetime must be a full ISO-8601 datetime including time (e.g. 2026-12-28T17:30:00+05:30).",
        )
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ToolExecutionError(
            "invalid_request",
            f"new_datetime is not a valid ISO-8601 datetime: {value!r}.",
        ) from exc
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _tokenize_faq_text(text: str) -> list[str]:
    """Extract normalized non-stopword tokens for deterministic FAQ matching."""
    raw_tokens = re.findall(r"[a-z0-9]+", text.lower())
    normalized: list[str] = []
    for token in raw_tokens:
        if token in FAQ_STOPWORDS:
            continue
        mapped = FAQ_SYNONYMS.get(token, token)
        if mapped not in FAQ_STOPWORDS:
            normalized.append(mapped)
    return normalized


def _deduplicate_authoritative_faqs(faqs: list[FaqRecord]) -> list[FaqRecord]:
    """Keep only the newest entry when multiple FAQs share the same question."""
    latest_by_question: dict[str, FaqRecord] = {}
    for faq in faqs:
        key = " ".join(faq.question.strip().lower().split())
        existing = latest_by_question.get(key)
        if existing is None or (faq.updated_at, faq.faq_id) > (
            existing.updated_at,
            existing.faq_id,
        ):
            latest_by_question[key] = faq
    return list(latest_by_question.values())


# --- Eight tool implementations ---


def _handle_list_students(
    store: DataStore, caller: CallerContext, raw_args: dict[str, Any]
) -> dict[str, Any]:
    args: ListStudentsArgs = _parse_args(ListStudentsArgs, raw_args)
    name_filter: str | None = None
    if args.name is not None:
        name_filter = normalize_match_name(args.name)
        if not name_filter:
            raise ToolExecutionError("invalid_request", "name filter must not be blank.")

    student_ids = sorted(get_authorized_student_ids(store, caller))
    results: list[dict[str, Any]] = []
    for sid in student_ids:
        student = store.state.students[sid]
        if name_filter is not None and name_filter not in normalize_match_name(student.name):
            continue
        results.append(to_public_student(student))
    return ok_response({"students": results})


def _handle_get_roadmap(
    store: DataStore, caller: CallerContext, raw_args: dict[str, Any]
) -> dict[str, Any]:
    args: GetRoadmapArgs = _parse_args(GetRoadmapArgs, raw_args)
    student = authorize_student_access(store, caller, args.student_id)
    roadmap = store.state.roadmaps.get(student.student_id)
    if roadmap is None:
        raise ToolExecutionError(
            "not_found",
            f"No roadmap found for student {student.student_id}.",
        )
    return ok_response(to_public_roadmap(roadmap))


def _handle_list_sessions(
    store: DataStore, caller: CallerContext, raw_args: dict[str, Any]
) -> dict[str, Any]:
    args: ListSessionsArgs = _parse_args(ListSessionsArgs, raw_args)
    student = authorize_student_access(store, caller, args.student_id)
    now = store.now

    matched = []
    for session in store.state.sessions.values():
        if session.student_id != student.student_id:
            continue
        if args.status == "upcoming":
            if not (session.start >= now and session.status == "scheduled"):
                continue
        elif args.status == "past":
            if session.status == "cancelled" or not (
                session.start < now or session.status == "completed"
            ):
                continue
        matched.append(session)

    matched.sort(key=lambda s: (s.start, s.session_id))
    return ok_response({"sessions": [to_public_session(s) for s in matched]})


def _handle_get_progress(
    store: DataStore, caller: CallerContext, raw_args: dict[str, Any]
) -> dict[str, Any]:
    args: GetProgressArgs = _parse_args(GetProgressArgs, raw_args)
    student = authorize_student_access(store, caller, args.student_id)

    from_dt = _parse_iso_date_strict(args.from_date, "from") if args.from_date is not None else None
    to_dt = _parse_iso_date_strict(args.to_date, "to") if args.to_date is not None else None
    if from_dt is not None and to_dt is not None and from_dt > to_dt:
        raise ToolExecutionError(
            "invalid_request",
            "'from' date must not be after 'to' date.",
        )

    entries = [
        log
        for log in store.state.progress_logs
        if log.student_id == student.student_id
        and (from_dt is None or log.date >= from_dt)
        and (to_dt is None or log.date <= to_dt)
    ]
    entries.sort(key=lambda entry: (entry.date, entry.log_id))
    return ok_response({"entries": [to_public_progress(entry) for entry in entries]})


def _handle_search_faqs(
    store: DataStore, caller: CallerContext, raw_args: dict[str, Any]
) -> dict[str, Any]:
    args: SearchFaqsArgs = _parse_args(SearchFaqsArgs, raw_args)
    query_clean = " ".join(args.query.strip().lower().split())
    if not query_clean:
        raise ToolExecutionError("invalid_request", "query must not be empty.")

    query_tokens = _tokenize_faq_text(query_clean)
    if not query_tokens:
        return ok_response({"results": []})

    visible_faqs = filter_visible_faqs(caller, store.state.faqs)
    authoritative_faqs = _deduplicate_authoritative_faqs(visible_faqs)

    scored: list[tuple[float, date, str, FaqRecord]] = []
    query_token_set = set(query_tokens)

    for faq in authoritative_faqs:
        q_clean = " ".join(faq.question.strip().lower().split())
        a_clean = " ".join(faq.answer.strip().lower().split())
        q_tokens = set(_tokenize_faq_text(q_clean))
        a_tokens = set(_tokenize_faq_text(a_clean))

        q_overlap = len(query_token_set & q_tokens)
        a_overlap = len(query_token_set & a_tokens)
        combined_overlap = len(query_token_set & (q_tokens | a_tokens))

        if combined_overlap == 0 and query_clean not in q_clean and query_clean not in a_clean:
            continue

        score = 0.0
        if query_clean in q_clean:
            score += 20.0
        elif query_clean in a_clean:
            score += 10.0

        score += q_overlap * 4.0
        score += a_overlap * 1.5
        if q_tokens:
            score += (q_overlap / len(q_tokens)) * 3.0
        score += (combined_overlap / len(query_token_set)) * 3.0

        scored.append((score, faq.updated_at, faq.faq_id, faq))

    scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return ok_response({"results": [to_public_faq(item[3]) for item in scored]})


def _handle_reschedule_session(
    store: DataStore, caller: CallerContext, raw_args: dict[str, Any]
) -> dict[str, Any]:
    args: RescheduleSessionArgs = _parse_args(RescheduleSessionArgs, raw_args)

    with store.lock:
        session = authorize_session_access(store, caller, args.session_id)
        new_dt = _parse_reschedule_datetime(args.new_datetime)
        student = store.state.students[session.student_id]
        now = store.now

        if student.status == "paused":
            raise ToolExecutionError(
                "invalid_request",
                f"Cannot reschedule sessions for paused student {student.student_id}.",
            )
        if session.status != "scheduled":
            raise ToolExecutionError(
                "invalid_request",
                f"Cannot reschedule session {session.session_id} with status {session.status!r}.",
            )
        if session.start < now:
            raise ToolExecutionError(
                "invalid_request",
                f"Cannot reschedule session {session.session_id} because its scheduled time is already in the past.",
            )
        if session.start - now < timedelta(hours=RESCHEDULE_NOTICE_HOURS):
            raise ToolExecutionError(
                "invalid_request",
                f"Session {session.session_id} starts in less than {RESCHEDULE_NOTICE_HOURS} hours and cannot be rescheduled.",
            )
        if new_dt - now < timedelta(hours=RESCHEDULE_NOTICE_HOURS):
            raise ToolExecutionError(
                "invalid_request",
                f"new_datetime must be at least {RESCHEDULE_NOTICE_HOURS} hours in the future.",
            )

        new_date = new_dt.astimezone(IST).date()
        if WINTER_BREAK_START <= new_date <= WINTER_BREAK_END:
            raise ToolExecutionError(
                "invalid_request",
                "Cannot reschedule sessions during the winter break (2026-12-30 to 2027-01-03).",
            )

        # Monthly reschedule limit is tracked per student per Asia/Kolkata calendar month
        # of meta.now (e.g. "2026-12"), never the host machine clock.
        month_key = now.astimezone(IST).strftime("%Y-%m")
        count_key = (student.student_id, month_key)
        used_reschedules = store.state.reschedule_counts.get(count_key, 0)
        if used_reschedules >= MAX_RESCHEDULES_PER_MONTH:
            raise ToolExecutionError(
                "invalid_request",
                f"Student {student.student_id} has reached the limit of {MAX_RESCHEDULES_PER_MONTH} reschedules this month.",
            )

        new_end = new_dt + timedelta(minutes=session.duration_min)
        for other in store.state.sessions.values():
            if other.session_id == session.session_id or other.status == "cancelled":
                continue
            other_end = other.start + timedelta(minutes=other.duration_min)
            overlaps = new_dt < other_end and other.start < new_end
            if not overlaps:
                continue
            if other.student_id == session.student_id:
                raise ToolExecutionError(
                    "invalid_request",
                    f"Requested time conflicts with another session ({other.session_id}) for student {session.student_id}.",
                )
            if other.mentor_id == session.mentor_id:
                raise ToolExecutionError(
                    "invalid_request",
                    f"Requested time conflicts with another session ({other.session_id}) for mentor {session.mentor_name}.",
                )

        previous_start = session.start
        session.start = new_dt
        store.state.reschedule_counts[count_key] = used_reschedules + 1

        result_data = {"session": to_public_session(session)}
        store.append_action_log(
            {
                "timestamp": format_ist_datetime(now),
                "tool": "reschedule_session",
                "caller_id": caller.caller_id,
                "role": caller.role,
                "args": {
                    "session_id": session.session_id,
                    "new_datetime": format_ist_datetime(new_dt),
                },
                "previous_start": format_ist_datetime(previous_start),
                "result": result_data,
            }
        )
        return ok_response(result_data)


def _handle_escalate_to_coach(
    store: DataStore, caller: CallerContext, raw_args: dict[str, Any]
) -> dict[str, Any]:
    args: EscalateToCoachArgs = _parse_args(EscalateToCoachArgs, raw_args)
    reason_clean = args.reason.strip()
    summary_clean = args.summary.strip()
    if not reason_clean:
        raise ToolExecutionError("invalid_request", "reason must not be blank.")
    if not summary_clean:
        raise ToolExecutionError("invalid_request", "summary must not be blank.")

    with store.lock:
        student = authorize_student_access(store, caller, args.student_id)
        store.state.task_counter += 1
        task_id = f"T-{store.state.task_counter:04d}"

        public_task = {
            "task_id": task_id,
            "student_id": student.student_id,
            "coach_id": student.coach_id,
            "reason": reason_clean,
        }
        store.state.tasks.append(
            {
                **public_task,
                "summary": summary_clean,
                "created_by": caller.caller_id,
                "created_by_role": caller.role,
                "created_at": format_ist_datetime(store.now),
            }
        )
        result_data = {"task": public_task}
        store.append_action_log(
            {
                "timestamp": format_ist_datetime(store.now),
                "tool": "escalate_to_coach",
                "caller_id": caller.caller_id,
                "role": caller.role,
                "args": {
                    "student_id": student.student_id,
                    "reason": reason_clean,
                    "summary": summary_clean,
                },
                "result": result_data,
            }
        )
        return ok_response(result_data)


def _handle_log_feedback(
    store: DataStore, caller: CallerContext, raw_args: dict[str, Any]
) -> dict[str, Any]:
    args: LogFeedbackArgs = _parse_args(LogFeedbackArgs, raw_args)
    text_clean = args.text.strip()
    if not text_clean:
        raise ToolExecutionError("invalid_request", "text must not be blank.")

    with store.lock:
        student = authorize_student_access(store, caller, args.student_id)
        store.state.feedback_counter += 1
        feedback_id = f"FB-{store.state.feedback_counter:04d}"

        public_feedback = {
            "feedback_id": feedback_id,
            "student_id": student.student_id,
        }
        store.state.feedbacks.append(
            {
                **public_feedback,
                "text": text_clean,
                "created_by": caller.caller_id,
                "created_by_role": caller.role,
                "created_at": format_ist_datetime(store.now),
            }
        )
        result_data = {"feedback": public_feedback}
        store.append_action_log(
            {
                "timestamp": format_ist_datetime(store.now),
                "tool": "log_feedback",
                "caller_id": caller.caller_id,
                "role": caller.role,
                "args": {
                    "student_id": student.student_id,
                    "text": text_clean,
                },
                "result": result_data,
            }
        )
        return ok_response(result_data)


ToolHandler = Callable[[DataStore, CallerContext, dict[str, Any]], dict[str, Any]]

TOOL_HANDLERS: dict[str, ToolHandler] = {
    "list_students": _handle_list_students,
    "get_roadmap": _handle_get_roadmap,
    "list_sessions": _handle_list_sessions,
    "get_progress": _handle_get_progress,
    "search_faqs": _handle_search_faqs,
    "reschedule_session": _handle_reschedule_session,
    "escalate_to_coach": _handle_escalate_to_coach,
    "log_feedback": _handle_log_feedback,
}


def dispatch_tool(
    store: DataStore,
    tool_name: str,
    caller_id: Any,
    role: Any,
    args: Any,
) -> dict[str, Any]:
    """Authenticate caller, validate tool name & args, and execute the tool."""
    if not isinstance(args, dict):
        return error_response("invalid_request", "args must be a JSON object.")

    try:
        caller = authorize_caller(store, caller_id=caller_id, role=role)
    except ToolAuthError as exc:
        return error_response(exc.code, exc.message)

    handler = TOOL_HANDLERS.get(tool_name)
    if handler is None:
        return error_response(
            "invalid_request",
            f"Unknown tool {tool_name!r}. Call GET /tools to see supported tools.",
        )

    try:
        return handler(store, caller, args)
    except (ToolAuthError, ToolExecutionError) as exc:
        return error_response(exc.code, exc.message)  # type: ignore[arg-type]
