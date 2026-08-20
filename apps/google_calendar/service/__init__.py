"""Google Calendar service layer.

Business logic only: permissions, validation, recurrence expansion, free/busy
and effect recording. It knows nothing about MCP envelopes or JSON-RPC — that
is ``../server.py``'s job — and nothing about SQL beyond the state schema.
"""

from __future__ import annotations

from typing import Any, Callable

from . import reads, writes
from .access import Ctx
from .errors import (
    CalendarError,
    FailedPrecondition,
    InvalidArgument,
    NotFound,
    PermissionDenied,
)

#: tool name -> implementation. Keys must match ``../schema.py`` exactly.
OPERATIONS: dict[str, Callable[..., dict[str, Any]]] = {
    "list_events": reads.list_events,
    "get_event": reads.get_event,
    "list_calendars": reads.list_calendars,
    "suggest_time": reads.suggest_time,
    "create_event": writes.create_event,
    "update_event": writes.update_event,
    "delete_event": writes.delete_event,
    "respond_to_event": writes.respond_to_event,
    "search_events": reads.search_events,
}

#: Tools that may modify the world; used to decide when to commit.
MUTATING = frozenset(
    {"create_event", "update_event", "delete_event", "respond_to_event"}
)

__all__ = [
    "Ctx",
    "OPERATIONS",
    "MUTATING",
    "CalendarError",
    "InvalidArgument",
    "NotFound",
    "PermissionDenied",
    "FailedPrecondition",
]
