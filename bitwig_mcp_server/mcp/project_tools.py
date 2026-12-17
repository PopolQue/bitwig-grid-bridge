"""MCP contracts for project structure: tracks, scenes, audition, remote controls, cue markers.

These commands use Controller API calls present in both build variants (Bitwig
6.1 and 6.2). Project edits are guarded by a fresh project token from
``grid_song_state``; remote-control edits by the selection token from
``get_selected_device_state``. Every mutation requires ``confirm`` or
``cooperative`` authority, and deletions always require ``confirm: true``.
Auditioning plays notes into a track without changing the project.
"""
from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any

from mcp.types import Tool

from bitwig_mcp_server.mcp.host_tools import _boolean, _hash, _integer, _number

if TYPE_CHECKING:
    from bitwig_mcp_server.osc.controller import BitwigOSCController

_HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_AUTH = {"confirm": {"type": "boolean"}, "cooperative": {"type": "boolean"}}
_TRACK = {"type": "integer", "minimum": 0, "maximum": 63}
_SCENE = {"type": "integer", "minimum": 0, "maximum": 15}
_NAME = {"type": "string", "minLength": 1, "maxLength": 256}

# Must match ProjectAccess.
MAX_AUDITION_NOTES = 16
MAX_AUDITION_MILLIS = 8000
REMOTE_CONTROLS = 8
CUE_MARKERS = 64


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> Tool:
    return Tool(name=name, description=description, inputSchema={
        "type": "object", "properties": properties, "required": required,
        "additionalProperties": False,
    })


def get_tools() -> list[Tool]:
    return [
        _tool("grid_track_structure", "Create (instrument, audio or effect; position -1 appends), delete, duplicate, rename or color a main-bank track, or enable/disable one of its sends. Guarded by the current project token; delete requires confirm.", {
            "operation": {"type": "string", "enum": ["create", "delete", "duplicate", "rename", "color", "send_enable"]},
            "expected_project_token": _HASH,
            "kind": {"type": "string", "enum": ["instrument", "audio", "effect"]},
            "position": {"type": "integer", "minimum": -1, "maximum": 63},
            "track_index": _TRACK, "name": _NAME,
            "color": {"type": "string", "pattern": "^#?[0-9a-fA-F]{6}$"},
            "send_index": {"type": "integer", "minimum": 0, "maximum": 7},
            "enabled": {"type": "boolean"}, **_AUTH,
        }, ["operation", "expected_project_token"]),
        _tool("grid_scenes", "List the first 16 scenes with name and clip count.", {}, []),
        _tool("grid_scene_control", "Launch, rename, duplicate or delete a scene, or create a new one. Edits are guarded by the current project token; delete requires confirm.", {
            "operation": {"type": "string", "enum": ["launch", "rename", "duplicate", "delete", "create"]},
            "scene_index": _SCENE, "name": _NAME, "expected_project_token": _HASH, **_AUTH,
        }, ["operation"]),
        _tool("grid_audition", "Play up to 16 notes into a track's instrument for duration_ms (max 8000) so a patch can be heard without a clip, or stop=true to release held notes. Does not change the project and does not record.", {
            "track_index": _TRACK,
            "notes": {"type": "array", "minItems": 1, "maxItems": MAX_AUDITION_NOTES, "items": {
                "type": "object",
                "properties": {
                    "pitch": {"type": "integer", "minimum": 0, "maximum": 127},
                    "velocity": {"type": "integer", "minimum": 1, "maximum": 127},
                },
                "required": ["pitch"], "additionalProperties": False,
            }},
            "duration_ms": {"type": "integer", "minimum": 10, "maximum": MAX_AUDITION_MILLIS},
            "stop": {"type": "boolean"},
        }, []),
        _tool("grid_remote_controls", "Read the selected device's remote-control pages and the 8 controls of the selected page: mapped state, name, normalized value and display value.", {}, []),
        _tool("grid_remote_control_edit", "Select, create or delete (the selected) remote-control page, rename a control, or set a mapped control's normalized value. Guarded by the current selection token except select_page; delete_page requires confirm. Mapping a parameter to a control is not available through the API.", {
            "operation": {"type": "string", "enum": ["select_page", "create_page", "delete_page", "rename", "set"]},
            "expected_selection_token": _HASH,
            "page_index": {"type": "integer", "minimum": 0, "maximum": 127},
            "slot": {"type": "integer", "minimum": 0, "maximum": REMOTE_CONTROLS - 1},
            "name": _NAME, "value": {"type": "number", "minimum": 0, "maximum": 1}, **_AUTH,
        }, ["operation"]),
        _tool("grid_cue_markers", "List arranger cue markers, add one at the play position, rename, move, jump to, or delete one. Edits are guarded by the current project token; delete requires confirm.", {
            "operation": {"type": "string", "enum": ["list", "add", "rename", "move", "jump", "delete"]},
            "expected_project_token": _HASH,
            "marker_index": {"type": "integer", "minimum": 0, "maximum": CUE_MARKERS - 1},
            "name": _NAME,
            "position_beats": {"type": "number", "minimum": 0, "maximum": 24576}, **_AUTH,
        }, ["operation"]),
    ]


_SCHEMAS = {tool.name: tool.inputSchema for tool in get_tools()}
TOOL_NAMES = frozenset(_SCHEMAS)

# Fields each operation accepts besides "operation" and authority flags, and which are optional.
_Fields = dict[str, tuple[set[str], set[str]]]
_TRACK_FIELDS: _Fields = {
    "create": ({"expected_project_token", "kind", "position"}, {"position"}),
    "delete": ({"expected_project_token", "track_index"}, set()),
    "duplicate": ({"expected_project_token", "track_index"}, set()),
    "rename": ({"expected_project_token", "track_index", "name"}, set()),
    "color": ({"expected_project_token", "track_index", "color"}, set()),
    "send_enable": ({"expected_project_token", "track_index", "send_index", "enabled"}, set()),
}
_SCENE_FIELDS: _Fields = {
    "launch": ({"scene_index"}, set()),
    "rename": ({"expected_project_token", "scene_index", "name"}, set()),
    "duplicate": ({"expected_project_token", "scene_index"}, set()),
    "delete": ({"expected_project_token", "scene_index"}, set()),
    "create": ({"expected_project_token"}, set()),
}
_REMOTE_FIELDS: _Fields = {
    "select_page": ({"page_index"}, set()),
    "create_page": ({"expected_selection_token"}, set()),
    "delete_page": ({"expected_selection_token"}, set()),
    "rename": ({"expected_selection_token", "slot", "name"}, set()),
    "set": ({"expected_selection_token", "slot", "value"}, set()),
}
_MARKER_FIELDS: _Fields = {
    "list": (set(), set()),
    "add": ({"expected_project_token"}, set()),
    "rename": ({"expected_project_token", "marker_index", "name"}, set()),
    "move": ({"expected_project_token", "marker_index", "position_beats"}, set()),
    "jump": ({"marker_index"}, set()),
    "delete": ({"expected_project_token", "marker_index"}, set()),
}
_OPERATIONS: dict[str, _Fields] = {
    "grid_track_structure": _TRACK_FIELDS,
    "grid_scene_control": _SCENE_FIELDS,
    "grid_remote_control_edit": _REMOTE_FIELDS,
    "grid_cue_markers": _MARKER_FIELDS,
}
_DELETES = {("grid_track_structure", "delete"), ("grid_scene_control", "delete"),
            ("grid_remote_control_edit", "delete_page"), ("grid_cue_markers", "delete")}
_AUTHORITY = frozenset({"confirm", "cooperative"})


def encode_name(arguments: dict[str, Any]) -> str:
    """Validate a display name and encode it as base64url for the bridge."""
    value = arguments.get("name")
    if (not isinstance(value, str) or not value.strip() or len(value) > 256
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError("name must contain 1-256 printable characters")
    return base64.urlsafe_b64encode(value.strip().encode("utf-8")).decode("ascii")


def encode_audition(notes: Any) -> str:
    """Validate audition notes and encode them as PITCH,VELOCITY items."""
    if not isinstance(notes, list) or not 1 <= len(notes) <= MAX_AUDITION_NOTES:
        raise ValueError(f"notes must be a list of 1-{MAX_AUDITION_NOTES} notes")
    items = []
    for index, note in enumerate(notes):
        if not isinstance(note, dict) or set(note) - {"pitch", "velocity"} or "pitch" not in note:
            raise ValueError(f"note {index} must be an object with pitch and optional velocity")
        pitch = _integer(note, "pitch", 0, 127)
        velocity = _integer(note, "velocity", 1, 127) if "velocity" in note else 100
        items.append(f"{pitch},{velocity}")
    return ";".join(items)


def _check_operation(name: str, arguments: dict[str, Any]) -> str:
    operation = arguments.get("operation")
    table = _OPERATIONS[name]
    if operation not in table:
        raise ValueError(f"unsupported operation for {name}")
    allowed, optional = table[operation]
    given = set(arguments) - {"operation"} - _AUTHORITY
    extra = given - allowed
    missing = allowed - optional - given
    if extra or missing:
        raise ValueError(f"{operation}: unknown={sorted(extra)}, missing={sorted(missing)}")
    return str(operation)


def execute(controller: BitwigOSCController, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    schema = _SCHEMAS.get(name)
    if schema is None:
        raise ValueError(f"unknown project tool: {name}")
    unknown = set(arguments) - schema["properties"].keys()
    missing = set(schema["required"]) - arguments.keys()
    if unknown or missing:
        raise ValueError(f"invalid fields: unknown={sorted(unknown)}, missing={sorted(missing)}")

    operation = _check_operation(name, arguments) if name in _OPERATIONS else None
    mutates = operation is not None and operation != "list"
    if mutates:
        if (name, operation) in _DELETES:
            if arguments.get("confirm") is not True:
                raise ValueError("deletion requires confirm: true")
        elif arguments.get("confirm") is not True and arguments.get("cooperative") is not True:
            raise ValueError("confirm must be true unless cooperative work is authorized")
    if name == "grid_audition":
        stop = arguments.get("stop", False)
        if not isinstance(stop, bool):
            raise ValueError("stop must be boolean")
        playing = {"track_index", "notes", "duration_ms"}
        given = set(arguments) - {"stop"}
        if stop and given:
            raise ValueError("stop takes no other fields")
        if not stop and given != playing:
            raise ValueError("audition requires track_index, notes and duration_ms (or stop=true)")

    if not controller._ensure_bridge_available():
        raise ValueError("Bitwig Grid bridge is unavailable")
    bridge = controller._require_bridge()
    token = lambda: _hash(arguments, "expected_project_token")  # noqa: E731
    track = lambda: _integer(arguments, "track_index", 0, 63)  # noqa: E731

    if name == "grid_track_structure":
        if operation == "create":
            kind = arguments.get("kind")
            if kind not in {"instrument", "audio", "effect"}:
                raise ValueError("kind must be instrument, audio or effect")
            position = _integer(arguments, "position", -1, 63) if "position" in arguments else -1
            return bridge.request(f"track-create {token()} {kind} {position}")
        if operation in {"delete", "duplicate"}:
            return bridge.request(f"track-{operation} {token()} {track()}")
        if operation == "rename":
            return bridge.request(f"track-rename {token()} {track()} {encode_name(arguments)}")
        if operation == "color":
            color = arguments.get("color")
            if not isinstance(color, str):
                raise ValueError("color must be RRGGBB hex")
            hex_value = color.removeprefix("#").lower()
            if len(hex_value) != 6 or any(c not in "0123456789abcdef" for c in hex_value):
                raise ValueError("color must be RRGGBB hex")
            return bridge.request(f"track-color {token()} {track()} {hex_value}")
        return bridge.request(
            f"send-enable {token()} {track()} {_integer(arguments, 'send_index', 0, 7)} "
            f"{_boolean(arguments, 'enabled')}"
        )
    if name == "grid_scenes":
        return bridge.request("scenes")
    if name == "grid_scene_control":
        scene = lambda: _integer(arguments, "scene_index", 0, 15)  # noqa: E731
        if operation == "launch":
            return bridge.request(f"scene-launch {scene()}")
        if operation == "rename":
            return bridge.request(f"scene-rename {token()} {scene()} {encode_name(arguments)}")
        if operation == "create":
            return bridge.request(f"scene-create {token()}")
        return bridge.request(f"scene-{operation} {token()} {scene()}")
    if name == "grid_audition":
        if arguments.get("stop"):
            return bridge.request("audition-stop")
        return bridge.request(
            f"audition {track()} {_integer(arguments, 'duration_ms', 10, MAX_AUDITION_MILLIS)} "
            f"{encode_audition(arguments.get('notes'))}"
        )
    if name == "grid_remote_controls":
        return bridge.request("remote-controls")
    if name == "grid_remote_control_edit":
        if operation == "select_page":
            return bridge.request(f"remote-page-select {_integer(arguments, 'page_index', 0, 127)}")
        selection = _hash(arguments, "expected_selection_token")
        slot = lambda: _integer(arguments, "slot", 0, REMOTE_CONTROLS - 1)  # noqa: E731
        if operation == "create_page":
            return bridge.request(f"remote-page-create {selection}")
        if operation == "delete_page":
            return bridge.request(f"remote-page-delete {selection}")
        if operation == "rename":
            return bridge.request(f"remote-control-rename {selection} {slot()} {encode_name(arguments)}")
        return bridge.request(f"remote-control-set {selection} {slot()} {_number(arguments, 'value', 0, 1)!r}")
    if name == "grid_cue_markers":
        marker = lambda: _integer(arguments, "marker_index", 0, CUE_MARKERS - 1)  # noqa: E731
        if operation == "list":
            return bridge.request("markers")
        if operation == "add":
            return bridge.request(f"marker-add {token()}")
        if operation == "rename":
            return bridge.request(f"marker-rename {token()} {marker()} {encode_name(arguments)}")
        if operation == "move":
            return bridge.request(
                f"marker-move {token()} {marker()} {_number(arguments, 'position_beats', 0, 24576)!r}"
            )
        if operation == "jump":
            return bridge.request(f"marker-jump {marker()}")
        return bridge.request(f"marker-delete {token()} {marker()}")
    raise ValueError(f"unhandled project tool: {name}")


__all__ = ["TOOL_NAMES", "encode_audition", "encode_name", "execute", "get_tools"]
