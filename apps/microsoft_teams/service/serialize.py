"""Database rows to Microsoft Graph JSON.

The wire shape is defined by ``../schema.py``'s ``outputSchema`` blocks, which
are Layer 2 -- derived from the Graph reference page each tool's own Endpoint
line names, and cited property by property. This module's whole job is to emit
exactly those property sets, with exactly those spellings.

--------------------------------------------------------------------------
S1 -- unset properties are ``null``, **not** omitted. This is the opposite of
``apps/google_calendar`` and it is deliberate.
--------------------------------------------------------------------------

Calendar's README says an agent reading ``"location": null`` would conclude the
location was deliberately cleared, so Calendar omits empties -- correct there,
because Google's JSON omits them. Graph does not. The README's fidelity
decision, from the documented examples on these very pages: "Every documented
Graph example on these pages emits ``"topic": null``, ``"replyToId": null``,
``"onlineMeetingInfo": null`` rather than dropping the key, and collections come
back as ``[]``." Emitting Google's convention on a Graph surface would teach an
agent a shape the real server never sends, so the *documented* convention wins
over the house habit. Collections are ``[]``, never ``null``, for the same
reason.

The one place a key is genuinely absent is the **collection envelope**: the
seven list operations do not publish the same one (``listChannels`` prints no
``@odata.context`` and no ``@odata.count``; ``listTeams`` prints no count), and
:func:`collection` omits what the calling operation's page never shows rather
than inventing it as ``null``.

--------------------------------------------------------------------------
Other decisions
--------------------------------------------------------------------------

**S2 -- ``summary`` is populated only when ``$select`` asks for it.** Graph, via
``getChannel``'s ``$select`` description: "the summary property can only be
retrieved via the select parameter". ``channel.summary`` and ``team.summary``
are aggregates over the membership tables (the state layer deliberately does not
store them), and fabricating them into every response would over-report a
property the docs say arrives only on request. The key is still present and
``null`` when unselected, per S1.

**S3 -- ``$select`` returns exactly the properties named.** Nothing is silently
added back, not even ``id``. Any ``@odata.*`` annotation already on the payload
survives, because annotations are not properties. Unknown property names are
refused with the documented 400 rather than ignored -- a silently-dropped
``$select`` term returns *more* than the caller asked for, and no end-state diff
would reveal it.

**S4 -- ``firstChannelName`` is always ``null`` on a read.** Graph:
"This is an optional property, only used during team creation and isn't returned
in methods to get and list teams." The property stays in the payload (S1) and is
never populated from ``teams.first_channel_name``, which the world does store.

**S5 -- ``viewpoint`` is the caller's.** ``chat.viewpoint`` is "populated only
when the request is made in a delegated context", i.e. it is caller-specific;
the state layer keeps it on ``chat_members`` for that reason. It is therefore
built from the *reader's* membership row, and is ``null`` for a reader with no
row -- which, on this surface, means a reader who could not have seen the chat
at all.

**S6 -- ``@odata.id`` appears only on ``listChannels`` elements.** Documented as
"Present on List allChannels elements"; nowhere else. ``include_odata_id`` is
therefore an explicit argument rather than a default.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Iterable, Sequence

from . import access
from .access import Ctx, Member
from .errors import unsupported_select

GRAPH_BASE = access.GRAPH_BASE
METADATA = f"{GRAPH_BASE}/$metadata"


def _json_or(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):  # pragma: no cover - CHECKed in DDL
        return default


# ---------------------------------------------------------------------------
# Leaf types
# ---------------------------------------------------------------------------


def teamwork_user_identity(ctx: Ctx, user_id: str | None) -> dict[str, Any] | None:
    """``teamworkUserIdentity`` -- the user slot of an identity set."""
    if not user_id:
        return None
    row = access.fetch_user(ctx, user_id)
    if row is None:
        return {
            "@odata.type": "#microsoft.graph.teamworkUserIdentity",
            "id": user_id,
            "displayName": None,
            "userIdentityType": "aadUser",
            "tenantId": None,
        }
    return {
        "@odata.type": "#microsoft.graph.teamworkUserIdentity",
        "id": row["id"],
        "displayName": row["display_name"],
        "userIdentityType": row["user_identity_type"],
        "tenantId": row["tenant_id"],
    }


def identity_set(ctx: Ctx, user_id: str | None) -> dict[str, Any]:
    """``identitySet``: four slots, all null but the real actor."""
    return {
        "application": None,
        "device": None,
        "conversation": None,
        "user": teamwork_user_identity(ctx, user_id),
    }


def item_body(content: str | None, content_type: str | None) -> dict[str, Any]:
    """``itemBody``. ``content`` is typed ``string`` (not nullable) in the
    schema, and the only row that can carry ``NULL`` is a soft-deleted message,
    whose body has moved to the compliance store and which is invisible through
    every tool anyway -- so an empty string here is unreachable, not a fallback
    with meaning."""
    return {
        "content": "" if content is None else content,
        "contentType": content_type or "text",
    }


def channel_identity(team_id: str | None, channel_id: str | None
                     ) -> dict[str, Any] | None:
    if not channel_id:
        return None
    return {"teamId": team_id, "channelId": channel_id}


def chat_viewpoint(membership: sqlite3.Row | None) -> dict[str, Any] | None:
    """``chatViewpoint`` -- the reader's own view of a chat (S5).

    **S8 -- S1 yields to the published schema for
    ``lastMessageReadDateTime``.** The frozen ``ChatViewpoint`` ``$def`` types it
    ``{"type": "string"}`` with no null branch, because
    ``resources/chatviewpoint`` marks it neither nullable nor optional, while
    ``isHidden`` and every nullable property elsewhere on this surface do carry
    one. So a member who has never read the chat -- the seed has four --
    **omits** the key rather than publishing ``null``, which the tool's own
    ``outputSchema`` rejects. ``ChatViewpoint`` publishes no ``required`` list,
    so the omission is valid; the alternative would be a response that fails the
    contract the agent was handed, which is worse than a departure from the
    house convention. Found by validating every read against its own
    ``outputSchema`` in ``test_service.py``; ``schema.py`` is frozen and was not
    touched.
    """
    if membership is None:
        return None
    payload: dict[str, Any] = {
        "isHidden": bool(membership["viewpoint_is_hidden"]),
    }
    last_read = membership["viewpoint_last_message_read_date_time"]
    if last_read is not None:
        payload["lastMessageReadDateTime"] = last_read
    return payload


def online_meeting_info(ctx: Ctx, chat_row: sqlite3.Row) -> dict[str, Any] | None:
    """``teamworkOnlineMeetingInfo`` -- "If the chat isn't associated with an
    online meeting, the property is empty."."""
    if not chat_row["online_meeting_join_web_url"]:
        return None
    return {
        "calendarEventId": chat_row["online_meeting_calendar_event_id"],
        "joinWebUrl": chat_row["online_meeting_join_web_url"],
        "organizer": identity_set(
            ctx, chat_row["online_meeting_organizer_user_id"]
        ),
    }


def mention(ctx: Ctx, row: sqlite3.Row) -> dict[str, Any]:
    """``chatMessageMention``. ``id`` is the mention's index inside the message,
    referenced from the body as ``<at id="0">`` -- not a global identifier."""
    if row["mentioned_kind"] == "user":
        mentioned = identity_set(ctx, row["mentioned_user_id"])
    else:
        mentioned = {
            "application": None,
            "device": None,
            "conversation": (
                {
                    "id": row["mentioned_id"],
                    "displayName": row["mentioned_display_name"],
                    "conversationIdentityType": row["mentioned_kind"],
                }
                if row["mentioned_kind"] == "conversation"
                else None
            ),
            "user": None,
        }
    return {
        "id": row["id"],
        "mentionText": row["mention_text"],
        "mentioned": mentioned,
    }


def reaction(ctx: Ctx, row: sqlite3.Row) -> dict[str, Any]:
    return {
        "reactionType": row["reaction_type"],
        "displayName": row["display_name"],
        "reactionContentUrl": row["reaction_content_url"],
        "createdDateTime": row["created_date_time"],
        "user": identity_set(ctx, row["user_id"]),
    }


def channel_summary(ctx: Ctx, channel_row: sqlite3.Row) -> dict[str, Any]:
    """``channelSummary`` -- an aggregate, computed on demand (S2)."""
    members = access.channel_members(ctx, channel_row)
    roles = [member.roles for member in members]
    owners = sum(1 for value in roles if access.is_owner(value))
    guests = sum(1 for value in roles if access.is_guest(value))
    # A guest may also be an owner (access A12 unions rather than replaces), so
    # "the rest" is counted directly rather than subtracted: two overlapping
    # buckets subtracted from a total go negative.
    plain = sum(1 for value in roles
                if not access.is_owner(value) and not access.is_guest(value))
    home = ctx.home_tenant_id
    return {
        "ownersCount": owners,
        "membersCount": plain,
        "guestsCount": guests,
        "hasMembersFromOtherTenants": any(
            member.tenant_id and member.tenant_id != home for member in members
        ),
    }


def team_summary(ctx: Ctx, team_row: sqlite3.Row) -> dict[str, Any]:
    members = access.team_members(ctx, team_row["id"])
    roles = [access.normalise_roles(row["roles"]) for row in members]
    owners = sum(1 for value in roles if access.is_owner(value))
    guests = sum(1 for value in roles if access.is_guest(value))
    plain = sum(1 for value in roles
                if not access.is_owner(value) and not access.is_guest(value))
    return {
        "ownersCount": owners,
        "membersCount": plain,
        "guestsCount": guests,
    }


# ---------------------------------------------------------------------------
# Entities
# ---------------------------------------------------------------------------


def chat(ctx: Ctx, row: sqlite3.Row, *, viewer: str | None = None,
         odata_context: str | None = None) -> dict[str, Any]:
    """``chat``. Property set and order follow ``schema.py``'s ``Chat`` $def."""
    membership = access.chat_membership(ctx, row["id"], viewer)
    payload: dict[str, Any] = {
        "chatType": row["chat_type"],
        "createdDateTime": row["created_date_time"],
        "id": row["id"],
        "isHiddenForAllMembers": bool(row["is_hidden_for_all_members"])
        if row["is_hidden_for_all_members"] is not None else None,
        "lastUpdatedDateTime": row["last_updated_date_time"],
        "migrationMode": row["migration_mode"],
        "onlineMeetingInfo": online_meeting_info(ctx, row),
        "originalCreatedDateTime": row["original_created_date_time"],
        "tenantId": row["tenant_id"],
        "topic": row["topic"],
        "viewpoint": chat_viewpoint(membership),
        "webUrl": row["web_url"],
    }
    if odata_context is not None:
        payload["@odata.context"] = odata_context
    return payload


def chat_message(ctx: Ctx, row: sqlite3.Row, *, replies: Sequence[dict] | None = None,
                 odata_context: str | None = None) -> dict[str, Any]:
    """``chatMessage``, for both containers.

    ``replies`` is a *relationship*, not a property, so it is absent unless
    ``$expand=replies`` asked for it -- the one deliberate omission in this
    module, and the schema describes it that way.
    """
    parent_id = None
    if row["reply_to_row_id"] is not None:
        parent = ctx.conn.execute(
            "SELECT id FROM messages WHERE row_id = ?", (row["reply_to_row_id"],)
        ).fetchone()
        parent_id = parent["id"] if parent else None
    team_id = None
    if row["channel_id"]:
        channel = ctx.conn.execute(
            "SELECT team_id FROM channels WHERE id = ?", (row["channel_id"],)
        ).fetchone()
        team_id = channel["team_id"] if channel else None

    payload: dict[str, Any] = {
        "attachments": _json_or(row["attachments_json"], []),
        "body": item_body(row["body_content"], row["body_content_type"]),
        "chatId": row["chat_id"],
        "channelIdentity": channel_identity(team_id, row["channel_id"]),
        "createdDateTime": row["created_date_time"],
        "deletedDateTime": row["deleted_date_time"],
        "etag": row["etag"],
        "eventDetail": _json_or(row["event_detail_json"], None),
        "from": identity_set(ctx, row["from_user_id"])
        if row["from_user_id"] else None,
        "id": row["id"],
        "importance": row["importance"],
        "lastEditedDateTime": row["last_edited_date_time"],
        "lastModifiedDateTime": row["last_modified_date_time"],
        "locale": row["locale"],
        "mentions": [mention(ctx, item) for item in access.message_mentions(ctx, row)],
        "messageHistory": _json_or(row["message_history_json"], []),
        "messageType": row["message_type"],
        "policyViolation": _json_or(row["policy_violation_json"], None),
        "reactions": [
            reaction(ctx, item) for item in access.message_reactions(ctx, row)
        ],
        "replyToId": parent_id,
        "subject": row["subject"],
        "summary": row["summary"],
        "webUrl": row["web_url"],
    }
    if replies is not None:
        payload["replies"] = list(replies)
    if odata_context is not None:
        payload["@odata.context"] = odata_context
    return payload


def channel(ctx: Ctx, row: sqlite3.Row, *, with_summary: bool = False,
            include_odata_id: bool = False,
            odata_context: str | None = None) -> dict[str, Any]:
    """``channel``. ``summary`` follows S2, ``@odata.id`` follows S6."""
    payload: dict[str, Any] = {
        "createdDateTime": row["created_date_time"],
        "description": row["description"],
        "displayName": row["display_name"],
        "email": row["email"],
        "id": row["id"],
        "isArchived": bool(row["is_archived"])
        if row["is_archived"] is not None else None,
        "isFavoriteByDefault": bool(row["is_favorite_by_default"])
        if row["is_favorite_by_default"] is not None else None,
        "layoutType": row["layout_type"],
        "membershipType": row["membership_type"],
        "migrationMode": row["migration_mode"],
        "originalCreatedDateTime": row["original_created_date_time"],
        "tenantId": row["tenant_id"],
        "webUrl": row["web_url"],
        "summary": channel_summary(ctx, row) if with_summary else None,
    }
    if include_odata_id:
        payload["@odata.id"] = (
            f"{GRAPH_BASE}/teams('{row['team_id']}')/channels('{row['id']}')"
        )
    if odata_context is not None:
        payload["@odata.context"] = odata_context
    return payload


def team(ctx: Ctx, row: sqlite3.Row, *, with_summary: bool = False
         ) -> dict[str, Any]:
    """``team``. No ``@odata.context`` inside the entity: ``team-get`` and
    ``resources/team`` contain zero occurrences of it, and the re-audit removed
    it from the ``Team`` $def for exactly that reason."""
    def settings(prefix: str, names: Iterable[tuple[str, str]]) -> dict[str, Any]:
        return {
            wire: (None if row[f"{prefix}_{column}"] is None
                   else bool(row[f"{prefix}_{column}"]))
            for wire, column in names
        }

    payload: dict[str, Any] = {
        "id": row["id"],
        "classification": row["classification"],
        "classSettings": _json_or(row["class_settings"], None),
        "createdDateTime": row["created_date_time"],
        "description": row["description"],
        "displayName": row["display_name"],
        # S4: stored, never returned by a get or a list.
        "firstChannelName": None,
        "funSettings": {
            "allowGiphy": None if row["fun_settings_allow_giphy"] is None
            else bool(row["fun_settings_allow_giphy"]),
            "giphyContentRating": row["fun_settings_giphy_content_rating"],
            "allowStickersAndMemes":
                None if row["fun_settings_allow_stickers_and_memes"] is None
                else bool(row["fun_settings_allow_stickers_and_memes"]),
            "allowCustomMemes": None if row["fun_settings_allow_custom_memes"] is None
            else bool(row["fun_settings_allow_custom_memes"]),
        },
        "guestSettings": settings(
            "guest_settings",
            (
                ("allowCreateUpdateChannels", "allow_create_update_channels"),
                ("allowDeleteChannels", "allow_delete_channels"),
            ),
        ),
        "internalId": row["internal_id"],
        "isArchived": bool(row["is_archived"])
        if row["is_archived"] is not None else None,
        "memberSettings": settings(
            "member_settings",
            (
                ("allowCreateUpdateChannels", "allow_create_update_channels"),
                ("allowDeleteChannels", "allow_delete_channels"),
                ("allowAddRemoveApps", "allow_add_remove_apps"),
                ("allowCreateUpdateRemoveTabs", "allow_create_update_remove_tabs"),
                ("allowCreateUpdateRemoveConnectors",
                 "allow_create_update_remove_connectors"),
            ),
        ),
        "messagingSettings": settings(
            "messaging_settings",
            (
                ("allowUserEditMessages", "allow_user_edit_messages"),
                ("allowUserDeleteMessages", "allow_user_delete_messages"),
                ("allowOwnerDeleteMessages", "allow_owner_delete_messages"),
                ("allowTeamMentions", "allow_team_mentions"),
                ("allowChannelMentions", "allow_channel_mentions"),
            ),
        ),
        "specialization": row["specialization"],
        "summary": team_summary(ctx, row) if with_summary else None,
        "tenantId": row["tenant_id"],
        "visibility": row["visibility"],
        "webUrl": row["web_url"],
    }
    return payload


def conversation_member(member: Member) -> dict[str, Any]:
    """``conversationMember`` / ``aadUserConversationMember``.

    One shape for chat members, channel members and a standard channel's
    synthesised team members (``access`` A4) -- the tool surface must not be able
    to tell which table the row came from, because Graph's does not expose that
    either.
    """
    return {
        "@odata.type": member.odata_type,
        "displayName": member.display_name,
        "id": member.membership_id,
        "roles": list(member.roles),
        "visibleHistoryStartDateTime": member.visible_history_start_date_time,
        "email": member.email,
        "tenantId": member.tenant_id,
        "userId": member.user_id,
    }


# ---------------------------------------------------------------------------
# Envelopes
# ---------------------------------------------------------------------------


def context(fragment: str) -> str:
    """An OData context URL: ``…/$metadata#<fragment>``.

    The *format* is Graph's, off the documented example responses; which
    fragment belongs to which operation is the caller's business, because the
    published envelopes differ per operation (see ``collection``).
    """
    return f"{METADATA}#{fragment}"


def collection(values: Sequence[Any], *, odata_context: str | None = None,
               count: int | None = None,
               next_link: str | None = None) -> dict[str, Any]:
    """A list response.

    Every argument that is ``None`` is **omitted**, not nulled -- the one place
    this module does that, because the seven list operations genuinely do not
    publish the same envelope. ``listChannels``'s Graph page prints neither
    ``@odata.context`` nor ``@odata.count``; ``listTeams``'s prints no count.
    Emitting them anyway would publish a property the documentation never shows.

    ``count`` is the number of items matching the request, not the page length:
    the documented examples show it exceeding the page size.
    """
    payload: dict[str, Any] = {}
    if odata_context is not None:
        payload["@odata.context"] = odata_context
    if count is not None:
        payload["@odata.count"] = count
    if next_link is not None:
        payload["@odata.nextLink"] = next_link
    payload["value"] = list(values)
    return payload


def empty() -> dict[str, Any]:
    """The result of an operation Graph answers with ``204 No Content``.

    Which operations those are is recorded per tool in
    ``_meta["graph.successResponse"]``; the MCP page states none, and how an HTTP
    status surfaces through an MCP tool result is undefined (README open question
    15). An empty object is the honest rendering of "no body".
    """
    return {}


# ---------------------------------------------------------------------------
# $select (S3)
# ---------------------------------------------------------------------------


def parse_select(value: Any) -> list[str]:
    """``$select`` -> a list of property names.

    The MCP page "publishes the name only -- no grammar ... and no statement of
    whether it is a comma-separated string or an array"; the parameter is typed
    ``string`` in ``schema.py``, and OData's own form is comma-separated, so that
    is what is parsed. Surrounding whitespace is tolerated; an empty term is a
    refusal rather than a silent skip.
    """
    if value is None:
        return []
    terms = [term.strip() for term in str(value).split(",")]
    if any(not term for term in terms):
        raise unsupported_select(
            [value], allowed=(), reason="empty property name in $select"
        )
    return terms


def project(payload: dict[str, Any], select: Sequence[str], *,
            allowed: Iterable[str] | None = None) -> dict[str, Any]:
    """Narrow a payload to the properties ``$select`` names (S3).

    Unknown names are refused with the documented 400. ``@odata.*`` annotations
    already on the payload survive, because they are annotations rather than
    properties.
    """
    if not select:
        return payload
    permitted = set(allowed) if allowed is not None else {
        key for key in payload if not key.startswith("@odata.")
    }
    unknown = [name for name in select if name not in permitted]
    if unknown:
        raise unsupported_select(unknown, allowed=permitted)
    out = {key: value for key, value in payload.items() if key.startswith("@odata.")}
    for name in select:
        if name in payload:
            out[name] = payload[name]
    return out


#: The selectable property sets, straight off the ``$defs`` in ``schema.py``.
#: ``reads.py`` passes these to :func:`project` so that "is this a real
#: property" is answered from the published schema and not from a hand-list.
CHANNEL_PROPERTIES = (
    "createdDateTime", "description", "displayName", "email", "id", "isArchived",
    "isFavoriteByDefault", "layoutType", "membershipType", "migrationMode",
    "originalCreatedDateTime", "tenantId", "webUrl", "summary",
)

TEAM_PROPERTIES = (
    "id", "classification", "classSettings", "createdDateTime", "description",
    "displayName", "firstChannelName", "funSettings", "guestSettings",
    "internalId", "isArchived", "memberSettings", "messagingSettings",
    "specialization", "summary", "tenantId", "visibility", "webUrl",
)

CHAT_PROPERTIES = (
    "chatType", "createdDateTime", "id", "isHiddenForAllMembers",
    "lastUpdatedDateTime", "migrationMode", "onlineMeetingInfo",
    "originalCreatedDateTime", "tenantId", "topic", "viewpoint", "webUrl",
)

CHAT_MESSAGE_PROPERTIES = (
    "attachments", "body", "chatId", "channelIdentity", "createdDateTime",
    "deletedDateTime", "etag", "eventDetail", "from", "id", "importance",
    "lastEditedDateTime", "lastModifiedDateTime", "locale", "mentions",
    "messageHistory", "messageType", "policyViolation", "reactions", "replyToId",
    "subject", "summary", "webUrl",
)

CONVERSATION_MEMBER_PROPERTIES = (
    "@odata.type", "displayName", "id", "roles", "visibleHistoryStartDateTime",
    "email", "tenantId", "userId",
)
