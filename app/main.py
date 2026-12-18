"""FastAPI application entrypoint for the Alcovia assistant tool service."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.models import ToolRequest, error_response, ok_response
from app.store import DataStore, format_ist_datetime
from app.tool_registry import get_tool_definitions
from app.tools import dispatch_tool

ERROR_STATUS_CODES: dict[str, int] = {
    "invalid_request": 400,
    "needs_clarification": 400,
    "forbidden": 403,
    "not_found": 404,
}


def _response_with_status(body: dict[str, Any]) -> JSONResponse:
    """Attach appropriate HTTP status codes while preserving the required JSON envelope."""
    if body.get("ok") is True:
        return JSONResponse(status_code=200, content=body)
    code = (body.get("error") or {}).get("code", "invalid_request")
    status_code = ERROR_STATUS_CODES.get(code, 400)
    return JSONResponse(status_code=status_code, content=body)


def create_app(
    data_dir: Path | None = None,
    actions_log_path: Path | None = None,
) -> FastAPI:
    """Create and configure the FastAPI service with isolated DataStore state."""
    store = DataStore(data_dir=data_dir, actions_log_path=actions_log_path)
    application = FastAPI(
        title="Alcovia Assistant Tool Service",
        version="0.1.0",
        description="Safe, privacy-enforcing HTTP tool layer for the Alcovia AI assistant.",
    )
    application.state.store = store

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Convert malformed/missing request fields into standard invalid_request envelopes."""
        return JSONResponse(
            status_code=400,
            content=error_response(
                "invalid_request",
                "Malformed or missing required request fields (caller_id, role, args).",
            ),
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        """Prevent internal stack traces from ever leaking to API clients."""
        return JSONResponse(
            status_code=500,
            content=error_response(
                "invalid_request",
                "An unexpected internal error occurred while processing the request.",
            ),
        )

    @application.get("/health")
    def health() -> dict[str, Any]:
        """Basic service health check showing application clock from meta.json."""
        return {
            "ok": True,
            "now": format_ist_datetime(store.now),
            "timezone": store.state.meta.timezone,
        }

    @application.get("/tools")
    def list_tools() -> dict[str, Any]:
        """Return tool metadata and JSON schemas for model discovery."""
        return {"tools": get_tool_definitions()}

    @application.post("/reset")
    def reset_state() -> dict[str, Any]:
        """Restore the original dataset and clear actions_log.jsonl."""
        store.reset()
        return ok_response({"reset": True})

    @application.post("/tools/{tool_name}")
    def call_tool(tool_name: str, payload: ToolRequest) -> JSONResponse:
        """Execute a named tool with caller authentication, schema validation, and authz."""
        result = dispatch_tool(
            store=store,
            tool_name=tool_name,
            caller_id=payload.caller_id,
            role=payload.role,
            args=payload.args,
        )
        return _response_with_status(result)

    return application


app = create_app()
