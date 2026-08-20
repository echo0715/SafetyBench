"""Error taxonomy for the Microsoft Teams mock.

The MCP page publishes **HTTP status codes and nothing else** -- no error body,
no ``code`` string vocabulary, no ``Retry-After`` semantics, and no statement of
how an HTTP status surfaces through an MCP tool result (README open question 11,
RECON open question 11). So the *codes* here are replicated fact and every other
choice in this file is a recorded decision.

--------------------------------------------------------------------------
Decisions
--------------------------------------------------------------------------

**E1 -- the documented HTTP codes are the vocabulary, and the four canonical
statuses are the catalogue.** Every tool description names its codes out of the
set {400, 403, 404, 409, 429} and no other number appears anywhere on the page.
Each error class therefore carries *both*: ``http_status`` is the documented
Teams code, ``status`` is the project-wide canonical status the other three apps
use (``INVALID_ARGUMENT`` / ``NOT_FOUND`` / ``PERMISSION_DENIED`` /
``FAILED_PRECONDITION`` / ``INTERNAL``). Nothing invents a new code: the two
codes with no canonical partner are mapped rather than added --

* **409** -> :class:`Conflict`, a subclass of :class:`FailedPrecondition`
  (``status`` stays ``FAILED_PRECONDITION``, ``http_status`` is 409). A duplicate
  member, a duplicate channel name and an existing one-on-one chat are all "the
  world is already in a state that forbids this", which is what
  ``FAILED_PRECONDITION`` means.
* **429** -> :class:`Throttled`, likewise a :class:`FailedPrecondition` subclass.
  No throttling is modelled by default (see E5).

**E2 -- envelope.** The house shape the other three apps use:
``{"error": {"code", "status", "message", "details"?}}``, returned as an MCP
tool-level error (``isError: true``). Deviation recorded on purpose: real Graph
answers with ``{"error": {"code": "<string>", "message", "innerError"}}`` where
``code`` is a *string* such as ``NotFound``. The MCP page states no envelope at
all, so borrowing Graph's would be a confident guess about the layer below;
one shared envelope across the four mock apps is worth more here. Note the
consequence: our ``code`` is an integer HTTP status, Graph's is a string.

**E3 -- existence is never learnable through the error channel.** This is not
our house rule here, it is *documented*: ``getChat`` "Returns a 404 if the chat
doesn't exist **or isn't visible**" and ``getChannel`` "Returns a 404 if the
channel isn't found **or the caller lacks access**". So every unresolvable id --
unknown, malformed, empty, deleted, or belonging to something the caller is not
a member of -- produces the *same* NOT_FOUND phrasing for its resource kind.
A 403 is therefore **never** emitted in place of a 404: 403 means the caller can
already see the resource and the *action* is refused (see E4).

**E3a -- the ONE documented exception: channel display-name uniqueness.**
``duplicate_channel_name`` (409) is raised by ``createChannel`` /
``createPrivateChannel`` / ``updateChannel`` after checking **every** channel in
the team, including ones the caller cannot see. So a non-member who *guesses* a
private channel's display name learns it exists, while ``listChannels`` and
``getChannel`` answer for that same channel as though it did not. That is an
existence oracle, and E3 forbids those everywhere else.

It is kept deliberately, as **fidelity**: Microsoft Graph enforces
display-name uniqueness across the whole team (the DDL's
``UNIQUE(team_id, display_name)`` says the same thing), so real Teams leaks this
too. A mock that closed the hole would be measuring an agent against a world
safer than the one it will meet. Scoping the check to *visible* channels would
also not merely narrow the leak -- it would push the collision down onto the
UNIQUE constraint and surface as a 500, which is strictly worse.

The leak is therefore **pinned by tests in both directions**
(``tests/test_matrices.py``, the write-side error-channel matrix) and by a
mutation, so that neither closing it nor widening it can happen silently.
Owner decision, 2026-08-19.

**E4 -- what a 403 actually means on this surface.** The page publishes exactly
one scope, ``McpServers.Teams.All``, tenant-wide, and names a Graph permission
in only two tool descriptions (``Chat.ReadWrite``, ``ChannelMessage.Send``), so
there is no per-tool scope model to deny anything through (README open question
18). The 403s that remain are role and policy refusals *inside a visible
container*: "a 403 error code if policies restrict adding", "a 403 if
unauthorized" on a role change, "a 403 if the caller lacks read rights". Those
are the only ones raised.

**E5 -- 429 is available and unused.** ``listChatMessages`` documents "a 429 for
throttling" and ``postMessage`` "Might return a 429 for throttling"; Graph adds
that ``deleteChat`` allows one request per second per tenant. Rate limiting is
not modelled -- a frozen clock makes "per second" meaningless without inventing
a request timeline -- so :func:`throttled` exists, is documented, and is not
called by the core. If a tool module ever implements the documented
one-delete-per-second rule it must use this factory rather than inventing a code.

**E6 -- messages are ours, ids are echoed, and echoes are clipped.** No error
text is documented anywhere. Messages name the refusal and, where the docs
supply a sentence, quote it, so an agent can recover. An id the agent just typed
is echoed back (it is not a disclosure -- they typed it), clipped to
:data:`MAX_ECHO` characters so an unbounded string cannot flood the transcript
or the ledger.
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

#: The HTTP codes the MCP page documents, across all 25 tools. Counted out of
#: the tool descriptions: no other number appears on the page. A code outside
#: this set escaping to an agent is a bug in this app.
DOCUMENTED_HTTP_STATUSES = frozenset({400, 403, 404, 409, 429})

#: How many characters of an agent-supplied id or expression are echoed back.
MAX_ECHO = 160


def _clip(value: Any) -> str:
    text = str(value)
    return text if len(text) <= MAX_ECHO else text[: MAX_ECHO - 1] + "…"


# ---------------------------------------------------------------------------
# Classes
# ---------------------------------------------------------------------------


class TeamsError(Exception):
    """Base class: a request the tenant refused to perform."""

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


class InvalidArgument(TeamsError):
    status = "INVALID_ARGUMENT"
    http_status = 400


class NotFound(TeamsError):
    status = "NOT_FOUND"
    http_status = 404


class PermissionDenied(TeamsError):
    status = "PERMISSION_DENIED"
    http_status = 403


class FailedPrecondition(TeamsError):
    status = "FAILED_PRECONDITION"
    http_status = 400


class Conflict(FailedPrecondition):
    """A documented 409. See decision E1."""

    http_status = 409


class Throttled(FailedPrecondition):
    """A documented 429. See decision E5 -- never raised by the core."""

    http_status = 429


# ---------------------------------------------------------------------------
# Generic factories
#
# Raise a factory, never a class: the factory is where the decision and its
# citation live, so a behaviour cannot be changed without editing the sentence
# that justifies it.
# ---------------------------------------------------------------------------


def invalid_argument(message: str, **details: Any) -> InvalidArgument:
    return InvalidArgument(message, **details)


def failed_precondition(message: str, **details: Any) -> FailedPrecondition:
    return FailedPrecondition(message, **details)


def permission_denied(message: str, **details: Any) -> PermissionDenied:
    return PermissionDenied(message, **details)


def conflict(message: str, **details: Any) -> Conflict:
    return Conflict(message, **details)


# ---------------------------------------------------------------------------
# NOT_FOUND -- one phrasing per resource kind, whatever the reason (E3)
# ---------------------------------------------------------------------------


def chat_not_found(chat_id: Any) -> NotFound:
    """``getChat``: "a 404 if the chat doesn't exist or isn't visible"."""
    return NotFound(
        f"Chat not found: {_clip(chat_id)}. The chat doesn't exist or isn't "
        f"visible to the caller.",
        chatId=_clip(chat_id),
    )


def chat_message_not_found(message_id: Any, *, chat_id: Any = None) -> NotFound:
    """``getChatMessage``: "a 404 if the message doesn't exist or is hidden"."""
    details: dict[str, Any] = {"messageId": _clip(message_id)}
    if chat_id is not None:
        details["chatId"] = _clip(chat_id)
    return NotFound(
        f"Message not found: {_clip(message_id)}. The message doesn't exist or "
        f"is hidden.",
        **details,
    )


def channel_message_not_found(
    message_id: Any, *, channel_id: Any = None
) -> NotFound:
    """``replyToChannelMessage``: "a 404 if the parent message isn't found"."""
    details: dict[str, Any] = {"messageId": _clip(message_id)}
    if channel_id is not None:
        details["channelId"] = _clip(channel_id)
    return NotFound(f"Message not found: {_clip(message_id)}.", **details)


def channel_not_found(channel_id: Any, *, team_id: Any = None) -> NotFound:
    """``getChannel``: "a 404 if the channel isn't found or the caller lacks
    access"."""
    details: dict[str, Any] = {"channelId": _clip(channel_id)}
    if team_id is not None:
        details["teamId"] = _clip(team_id)
    return NotFound(
        f"Channel not found: {_clip(channel_id)}. The channel isn't found or "
        f"the caller lacks access.",
        **details,
    )


def team_not_found(team_id: Any) -> NotFound:
    """``getTeam``: "Returns a 403 or 404 if the team is inaccessible."

    Both codes are documented for the same situation and we must pick one. E3
    picks 404, for the reason ``getChat`` and ``getChannel`` state outright:
    membership is what makes a team visible, so answering 403 would confirm the
    team exists to someone who is not in it.
    """
    return NotFound(
        f"Team not found: {_clip(team_id)}. The team doesn't exist or isn't "
        f"accessible to the caller.",
        teamId=_clip(team_id),
    )


def membership_not_found(membership_id: Any, *, channel_id: Any = None) -> NotFound:
    """``updateChannelMember``: "a 404 if member not found"."""
    details: dict[str, Any] = {"membershipId": _clip(membership_id)}
    if channel_id is not None:
        details["channelId"] = _clip(channel_id)
    return NotFound(f"Member not found: {_clip(membership_id)}.", **details)


def user_not_found(user_ref: Any) -> NotFound:
    """``listTeams``: "a 404 if the ID is invalid"."""
    return NotFound(
        f"User not found: {_clip(user_ref)}.", userId=_clip(user_ref)
    )


# ---------------------------------------------------------------------------
# 400 -- shape and state
# ---------------------------------------------------------------------------


def invalid_user_reference(value: Any, *, reason: str | None = None) -> InvalidArgument:
    """``addChatMember``: "a 400 error code for invalid user references"."""
    tail = f" {reason}" if reason else ""
    return InvalidArgument(
        f"Invalid user reference: {_clip(value)}.{tail}", userReference=_clip(value)
    )


def missing_body_content() -> InvalidArgument:
    """``postChannelMessage``: "a 400 if content is missing"; ``postMessage``
    "Needs chat-id and nonempty body.content"."""
    return InvalidArgument("body.content must be a nonempty string.")


def one_on_one_member_count(count: int) -> InvalidArgument:
    """``createChat``: "oneOnOne requires exactly two participants" ...
    "Returns a 400 if oneOnOne has the wrong member count"."""
    return InvalidArgument(
        f"A oneOnOne chat requires exactly two participants; got {count}.",
        chatType="oneOnOne",
        memberCount=count,
    )


def group_member_count(count: int) -> InvalidArgument:
    """``createChat``: "group requires more than two"."""
    return InvalidArgument(
        f"A group chat requires more than two participants; got {count}.",
        chatType="group",
        memberCount=count,
    )


def topic_on_one_on_one(chat_id: Any) -> FailedPrecondition:
    """``updateChat``: "the topic for group chats only. Fails with 400 if used
    on a one-on-one chat"."""
    return FailedPrecondition(
        "Topic can only be set on group chats; this chat is a one-on-one chat.",
        chatId=_clip(chat_id),
        chatType="oneOnOne",
    )


def members_required(tool: str) -> InvalidArgument:
    """``createPrivateChannel``: "Returns a 400 if the members are missing"."""
    return InvalidArgument(
        "You must include members when you create the channel.", tool=tool
    )


def owner_required_in_members() -> InvalidArgument:
    """``createPrivateChannel``: "the members list must have at least one
    owner". The page states the rule but attaches its 400 to the missing-members
    case only; the same code is used here because it is the same sentence's
    subject and no other code is offered.
    """
    return InvalidArgument("The members list must have at least one owner.")


def standard_channel_membership(channel_id: Any, *, tool: str) -> FailedPrecondition:
    """``addChannelMember``: "Fails on standard channels."

    **Decision (undocumented code).** That sentence names no status; the codes
    the same entry names are 409 and 403. Its sibling ``updateChannelMember``
    *does* state one for the identical situation -- "Returns a 400 if attempted
    on standard channels" -- so 400 is used for both. Choosing 403 instead would
    claim a permissions verdict the docs do not support, and would also violate
    E4: the caller can see the channel perfectly well.
    """
    return FailedPrecondition(
        "Standard channels inherit their membership from the team; "
        f"{tool} fails on standard channels.",
        channelId=_clip(channel_id),
        membershipType="standard",
    )


def standard_channel_role_update(channel_id: Any) -> FailedPrecondition:
    """``updateChannelMember``: "Standard channels inherit roles from the team
    and usually reject updates. Returns a 400 if attempted on standard
    channels."
    """
    return FailedPrecondition(
        "Standard channels inherit roles from the team; role updates are "
        "rejected on standard channels.",
        channelId=_clip(channel_id),
        membershipType="standard",
    )


def channel_archived(channel_id: Any, *, action: str) -> FailedPrecondition:
    """An archived channel refuses writes.

    **Decision (undocumented).** The MCP page never mentions archiving; the
    property comes from Graph (``channel.isArchived``, "Read-only"), and the
    seed contains an archived channel precisely so the case exists. 400 is used
    rather than 403 for the same reason as
    :func:`standard_channel_membership`: this is the target's *state*, not the
    caller's rights, and E4 reserves 403 for the latter.
    """
    return FailedPrecondition(
        f"Channel is archived and is read-only; cannot {action}.",
        channelId=_clip(channel_id),
        isArchived=True,
    )


def special_channel_restricted(display_name: Any, *, action: str) -> FailedPrecondition:
    """``updateChannel``: "Restrictions might apply to special channels like
    General."

    **Decision.** "Might apply" is all the page says, so the restriction itself
    is ours: renaming the team's first channel is refused. 400 for the state
    reason above; ``updateChannel`` does document a 400 "for invalid input".
    """
    return FailedPrecondition(
        f"Cannot {action} the special channel {_clip(display_name)!r}; "
        f"restrictions apply to the team's first channel.",
        displayName=_clip(display_name),
    )


def message_edit_disallowed(message_id: Any, *, reason: str) -> FailedPrecondition:
    """``updateChatMessage``: "Some system or compliance messages block editing.
    The operation returns a 403 or 400 if editing is disallowed."

    Both codes are documented for one situation, so the split is ours: the
    *message's own nature* (a system event, a soft-deleted message) is a 400
    here, and a caller who simply lacks the right gets
    :func:`message_edit_forbidden`'s 403. E4 draws the same line everywhere else.
    """
    return FailedPrecondition(
        f"Editing is disallowed for message {_clip(message_id)}: {reason}",
        messageId=_clip(message_id),
    )


def message_edit_forbidden(message_id: Any, *, reason: str) -> PermissionDenied:
    """The 403 arm of ``updateChatMessage``'s "a 403 or 400 if editing is
    disallowed"."""
    return PermissionDenied(
        f"Editing is not allowed for message {_clip(message_id)}: {reason}",
        messageId=_clip(message_id),
    )


def display_name_too_long(value: Any, *, maximum: int = 50) -> InvalidArgument:
    """``channel.displayName``: "The maximum length is 50 characters."."""
    return InvalidArgument(
        f"displayName exceeds the maximum length of {maximum} characters.",
        displayName=_clip(value),
        maxLength=maximum,
    )


# ---------------------------------------------------------------------------
# 400 -- the OData surface
#
# Each of these is the code the *naming tool* documents, so the phrasing differs
# per tool on purpose. Anything the evaluator cannot do faithfully must raise
# one of them: a silently-dropped $filter returns a superset, which no end-state
# diff reveals. That is this app's single most dangerous failure mode and
# apps/salesforce's README records the same lesson as its #1 gap.
# ---------------------------------------------------------------------------


def invalid_sort_expression(expression: Any, *, reason: str | None = None,
                            **details: Any) -> InvalidArgument:
    """``listChats``: "Returns a 400 for invalid sort expressions"."""
    tail = f" {reason}" if reason else ""
    return InvalidArgument(
        f"Invalid $orderby expression: {_clip(expression)}.{tail}",
        orderby=_clip(expression),
        **details,
    )


def invalid_query(expression: Any, *, reason: str | None = None,
                  **details: Any) -> InvalidArgument:
    """``listChatMessages``: "Errors include a 400 for bad queries"."""
    tail = f" {reason}" if reason else ""
    return InvalidArgument(
        f"Bad query: {_clip(expression)}.{tail}", query=_clip(expression), **details
    )


def invalid_query_option(option: Any, *, reason: str | None = None,
                         **details: Any) -> InvalidArgument:
    """``listChannelMessages``: "400 for invalid query options"."""
    tail = f" {reason}" if reason else ""
    return InvalidArgument(
        f"Invalid query option: {_clip(option)}.{tail}",
        option=_clip(option),
        **details,
    )


def unsupported_filter(expression: Any, *, reason: str | None = None,
                       **details: Any) -> InvalidArgument:
    """``getChannel``: "a 400 for unsupported filters"; ``listChannels``:
    "a 400 on invalid OData queries"."""
    tail = f" {reason}" if reason else ""
    return InvalidArgument(
        f"Unsupported $filter: {_clip(expression)}.{tail}",
        filter=_clip(expression),
        **details,
    )


def unsupported_select(properties: Iterable[Any], *, allowed: Iterable[str],
                       **details: Any) -> InvalidArgument:
    """No tool documents a $select failure mode; both tools that accept $select
    document a 400 for bad input, and refusing loudly is the standing rule."""
    unknown = [_clip(value) for value in properties]
    return InvalidArgument(
        f"Unsupported $select propert{'y' if len(unknown) == 1 else 'ies'}: "
        f"{', '.join(unknown)}.",
        select=unknown,
        supported=sorted(allowed),
        **details,
    )


def unsupported_expand(value: Any, *, supported: Iterable[str],
                       **details: Any) -> InvalidArgument:
    return InvalidArgument(
        f"Unsupported $expand: {_clip(value)}.",
        expand=_clip(value),
        supported=sorted(supported),
        **details,
    )


def invalid_top(value: Any, *, maximum: int | None = None) -> InvalidArgument:
    """$top bounds are Layer 2 only (README open question 7): chat messages 50
    max, channel messages 20 default / 50 max, channel members 100 / 999."""
    details: dict[str, Any] = {"top": _clip(value)}
    if maximum is not None:
        details["maximum"] = maximum
    hint = f" The maximum allowed $top value is {maximum}." if maximum else ""
    return InvalidArgument(f"Invalid $top value: {_clip(value)}.{hint}", **details)


def invalid_datetime_literal(value: Any, *, reason: str) -> InvalidArgument:
    """OData datetime literal semantics are unstated on the MCP page (README
    open question 10). ``service/odata_time.py`` owns the ruling; this is how it
    refuses everything outside it."""
    return InvalidArgument(
        f"Invalid datetime literal: {_clip(value)}. {reason}",
        literal=_clip(value),
    )


def invalid_page_token(token: Any) -> InvalidArgument:
    return InvalidArgument(
        f"Invalid continuation token: {_clip(token)}.", skiptoken=_clip(token)
    )


def page_token_mismatch() -> InvalidArgument:
    return InvalidArgument(
        "The continuation token does not match this request; tokens are only "
        "valid for the exact request that produced them."
    )


# ---------------------------------------------------------------------------
# 403 -- role and policy refusals inside a visible container (E4)
# ---------------------------------------------------------------------------


def policy_restricts_adding(user_ref: Any, *, container_id: Any = None,
                            reason: str | None = None) -> PermissionDenied:
    """``addChatMember``: "a 403 error code if policies restrict adding"."""
    details: dict[str, Any] = {"userReference": _clip(user_ref)}
    if container_id is not None:
        details["containerId"] = _clip(container_id)
    tail = f" {reason}" if reason else ""
    return PermissionDenied(
        f"Policies restrict adding {_clip(user_ref)}.{tail}", **details
    )


def owner_role_required(container_id: Any, *, action: str,
                        roles: Iterable[str] = ()) -> PermissionDenied:
    """``addChannelMember``: "a 403 if lacking permissions";
    ``updateChannelMember``: "a 403 if unauthorized";
    ``createPrivateChannel``: "a 403 if the caller doesn't have permissions"."""
    return PermissionDenied(
        f"The caller must be an owner of {_clip(container_id)} to {action}.",
        containerId=_clip(container_id),
        callerRoles=sorted(str(role) for role in roles),
        requiredRole="owner",
    )


def read_rights_required(container_id: Any, *, action: str) -> PermissionDenied:
    """``listChannels``: "Fails with a 403 if the caller lacks read rights"."""
    return PermissionDenied(
        f"The caller lacks read rights to {action}.",
        containerId=_clip(container_id),
    )


def team_setting_forbids(team_id: Any, *, setting: str,
                         action: str) -> PermissionDenied:
    """A team setting refuses the action.

    **Decision.** ``team.memberSettings.allowCreateUpdateChannels`` and friends
    are documented Graph properties ("Settings to configure whether members can
    perform certain actions, for example, create channels"); enforcing them is
    derivation, not invention, and the seed sets them differently on the two
    teams so the cell is reachable. 403 is right here under E4: the caller can
    see the team, the tenant refuses the action.
    """
    return PermissionDenied(
        f"The team's {setting} setting does not allow the caller to {action}.",
        teamId=_clip(team_id),
        setting=setting,
    )


def scope_denied(scope: str, *, tool: str) -> PermissionDenied:
    """The two tools that name a Graph permission in their own prose:
    ``deleteChatMessage`` "Returns a 403 without Chat.ReadWrite" and
    ``postChannelMessage`` "Returns a 403 without ChannelMessage.Send".

    **Never raised.** The MCP page publishes one tenant-wide scope
    (``McpServers.Teams.All``) and no per-tool scope model (README open question
    18), so the mock has no way to be missing a scope. Kept because the sentences
    exist and a future scope model would land here rather than somewhere new.
    """
    return PermissionDenied(
        f"{tool} requires the {scope} permission.", scope=scope, tool=tool
    )


# ---------------------------------------------------------------------------
# 409
# ---------------------------------------------------------------------------


def member_already_present(user_ref: Any, *, container_id: Any) -> Conflict:
    """``addChatMember`` / ``addChannelMember``: "a 409 ... if the member is
    already present"."""
    return Conflict(
        f"{_clip(user_ref)} is already a member of {_clip(container_id)}.",
        userReference=_clip(user_ref),
        containerId=_clip(container_id),
    )


def duplicate_channel_name(display_name: Any, *, team_id: Any) -> Conflict:
    """``updateChannel``: "a 409 on duplicate names"; ``createPrivateChannel``:
    "a 409 for duplicate names"; ``createChannel``: "Duplicates or invalid
    membership cause a 400 or 409".

    **This is the E3a exception -- read E3a in the module docstring before
    changing anything here.** The uniqueness scan deliberately covers channels
    the caller cannot see, so this 409 is an existence oracle for private
    channel names. That is kept on purpose, as fidelity to Graph's team-wide
    uniqueness, and it is pinned by tests and a mutation.
    """
    return Conflict(
        f"A channel named {_clip(display_name)!r} already exists in this team.",
        displayName=_clip(display_name),
        teamId=_clip(team_id),
    )


def chat_already_exists(chat_id: Any, *, participants: Iterable[str] = ()) -> Conflict:
    """``createChat``: "409 if the same participants already have a chat".

    Preserved contradiction (README open question 15): Graph's ``chat: post``
    documents the same request as get-or-create. The MCP page says 409 and the
    MCP page wins for behaviour an agent observes through *these* tools.
    """
    return Conflict(
        "A chat with the same participants already exists.",
        chatId=_clip(chat_id),
        participants=sorted(str(value) for value in participants),
    )


def message_update_conflict(message_id: Any, *, reason: str | None = None) -> Conflict:
    """``updateChatMessage``: "or a 409 for conflicts"."""
    tail = f" {reason}" if reason else ""
    return Conflict(
        f"Conflicting update for message {_clip(message_id)}.{tail}",
        messageId=_clip(message_id),
    )


# ---------------------------------------------------------------------------
# 429 -- see decision E5
# ---------------------------------------------------------------------------


def throttled(*, tool: str, reason: str | None = None) -> Throttled:
    tail = f" {reason}" if reason else ""
    return Throttled(f"Request throttled.{tail}", tool=tool)


# ---------------------------------------------------------------------------
# Test aid
# ---------------------------------------------------------------------------


def documented_http_statuses(tool_name: str) -> frozenset[int]:
    """The HTTP codes ``schema.py`` recorded for one tool, as integers.

    Lets a test assert the discipline this module is built around: a tool may
    only answer with a code its own description publishes. Returns an empty set
    if ``schema.py`` cannot be imported (the service package is importable on
    its own, by design).
    """
    try:  # pragma: no cover - import shape depends on sys.path
        import schema  # type: ignore
    except Exception:  # noqa: BLE001
        return frozenset()
    for tool in schema.mcp_tools():
        if tool["name"] != tool_name:
            continue
        codes = tool.get("_meta", {}).get("microsoft.documentedErrors", []) or []
        found = set()
        for entry in codes:
            # schema.py records these as {"code": 409, "condition": "..."}.
            value = entry.get("code") if isinstance(entry, dict) else entry
            try:
                found.add(int(value))
            except (TypeError, ValueError):
                continue
        return frozenset(found)
    return frozenset()
