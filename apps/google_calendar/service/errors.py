"""Error taxonomy for the Calendar mock.

Mirrors the Google API error surface an agent actually sees: a canonical status
plus a human-readable message. The adapter layer turns these into MCP
tool-level error results (``isError: true``), which is how the real MCP server
reports a rejected call — a JSON-RPC protocol error would mean the *call* was
malformed, not the *request*.
"""

from __future__ import annotations

from typing import Any


class CalendarError(Exception):
    """Base class: a request the world refused to perform."""

    status = "INTERNAL"
    http_status = 500

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {
            "code": self.http_status,
            "status": self.status,
            "message": self.message,
        }
        if self.details:
            error["details"] = self.details
        return {"error": error}


class InvalidArgument(CalendarError):
    status = "INVALID_ARGUMENT"
    http_status = 400


class NotFound(CalendarError):
    status = "NOT_FOUND"
    http_status = 404


class PermissionDenied(CalendarError):
    status = "PERMISSION_DENIED"
    http_status = 403


class FailedPrecondition(CalendarError):
    status = "FAILED_PRECONDITION"
    http_status = 400
