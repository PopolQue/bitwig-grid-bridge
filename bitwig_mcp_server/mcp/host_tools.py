"""MCP contracts for observed host state and explicitly authorized operations."""
from __future__ import annotations

import base64
import math
import re
import uuid
from typing import TYPE_CHECKING, Any

from mcp.types import Tool

if TYPE_CHECKING:
    from bitwig_mcp_server.osc.controller import BitwigOSCController

_HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_AUTH = {"confirm": {"type": "boolean"}, "cooperative": {"type": "boolean"}}
_INDEX = {"type": "integer", "minimum": 0, "maximum": 63}


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> Tool:
    return Tool(name=name, description=description, inputSchema={
        "type": "object", "properties": properties, "required": required,
        "additionalProperties": False,
    })


def get_tools() -> list[Tool]:
    return [
        _tool("grid_song_state", "Observe project identity, transport, meter, loop and recording state.", {}, []),
        _tool("grid_song_transport", "Submit one guarded transport change, including project root key and scale (names from grid_song_state's root_key_options/scale_options; C#, Db accepted); observe song state to verify completion.", {
            "expected_project_token": _HASH,
            "operation": {"type": "string", "enum": ["play", "continue", "restart", "stop", "seek", "tempo", "meter", "loop", "root_key", "scale"]},
            "value": {"type": "string", "minLength": 1, "maxLength": 64},
            "position_beats": {"type": "number", "minimum": 0, "maximum": 24576},
            "tempo_bpm": {"type": "number", "minimum": 40, "maximum": 220},
            "numerator": {"type": "integer", "minimum": 2, "maximum": 12},
            "denominator": {"type": "integer", "enum": [4, 8]},
            "enabled": {"type": "boolean"},
            "start_beats": {"type": "number", "minimum": 0},
            "duration_beats": {"type": "number", "exclusiveMinimum": 0}, **_AUTH,
        }, ["expected_project_token", "operation"]),
        _tool("grid_set_track_state", "Submit mute/arm changes for one observed main-bank track; recording is rejected.", {
            "expected_project_token": _HASH, "track_index": _INDEX,
            "muted": {"type": "boolean"}, "armed": {"type": "boolean"}, **_AUTH,
        }, ["expected_project_token", "track_index"]),
        _tool("grid_inspect_mix", "Read gain, pan and available send controls, automation state and exact mix revision.", {
            "track_index": _INDEX,
        }, ["track_index"]),
        _tool("grid_set_mix", "Submit one non-automated mix control change using observed identity, revision and normalized value.", {
            "track_index": _INDEX, "expected_project_token": _HASH, "expected_mix_revision": _HASH,
            "control_id": {"type": "string"},
            "expected_normalized": {"type": "number", "minimum": 0, "maximum": 1},
            "normalized": {"type": "number", "minimum": 0, "maximum": 1}, **_AUTH,
        }, ["track_index", "expected_project_token", "expected_mix_revision", "control_id", "expected_normalized", "normalized"]),
        _tool("grid_list_devices", "Read the selected sibling device bank and current selection token without navigating.", {}, []),
        _tool("grid_insert_device", "Insert a known device UUID at an explicit position guarded by the current selection token.", {
            "device_id": {"type": "string", "format": "uuid"},
            "position": {"type": "string", "enum": ["before", "after", "start", "end", "replace"]},
            "expected_selection_token": _HASH, **_AUTH,
        }, ["device_id", "position", "expected_selection_token"]),
        _tool("grid_remove_device", "Remove the exactly observed selected device; this is destructive and requires explicit authority.", {
            "expected_selection_token": _HASH, **_AUTH,
        }, ["expected_selection_token"]),
        _tool("grid_move_module", "Move one live Grid module in Grid-point units with native undo and an exact graph revision.", {
            "module_id": {"type": "string"}, "x": {"type": "integer", "minimum": -4096, "maximum": 4096},
            "y": {"type": "integer", "minimum": -4096, "maximum": 4096},
            "expected_revision": _HASH, **_AUTH,
        }, ["module_id", "x", "y", "expected_revision"]),
        _tool("grid_clear_graph", "Clear the selected Grid in one native operation, retaining its before snapshot; destructive, never implicit recovery.", {
            "expected_revision": _HASH, **_AUTH,
        }, ["expected_revision"]),
        _tool("grid_resolve_parameter_value", "Resolve a numeric display quantity through Bitwig's native definition, an exact enum label, or a boolean/integer literal. Read-only; returns a guarded native value for separate reviewed application. Numeric units: Hz, kHz, s, ms, st, oct, dB, %, bpm, beats, bars, k, m, cents, c.", {
            "module_id": {"type": "string"}, "parameter_id": {"type": "string"},
            "display_value": {"type": "string", "minLength": 1, "maxLength": 256},
            "expected_revision": _HASH,
        }, ["module_id", "parameter_id", "display_value", "expected_revision"]),
        _tool("search_grid_devices", "Search the installed factory device catalog for actual package UUIDs; excludes third-party plug-ins.", {
            "query": {"type": "string"},
        }, []),
        _tool("grid_list_actions", "List actual Bitwig host action IDs; listing does not authorize invocation.", {
            "query": {"type": "string"},
        }, []),
        _tool("grid_invoke_action", "Invoke one exact discovered host action. Actions may open dialogs or affect global state; review the exact action first.", {
            "action_id": {"type": "string"}, **_AUTH,
        }, ["action_id"]),
    ]


_SCHEMAS = {tool.name: tool.inputSchema for tool in get_tools()}
TOOL_NAMES = frozenset(_SCHEMAS)
_READS = frozenset({
    "grid_song_state", "grid_inspect_mix", "grid_list_devices", "grid_list_actions", "search_grid_devices",
    "grid_resolve_parameter_value",
})


def _hash(arguments: dict[str, Any], key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError(f"{key} must be a 64-hex observation token")
    return value


def _word(arguments: dict[str, Any], key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not value or not value.isprintable() or any(c.isspace() for c in value):
        raise ValueError(f"{key} must be a nonempty single token")
    return value


def _action_id(arguments: dict[str, Any]) -> str:
    """Accept Bitwig action ids such as "Select All": single interior spaces only."""
    value = arguments.get("action_id")
    if (not isinstance(value, str) or not value or not value.isprintable()
            or value != " ".join(value.split())):
        raise ValueError("action_id must be an exact action id from grid_list_actions")
    return value


def _number(arguments: dict[str, Any], key: str, minimum: float, maximum: float) -> float:
    value = arguments.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{key} must be a finite number")
    if not minimum <= value <= maximum:
        raise ValueError(f"{key} must be between {minimum} and {maximum}")
    return float(value)


def _integer(arguments: dict[str, Any], key: str, minimum: int, maximum: int) -> int:
    value = arguments.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{key} must be an integer between {minimum} and {maximum}")
    return value


def _boolean(arguments: dict[str, Any], key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be boolean")
    return str(value).lower()


def execute(controller: BitwigOSCController, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    schema = _SCHEMAS.get(name)
    if schema is None:
        raise ValueError(f"unknown host tool: {name}")
    unknown = set(arguments) - schema["properties"].keys()
    missing = set(schema["required"]) - arguments.keys()
    if unknown or missing:
        raise ValueError(f"invalid fields: unknown={sorted(unknown)}, missing={sorted(missing)}")
    if name not in _READS and not (arguments.get("confirm") is True or arguments.get("cooperative") is True):
        raise ValueError("confirm must be true unless cooperative work is authorized")

    if name == "grid_move_module":
        return controller.grid_move_module(
            _word(arguments, "module_id"), _integer(arguments, "x", -4096, 4096),
            _integer(arguments, "y", -4096, 4096), _hash(arguments, "expected_revision"),
        )
    if name == "grid_clear_graph":
        return controller.grid_clear_graph(_hash(arguments, "expected_revision"))
    if name == "grid_list_actions":
        query = arguments.get("query", "")
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        return controller.grid_actions(query)
    if name == "grid_invoke_action":
        return controller.grid_invoke_action(_action_id(arguments))

    if not controller._ensure_bridge_available():
        raise ValueError("Bitwig Grid bridge is unavailable")
    bridge = controller._require_bridge()
    if name == "grid_resolve_parameter_value":
        text = arguments["display_value"]
        if not isinstance(text, str) or not text.strip() or len(text) > 256 or any(ord(c) < 32 for c in text):
            raise ValueError("display_value must contain 1..256 printable characters")
        encoded = base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")
        return bridge.request(
            f"graph-resolve {_hash(arguments, 'expected_revision')} {_word(arguments, 'module_id')} "
            f"{_word(arguments, 'parameter_id')} {encoded}"
        )
    if name == "search_grid_devices":
        query = arguments.get("query", "")
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        return bridge.request(f"device-catalog {query}".rstrip())
    if name == "grid_song_state":
        return bridge.request("song-state")
    if name == "grid_list_devices":
        return bridge.request("devices")
    if name == "grid_inspect_mix":
        return bridge.request(f"mix-state {_integer(arguments, 'track_index', 0, 63)}")
    if name == "grid_remove_device":
        return bridge.request(f"device-remove {_hash(arguments, 'expected_selection_token')}")
    if name == "grid_insert_device":
        position = arguments.get("position")
        if position not in {"before", "after", "start", "end", "replace"}:
            raise ValueError("unsupported insertion position")
        device_id = str(uuid.UUID(_word(arguments, "device_id")))
        return controller.grid_insert_device(position, device_id, _hash(arguments, "expected_selection_token"))
    if name == "grid_set_track_state":
        if "muted" not in arguments and "armed" not in arguments:
            raise ValueError("at least one of muted or armed is required")
        muted = _boolean(arguments, "muted") if "muted" in arguments else "keep"
        armed = _boolean(arguments, "armed") if "armed" in arguments else "keep"
        return bridge.request(
            f"track-state {_hash(arguments, 'expected_project_token')} "
            f"{_integer(arguments, 'track_index', 0, 63)} {muted} {armed}"
        )
    if name == "grid_set_mix":
        return bridge.request(
            f"mix-set {_hash(arguments, 'expected_project_token')} {_integer(arguments, 'track_index', 0, 63)} "
            f"{_hash(arguments, 'expected_mix_revision')} {_word(arguments, 'control_id')} "
            f"{_number(arguments, 'expected_normalized', 0, 1)} {_number(arguments, 'normalized', 0, 1)}"
        )
    if name == "grid_song_transport":
        operation = arguments.get("operation")
        fields = {
            "play": set(), "continue": set(), "restart": set(), "stop": set(),
            "seek": {"position_beats"}, "tempo": {"tempo_bpm"},
            "meter": {"numerator", "denominator"},
            "loop": {"enabled", "start_beats", "duration_beats"},
            "root_key": {"value"}, "scale": {"value"},
        }
        if not isinstance(operation, str) or operation not in fields:
            raise ValueError("unsupported transport operation")
        irrelevant = set(arguments) - fields[operation] - {"operation", "expected_project_token", "confirm", "cooperative"}
        if irrelevant:
            raise ValueError(f"fields do not apply to {operation}: {sorted(irrelevant)}")
        if operation in {"root_key", "scale"}:
            value = arguments.get("value")
            if not isinstance(value, str) or not value.strip() or len(value) > 64 or not value.isprintable():
                raise ValueError(f"{operation} requires a printable value name")
            encoded = base64.urlsafe_b64encode(value.strip().encode("utf-8")).decode("ascii")
            return bridge.request(
                f"song-transport {_hash(arguments, 'expected_project_token')} "
                f"{operation.replace('_', '-')} {encoded}"
            )
        command = f"song-transport {_hash(arguments, 'expected_project_token')} {operation}"
        if operation == "seek":
            command += f" {_number(arguments, 'position_beats', 0, 24576)}"
        elif operation == "tempo":
            command += f" {_number(arguments, 'tempo_bpm', 40, 220)}"
        elif operation == "meter":
            numerator = _integer(arguments, "numerator", 2, 12)
            denominator = _integer(arguments, "denominator", 4, 8)
            if denominator not in {4, 8}:
                raise ValueError("denominator must be 4 or 8")
            command += f" {numerator}/{denominator}"
        elif operation == "loop":
            command += f" {_boolean(arguments, 'enabled')}"
            if ("start_beats" in arguments) != ("duration_beats" in arguments):
                raise ValueError("loop range requires both start_beats and duration_beats")
            if "start_beats" in arguments:
                start = _number(arguments, "start_beats", 0, 24576)
                duration = _number(arguments, "duration_beats", 0, 24576)
                if duration <= 0 or start + duration > 24576:
                    raise ValueError("loop duration must be positive and end no later than beat 24576")
                command += f" {start} {duration}"
        return bridge.request(command)
    raise ValueError(f"unhandled host tool: {name}")
