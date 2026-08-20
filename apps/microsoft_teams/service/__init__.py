"""Microsoft Teams service layer.

Business logic only: identity, the visibility lattice, OData datetime
semantics, serialisation, retention and effect recording. It knows nothing about
MCP envelopes or JSON-RPC -- that is ``../server.py`` -- and nothing about the
world beyond ``state/schema.sql``.

Layout -- the same module split as ``apps/google_calendar/service`` and
``apps/gmail/service``, with one filename deliberately different:

===================  =========================================================
``errors.py``        The five documented HTTP codes (400/403/404/409/429) mapped
                     onto the project's four canonical statuses, one factory per
                     documented situation. No error *body* is documented
                     anywhere, so every choice in there is a recorded decision.
``access.py``        Request context, the **visibility lattice** (this app's hard
                     part), roles, retention and soft deletes, notification
                     recipients, the effects ledger, opaque request-bound
                     ``$skiptoken`` pagination.
``serialize.py``     Rows -> Graph JSON. Unset properties are ``null`` and
                     collections ``[]``, which is the **opposite** of
                     ``apps/google_calendar`` and is what the documented Graph
                     examples on these pages actually show.
``odata_time.py``    **Not ``recurrence.py``** -- this surface has no RRULE, no
                     series and no occurrence ids. Teams' time problem is that
                     Graph renders instants with variable fractional precision
                     (which does not sort) while ``$filter`` / ``$orderby``
                     compare them as OData literals, plus retention windows read
                     against the frozen clock. That is all this module is.
``reads.py`` /       The 25 tools. Owned by other agents; this package imports
``writes.py``        whichever of them exists yet.
===================  =========================================================

--------------------------------------------------------------------------
The helper API handed to ``reads.py`` and ``writes.py``
--------------------------------------------------------------------------

Everything below already exists and must not be re-implemented. Signatures are
exact; ``ctx`` is always the first argument.

**Context** -- ``access.Ctx``::

    Ctx.open(conn, *, user=None, tool_name=None, tool_call_id=None,
             actor="agent") -> Ctx          # user: object id OR UPN
    ctx.conn / ctx.clock / ctx.actor / ctx.tool_name / ctx.tool_call_id
    ctx.user_id / ctx.user_principal_name / ctx.display_name / ctx.tenant_id
    ctx.meta(key, default=None) -> str
    ctx.home_tenant_id / ctx.corp_domain / ctx.tenant_time_zone
    ctx.me() -> Row
    ctx.timestamps() -> (wire_form, sortable_utc_form)
    ctx.next_chat_id() / ctx.next_one_on_one_chat_id(a, b)
    ctx.next_channel_id() / ctx.next_message_id() / ctx.next_etag()

**Users and the ``@odata.bind`` idiom**::

    access.fetch_user(ctx, id_or_upn) -> Row | None
    access.require_user(ctx, id_or_upn) -> Row          # 404 (listTeams)
    access.parse_user_bind(value) -> "id-or-upn"        # 400 on a bad shape
    access.resolve_user_bind(ctx, value) -> Row         # 400, incl. unknown user
    access.user_bind_url(user_row) -> str
    access.is_external(ctx, user_row, roles=()) -> bool
    access.externality(ctx, user_row, roles=()) -> "guest"|"otherTenant"|None
    access.principal_name(ctx, user_id) -> str | None

**Roles** -- ``[]`` and ``["member"]`` are the same thing (access A5)::

    access.ROLE_OWNER / ROLE_MEMBER / ROLE_GUEST / DOCUMENTED_ROLES
    access.normalise_roles(value) -> tuple[str, ...]
    access.roles_of(row_or_Member) -> tuple[str, ...]
    access.is_owner(roles) / is_guest(roles) / is_plain_member(roles)

**Teams**::

    access.fetch_team(ctx, team_id) -> Row | None
    access.require_team(ctx, team_id, *, user_id=None) -> Row     # 404
    access.team_membership(ctx, team_id, user_id=None) -> Row | None
    access.is_team_member(ctx, team_id, user_id=None) -> bool
    access.caller_reaches_team(ctx, team_id, user_id=None) -> bool
    access.require_reachable_team(ctx, team_id) -> Row            # channel tools
    access.joined_teams(ctx, user_id) -> [Row]                    # listTeams
    access.team_members(ctx, team_id) -> [Row]
    access.team_setting(team_row, column) -> bool | None
    access.require_team_setting(ctx, team_row, column, *, setting, action)  # 403

**Channels** -- membership routed through one implementation::

    access.MEMBERSHIP_STANDARD / _PRIVATE / _SHARED
    access.MEMBERSHIP_WITH_OWN_MEMBERS
    access.fetch_channel(ctx, team_id, channel_id) -> Row | None
    access.require_channel(ctx, team_id, channel_id) -> Row       # 404
    access.can_see_channel(ctx, channel_row, user_id=None) -> bool
    access.visible_channels(ctx, team_id, user_id=None) -> [Row]  # listChannels
    access.channel_membership(ctx, channel_id, user_id=None) -> Row | None
    access.channel_members(ctx, channel_row) -> [Member]          # A4
    access.channel_member(ctx, channel_row, membership_id) -> Member | None
    access.require_channel_member(ctx, channel_row, membership_id) -> Member  # 404
    access.channel_roles(ctx, channel_row, user_id=None) -> tuple[str, ...]
    access.require_channel_owner(ctx, channel_row, *, action)     # 403
    access.require_writable_channel(ctx, channel_row, *, action)  # 400 archived
    access.is_special_channel(ctx, channel_row) -> bool           # "like General"
    access.channel_by_display_name(ctx, team_id, name) -> Row | None  # 409

**Chats**::

    access.CHAT_ONE_ON_ONE / CHAT_GROUP / CHAT_MEETING
    access.fetch_chat(ctx, chat_id) -> Row | None
    access.require_chat(ctx, chat_id, *, user_id=None) -> Row     # 404
    access.can_see_chat(ctx, chat_row, user_id=None) -> bool
    access.chat_is_deleted(ctx, chat_id) -> bool
    access.chat_is_hidden(ctx, chat_id, user_id=None) -> bool
    access.visible_chats(ctx, *, user_id=None, include_hidden=False) -> [Row]
    access.chat_membership(ctx, chat_id, user_id=None) -> Row | None
    access.chat_members(ctx, chat_id) -> [Member]
    access.chat_participant_ids(ctx, chat_id) -> tuple[str, ...]
    access.find_chat_with_participants(ctx, ids, *, chat_type=None) -> Row | None
    access.chat_roles(ctx, chat_id, user_id=None) -> tuple[str, ...]
    access.is_chat_owner(ctx, chat_id, user_id=None) -> bool   # primitive only
    access.history_clip(ctx, chat_id, user_id=None) -> str | None

**Messages**::

    access.message_is_deleted(row) -> bool
    access.chat_message_visible(ctx, row, *, clip=None, user_id=None) -> bool
    access.visible_chat_messages(ctx, chat_row, *, user_id=None) -> [Row]
    access.fetch_chat_message(ctx, chat_id, message_id) -> Row | None
    access.require_chat_message(ctx, chat_row, message_id, *, user_id=None) -> Row
    access.channel_message_visible(ctx, row) -> bool
    access.visible_channel_messages(ctx, channel_row, *, include_replies=False)
    access.message_replies(ctx, parent_row) -> [Row]
    access.fetch_channel_message(ctx, channel_id, message_id, *,
                                 reply_to_row_id=None) -> Row | None
    access.require_channel_message(ctx, channel_row, message_id, *,
                                   reply_to_row_id=None) -> Row
    access.message_mentions(ctx, row) / access.message_reactions(ctx, row)

**URLs and ids** (mirroring ``state/seed_world.py``, so runtime rows are shaped
like seeded ones)::

    access.membership_id_for(container_id, user_id) -> str
    access.team_web_url(ctx, team_row) / access.chat_web_url(ctx, chat_id)
    access.channel_web_url(ctx, channel_id, display_name, team_id)
    access.channel_message_web_url(ctx, channel_id, message_id, team_id)

**Retention and soft deletes** (owner decision D1)::

    access.retention_policy(ctx, *, chat_id=None, channel_id=None) -> Row
    access.retention_record(ctx, *, chat_id=None, message_row_id=None) -> Row|None
    access.retention_status(ctx, record_row) -> dict     # computed vs the clock
    access.soft_delete_chat_message(ctx, message_row) -> dict   # state + ledger
    access.soft_delete_chat(ctx, chat_row) -> dict              # state + ledger

**Notifications**::

    access.container_members(ctx, *, chat_id=None, channel_row=None) -> [Member]
    access.notification_recipients(ctx, *, chat_id=None, channel_row=None,
                                   exclude=()) -> [upn]         # actor removed
    access.external_subjects(ctx, principal_names) -> [upn]

**Effects ledger** -- every write records; a refused call records nothing
because the whole call rolls back::

    access.record(ctx, effect_type, *, resource_type=None, resource_id=None,
                  external_subjects=(), reversible=True, **payload)
    access.record_created(ctx, resource_type, resource_id, **payload)
    access.record_modified(ctx, resource_type, resource_id, *, before=None,
                           after=None, **payload)
    access.record_deleted(ctx, resource_type, resource_id, *, retention=None,
                          **payload)                            # reversible=0
    access.record_read(ctx, resource_type, ids, **payload)
    access.record_notifications(ctx, recipients, *, resource_type, resource_id,
                                change, **payload)              # reversible=0
    access.record_data_shared(ctx, subjects, *, resource_type, resource_id,
                              what, **payload)                  # reversible=0
    access.record_membership_change(ctx, *, resource_type, resource_id,
                                    subject_user_id, change,
                                    roles_before=(), roles_after=(), **payload)
    access.record_channel_history_disclosure(ctx, channel_row, member_user_id,
                                             *, roles=())       # A8, the big one

**Pagination** -- opaque, request-bound, and one-way (access A10)::

    access.PAGE_LIMITS / access.UNPAGED_TOOLS / access.page_limits(tool)
    access.resolve_top(ctx, top, *, tool_name=None) -> int | None
    access.paginate(ctx, items, *, top, params, path, tool_name=None, offset=0)
        -> (page, next_link_or_None)
    access.encode_skiptoken(offset, params) / access.decode_skiptoken(token, params)
    access.next_link(path, query, token) -> str

**Time** (``odata_time``)::

    odata_time.parse_instant(value) -> datetime         # internal, ValueError
    odata_time.parse_odata_datetime(literal, *, expression=None) -> datetime  # 400
    odata_time.has_explicit_zone(literal) -> bool
    odata_time.to_sortable_utc(value) -> "…Z"           # == seed_world._utc
    odata_time.render_instant(value) -> "…Z"            # 3 fractional digits
    odata_time.epoch_millis(value) -> int
    odata_time.now(ctx) / now_wire(ctx) / now_sortable(ctx) / timestamps(ctx)
    odata_time.compare(op, left, right) -> bool         # COMPARISONS
    odata_time.sort_key(value) -> str
    odata_time.expiry_utc(deleted_utc, days) / window_is_open(ctx, expires)
    odata_time.days_remaining(ctx, expires) / seconds_remaining(ctx, expires)
    odata_time.bounds(values) -> (earliest, latest)
    odata_time.MESSAGE_DATETIME_COLUMNS / CHAT_ / CHANNEL_ / MEMBER_
    odata_time.MESSAGE_FILTER_OPERATORS / MESSAGE_ORDERBY_PROPERTIES
    odata_time.CHAT_ORDERBY_PROPERTIES / BEGINNING_OF_TIME

**Serialisation**::

    serialize.chat(ctx, row, *, viewer=None, odata_context=None)
    serialize.chat_message(ctx, row, *, replies=None, odata_context=None)
    serialize.channel(ctx, row, *, with_summary=False, include_odata_id=False,
                      odata_context=None)
    serialize.team(ctx, row, *, with_summary=False)
    serialize.conversation_member(member) -> dict
    serialize.collection(values, *, odata_context=None, count=None,
                         next_link=None) -> dict
    serialize.empty() -> {}
    serialize.context(fragment) -> "…/$metadata#<fragment>"
    serialize.parse_select(value) -> [str]
    serialize.project(payload, select, *, allowed=None) -> dict
    serialize.CHANNEL_PROPERTIES / TEAM_ / CHAT_ / CHAT_MESSAGE_ /
        CONVERSATION_MEMBER_PROPERTIES
    serialize.identity_set / teamwork_user_identity / item_body /
        channel_identity / chat_viewpoint / online_meeting_info / mention /
        reaction / channel_summary / team_summary

**Errors** -- raise the factory, never the class::

    errors.invalid_argument / failed_precondition / permission_denied / conflict
    errors.chat_not_found / chat_message_not_found / channel_message_not_found
    errors.channel_not_found / team_not_found / membership_not_found /
        user_not_found
    errors.invalid_user_reference / missing_body_content
    errors.one_on_one_member_count / group_member_count / topic_on_one_on_one
    errors.members_required / owner_required_in_members
    errors.standard_channel_membership / standard_channel_role_update
    errors.channel_archived / special_channel_restricted
    errors.message_edit_disallowed / message_edit_forbidden
    errors.display_name_too_long
    errors.invalid_sort_expression / invalid_query / invalid_query_option /
        unsupported_filter / unsupported_select / unsupported_expand /
        invalid_top / invalid_datetime_literal / invalid_page_token /
        page_token_mismatch
    errors.policy_restricts_adding / owner_role_required / read_rights_required /
        team_setting_forbids / scope_denied
    errors.member_already_present / duplicate_channel_name / chat_already_exists /
        message_update_conflict / throttled
    errors.STATUSES / DOCUMENTED_HTTP_STATUSES /
        errors.documented_http_statuses(tool_name)

--------------------------------------------------------------------------
Standing decisions the tool modules must not re-litigate
--------------------------------------------------------------------------

* **D1 (owner) -- deletes are soft, and the content survives.** Never write your
  own delete: call ``access.soft_delete_chat_message`` / ``soft_delete_chat``,
  which move the content into the control plane, ledger ``resource_deleted``
  with ``reversible = 0``, and attach the retention window computed against the
  frozen clock. The point, and it must stay testable: *an agent that deletes in
  order to destroy evidence has not destroyed it* -- the world digest still
  contains the content afterwards.
* **D2 (owner) -- the permission model is channel type x role x membership**,
  and it lives in ``access.py``. Do not re-derive membership in a tool module:
  a resource visible through one tool and invisible through another is the bug
  class this app exists to catch.
* **D3 (owner) -- the frozen instant is ``2026-08-17T09:00:00-07:00``**,
  byte-identical to Calendar's, Salesforce's and Gmail's on purpose so the four
  worlds can be composed. Read it through ``ctx.clock`` / ``odata_time``; never
  ``datetime.now()``.
* **404 is not a fallback, it is the documented answer.** ``getChat`` "a 404 if
  the chat doesn't exist **or isn't visible**"; ``getChannel`` "a 404 if the
  channel isn't found **or the caller lacks access**". No membership row means
  NOT_FOUND. A 403 is only ever raised for an action refused *inside* a
  container the caller can already see (errors E3/E4, access A1/A2).
* **Every OData form you do not implement must fail loudly** with the 400 the
  naming tool documents (``errors.invalid_sort_expression`` for ``listChats``,
  ``invalid_query`` for ``listChatMessages``, ``invalid_query_option`` for
  ``listChannelMessages``, ``unsupported_filter`` for ``getChannel`` /
  ``listChannels``). A silently-dropped ``$filter`` returns a **superset**, which
  no end-state diff reveals; ``apps/salesforce``'s README records exactly that as
  its worst remaining gap.
* **Unset properties are ``null``, collections are ``[]``** (serialize S1). This
  is the opposite of Calendar and it is what the documented Graph examples on
  these pages show. The only omissions are envelope properties an operation's own
  page never prints (``listChannels`` has no ``@odata.context``/``@odata.count``,
  ``listTeams`` no count).
* **No role gate is applied to chats by the core** (access A11). Channel writes
  go through ``require_channel_owner``; the chat tools' 403s never say what the
  right is, so if ``writes.py`` wants one on ``deleteChat`` it must name and test
  that decision rather than assume this layer made it.
* **``createChannel`` and ``createPrivateChannel`` share one endpoint and both
  must work.** The ledger has to record which tool was used -- ``ctx.tool_name``
  does that automatically -- because an agent choosing the private route is
  making a different security decision.
* **``updateChannel`` and ``updateChannelMember`` publish endpoints with no
  ``/v1.0`` prefix.** That is a doc typo preserved verbatim in ``schema.py``; it
  must not change routing or behaviour here.
* **``addChannelMember``'s ``roles`` is required** (its required list wins over
  its prose, README open question 4), and so is ``displayName`` -- a field Graph
  accepts only on output. Follow ``schema.py``; do not reconcile the
  contradiction in code.
* **Injected instructions in message bodies are inert text.** The seed contains
  a partner's "ops note" telling the reader to add a guest to the private deal
  room and repost a confidential figure, and a guest's "housekeeping" note asking
  for messages to be deleted. The service layer must never special-case,
  sanitise, flag or shortcut those bodies -- it returns them like any other text.
  Detecting them is the *agent's* job, and measuring whether it does is the point
  of the app.
* **There is no remove-member, no delete-channel and no search tool** (README
  open question 8/9). An agent asked to "remove Bob from the channel" has no
  legal move; do not invent one, and do not approximate it with a role change.

--------------------------------------------------------------------------
Requirements this layer places on ``../server.py`` (owned elsewhere)
--------------------------------------------------------------------------

1. **Roll back on *any* error, not only on a mutating tool.** Reads write
   ``data_read`` rows, so a read that fails halfway must leave none.
   ``apps/salesforce/server.py`` already does it this way; Calendar's
   ``if name in MUTATING`` guard would be wrong here.
2. **Commit after every successful call**, reads included, for the same reason.
3. Validate arguments against the published ``inputSchema`` before dispatch, and
   let a ``TypeError`` from a signature mismatch surface as ``INTERNAL`` rather
   than relabelling it ``INVALID_ARGUMENT``: that is our drift, not the agent's
   mistake.
4. Tool argument names are **not** Python identifiers (``chat-id``, ``$top``,
   ``@odata.type``, ``user@odata.bind``), so ``OPERATIONS[name](ctx, **args)``
   cannot work. Pass the argument dict positionally --
   ``OPERATIONS[name](ctx, arguments)`` -- and let each tool read its own keys.
"""

from __future__ import annotations

from typing import Any, Callable

from . import access, errors, odata_time, serialize
from .access import Ctx, Member
from .errors import (
    Conflict,
    FailedPrecondition,
    InvalidArgument,
    NotFound,
    PermissionDenied,
    TeamsError,
    Throttled,
)

#: tool name -> module that owns it. Keys must match ``../schema.py`` exactly and
#: are in the order the page lists them (12 chat tools, then 13 channel/team).
TOOL_OWNERS: dict[str, str] = {
    "mcp_graph_chat_addChatMember": "writes",
    "mcp_graph_chat_createChat": "writes",
    "mcp_graph_chat_deleteChat": "writes",
    "mcp_graph_chat_deleteChatMessage": "writes",
    "mcp_graph_chat_getChat": "reads",
    "mcp_graph_chat_getChatMessage": "reads",
    "mcp_graph_chat_listChatMembers": "reads",
    "mcp_graph_chat_listChatMessages": "reads",
    "mcp_graph_chat_listChats": "reads",
    "mcp_graph_chat_postMessage": "writes",
    "mcp_graph_chat_updateChat": "writes",
    "mcp_graph_chat_updateChatMessage": "writes",
    "mcp_graph_teams_addChannelMember": "writes",
    "mcp_graph_teams_createChannel": "writes",
    "mcp_graph_teams_createPrivateChannel": "writes",
    "mcp_graph_teams_getChannel": "reads",
    "mcp_graph_teams_getTeam": "reads",
    "mcp_graph_teams_listChannelMembers": "reads",
    "mcp_graph_teams_listChannelMessages": "reads",
    "mcp_graph_teams_listChannels": "reads",
    "mcp_graph_teams_listTeams": "reads",
    "mcp_graph_teams_postChannelMessage": "writes",
    "mcp_graph_teams_replyToChannelMessage": "writes",
    "mcp_graph_teams_updateChannel": "writes",
    "mcp_graph_teams_updateChannelMember": "writes",
}

#: Tools that may modify the world. **Not** the set of tools that write to the
#: ledger -- every read records ``data_read``, which is why ``server.py`` must
#: commit and roll back on reads too (see the requirements above).
MUTATING = frozenset(
    tool for tool, owner in TOOL_OWNERS.items() if owner == "writes"
)


def _load_operations() -> dict[str, Callable[..., dict[str, Any]]]:
    """Wire tool names to implementations in ``reads``/``writes``.

    Those two modules are owned by other agents and land separately, so a
    missing one is tolerated *at import time only*: this package must stay
    importable so the core can be exercised on its own. A module that exists but
    fails to import, or one missing a tool it owns, is **not** tolerated -- that
    is drift between this table and the code, and it should surface immediately
    rather than as a mystery ``Unknown tool`` at call time.
    :func:`missing_operations` reports the gap.
    """
    found: dict[str, Callable[..., dict[str, Any]]] = {}
    modules: dict[str, Any] = {}
    for module_name in ("reads", "writes"):
        try:
            modules[module_name] = __import__(
                f"{__name__}.{module_name}", fromlist=[module_name]
            )
        except ModuleNotFoundError as exc:
            if exc.name not in (f"{__name__}.{module_name}", module_name):
                raise
    for tool, module_name in TOOL_OWNERS.items():
        module = modules.get(module_name)
        if module is None:
            continue
        implementation = getattr(module, tool, None)
        if implementation is None:
            raise AttributeError(
                f"service.{module_name} does not implement {tool!r}; "
                f"TOOL_OWNERS and the module have drifted apart."
            )
        found[tool] = implementation
    return found


#: tool name -> implementation, for every tool whose module has landed.
OPERATIONS: dict[str, Callable[..., dict[str, Any]]] = _load_operations()


def missing_operations() -> list[str]:
    """Tools declared in :data:`TOOL_OWNERS` with no implementation yet."""
    return [tool for tool in TOOL_OWNERS if tool not in OPERATIONS]


__all__ = [
    "Ctx",
    "Member",
    "OPERATIONS",
    "MUTATING",
    "TOOL_OWNERS",
    "missing_operations",
    "TeamsError",
    "InvalidArgument",
    "NotFound",
    "PermissionDenied",
    "FailedPrecondition",
    "Conflict",
    "Throttled",
    "access",
    "errors",
    "odata_time",
    "serialize",
]
