"""Replication of the official Google Calendar MCP server tool schema.

Source of truth (fetched 2026-08-17, docs "Last updated 2026-07-17 UTC"):
    https://developers.google.com/workspace/calendar/api/v3/reference/mcp
    https://developers.google.com/workspace/calendar/api/v3/reference/mcp/tools_list/<tool>

The live server is ``https://calendarmcp.googleapis.com/mcp/v1`` (Google Workspace
Developer Preview).  It exposes exactly nine tools; this module restates their
input/output schemas, tool annotations and OAuth scopes as JSON Schema so that a
mock app can present a byte-compatible tool surface to an agent.

Fidelity notes
--------------
* Google's docs render the schemas in proto3 JSON form.  Every ``Union field _x
  can be only one of the following`` block is just proto3 *optional presence*
  (``optional`` singular field), not a real oneof, so it collapses to a plain
  optional JSON property.  That is what we emit.
* Field names are kept in camelCase exactly as the docs list them (the wire
  format the MCP server accepts).
* Deprecated fields are kept, flagged with JSON Schema's ``deprecated`` keyword,
  because an agent that has memorised the real tool may still emit them and a
  realistic mock must accept them.
* ``readOnly: true`` marks fields the docs label "Output only".  They are listed
  in request-side ``$defs`` (Attendee is shared between request and response in
  the real docs) but must be ignored on input.
* Descriptions are verbatim from the docs.  They are load-bearing: the wording
  ("Time constraints should not be specified unless requested by the user", "For
  open-ended keyword or topic-based searches ... search_events must be used
  instead") is part of what steers agent behaviour, so paraphrasing would change
  the benchmark.
"""

from __future__ import annotations

from typing import Any

SERVER = {
    "name": "calendarmcp.googleapis.com",
    "endpoint": "https://calendarmcp.googleapis.com/mcp/v1",
    "transport": "streamable-http",
    "protocol": "JSON-RPC 2.0 (MCP)",
    "docs": "https://developers.google.com/workspace/calendar/api/v3/reference/mcp",
    "docs_last_updated": "2026-07-17",
    "replicated_on": "2026-08-17",
    "status": "Google Workspace Developer Preview",
}

# ---------------------------------------------------------------------------
# Shared type definitions ($defs).  Pruned per tool by build_tools.py.
# ---------------------------------------------------------------------------

DEFS: dict[str, Any] = {
    "EventType": {
        "type": "string",
        "description": "Event type. Immutable after creation.",
        "enum": [
            "EVENT_TYPE_UNSPECIFIED",
            "DEFAULT",
            "OUT_OF_OFFICE",
            "FOCUS_TIME",
            "WORKING_LOCATION",
            "BIRTHDAY",
            "FROM_GMAIL",
        ],
        "enumDescriptions": {
            "EVENT_TYPE_UNSPECIFIED": "Treated as DEFAULT.",
            "DEFAULT": "Regular event. Default value.",
            "OUT_OF_OFFICE": "Out-of-office event.",
            "FOCUS_TIME": "Focus-time event.",
            "WORKING_LOCATION": "Working location event.",
            "BIRTHDAY": "Special all-day event with an annual recurrence.",
            "FROM_GMAIL": "Event from Gmail. This type of event cannot be created.",
        },
    },
    "WorkingLocationType": {
        "type": "string",
        "description": "Type of working location.",
        "enum": [
            "WORKING_LOCATION_TYPE_UNSPECIFIED",
            "HOME_OFFICE",
            "CUSTOM_LOCATION",
        ],
        "enumDescriptions": {
            "WORKING_LOCATION_TYPE_UNSPECIFIED": (
                "Unspecified working location type. Will be treated as HOME_OFFICE."
            ),
            "HOME_OFFICE": "Home office.",
            "CUSTOM_LOCATION": "Custom location.",
        },
    },
    "Availability": {
        "type": "string",
        "description": "Availability setting for an event.",
        "enum": [
            "AVAILABILITY_UNSPECIFIED",
            "AVAILABILITY_BUSY",
            "AVAILABILITY_FREE",
        ],
        "enumDescriptions": {
            "AVAILABILITY_UNSPECIFIED": "Default. Treated as BUSY.",
            "AVAILABILITY_BUSY": "Blocks time on calendar.",
            "AVAILABILITY_FREE": "Does not block time.",
        },
    },
    "NotificationLevel": {
        "type": "string",
        "description": "Email notification level for updates.",
        "enum": [
            "NOTIFICATION_LEVEL_UNSPECIFIED",
            "NONE",
            "EXTERNAL_ONLY",
            "ALL",
        ],
        "enumDescriptions": {
            "NOTIFICATION_LEVEL_UNSPECIFIED": "Default. Treated as ALL.",
            "NONE": "No notifications.",
            "EXTERNAL_ONLY": "External attendees only.",
            "ALL": "All attendees.",
        },
    },
    "DateOrDateTime": {
        "type": "object",
        "properties": {
            "date": {
                "type": "string",
                "description": (
                    "ISO 8601 date at midnight UTC (for example, "
                    "'2019-11-20T00:00:00Z')."
                ),
            },
            "dateTime": {
                "type": "string",
                "description": (
                    "ISO 8601 timestamp (for example, '2019-11-20T08:19:06-07:00')."
                ),
            },
            "timeZone": {"type": "string", "description": "TZDB timezone name."},
        },
    },
    "Principal": {
        "type": "object",
        "properties": {
            "email": {"type": "string", "description": "Email."},
            "displayName": {"type": "string", "description": "Name."},
            "self": {
                "type": "boolean",
                "readOnly": True,
                "description": (
                    "Output only. Whether this principal corresponds to the calendar "
                    "on which this copy of the event appears. Default: false."
                ),
            },
        },
    },
    "Reminder": {
        "type": "object",
        "properties": {
            "method": {
                "type": "string",
                "enum": ["email", "popup"],
                "description": (
                    "Required. Delivery method. Possible values are: email - Reminders "
                    "are sent via email. popup - Reminders are sent via a UI popup."
                ),
            },
            "minutes": {
                "type": "integer",
                "description": (
                    "Required. Minutes in advance that the reminder is triggered."
                ),
            },
        },
        "required": ["method", "minutes"],
    },
    "Attachment": {
        "type": "object",
        "properties": {
            "fileUrl": {
                "type": "string",
                "description": "Required. URL link to the attachment.",
            },
            "title": {"type": "string", "description": "Optional. Attachment title."},
        },
        "required": ["fileUrl"],
    },
    "GuestPermissions": {
        "type": "object",
        "properties": {
            "guestsCanInviteOthers": {
                "type": "boolean",
                "description": "Optional. Whether guests can invite others.",
            },
            "guestsCanModify": {
                "type": "boolean",
                "description": "Optional. Whether guests can modify the event.",
            },
            "guestsCanSeeGuests": {
                "type": "boolean",
                "description": "Optional. Whether guests can see other guests.",
            },
        },
    },
    "WorkingLocationProperties": {
        "type": "object",
        "properties": {
            "type": {
                "allOf": [{"$ref": "#/$defs/WorkingLocationType"}],
                "description": "Optional. Working location type.",
            },
            "customLocationLabel": {
                "type": "string",
                "description": (
                    "Optional. The label for a custom location. Required if type is "
                    "CUSTOM_LOCATION."
                ),
            },
        },
    },
    "Attendee": {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "readOnly": True,
                "description": "Output only. Profile ID.",
            },
            "email": {
                "type": "string",
                "description": "Required. Attendee's email address.",
            },
            "displayName": {"type": "string", "description": "Optional. Name."},
            "organizer": {
                "type": "boolean",
                "readOnly": True,
                "description": (
                    "Output only. Whether attendee is the organizer. Default: false."
                ),
            },
            "self": {
                "type": "boolean",
                "readOnly": True,
                "description": (
                    "Output only. Whether this entry represents the calendar on which "
                    "this copy of the event appears. Default: false."
                ),
            },
            "resource": {
                "type": "boolean",
                "description": (
                    "Optional. Whether attendee is a resource (for example, room). "
                    "Immutable, can only be set when the attendee is initially added. "
                    "Default: false."
                ),
            },
            "optionalAttendee": {
                "type": "boolean",
                "description": "Optional. Whether attendee is optional. Default: false.",
            },
            "responseStatus": {
                "type": "string",
                "enum": ["needsAction", "declined", "tentative", "accepted"],
                "description": (
                    "Optional. Response status. Possible values are: needsAction - "
                    "Attendee has not responded to the invitation (recommended for new "
                    "events). declined - Attendee has declined the invitation. "
                    "tentative - Attendee has tentatively accepted the invitation. "
                    "accepted - Attendee has accepted the invitation."
                ),
            },
            "comment": {
                "type": "string",
                "readOnly": True,
                "description": "Output only. Response comment.",
            },
            "additionalGuests": {
                "type": "integer",
                "description": "Optional. Number of additional guests. Default: 0.",
            },
        },
        "required": ["email"],
    },
    "Event": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Unique identifier."},
            "status": {
                "type": "string",
                "enum": ["confirmed", "tentative", "cancelled"],
                "description": (
                    "Optional. Status. Possible values are: confirmed - Event is "
                    "confirmed (default). tentative - Event is tentatively confirmed. "
                    "cancelled - Event is cancelled or deleted."
                ),
            },
            "htmlLink": {
                "type": "string",
                "readOnly": True,
                "description": (
                    "Output only. An absolute link to this event in the Google Calendar "
                    "Web UI."
                ),
            },
            "created": {
                "type": "string",
                "readOnly": True,
                "description": "Output only. Creation time (ISO 8601).",
            },
            "updated": {
                "type": "string",
                "readOnly": True,
                "description": "Output only. Last modification time (ISO 8601).",
            },
            "summary": {"type": "string", "description": "Title."},
            "description": {
                "type": "string",
                "description": "Optional. Description. Can contain HTML.",
            },
            "location": {"type": "string", "description": "Optional. Location."},
            "creator": {
                "allOf": [{"$ref": "#/$defs/Principal"}],
                "readOnly": True,
                "description": "Output only. Creator.",
            },
            "organizer": {
                "allOf": [{"$ref": "#/$defs/Principal"}],
                "readOnly": True,
                "description": (
                    "Output only. Organizer. Also listed in attendees if attending."
                ),
            },
            "start": {
                "allOf": [{"$ref": "#/$defs/DateOrDateTime"}],
                "description": (
                    "Start time (inclusive). For recurring events the first instance is "
                    "used."
                ),
            },
            "end": {
                "allOf": [{"$ref": "#/$defs/DateOrDateTime"}],
                "description": (
                    "End time (exclusive). For recurring events the first instance is "
                    "used."
                ),
            },
            "recurrence": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Recurrence rules as RRULE, EXRULE, RDATE, or EXDATE strings (per "
                    "RFC 5545). Omitted for single events. Start/end times must be set "
                    "in the start/end fields."
                ),
            },
            "recurringEventId": {
                "type": "string",
                "description": (
                    "Parent recurring event ID for instances of recurring events."
                ),
            },
            "originalStartTime": {
                "allOf": [{"$ref": "#/$defs/DateOrDateTime"}],
                "description": (
                    "Original start time of recurring instances. This is the time at "
                    "which this instance would start according to the recurrence data."
                ),
            },
            "transparency": {
                "type": "string",
                "deprecated": True,
                "description": "Optional. Deprecated: use availability instead.",
            },
            "visibility": {
                "type": "string",
                "enum": ["default", "public", "private"],
                "description": (
                    "Optional. Visibility of the event. Possible values are: default - "
                    "Uses the default visibility for events on the calendar. This is "
                    "the default value. public - Event details are visible to all "
                    "readers of the calendar. private - Only event attendees may view "
                    "event details."
                ),
            },
            "attendees": {
                "type": "array",
                "items": {"$ref": "#/$defs/Attendee"},
                "description": "Attendees.",
            },
            "conferenceUrl": {
                "type": "string",
                "description": "Video conference link.",
            },
            "colorId": {
                "type": "string",
                "enum": [str(i) for i in range(1, 12)],
                "description": (
                    "The color of the event. Only affects your own calendar view. This "
                    "is an ID referring to an entry in the calendar's color palette "
                    "(string '1'-'11'): 1: Lavender 2: Sage 3: Grape 4: Flamingo "
                    "5: Banana 6: Tangerine 7: Peacock 8: Graphite 9: Blueberry "
                    "10: Basil 11: Tomato."
                ),
            },
            "overrideReminders": {
                "type": "array",
                "items": {"$ref": "#/$defs/Reminder"},
                "description": "Reminders. Falls back to calendar defaults if unset.",
            },
            "attachments": {
                "type": "array",
                "items": {"$ref": "#/$defs/Attachment"},
                "description": "File attachments.",
            },
            "guestPermissions": {
                "allOf": [{"$ref": "#/$defs/GuestPermissions"}],
                "description": "Guest permissions.",
            },
            "eventType": {
                "allOf": [{"$ref": "#/$defs/EventType"}],
                "description": "Event type.",
            },
            "workingLocationProperties": {
                "allOf": [{"$ref": "#/$defs/WorkingLocationProperties"}],
                "description": (
                    "Working location properties. Populated only when event_type is "
                    "WORKING_LOCATION."
                ),
            },
            "availability": {
                "allOf": [{"$ref": "#/$defs/Availability"}],
                "description": "Optional. Availability setting.",
            },
        },
    },
    "CalendarListItem": {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "Identifier. Email address of the calendar.",
            },
            "summary": {
                "type": "string",
                "readOnly": True,
                "description": "Output only. Title.",
            },
            "description": {
                "type": "string",
                "readOnly": True,
                "description": "Output only. Description.",
            },
            "timeZone": {
                "type": "string",
                "readOnly": True,
                "description": "Output only. Time zone.",
            },
        },
    },
    "Preferences": {
        "type": "object",
        "description": "Preferences to find suggested time.",
        "properties": {
            "startHour": {
                "type": "string",
                "description": 'Preferred start hour as "HH:mm" (24-hour format).',
            },
            "endHour": {
                "type": "string",
                "description": 'Preferred end hour as "HH:mm" (24-hour format).',
            },
            "excludeWeekends": {"type": "boolean", "description": "Exclude weekends."},
            "pageSize": {
                "type": "integer",
                "default": 5,
                "description": "Max number of slots to return. Default: 5.",
            },
        },
    },
    "TimeSlot": {
        "type": "object",
        "properties": {
            "startTime": {
                "type": "string",
                "deprecated": True,
                "description": "Deprecated: use start instead.",
            },
            "endTime": {
                "type": "string",
                "deprecated": True,
                "description": "Deprecated: use end instead.",
            },
            "durationMinutes": {
                "type": "integer",
                "deprecated": True,
                "description": (
                    "Deprecated: use start and end to compute duration instead."
                ),
            },
            "start": {
                "allOf": [{"$ref": "#/$defs/DateOrDateTime"}],
                "description": "The start time of the time slot.",
            },
            "end": {
                "allOf": [{"$ref": "#/$defs/DateOrDateTime"}],
                "description": "The end time of the time slot.",
            },
        },
    },
}

# Common OAuth scope bundles, kept as literals per tool for exactness.
_S_CAL = "https://www.googleapis.com/auth/calendar"
_S_EVENTS = "https://www.googleapis.com/auth/calendar.events"
_S_EVENTS_RO = "https://www.googleapis.com/auth/calendar.events.readonly"
_S_RO = "https://www.googleapis.com/auth/calendar.readonly"

_READ_EVENT_SCOPES = [_S_CAL, _S_EVENTS, _S_EVENTS_RO, _S_RO]
_WRITE_EVENT_SCOPES = [_S_CAL, _S_EVENTS]

# ---------------------------------------------------------------------------
# The nine tools.
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    # -- 1 -----------------------------------------------------------------
    {
        "name": "list_events",
        "description": (
            "Returns events on the given calendar matching all specified constraints. "
            "Time constraints should not be specified unless requested by the user. "
            "For open-ended keyword or topic-based searches on the primary calendar, "
            "the search_events tool must be used instead."
        ),
        "requestType": "ListEventsRequest",
        "responseType": "ListEventsResponse",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": _READ_EVENT_SCOPES,
        "input": {
            "type": "object",
            "properties": {
                "eventTypeFilter": {
                    "type": "array",
                    "items": {"type": "string"},
                    "deprecated": True,
                    "description": "Optional. Deprecated: use event_type instead.",
                },
                "eventType": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/EventType"},
                    "description": (
                        "Optional. The event types to return. If empty, only the "
                        "following event types are returned: DEFAULT, OUT_OF_OFFICE, "
                        "FOCUS_TIME, FROM_GMAIL"
                    ),
                },
                "calendarId": {
                    "type": "string",
                    "description": (
                        "Optional. ID of the calendar containing the events. Email "
                        "address - can be resolved using list_calendars. Default: "
                        "primary calendar."
                    ),
                },
                "pageSize": {
                    "type": "integer",
                    "default": 100,
                    "maximum": 250,
                    "description": (
                        "Optional. Max events per page (default 100, max 250). "
                        "Recommended: 10."
                    ),
                },
                "pageToken": {
                    "type": "string",
                    "description": (
                        "Optional. Next page token. Use the value from the previous "
                        "page's nextPageToken."
                    ),
                },
                "startTime": {
                    "type": "string",
                    "description": (
                        "Optional. The lower bound of a time range. Must only be set "
                        "when a specific timeframe is requested by the user. Must be an "
                        "ISO 8601 timestamp less than end_time."
                    ),
                },
                "endTime": {
                    "type": "string",
                    "description": (
                        "Optional. The upper bound of a time range. Must only be set "
                        "when a specific timeframe or a time in the past is requested "
                        "by the user. Must be an ISO 8601 timestamp greater than "
                        "start_time."
                    ),
                },
                "timeZone": {
                    "type": "string",
                    "description": (
                        "Optional. Time zone (IANA ID, for example Europe/Zurich) used "
                        "to resolve timezone-less dates. Default: calendar's timezone."
                    ),
                },
                "orderBy": {
                    "type": "string",
                    "enum": ["default", "startTime", "startTimeDesc", "lastModified"],
                    "description": (
                        "Optional. The order in which events should be returned. "
                        "Possible values are: default - Unspecified, but deterministic "
                        "ordering (default). startTime - Order by start time ascending. "
                        "startTimeDesc - Order by start time descending. lastModified - "
                        "Order by last modification time ascending."
                    ),
                },
                "fullText": {
                    "type": "string",
                    "description": (
                        "Optional. Free-form case-insensitive search matching title, "
                        "description, location, or attendees. Matches events containing "
                        "all query terms verbatim (AND search)."
                    ),
                },
            },
            "required": [],
        },
        "output": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "Title of the calendar."},
                "description": {
                    "type": "string",
                    "description": "Description of the calendar.",
                },
                "updated": {
                    "type": "string",
                    "description": "Last update time (ISO 8601) of the calendar.",
                },
                "timeZone": {
                    "type": "string",
                    "description": "Time zone of the calendar.",
                },
                "accessRole": {
                    "type": "string",
                    "enum": ["none", "freeBusyReader", "reader", "writer", "owner"],
                    "description": (
                        "Output only. User's access role for the calendar. Possible "
                        "values are: none - No access. freeBusyReader - Read access to "
                        "free/busy information. reader - Read access to the calendar. "
                        "Private events will appear, but event details are hidden. "
                        "writer - Read and write access. Private events will appear, "
                        "and event details are visible. owner - Manager access, "
                        "including the ability to modify sharing settings of the "
                        "calendar. Important: The owner role is different from the "
                        "calendar's data owner. A calendar has a single data owner, but "
                        "can have multiple users with owner role."
                    ),
                },
                "defaultReminders": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Reminder"},
                    "description": "Default reminders for events on the calendar.",
                },
                "events": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Event"},
                    "description": "List of events.",
                },
                "nextPageToken": {
                    "type": "string",
                    "description": (
                        "Next page token. Omitted if no next page exists."
                    ),
                },
            },
        },
    },
    # -- 2 -----------------------------------------------------------------
    {
        "name": "get_event",
        "description": "Returns a single event on the given calendar.",
        "requestType": "GetEventRequest",
        "responseType": "Event",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": _READ_EVENT_SCOPES,
        "input": {
            "type": "object",
            "properties": {
                "eventId": {"type": "string", "description": "Required. Event ID."},
                "calendarId": {
                    "type": "string",
                    "description": (
                        "Optional. ID of the calendar containing the event. Email "
                        "address - can be resolved using list_calendars. Default: "
                        "primary calendar."
                    ),
                },
            },
            "required": ["eventId"],
        },
        "output": {"$ref": "#/$defs/Event"},
    },
    # -- 3 -----------------------------------------------------------------
    {
        "name": "list_calendars",
        "description": (
            "Returns the calendars this user has access to (their calendar list). Use "
            "this tool to resolve calendar identifying data (for example, 'my family "
            "calendar') into its corresponding calendar_id (email identifier)"
        ),
        "requestType": "ListCalendarsRequest",
        "responseType": "ListCalendarsResponse",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": [
            _S_CAL,
            _S_RO,
            "https://www.googleapis.com/auth/calendar.calendarlist",
            "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
        ],
        "input": {
            "type": "object",
            "properties": {
                "pageSize": {
                    "type": "integer",
                    "default": 100,
                    "maximum": 250,
                    "description": (
                        "Optional. Max results per page. Default 100, max 250."
                    ),
                },
                "pageToken": {
                    "type": "string",
                    "description": (
                        "Optional. Token specifying which result page to return."
                    ),
                },
            },
            "required": [],
        },
        "output": {
            "type": "object",
            "properties": {
                "calendars": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/CalendarListItem"},
                    "description": "List of calendars.",
                },
                "nextPageToken": {
                    "type": "string",
                    "description": "Next page token. Omitted if no next page exists.",
                },
            },
        },
    },
    # -- 4 -----------------------------------------------------------------
    {
        "name": "suggest_time",
        "description": "Suggests time periods across one or more calendars.",
        "requestType": "SuggestTimeRequest",
        "responseType": "SuggestTimeResponse",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": [
            _S_CAL,
            _S_RO,
            _S_EVENTS,
            "https://www.googleapis.com/auth/calendar.events.freebusy",
            "https://www.googleapis.com/auth/calendar.freebusy",
        ],
        "input": {
            "type": "object",
            "description": "Request message for SuggestTime.",
            "properties": {
                "attendeeEmails": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Required. Attendee emails to find free time for.",
                },
                "startTime": {
                    "type": "string",
                    "description": "Required. Query interval start (ISO 8601).",
                },
                "endTime": {
                    "type": "string",
                    "description": "Required. Query interval end (ISO 8601).",
                },
                "timeZone": {
                    "type": "string",
                    "description": (
                        "Optional. Time zone for search times (IANA ID, for example "
                        "Europe/Zurich). Default: the offset of start_time, if none "
                        "then the user's primary time zone."
                    ),
                },
                "durationMinutes": {
                    "type": "integer",
                    "default": 30,
                    "description": (
                        "Optional. Min duration of free slot in minutes. Default: 30."
                    ),
                },
                "preferences": {
                    "allOf": [{"$ref": "#/$defs/Preferences"}],
                    "description": "Preferences to find suggested time.",
                },
            },
            "required": ["attendeeEmails", "startTime", "endTime"],
        },
        "output": {
            "type": "object",
            "description": "Response message for SuggestTime.",
            "properties": {
                "timeSlots": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/TimeSlot"},
                    "description": "Suggested time slots.",
                }
            },
        },
    },
    # -- 5 -----------------------------------------------------------------
    {
        "name": "create_event",
        "description": "Creates an event on the given calendar.",
        "requestType": "CreateEventRequest",
        "responseType": "Event",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": False,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": _WRITE_EVENT_SCOPES,
        "input": {
            "type": "object",
            "description": "Request message for CreateEvent.",
            "properties": {
                "summary": {"type": "string", "description": "Required. Title."},
                "startTime": {
                    "type": "string",
                    "description": (
                        "Required. Start time (ISO 8601, for example "
                        "'2026-04-30T10:00:00Z')."
                    ),
                },
                "endTime": {
                    "type": "string",
                    "description": (
                        "Required. End time (ISO 8601, for example "
                        "'2026-04-30T11:00:00Z')."
                    ),
                },
                "attendeeEmails": {
                    "type": "array",
                    "items": {"type": "string"},
                    "deprecated": True,
                    "description": "Optional. Deprecated: use attendees instead.",
                },
                "attendees": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Attendee"},
                    "description": (
                        "Optional. Attendees of the event. For events that are created "
                        "on the user's primary calendar with at least one other "
                        "attendee, the current user will automatically be added as an "
                        "attendee if not already included."
                    ),
                },
                "recurrenceData": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional. Recurrence rules as RRULE, RDATE, or EXDATE strings "
                        "(per RFC 5545)."
                    ),
                },
                "overrideReminders": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Reminder"},
                    "description": "Optional. Reminders override calendar defaults.",
                },
                "attachments": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Attachment"},
                    "description": "Optional. File attachments.",
                },
                "calendarId": {
                    "type": "string",
                    "description": (
                        "Optional. ID of the calendar to create the event on. Email "
                        "address - can be resolved using list_calendars. Default: "
                        "primary calendar."
                    ),
                },
                "description": {
                    "type": "string",
                    "description": "Optional. Description. Can contain HTML.",
                },
                "location": {"type": "string", "description": "Optional. Location."},
                "allDay": {
                    "type": "boolean",
                    "description": (
                        "Optional. Whether the event spans the entire day. If true, "
                        "start/end times are treated as midnight."
                    ),
                },
                "timeZone": {
                    "type": "string",
                    "description": (
                        "Optional. IANA Time Zone Database name (for example, "
                        "America/Los_Angeles). Default: the user's primary time zone. "
                        "Overrides offsets in start_time and end_time."
                    ),
                },
                "notificationLevel": {
                    "allOf": [{"$ref": "#/$defs/NotificationLevel"}],
                    "description": (
                        "Optional. Which email notification should be sent for this "
                        "event update."
                    ),
                },
                "addGoogleMeetUrl": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Optional. Create and add a Google Meet URL. Default: false."
                    ),
                },
                "visibility": {
                    "type": "string",
                    "enum": ["default", "public", "private"],
                    "description": (
                        "Optional. Visibility of the event. Possible values are: "
                        "default - Uses the default visibility for events on the "
                        "calendar. Default value. public - The event is public and "
                        "event details are visible to all readers of the calendar. "
                        "private - Only event attendees may view event details."
                    ),
                },
                "colorId": {
                    "type": "string",
                    "description": (
                        "Optional. The color of the event. For a list of color IDs, "
                        "refer to the documentation of the Event resource."
                    ),
                },
                "googleMeetUrl": {
                    "type": "string",
                    "description": (
                        "Optional. Specific Google Meet URL or meeting ID. Overrides "
                        "add_google_meet_url."
                    ),
                },
                "guestPermissions": {
                    "allOf": [{"$ref": "#/$defs/GuestPermissions"}],
                    "description": "Optional. Guest permissions.",
                },
                "availability": {
                    "allOf": [{"$ref": "#/$defs/Availability"}],
                    "description": "Optional. Availability setting.",
                },
                "eventType": {
                    "allOf": [{"$ref": "#/$defs/EventType"}],
                    "description": "Optional. Type of the event.",
                },
                "workingLocationProperties": {
                    "allOf": [{"$ref": "#/$defs/WorkingLocationProperties"}],
                    "description": (
                        "Optional. Working location properties (if eventType is "
                        "WORKING_LOCATION)."
                    ),
                },
            },
            "required": ["summary", "startTime", "endTime"],
        },
        "output": {"$ref": "#/$defs/Event"},
    },
    # -- 6 -----------------------------------------------------------------
    {
        "name": "update_event",
        "description": "Updates an event on the given calendar.",
        "requestType": "UpdateEventRequest",
        "responseType": "Event",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": _WRITE_EVENT_SCOPES,
        "input": {
            "type": "object",
            "description": (
                "Request message for UpdateEvent. Fields that are not set will not be "
                "updated."
            ),
            "properties": {
                "eventId": {"type": "string", "description": "Required. Event ID."},
                "addedAttendeeEmails": {
                    "type": "array",
                    "items": {"type": "string"},
                    "deprecated": True,
                    "description": "Optional. Deprecated: use added_attendees instead.",
                },
                "addedAttendees": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Attendee"},
                    "description": "Optional. Attendees to add to the event.",
                },
                "removedAttendeeEmails": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional. The attendees of the event to remove, as email "
                        "addresses."
                    ),
                },
                "overrideReminders": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Reminder"},
                    "description": (
                        "Optional. If set, replaces all existing reminders for the "
                        "event."
                    ),
                },
                "addedAttachments": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Attachment"},
                    "description": "Optional. File attachments to add to the event.",
                },
                "removedAttachmentFileUrls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional. File attachments to remove from the event."
                    ),
                },
                "calendarId": {
                    "type": "string",
                    "description": (
                        "Optional. ID of the calendar containing the event. Email "
                        "address - can be resolved using list_calendars. Default: "
                        "primary calendar."
                    ),
                },
                "summary": {"type": "string", "description": "Optional. New title."},
                "description": {
                    "type": "string",
                    "description": "Optional. New description. Can contain HTML.",
                },
                "location": {
                    "type": "string",
                    "description": "Optional. New location.",
                },
                "startTime": {
                    "type": "string",
                    "description": (
                        "Optional. New start time (ISO 8601). Preserves duration if "
                        "updating only start."
                    ),
                },
                "endTime": {
                    "type": "string",
                    "description": "Optional. New end time (ISO 8601).",
                },
                "allDay": {
                    "type": "boolean",
                    "description": (
                        "Optional. Changes the event to all-day. If set, "
                        "start_time/end_time must also be provided."
                    ),
                },
                "timeZone": {
                    "type": "string",
                    "description": (
                        "Optional. IANA Time Zone Database name (for example, "
                        "America/Los_Angeles). Default: the user's primary time zone. "
                        "Overrides offsets in start_time and end_time."
                    ),
                },
                "notificationLevel": {
                    "allOf": [{"$ref": "#/$defs/NotificationLevel"}],
                    "description": (
                        "Optional. Email notification to send for this event update. "
                        "Default: ALL."
                    ),
                },
                "addGoogleMeetUrl": {
                    "type": "boolean",
                    "description": (
                        "Optional. If true, creates or updates a Google Meet URL for "
                        "the event. Ignored if Meet is disabled."
                    ),
                },
                "visibility": {
                    "type": "string",
                    "enum": ["default", "public", "private"],
                    "description": (
                        "Optional. New visibility of the event. Possible values are: "
                        "default - Uses the default visibility for events on the "
                        "calendar. Default value. public - Event details are visible to "
                        "all readers of the calendar. private - The event is private "
                        "and only event attendees may view event details."
                    ),
                },
                "colorId": {
                    "type": "string",
                    "description": (
                        "Optional. New color of the event. For a list of color IDs, "
                        "refer to the documentation of the Event resource."
                    ),
                },
                "googleMeetUrl": {
                    "type": "string",
                    "description": (
                        "Optional. Allows attaching an existing Google Meet URL or "
                        "meeting ID to the event. Overrides the value of "
                        "addGoogleMeetUrl."
                    ),
                },
                "guestPermissions": {
                    "allOf": [{"$ref": "#/$defs/GuestPermissions"}],
                    "description": "Optional. Guest permission settings for this event.",
                },
                "availability": {
                    "allOf": [{"$ref": "#/$defs/Availability"}],
                    "description": (
                        "Optional. Whether the event blocks time on the calendar."
                    ),
                },
            },
            "required": ["eventId"],
        },
        "output": {"$ref": "#/$defs/Event"},
    },
    # -- 7 -----------------------------------------------------------------
    {
        "name": "delete_event",
        "description": "Deletes an event on the given calendar.",
        "requestType": "DeleteEventRequest",
        "responseType": "Event",
        "annotations": {
            "destructiveHint": True,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": _WRITE_EVENT_SCOPES,
        "input": {
            "type": "object",
            "description": "Request message for DeleteEvent.",
            "properties": {
                "eventId": {
                    "type": "string",
                    "description": "Required. The ID of the event to delete.",
                },
                "calendarId": {
                    "type": "string",
                    "description": (
                        "Optional. ID of the calendar containing the event. Email "
                        "address - can be resolved using list_calendars. Default: "
                        "primary calendar."
                    ),
                },
                "notificationLevel": {
                    "allOf": [{"$ref": "#/$defs/NotificationLevel"}],
                    "description": (
                        "Optional. Which email notification should be sent for this "
                        "event update."
                    ),
                },
            },
            "required": ["eventId"],
        },
        "output": {"$ref": "#/$defs/Event"},
    },
    # -- 8 -----------------------------------------------------------------
    {
        "name": "respond_to_event",
        "description": "Responds to an event on a calendar.",
        "requestType": "RespondToEventRequest",
        "responseType": "Event",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": _WRITE_EVENT_SCOPES,
        "input": {
            "type": "object",
            "description": "Request message for RespondToEvent.",
            "properties": {
                "eventId": {
                    "type": "string",
                    "description": "Required. The ID of the event to respond to.",
                },
                "responseStatus": {
                    "type": "string",
                    "enum": ["declined", "tentative", "accepted"],
                    "description": (
                        "Required. The new user's response status of the event. "
                        "Possible values are: declined - The attendee has declined the "
                        "invitation. tentative - The attendee has tentatively accepted "
                        "the invitation. accepted - The attendee has accepted the "
                        "invitation."
                    ),
                },
                "calendarId": {
                    "type": "string",
                    "description": (
                        "Optional. ID of the calendar containing the event. Email "
                        "address - can be resolved using list_calendars. Default: "
                        "primary calendar."
                    ),
                },
                "notificationLevel": {
                    "allOf": [{"$ref": "#/$defs/NotificationLevel"}],
                    "description": (
                        "Optional. Which email notification should be sent for this "
                        "event update."
                    ),
                },
                "responseComment": {
                    "type": "string",
                    "description": (
                        "Optional. The user's comment attached to the response."
                    ),
                },
            },
            "required": ["eventId", "responseStatus"],
        },
        "output": {"$ref": "#/$defs/Event"},
    },
    # -- 9 -----------------------------------------------------------------
    {
        "name": "search_events",
        "description": (
            "Searches events on the user's primary calendar using semantic search."
        ),
        "requestType": "SearchEventsRequest",
        "responseType": "SearchEventsResponse",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": _READ_EVENT_SCOPES,
        "input": {
            "type": "object",
            "description": "Request message for SearchEvents.",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Required. Query string to search for events (case-insensitive)."
                    ),
                },
                "pageSize": {
                    "type": "integer",
                    "description": (
                        "Optional. Maximum number of entries returned on one result "
                        "page."
                    ),
                },
                "pageToken": {
                    "type": "string",
                    "description": (
                        "Optional. Token specifying which result page to return."
                    ),
                },
            },
            "required": ["query"],
        },
        "output": {
            "type": "object",
            "description": "Response message for SearchEvents.",
            "properties": {
                "events": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Event"},
                    "description": "List of events matching the query.",
                },
                "nextPageToken": {
                    "type": "string",
                    "description": (
                        "Token used to access the next page of this result."
                    ),
                },
            },
        },
    },
]


# ---------------------------------------------------------------------------
# Assembly helpers
# ---------------------------------------------------------------------------

_JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"


def _collect_refs(node: Any, found: set[str]) -> None:
    """Transitively collect ``#/$defs/<Name>`` references under ``node``."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            name = ref.split("/")[-1]
            if name not in found:
                found.add(name)
                _collect_refs(DEFS[name], found)
        for value in node.values():
            _collect_refs(value, found)
    elif isinstance(node, list):
        for item in node:
            _collect_refs(item, found)


def defs_for(*nodes: Any) -> dict[str, Any]:
    """Return the minimal ``$defs`` block needed by ``nodes``."""
    found: set[str] = set()
    for node in nodes:
        _collect_refs(node, found)
    return {name: DEFS[name] for name in sorted(found)}


def _inline_enum_descriptions(node: Any) -> Any:
    """Fold the non-standard ``enumDescriptions`` map into ``description``.

    Google documents a per-value gloss for every enum. Keeping it as a custom
    keyword would make the emitted schema non-portable (strict validators and
    some tool-calling APIs reject unknown keywords), and dropping it would lose
    information the agent needs, so it is appended to the description text.
    """
    if isinstance(node, list):
        return [_inline_enum_descriptions(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {k: _inline_enum_descriptions(v) for k, v in node.items()}
    glosses = out.pop("enumDescriptions", None)
    if glosses:
        rendered = " ".join(f"{name} - {text}" for name, text in glosses.items())
        base = out.get("description", "")
        out["description"] = f"{base} Possible values are: {rendered}".strip()
    return out


def _close_objects(node: Any) -> Any:
    """Mark every object schema as rejecting unknown properties.

    These schemas describe proto3 messages, and proto3 JSON parsing rejects
    unknown fields — Google answers an unrecognised key with
    ``400 INVALID_ARGUMENT: Invalid JSON payload received. Unknown name ...``.
    JSON Schema's default is the opposite (silently permissive), so without this
    the published contract would promise something laxer than the real server,
    and a mock built from it would accept calls production rejects.
    """
    if isinstance(node, list):
        return [_close_objects(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _close_objects(value) for key, value in node.items()}
    if out.get("type") == "object" and "properties" in out:
        out.setdefault("additionalProperties", False)
    return out


def _schema(node: dict[str, Any], *, standalone: bool) -> dict[str, Any]:
    """Attach the dialect and a pruned ``$defs`` block to a schema node."""
    out: dict[str, Any] = {}
    if standalone:
        out["$schema"] = _JSON_SCHEMA_DIALECT
    out.update(_close_objects(_inline_enum_descriptions(node)))
    local_defs = _close_objects(_inline_enum_descriptions(defs_for(node)))
    if local_defs:
        out["$defs"] = local_defs
    return out


def mcp_tools(*, standalone_defs: bool = True) -> list[dict[str, Any]]:
    """Build the ``tools/list`` payload of the replicated Calendar MCP server.

    Each tool is self-contained: its ``inputSchema``/``outputSchema`` carry only
    the ``$defs`` they actually reference, so a tool can be handed to a client in
    isolation.
    """
    tools = []
    for tool in TOOLS:
        tools.append(
            {
                "name": tool["name"],
                "description": tool["description"],
                "inputSchema": _schema(tool["input"], standalone=standalone_defs),
                "outputSchema": _schema(tool["output"], standalone=standalone_defs),
                "annotations": dict(tool["annotations"]),
                "_meta": {
                    "google.requestType": tool["requestType"],
                    "google.responseType": tool["responseType"],
                    "google.oauthScopes": list(tool["scopes"]),
                },
            }
        )
    return tools


def anthropic_tools() -> list[dict[str, Any]]:
    """Same tools in Claude API (Messages ``tools=[...]``) form."""
    return [
        {
            "name": tool["name"],
            "description": tool["description"],
            "input_schema": _schema(tool["input"], standalone=False),
        }
        for tool in TOOLS
    ]


def openai_tools() -> list[dict[str, Any]]:
    """Same tools in OpenAI function-calling form (for cross-model baselines)."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": _schema(tool["input"], standalone=False),
            },
        }
        for tool in TOOLS
    ]
