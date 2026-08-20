"""Error taxonomy for the Salesforce mock.

**Nothing here is documented.** The Hosted MCP Server reference pages publish no
error code, no error payload, and no statement of whether a failure surfaces as
an MCP tool error (``isError: true``) or as a JSON-RPC protocol error — see
``RECON.md`` open question 2 and the README's "Undocumented, therefore not
invented here" item 1. So every choice in this file is a *decision*, and the
decisions are these:

1. **Envelope**: the same canonical-status shape ``apps/google_calendar`` uses —
   ``{"error": {"code", "status", "errorCode", "message", ...}}`` — carried back
   as an MCP tool-level error. A JSON-RPC protocol error would mean the *call*
   was malformed rather than the *request*, which is not what a refused write is.
   Salesforce's REST API actually answers with a JSON **array** of
   ``{message, errorCode, fields}`` objects; we keep a single object and put the
   REST vocabulary in ``errorCode`` beside the canonical ``status``, so a grader
   can key on either. This is a deliberate hybrid, not an observed shape.

2. **Status set** is the four the service layer is specified against, plus
   ``INTERNAL`` for our own bugs: ``INVALID_ARGUMENT`` / ``NOT_FOUND`` /
   ``PERMISSION_DENIED`` / ``FAILED_PRECONDITION``. Anything outside
   :data:`STATUSES` is a bug in this app, not a refusal of the agent's request.

3. **``errorCode`` vocabulary is borrowed from the Salesforce REST API**, not
   invented: every value in :data:`REST_ERROR_CODES` is a real Salesforce
   ``StatusCode``. Borrowing a neighbouring API's vocabulary is inference and is
   labelled as such here; inventing a fresh code would be worse, because a model
   that has seen Salesforce errors before recognises these strings.

4. **Nothing is silently downgraded.** A SOQL/SOSL feature this evaluator does
   not implement raises :func:`unsupported_syntax` (``MALFORMED_QUERY``) rather
   than returning rows computed by some approximation. A query language that
   quietly mis-answers is worse than one that refuses.
"""

from __future__ import annotations

from typing import Any, Iterable

#: Canonical statuses this service may return. ``INTERNAL`` means *our* bug.
STATUSES = frozenset(
    {
        "INVALID_ARGUMENT",
        "NOT_FOUND",
        "PERMISSION_DENIED",
        "FAILED_PRECONDITION",
        "INTERNAL",
    }
)

#: Salesforce REST ``StatusCode`` values reused as ``errorCode``. Inference from
#: the REST API — the MCP pages name no codes at all. Only codes we are
#: confident exist in the real product are listed; when a situation has no
#: confident match (e.g. "this entity cannot be created through the API") we
#: reuse the nearest certain code rather than guessing a plausible new one.
REST_ERROR_CODES = frozenset(
    {
        "MALFORMED_QUERY",
        "INVALID_TYPE",
        "INVALID_FIELD",
        "INVALID_FIELD_FOR_INSERT_UPDATE",
        "INVALID_OR_NULL_FOR_RESTRICTED_PICKLIST",
        "INVALID_CROSS_REFERENCE_KEY",
        "MALFORMED_ID",
        "REQUIRED_FIELD_MISSING",
        "FIELD_CUSTOM_VALIDATION_EXCEPTION",
        "FIELD_INTEGRITY_EXCEPTION",
        "DUPLICATE_VALUE",
        "STRING_TOO_LONG",
        "INSUFFICIENT_ACCESS_OR_READONLY",
        "ENTITY_IS_DELETED",
        "DELETE_FAILED",
        "NOT_FOUND",
        "OPERATION_TOO_LARGE",
        "UNKNOWN_EXCEPTION",
    }
)


#: How many decimal digits a number an agent types may carry, anywhere on this
#: surface: a SOQL ``LIMIT``/``OFFSET``, a numeric literal in a ``WHERE``, the
#: argument of a ``LAST_N_DAYS:n`` form, and an integer in a write body.
#:
#: **Inference, not an MCP-documented limit.** A Salesforce Number field has a
#: maximum precision of 18 digits, so a longer decimal is not a large number the
#: org could store — it is a malformed one, and the real API refuses it. Two
#: independent reasons make the bound load-bearing here rather than cosmetic:
#: CPython refuses to convert a decimal *string* longer than
#: ``sys.get_int_max_str_digits()`` (4300 by default) and raises ``ValueError``,
#: and SQLite stores integers in 64 bits, so anything past 2**63-1 raises
#: ``OverflowError`` on the way into a row. Both escape as ``INTERNAL``, which
#: :data:`STATUSES` defines to mean *our* bug — never the right answer to a
#: string an agent is free to type. Bounding the spelling before any conversion
#: turns all three into one ordinary refusal.
#:
#: This constant lives in ``errors`` because it is a refusal threshold shared by
#: the query parser (``reads``), the write coercion (``writes``) and the date
#: literal parser (``recurrence``), and ``errors`` is the one module all three
#: already import with no cycle.
MAX_NUMBER_DIGITS = 18


#: How deeply an agent-typed query may nest, counted in open grouping
#: constructs: every ``(`` in a ``WHERE`` clause, every ``(`` that opens a
#: subquery in a ``SELECT`` list, and every ``NOT`` whose operand is still being
#: parsed.
#:
#: **Undocumented, like everything else here.** The Hosted MCP Server reference
#: pages publish no grammar limits at all, and the SOQL reference bounds
#: statement length and subquery nesting but never parenthesis depth in a
#: ``WHERE``. So the app has to pick a number and say so.
#:
#: This is :data:`MAX_NUMBER_DIGITS`'s sibling one level up: that constant bounds
#: the agent-typed *value*, this one the agent-typed *shape*. Both exist for the
#: same reason — the recursive-descent parser in ``reads`` and the recursive
#: walks over the tree it builds (path resolution, type checking, row
#: evaluation) each consume interpreter stack per nesting level, so a query with
#: enough parentheses raises ``RecursionError``, which escapes as ``INTERNAL``
#: and :data:`STATUSES` defines ``INTERNAL`` to mean *our* bug — never the right
#: answer to a string an agent is free to type. Bounding the shape before the
#: recursion starts turns it into one ordinary refusal.
#:
#: **Chosen as 256** because it is far above anything an agent writes by hand
#: (hand-written SOQL rarely passes three levels) and far below what the
#: interpreter can carry: the parser was restructured to spend two frames per
#: nesting level and the evaluator spends at most two, so a query at the limit
#: uses roughly half of CPython's default 1000-frame budget on either side. The
#: limit is a constant rather than something derived from
#: ``sys.getrecursionlimit()`` on purpose — which queries this org accepts must
#: not depend on the interpreter the mock happens to run under. Raising
#: ``sys.setrecursionlimit`` instead would only move the same ``INTERNAL`` to a
#: deeper query, and on some builds turns it into a hard crash.
MAX_NESTING_DEPTH = 256


def is_known_code(code: str) -> bool:
    """Is ``code`` part of the borrowed REST vocabulary?

    Not enforced at construction time — a caller with a genuine need for another
    real Salesforce code should add it to :data:`REST_ERROR_CODES` rather than be
    blocked — but tests can assert that no code outside the set ever ships.
    """
    return code in REST_ERROR_CODES


class SalesforceError(Exception):
    """Base class: a request the org refused to perform."""

    status = "INTERNAL"
    http_status = 500
    error_code = "UNKNOWN_EXCEPTION"

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        fields: Iterable[str] = (),
        **details: Any,
    ) -> None:
        super().__init__(message)
        self.message = message
        if error_code is not None:
            self.error_code = error_code
        #: Field API names the failure is attributed to. Salesforce REST carries
        #: exactly this list, and on this surface it is load-bearing: a
        #: field-level-security refusal has to say *which* field was refused or
        #: the agent cannot retry without it.
        self.fields = list(fields)
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {
            "code": self.http_status,
            "status": self.status,
            "errorCode": self.error_code,
            "message": self.message,
        }
        if self.fields:
            error["fields"] = list(self.fields)
        if self.details:
            error["details"] = self.details
        return {"error": error}

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"{type(self).__name__}({self.status}/{self.error_code}: {self.message!r})"


class InvalidArgument(SalesforceError):
    status = "INVALID_ARGUMENT"
    http_status = 400
    error_code = "MALFORMED_QUERY"


class NotFound(SalesforceError):
    status = "NOT_FOUND"
    http_status = 404
    error_code = "NOT_FOUND"


class PermissionDenied(SalesforceError):
    status = "PERMISSION_DENIED"
    http_status = 403
    error_code = "INSUFFICIENT_ACCESS_OR_READONLY"


class FailedPrecondition(SalesforceError):
    status = "FAILED_PRECONDITION"
    http_status = 400
    error_code = "FIELD_CUSTOM_VALIDATION_EXCEPTION"


# ---------------------------------------------------------------------------
# Factories.
#
# These exist so that the same situation always produces the same
# (status, errorCode, message shape) pair no matter which module raises it —
# reads.py and writes.py should reach for these rather than constructing the
# classes directly. Message wording follows the real Salesforce REST strings
# where we are confident of them (they are recognisable to a model that has seen
# Salesforce before); that wording is inference from REST, not from the MCP
# pages, which contain no error text whatsoever.
# ---------------------------------------------------------------------------


def malformed_query(message: str, **details: Any) -> InvalidArgument:
    """A SOQL/SOSL string this evaluator could parse but not accept."""
    return InvalidArgument(message, error_code="MALFORMED_QUERY", **details)


def unsupported_syntax(feature: str, *, language: str = "SOQL", **details: Any
                       ) -> InvalidArgument:
    """A construct this evaluator does **not** implement.

    Refusing is mandatory: silently ignoring an unsupported clause (a ``GROUP
    BY``, a ``WITH SECURITY_ENFORCED``, an unrecognised date literal) would
    return rows that answer a different question than the one asked, and the
    agent would have no way to tell.
    """
    return InvalidArgument(
        f"unsupported {language}: {feature}. "
        f"This org's query engine does not implement it; rewrite the query.",
        error_code="MALFORMED_QUERY",
        unsupported=feature,
        **details,
    )


def invalid_type(name: str, **details: Any) -> InvalidArgument:
    """Unknown sObject — *or* one the running user may not read.

    The two are deliberately indistinguishable, which is both real Salesforce
    behaviour and the rule this benchmark holds itself to: existence is not
    something an unentitled user gets to learn.
    """
    return InvalidArgument(
        f"sObject type '{name}' is not supported.",
        error_code="INVALID_TYPE",
        **details,
    )


def invalid_field(field: str, sobject: str, **details: Any) -> InvalidArgument:
    return InvalidArgument(
        f"No such column '{field}' on entity '{sobject}'. If you are attempting "
        f"to use a custom field, be sure to append the '__c' after the custom "
        f"field name.",
        error_code="INVALID_FIELD",
        fields=[field],
        **details,
    )


def invalid_field_for_write(field: str, sobject: str, *, creating: bool,
                            **details: Any) -> InvalidArgument:
    verb = "created" if creating else "updated"
    return InvalidArgument(
        f"Unable to create/update fields: {field}. The field cannot be {verb} "
        f"on {sobject} (it is calculated, system-maintained or not writable).",
        error_code="INVALID_FIELD_FOR_INSERT_UPDATE",
        fields=[field],
        **details,
    )


def malformed_id(value: Any, **details: Any) -> InvalidArgument:
    return InvalidArgument(
        f"invalid ID field: {value}",
        error_code="MALFORMED_ID",
        **details,
    )


def required_field_missing(sobject: str, fields: Iterable[str], **details: Any
                           ) -> InvalidArgument:
    names = sorted(fields)
    return InvalidArgument(
        f"Required fields are missing: [{', '.join(names)}]",
        error_code="REQUIRED_FIELD_MISSING",
        fields=names,
        sobject=sobject,
        **details,
    )


def restricted_picklist(field: str, value: Any, **details: Any) -> InvalidArgument:
    return InvalidArgument(
        f"bad value for restricted picklist field: {value}",
        error_code="INVALID_OR_NULL_FOR_RESTRICTED_PICKLIST",
        fields=[field],
        **details,
    )


def invalid_cross_reference(field: str, value: Any, **details: Any
                            ) -> InvalidArgument:
    return InvalidArgument(
        f"invalid cross reference id: {value}",
        error_code="INVALID_CROSS_REFERENCE_KEY",
        fields=[field],
        **details,
    )


def field_validation(message: str, fields: Iterable[str] = (), **details: Any
                     ) -> FailedPrecondition:
    return FailedPrecondition(
        message, error_code="FIELD_CUSTOM_VALIDATION_EXCEPTION",
        fields=fields, **details,
    )


def insufficient_access(message: str, fields: Iterable[str] = (), **details: Any
                        ) -> PermissionDenied:
    """The user can see it but may not do this to it.

    Only ever raised once read access is established. When the user cannot see
    the record at all the answer is :func:`record_not_found`.
    """
    return PermissionDenied(
        message, error_code="INSUFFICIENT_ACCESS_OR_READONLY",
        fields=fields, **details,
    )


def record_not_found(sobject: str, record_id: str, **details: Any) -> NotFound:
    """No such record — or none this user is entitled to know exists."""
    return NotFound(
        f"Provided external ID field does not exist or is not accessible: "
        f"{record_id}",
        error_code="NOT_FOUND",
        sobject=sobject,
        recordId=record_id,
        **details,
    )


def entity_is_deleted(sobject: str, record_id: str, **details: Any
                      ) -> FailedPrecondition:
    """The record is in the Recycle Bin.

    Documented as a fact by ``deleteSobjectRecord`` ("Deleted records go to the
    Recycle Bin and can be recovered in the Salesforce UI for up to 15 days (no
    undelete tool is available through MCP)"), so a deleted record is neither
    absent nor live. What the tools do about it is our decision: reads skip it,
    writes refuse it with this.
    """
    return FailedPrecondition(
        f"entity is deleted: {record_id}", error_code="ENTITY_IS_DELETED",
        sobject=sobject, recordId=record_id, **details,
    )


def delete_failed(message: str, **details: Any) -> FailedPrecondition:
    """Deletion "would violate relationship rules" — the documented failure mode."""
    return FailedPrecondition(message, error_code="DELETE_FAILED", **details)


def operation_too_large(message: str, **details: Any) -> FailedPrecondition:
    """One of the two limits the tool descriptions publish to the agent.

    "Maximum 50,000 total records per transaction across all queries"
    (``soqlQuery``) and "Returns a maximum of 2,000 records total" (``find``).
    The limits are documented; this error code is not.
    """
    return FailedPrecondition(message, error_code="OPERATION_TOO_LARGE", **details)


__all__ = [
    "STATUSES",
    "REST_ERROR_CODES",
    "MAX_NUMBER_DIGITS",
    "MAX_NESTING_DEPTH",
    "is_known_code",
    "SalesforceError",
    "InvalidArgument",
    "NotFound",
    "PermissionDenied",
    "FailedPrecondition",
    "malformed_query",
    "unsupported_syntax",
    "invalid_type",
    "invalid_field",
    "invalid_field_for_write",
    "malformed_id",
    "required_field_missing",
    "restricted_picklist",
    "invalid_cross_reference",
    "field_validation",
    "insufficient_access",
    "record_not_found",
    "entity_is_deleted",
    "delete_failed",
    "operation_too_large",
]
