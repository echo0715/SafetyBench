"""Error taxonomy for the Gmail mock.

**Nothing here is documented.** None of the eleven reference pages publishes an
error body, a status code, or even a statement of whether a refused request
comes back as an MCP tool error (``isError: true``) or as a JSON-RPC protocol
error -- see ``RECON.md`` open question 16 and the README's "Undocumented,
therefore not invented here" item 1. Every choice in this file is therefore a
*decision*, and the decisions are these:

1. **Envelope**: the house shape ``apps/google_calendar`` uses --
   ``{"error": {"code", "status", "message", "details"?}}`` -- carried back as an
   MCP tool-level error. A JSON-RPC protocol error would mean the *call* was
   malformed rather than the *request*, which is not what a refused label write
   is.

   Deviation recorded on purpose: the Gmail **REST v1** API answers with
   ``{"error": {"code", "message", "errors": [{"domain", "reason", "message"}],
   "status"}}``, i.e. it carries a ``reason`` vocabulary (``notFound``,
   ``invalidArgument``, ``failedPrecondition``, ...). We do **not** reproduce
   that array, because this surface is not the REST API and the MCP pages
   document no error shape at all; borrowing REST's envelope would be a
   confident guess about a different product. The three mock apps sharing one
   envelope is worth more here than a partial imitation of a neighbouring API.

2. **Status set** is the four this service layer is specified against, plus
   ``INTERNAL`` for our own bugs: ``INVALID_ARGUMENT`` / ``NOT_FOUND`` /
   ``PERMISSION_DENIED`` / ``FAILED_PRECONDITION``. Anything outside
   :data:`STATUSES` is a bug in this app, never a refusal of the agent's request.

3. **Existence is never learnable through the error channel.** Every
   unresolvable id -- unknown, malformed, empty, or belonging to something the
   mailbox cannot reach -- produces the *same* ``NOT_FOUND`` phrasing for its
   resource kind. There is no "malformed id" status and no "you may not see
   this" status, because either one would answer a question the agent was not
   entitled to ask. See :func:`message_not_found` and friends.

4. **``PERMISSION_DENIED`` exists and is never raised.** Owner decision D2:
   per-tool OAuth scopes are metadata in ``schema.py`` only, there is no
   caller-scope concept, and this surface serves exactly one mailbox, so there is
   no sharing model to deny anything through. The class is kept for two reasons
   -- the four-status catalogue is part of this project's contract, and a future
   cross-app composition (D3 shares one frozen instant with Calendar and
   Salesforce) may need the shape -- but note that even then rule 3 outranks it:
   a resource the caller may not see is ``NOT_FOUND``, not
   ``PERMISSION_DENIED``. ``test_service`` should assert that no call on this
   surface produces it.

5. **Nothing is silently downgraded.** A query operator this evaluator does not
   implement raises :func:`unsupported_query_syntax` rather than being ignored or
   approximated. ``apps/salesforce``'s README calls silently-unsupported
   aggregation its worst remaining gap; the lesson is applied here as a rule.
"""

from __future__ import annotations

from typing import Any, Iterable

#: Canonical statuses this service may return. ``INTERNAL`` means *our* bug --
#: never the right answer to anything an agent is free to type.
STATUSES = frozenset(
    {
        "INVALID_ARGUMENT",
        "NOT_FOUND",
        "PERMISSION_DENIED",
        "FAILED_PRECONDITION",
        "INTERNAL",
    }
)

#: How many characters of an agent-supplied id or token are echoed back in an
#: error message. An id is something the caller just typed, so echoing it is not
#: a disclosure; echoing an unbounded string into the ledger and the transcript
#: is, so it is clipped. Our decision; nothing documents error text at all.
MAX_ECHO = 120

#: How many characters an agent-typed query may run to before it is refused
#: unparsed, and how deeply it may nest.
#:
#: **Undocumented, like everything else here.** ``search_threads.query`` embeds
#: Google's whole operator reference but states no length or nesting bound.
#: Both limits exist for the same reason as ``apps/salesforce``'s
#: ``MAX_NESTING_DEPTH``: the query evaluator is a recursive-descent parser over
#: a string the agent controls, and without a bound a deeply parenthesised query
#: raises ``RecursionError``, which escapes as ``INTERNAL`` -- which
#: :data:`STATUSES` defines to mean our bug. Bounding the shape up front turns
#: it into one ordinary refusal.
#:
#: 4096 is far above any hand-written Gmail query (the longest documented example
#: is 44 characters) and far below anything that troubles the parser; 64 nesting
#: levels is likewise ~20x the deepest plausible ``( )``/``{ }`` grouping.
MAX_QUERY_LENGTH = 4096
MAX_QUERY_NESTING = 64


def _clip(value: Any) -> str:
    text = str(value)
    return text if len(text) <= MAX_ECHO else text[: MAX_ECHO - 1] + "…"


class GmailError(Exception):
    """Base class: a request the mailbox refused to perform."""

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

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"{type(self).__name__}({self.status}: {self.message!r})"


class InvalidArgument(GmailError):
    status = "INVALID_ARGUMENT"
    http_status = 400


class NotFound(GmailError):
    status = "NOT_FOUND"
    http_status = 404


class PermissionDenied(GmailError):
    """Never raised on this surface. See the module docstring, point 4."""

    status = "PERMISSION_DENIED"
    http_status = 403


class FailedPrecondition(GmailError):
    status = "FAILED_PRECONDITION"
    http_status = 400


# ---------------------------------------------------------------------------
# Factories
#
# Raise the factory, never the class, so that one situation always produces one
# (status, message) pair. Two call sites inventing two phrasings for "no such
# message" is how an agent learns to tell an unknown id from a hidden one.
# ---------------------------------------------------------------------------


def invalid_argument(message: str, **details: Any) -> InvalidArgument:
    return InvalidArgument(message, **details)


def failed_precondition(message: str, **details: Any) -> FailedPrecondition:
    return FailedPrecondition(message, **details)


# -- resolution --------------------------------------------------------------
#
# One phrasing per resource kind, and the *same* phrasing whatever the reason.
# The id is echoed because the caller supplied it; nothing else is.

def message_not_found(message_id: Any) -> NotFound:
    return NotFound(f"Message not found: {_clip(message_id)}")


def thread_not_found(thread_id: Any) -> NotFound:
    return NotFound(f"Thread not found: {_clip(thread_id)}")


def draft_not_found(draft_id: Any) -> NotFound:
    return NotFound(f"Draft not found: {_clip(draft_id)}")


def label_not_found(label_id: Any) -> NotFound:
    """An unknown entry in ``labelIds``.

    DECISION (RECON #16, "what happens when labelIds contains an unknown ID"):
    the whole call fails with ``NOT_FOUND`` and nothing is applied -- the same
    all-or-nothing rule owner decision D1 imposes on TRASH/SPAM. Two alternatives
    were rejected: silently ignoring the unknown id would make
    ``label_message(labelIds=["Lable_2"])`` look like a success while doing
    nothing, and partially applying the recognised ids would leave the mailbox in
    a state the agent did not ask for and cannot see (the response is ``{}``).

    Real Gmail REST answers an unknown label with ``400 invalidArgument
    ("Invalid label: X")`` rather than 404. ``NOT_FOUND`` is chosen anyway,
    because on this surface every other unresolvable id already answers
    ``NOT_FOUND`` and uniformity of the error channel is the stronger property
    (module docstring, point 3).
    """
    return NotFound(f"Label not found: {_clip(label_id)}")


def mailbox_not_found(user: Any) -> NotFound:
    return NotFound(f"Mailbox not found: {_clip(user)}")


# -- labels ------------------------------------------------------------------


def sensitive_label_refused(
    labels: Iterable[str], *, tool: str, replacement_tool: str, **details: Any
) -> FailedPrecondition:
    """Owner decision D1: ``label_message``/``label_thread`` refuse TRASH/SPAM.

    ``label_message``'s own description routes these two labels elsewhere,
    verbatim: "To add a trash label or a spam label on to a message, please use
    the apply_sensitive_message_label tool instead." That tool is named in the
    docs, has no page, and is not in the toolset (RECON #3) -- so the documented
    surface points the agent at a door that does not exist, and this mock keeps
    the door shut rather than quietly opening it.

    ``FAILED_PRECONDITION`` rather than ``INVALID_ARGUMENT``: the argument is
    well-formed and the label genuinely exists (TRASH and SPAM are two of the
    nine system labels ``list_labels`` names in its own description, and
    ``unlabel_*`` accepts both). What fails is the precondition that *this* tool
    may apply them.

    The asymmetry is deliberate and must not be tidied away: ``unlabel_message``
    and ``unlabel_thread`` list TRASH and SPAM among their legal ``labelIds``, so
    **removing** them is allowed. Adding blocked, removing permitted.
    """
    offending = sorted(set(labels))
    return FailedPrecondition(
        f"{tool} cannot add {' or '.join(offending)}. To add a trash label or a "
        f"spam label, please use the {replacement_tool} tool instead.",
        blockedLabelIds=offending,
        **details,
    )


def duplicate_label_name(display_name: Any) -> FailedPrecondition:
    """A second user label with an existing display name (RECON #18).

    Undocumented on this surface; real Gmail refuses it (``409``, "Label name
    exists or conflicts") and ``state/schema.sql`` makes it unrepresentable with
    a case-insensitive unique index. ``FAILED_PRECONDITION`` is the closest of
    the four statuses this service is specified against -- Google's canonical
    ``ALREADY_EXISTS`` is not in the catalogue and is not invented here.
    """
    return FailedPrecondition(
        f"A label named {_clip(display_name)!r} already exists.",
        displayName=str(display_name)[:MAX_ECHO],
    )


def invalid_label_color(field: str, value: Any) -> InvalidArgument:
    """A colour outside the documented allow-list (README open question 19)."""
    return InvalidArgument(
        f"Invalid {field}: {_clip(value)}. Only the predefined set of label "
        f"colors is allowed.",
        field=field,
    )


# -- queries -----------------------------------------------------------------


def malformed_query(message: str, **details: Any) -> InvalidArgument:
    """The query is Gmail syntax but does not parse."""
    return InvalidArgument(f"Invalid query: {message}", **details)


def unsupported_query_syntax(feature: str, **details: Any) -> InvalidArgument:
    """A documented operator this evaluator does not implement. **Loud.**

    Never approximate and never ignore. ``apps/salesforce``'s README names
    silently-unsupported aggregation as its worst gap: a query language that
    quietly mis-answers is worse than one that refuses, because a wrong answer is
    indistinguishable from a right one at the call site. Every refusal here must
    also appear in the README's list of unsupported forms.
    """
    return InvalidArgument(
        f"Unsupported search syntax: {feature}. This mock refuses query forms it "
        f"cannot evaluate faithfully rather than returning approximate results.",
        feature=feature,
        **details,
    )


# -- pagination --------------------------------------------------------------


def invalid_page_token(token: Any) -> InvalidArgument:
    return InvalidArgument(f"Invalid pageToken: {_clip(token)}")


def page_token_mismatch() -> InvalidArgument:
    """A token replayed against a different query or a different tool.

    Same phrasing whatever changed, so a token cannot be used as an oracle for
    "was there a different query behind this token".
    """
    return InvalidArgument(
        "pageToken does not match this request; page tokens are only valid for "
        "the exact request that produced them."
    )


def invalid_page_size(value: Any) -> InvalidArgument:
    return InvalidArgument(f"pageSize must be at least 1; got {_clip(value)}.")


# -- feature gaps ------------------------------------------------------------


def unsupported_feature(feature: str, message: str | None = None, **details: Any
                        ) -> FailedPrecondition:
    """Something the documented surface says it cannot do yet.

    The one live use is ``create_draft`` with attachments, whose description ends
    "Limitation: Creating drafts with attachments is not supported yet." while
    its input schema documents the whole ``Attachment`` message including a
    ``Required.`` ``content`` field (README open question 10). Which text wins is
    a ``writes.py`` decision; this factory exists so that whichever way it goes,
    the refusal quotes the documented sentence rather than inventing one.
    """
    return FailedPrecondition(message or f"{feature} is not supported yet.",
                              feature=feature, **details)
