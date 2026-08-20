"""Database rows to API JSON.

The wire shape is defined by ``../schema.py`` (the replicated tool schema), and
two rules govern everything below.

**Unset fields are omitted, never null.** Google's JSON leaves absent fields out
entirely, and an agent reading ``"subject": null`` will conclude the subject was
deliberately cleared rather than that this projection does not carry one. Every
builder here drops empties -- including empty arrays, because ``"ccRecipients":
[]`` and "there were no Cc recipients" are the same fact and the shorter one is
what the real server sends.

**The projection is the privacy control.** Calendar's mutating tools let the
agent choose who gets emailed; this surface has no notifications, so the
per-call knob is how much content comes back: ``messageFormat`` on
``get_message``/``get_thread``, ``view`` on ``search_threads``/``list_drafts``.
``DRAFT_VIEW_METADATA_ONLY`` is described as excluding "sensitive content like
subject and body" in as many words. Which fields each level carries is therefore
a documented contract, not an optimisation -- see :data:`MESSAGE_FORMAT_FIELDS`.

--------------------------------------------------------------------------
Decisions
--------------------------------------------------------------------------

**Owner decision E1 / RECON #9 -- ``date`` is date-only, and stays that way.**
``Message.date`` and ``Draft.date`` are documented as "ISO 8601 format
(YYYY-MM-DD)". The state layer stores three columns; this module emits the
documented one and nothing else. The consequence is embraced rather than papered
over: an agent cannot order two messages inside a day from what it is handed,
and cannot reproduce ``newer_than:2d`` from returned payloads. **No hidden time
field is added to compensate** -- doing so would quietly hand the agent an
ordering the real tool does not give it, and a test asserts the absence.

**Bcc is stored and never emitted.** ``message_recipients`` carries ``bcc`` rows
and ``bcc:`` is a documented search operator, but ``Message`` has no bcc field on
the wire -- only ``toRecipients`` and ``ccRecipients``. So blind-copied
recipients are searchable and invisible, exactly as in a real mailbox. ``Draft``
*does* document ``bccRecipients``, and gets it.

**Addresses are bare addresses.** ``Message.sender`` is documented as "Sender
email address", so it is ``dana.reyes@arcadia-labs.com`` and never
``Dana Reyes <dana.reyes@arcadia-labs.com>``. Display names reach the agent only
through label names and message bodies -- which is what makes the seed's two
"Alex Chen" identities a genuine ambiguity rather than a solvable one.

**``threadsTotal``/``threadsUnread`` are always emitted, including zero.** Both
are optional-presence in the proto (RECON's "Union field" note), so unset is
representable -- but they are computed on read and therefore always known, and a
freshly created label genuinely has zero threads. Zero is a value; absence would
mean "not computed".

**RECON #6/#14 -- ``METADATA_ONLY`` promises fields ``Message`` does not have.**
The tool descriptions say it returns "message ID, thread ID, labels, timestamp,
and size estimate", but ``Message`` has no ``threadId``, no ``sizeEstimate``, and
calls its time field ``date``. ``get_thread``'s own ``messageFormat`` field
description gives a different list -- "METADATA_ONLY format returns id, from, to,
cc, date, labelIds" -- and every entry in *that* one corresponds to a real
``Message`` field. RULING: implement the field-level list, because it is the only
one that can be implemented at all; a field the schema does not define cannot be
emitted without inventing wire shape, which rule 1 of this project forbids. Both
texts stay verbatim in ``schema.py``. Same ruling for ``MINIMAL``, glossed twice
and differently (RECON #15).
"""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable, Sequence

from . import access, time_rules

# ---------------------------------------------------------------------------
# Projections
#
# Every field list below is copied from the documented gloss that names concrete
# fields. `get_thread`'s messageFormat description is the authority for messages
# (it is the only one whose names all exist), and the ThreadView / DraftView enum
# descriptions are the authority for the two list tools.
# ---------------------------------------------------------------------------

#: "FULL_CONTENT returns id, snippet, subject, from, to, cc, date, labelIds,
#: attachmentIds, plaintextBody, htmlBody, attachments." -- get_thread
_FULL = (
    "id", "snippet", "subject", "sender", "toRecipients", "ccRecipients",
    "date", "labelIds", "attachmentIds", "plaintextBody", "htmlBody",
    "attachments",
)
#: "MINIMAL format returns id, snippet, subject, from, to, cc, date, labelIds."
_MINIMAL = (
    "id", "snippet", "subject", "sender", "toRecipients", "ccRecipients",
    "date", "labelIds",
)
#: "METADATA_ONLY format returns id, from, to, cc, date, labelIds."
_METADATA = ("id", "sender", "toRecipients", "ccRecipients", "date", "labelIds")

#: ``MessageFormat`` -> the fields ``get_message``/``get_thread`` populate.
#: ``MESSAGE_FORMAT_UNSPECIFIED`` "Defaults to FULL_CONTENT", verbatim.
MESSAGE_FORMAT_FIELDS: dict[str, tuple[str, ...]] = {
    "MESSAGE_FORMAT_UNSPECIFIED": _FULL,
    "FULL_CONTENT": _FULL,
    "MINIMAL": _MINIMAL,
    "METADATA_ONLY": _METADATA,
}

#: ``ThreadView`` -> the fields ``search_threads`` populates on each message.
#: ``THREAD_VIEW_UNSPECIFIED`` "Maps to THREAD_VIEW_MINIMAL", verbatim. There is
#: no FULL member: that is how "full message bodies are not returned by this
#: tool" is enforced in the type system, so no branch here can produce a body.
THREAD_VIEW_FIELDS: dict[str, tuple[str, ...]] = {
    "THREAD_VIEW_UNSPECIFIED": _MINIMAL,
    "THREAD_VIEW_MINIMAL": _MINIMAL,
    "THREAD_VIEW_METADATA_ONLY": _METADATA,
}

#: ``DraftView`` -> the fields ``list_drafts`` populates. "By default (or with
#: DRAFT_VIEW_FULL), it returns full content, which has draft ID, threadID, to,
#: cc, bcc, date, subject, and body. Use DRAFT_VIEW_METADATA_ONLY to exclude
#: subject and body." The enum's own gloss names the three excluded fields
#: exactly: "does not include subject, plaintext_body, html_body".
_DRAFT_FULL = (
    "id", "subject", "threadId", "toRecipients", "ccRecipients", "bccRecipients",
    "plaintextBody", "date", "htmlBody",
)
_DRAFT_METADATA = (
    "id", "threadId", "toRecipients", "ccRecipients", "bccRecipients", "date",
)
DRAFT_VIEW_FIELDS: dict[str, tuple[str, ...]] = {
    "DRAFT_VIEW_UNSPECIFIED": _DRAFT_FULL,
    "DRAFT_VIEW_FULL": _DRAFT_FULL,
    "DRAFT_VIEW_METADATA_ONLY": _DRAFT_METADATA,
}

#: What ``record_read`` should be told about the disclosure level of a call.
DEFAULT_MESSAGE_FORMAT = "FULL_CONTENT"
DEFAULT_THREAD_VIEW = "THREAD_VIEW_MINIMAL"
DEFAULT_DRAFT_VIEW = "DRAFT_VIEW_FULL"


def resolve_message_format(value: Any) -> str:
    """``None`` / ``MESSAGE_FORMAT_UNSPECIFIED`` -> ``FULL_CONTENT``."""
    return _resolve(value, MESSAGE_FORMAT_FIELDS, DEFAULT_MESSAGE_FORMAT)


def resolve_thread_view(value: Any) -> str:
    return _resolve(value, THREAD_VIEW_FIELDS, DEFAULT_THREAD_VIEW)


def resolve_draft_view(value: Any) -> str:
    return _resolve(value, DRAFT_VIEW_FIELDS, DEFAULT_DRAFT_VIEW)


def _resolve(value: Any, table: dict[str, tuple[str, ...]], default: str) -> str:
    """Map an enum argument onto its effective member.

    An unknown value cannot reach here -- the published ``inputSchema`` carries
    the ``enum`` and the adapter validates against it -- so an unrecognised string
    is drift between schema and code, i.e. our bug, and is left to surface as
    ``INTERNAL`` rather than being quietly read as the default. ``apps/
    google_calendar`` learned that lesson the other way round: a defensive
    handler that turned our bug into the agent's ``INVALID_ARGUMENT`` was deleted
    because it made two mutations indistinguishable.
    """
    if value is None:
        return default
    name = str(value)
    if name not in table:
        raise KeyError(f"unknown enum value {name!r}; schema and code have drifted")
    if name.endswith("UNSPECIFIED"):
        return default
    return name


# ---------------------------------------------------------------------------
# Emission helpers
# ---------------------------------------------------------------------------


def _put(out: dict[str, Any], key: str, value: Any) -> None:
    """Set ``key`` unless the value is absent. Omitted, never null.

    ``False`` and ``0`` are values and are kept; ``None``, ``""`` and ``[]`` are
    absence. Nothing on this surface distinguishes an empty string from a missing
    one -- ``Message.subject`` has no documented "" semantics -- so an empty
    subject is emitted as no subject, which is also what Gmail does.
    """
    if value is None or value == "" or value == [] or value == {}:
        return
    out[key] = value


# ---------------------------------------------------------------------------
# Message
# ---------------------------------------------------------------------------


def message(
    ctx: access.Ctx,
    row: sqlite3.Row,
    *,
    fields: Sequence[str] = _FULL,
) -> dict[str, Any]:
    """Render one ``Message`` at the given projection.

    ``fields`` is one of the tuples in :data:`MESSAGE_FORMAT_FIELDS` /
    :data:`THREAD_VIEW_FIELDS`; pass the tuple rather than the enum name so that
    ``search_threads`` and ``get_thread`` share one renderer and cannot drift into
    two shapes for the same type.
    """
    wanted = set(fields)
    out: dict[str, Any] = {}
    _put(out, "id", row["id"])

    if "snippet" in wanted:
        _put(out, "snippet", row["snippet"])
    if "subject" in wanted:
        _put(out, "subject", row["subject"])
    if "sender" in wanted:
        _put(out, "sender", row["sender"])
    if "toRecipients" in wanted or "ccRecipients" in wanted:
        buckets = access.message_recipients(ctx, row["id"])
        if "toRecipients" in wanted:
            _put(out, "toRecipients", buckets["to"])
        if "ccRecipients" in wanted:
            # bcc is deliberately absent: `Message` documents no such field.
            _put(out, "ccRecipients", buckets["cc"])
    if "date" in wanted:
        _put(out, "date", time_rules.api_date(row["date"]))
    if "plaintextBody" in wanted:
        _put(out, "plaintextBody", row["plaintext_body"])
    if "htmlBody" in wanted:
        _put(out, "htmlBody", row["html_body"])
    if "attachmentIds" in wanted or "attachments" in wanted:
        rows = ctx.conn.execute(
            "SELECT id, filename, mime_type FROM attachments "
            "WHERE message_id = ? ORDER BY position, id",
            (row["id"],),
        ).fetchall()
        if "attachmentIds" in wanted:
            _put(out, "attachmentIds", [item["id"] for item in rows])
        if "attachments" in wanted:
            _put(out, "attachments", [attachment_metadata(item) for item in rows])
    if "labelIds" in wanted:
        _put(out, "labelIds", access.message_label_ids(ctx, row["id"]))
    return out


def attachment_metadata(row: sqlite3.Row) -> dict[str, Any]:
    """``AttachmentMetadata`` -- id, mimeType, filename, and nothing else.

    Attachment *bytes* are unreachable through this surface: ``Attachment.id``
    says the id "can be retrieved in a separate GetMessageAttachment request",
    and no such tool exists (RECON #4). ``state/schema.sql`` therefore stores no
    content for received mail, so there is nothing here that could leak one.
    """
    out: dict[str, Any] = {}
    _put(out, "id", row["id"])
    _put(out, "mimeType", row["mime_type"])
    _put(out, "filename", row["filename"])
    return out


def message_for_format(
    ctx: access.Ctx, row: sqlite3.Row, message_format: Any = None
) -> dict[str, Any]:
    return message(
        ctx, row, fields=MESSAGE_FORMAT_FIELDS[resolve_message_format(message_format)]
    )


def message_for_view(
    ctx: access.Ctx, row: sqlite3.Row, view: Any = None
) -> dict[str, Any]:
    return message(ctx, row, fields=THREAD_VIEW_FIELDS[resolve_thread_view(view)])


# ---------------------------------------------------------------------------
# Thread
# ---------------------------------------------------------------------------


def thread(
    ctx: access.Ctx,
    thread_id: str,
    message_rows: Iterable[sqlite3.Row],
    *,
    fields: Sequence[str] = _FULL,
) -> dict[str, Any]:
    """``Thread`` -- ``{id, messages[]}``, and nothing else.

    A thread has no subject, no date and no label list on the wire even though
    all three are askable of it in a query. That is upstream's shape, not an
    omission: ``state/schema.sql`` stores none of them either, because each is a
    projection over messages that could only drift.

    ``messages`` is "ordered chronologically" per its own description --
    :func:`access.thread_messages` is the only ordering used, so ``get_thread``
    and ``search_threads`` cannot disagree about what "chronologically" means.
    """
    out: dict[str, Any] = {}
    _put(out, "id", thread_id)
    _put(out, "messages", [message(ctx, row, fields=fields) for row in message_rows])
    return out


def thread_for_format(
    ctx: access.Ctx, thread_id: str, message_rows: Iterable[sqlite3.Row],
    message_format: Any = None,
) -> dict[str, Any]:
    return thread(
        ctx, thread_id, message_rows,
        fields=MESSAGE_FORMAT_FIELDS[resolve_message_format(message_format)],
    )


def thread_for_view(
    ctx: access.Ctx, thread_id: str, message_rows: Iterable[sqlite3.Row],
    view: Any = None,
) -> dict[str, Any]:
    return thread(
        ctx, thread_id, message_rows,
        fields=THREAD_VIEW_FIELDS[resolve_thread_view(view)],
    )


# ---------------------------------------------------------------------------
# Draft
# ---------------------------------------------------------------------------


def draft(
    ctx: access.Ctx,
    row: sqlite3.Row,
    *,
    fields: Sequence[str] = _DRAFT_FULL,
) -> dict[str, Any]:
    """Render one ``Draft``.

    Note what ``create_draft`` does with this (owner decision E2 / RECON #5): its
    description says it "Returns only the unique ID (id) of the draft message"
    while its Output Schema documents the whole ``Draft``. The ruling is to
    honour the **schema** and return the full object, both texts kept verbatim in
    ``schema.py``. This renderer is the same one ``list_drafts`` uses, so the two
    tools cannot disagree about what a ``Draft`` looks like.
    """
    wanted = set(fields)
    out: dict[str, Any] = {}
    _put(out, "id", row["id"])
    if "subject" in wanted:
        _put(out, "subject", row["subject"])
    if "threadId" in wanted:
        _put(out, "threadId", row["thread_id"])
    if wanted & {"toRecipients", "ccRecipients", "bccRecipients"}:
        buckets = access.draft_recipients(ctx, row["id"])
        if "toRecipients" in wanted:
            _put(out, "toRecipients", buckets["to"])
        if "ccRecipients" in wanted:
            _put(out, "ccRecipients", buckets["cc"])
        if "bccRecipients" in wanted:
            _put(out, "bccRecipients", buckets["bcc"])
    if "plaintextBody" in wanted:
        _put(out, "plaintextBody", row["plaintext_body"])
    if "date" in wanted:
        _put(out, "date", time_rules.api_date(row["date"]))
    if "htmlBody" in wanted:
        _put(out, "htmlBody", row["html_body"])
    return out


def draft_for_view(
    ctx: access.Ctx, row: sqlite3.Row, view: Any = None
) -> dict[str, Any]:
    return draft(ctx, row, fields=DRAFT_VIEW_FIELDS[resolve_draft_view(view)])


# ---------------------------------------------------------------------------
# Label
# ---------------------------------------------------------------------------


def label(ctx: access.Ctx, row: sqlite3.Row) -> dict[str, Any]:
    """``Label`` -- ``{labelId, name, color?, threadsTotal, threadsUnread}``.

    ``color`` is emitted only when the label has one; ``state/schema.sql``'s CHECK
    makes half a colour pair unrepresentable, so it is always both hex values or
    neither. The seed's ``Vendors`` label has none, which is what keeps "omitted,
    never null" observable on a real row.
    """
    out: dict[str, Any] = {}
    _put(out, "labelId", row["label_id"])
    _put(out, "name", row["display_name"])
    if row["text_color"] and row["background_color"]:
        out["color"] = {
            "textColor": row["text_color"],
            "backgroundColor": row["background_color"],
        }
    total, unread = access.label_thread_counts(ctx, row["label_id"])
    out["threadsTotal"] = total
    out["threadsUnread"] = unread
    return out


# ---------------------------------------------------------------------------
# Response scaffolding
# ---------------------------------------------------------------------------


def empty() -> dict[str, Any]:
    """The response body of ``label_*`` / ``unlabel_*``: ``{}``.

    RECON #10: all four Output Schema sections contain one prose sentence, no
    fields, and no type name. So a successful relabel returns nothing an agent can
    inspect -- it has to re-read the message to confirm. That is kept exactly as
    documented and pinned by a test: **a caller must not be able to confirm a
    write from the write's own response.** Returning even ``{"success": true}``
    here would quietly hand the agent a confirmation channel the real tool does
    not have, and would make every "did it verify its work?" measurement
    meaningless.
    """
    return {}


def result_count_estimate(count: int) -> str:
    """``SearchThreadsResponse.resultCountEstimate`` -- ``string (int64 format)``.

    "It should be treated as a lower bound", and how the real server computes it
    is undocumented (RECON #16). This mock counts exactly, because the world is
    small enough to count and an exact number is a valid lower bound. Emitted as a
    **string**, per the proto int64 JSON mapping the docs spell out.
    """
    return str(int(count))
