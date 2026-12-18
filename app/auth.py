"""Centralized caller authentication, role-based authorization, and FAQ visibility rules."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.models import ErrorCode, FaqRecord, Role, SessionRecord, StudentRecord
from app.store import DataStore, normalize_id

VALID_ROLES: frozenset[str] = frozenset({"teen", "parent", "coach"})


@dataclass(frozen=True)
class CallerContext:
    """Verified caller identity and role."""

    caller_id: str
    role: Role


class ToolAuthError(Exception):
    """Domain authorization or validation error surfaced as an HTTP tool error."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.message = message


def authorize_caller(store: DataStore, caller_id: Any, role: Any) -> CallerContext:
    """Validate identity fields and verify caller_id exists for the claimed role.

    Rules:
    - Missing or malformed caller_id/role -> invalid_request
    - Unknown role (including 'mentor') -> invalid_request
    - Valid role with unknown caller_id -> forbidden
    """
    if not isinstance(role, str) or not role.strip():
        raise ToolAuthError("invalid_request", "role must be a non-empty string.")
    if role not in VALID_ROLES:
        raise ToolAuthError(
            "invalid_request",
            f"Unsupported role {role!r}. Expected one of: teen, parent, coach.",
        )

    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolAuthError("invalid_request", "caller_id must be a non-empty string.")

    cid = normalize_id(caller_id)

    if role == "teen" and cid not in store.state.students:
        raise ToolAuthError("forbidden", f"Unknown teen caller {cid!r}.")
    if role == "parent" and cid not in store.state.parents:
        raise ToolAuthError("forbidden", f"Unknown parent caller {cid!r}.")
    if role == "coach" and cid not in store.state.coaches:
        raise ToolAuthError("forbidden", f"Unknown coach caller {cid!r}.")

    return CallerContext(caller_id=cid, role=role)  # type: ignore[arg-type]


# Backward-compatible alias for Phase 2 imports
authenticate_caller = authorize_caller


def get_authorized_student_ids(store: DataStore, caller: CallerContext) -> list[str]:
    """Return the ordered list of student_ids that the verified caller may access."""
    students = store.state.students
    if caller.role == "teen":
        return [caller.caller_id] if caller.caller_id in students else []
    if caller.role == "parent":
        parent = store.state.parents[caller.caller_id]
        return [sid for sid in parent.student_ids if sid in students]
    if caller.role == "coach":
        coach = store.state.coaches[caller.caller_id]
        return [sid for sid in coach.student_ids if sid in students]
    return []


def can_access_student(store: DataStore, caller: CallerContext, student_id: str) -> bool:
    """Return True iff the caller is authorized to view/act on student_id."""
    sid = normalize_id(student_id)
    return sid in set(get_authorized_student_ids(store, caller))


def authorize_student_access(
    store: DataStore,
    caller: CallerContext,
    student_id: Any,
) -> StudentRecord:
    """Validate student_id, check existence (not_found), then check permission (forbidden)."""
    if not isinstance(student_id, str) or not student_id.strip():
        raise ToolAuthError("invalid_request", "student_id must be a non-empty string.")

    sid = normalize_id(student_id)
    student = store.state.students.get(sid)
    if student is None:
        raise ToolAuthError("not_found", f"Student {sid!r} was not found.")

    if not can_access_student(store, caller, sid):
        raise ToolAuthError(
            "forbidden",
            f"Caller {caller.caller_id} ({caller.role}) is not authorized to access student {sid}.",
        )

    return student


def authorize_session_access(
    store: DataStore,
    caller: CallerContext,
    session_id: Any,
) -> SessionRecord:
    """Validate session_id, check existence (not_found), then enforce student-level auth."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ToolAuthError("invalid_request", "session_id must be a non-empty string.")

    sess_id = normalize_id(session_id)
    session = store.state.sessions.get(sess_id)
    if session is None:
        raise ToolAuthError("not_found", f"Session {sess_id!r} was not found.")

    # Enforce student ownership/linking before allowing access to the session.
    authorize_student_access(store, caller, session.student_id)
    return session


def can_view_faq(caller: CallerContext, faq: FaqRecord) -> bool:
    """Only coaches may view internal FAQs; teens and parents see audience='all' only."""
    if caller.role == "coach":
        return faq.audience in {"all", "internal"}
    return faq.audience == "all"


def filter_visible_faqs(caller: CallerContext, faqs: Iterable[FaqRecord]) -> list[FaqRecord]:
    """Filter FAQ records to only those the caller's role is permitted to see."""
    return [faq for faq in faqs if can_view_faq(caller, faq)]
