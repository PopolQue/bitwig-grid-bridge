"""MCP contracts for Bitwig 6.2 (Controller API 26) live features.

Launcher clips and notes, automation-lane inventory, device modulators, and the
insertion browser. Every write is guarded by a fresh project or selection token
and requires ``confirm`` or ``cooperative`` authority; reads never mutate the
project, although reading notes selects the clip in Bitwig's launcher.
"""
from __future__ import annotations

import base64
import uuid
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from mcp.types import Tool

from bitwig_mcp_server.mcp.host_tools import _hash, _integer, _number, _word

if TYPE_CHECKING:
    from bitwig_mcp_server.osc.controller import BitwigOSCController

_HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_AUTH = {"confirm": {"type": "boolean"}, "cooperative": {"type": "boolean"}}
_TRACK = {"type": "integer", "minimum": 0, "maximum": 63}
_SLOT = {"type": "integer", "minimum": 0, "maximum": 15}

# Must match LiveAccess: 2048 grid steps and at most 4096 notes per write.
GRID_STEPS = 2048
MAX_NOTES = 4096
# Coarsest first: the first grid every note start fits on is used.
_STEP_CANDIDATES = tuple(
    Fraction(n, d) for n, d in (
        (4, 1), (2, 1), (1, 1), (1, 2), (1, 3), (1, 4), (1, 6), (1, 8),
        (1, 12), (1, 16), (1, 24), (1, 32), (1, 48), (1, 64),
    )
)
_GRID_TOLERANCE = 1e-6

_NOTE_FIELDS = frozenset({"start_beats", "pitch", "velocity", "duration_beats", "channel"})
_NOTE_REQUIRED = frozenset({"start_beats", "pitch", "velocity", "duration_beats"})
_NOTE: dict[str, Any] = {
    "type": "object",
    "properties": {
        "start_beats": {"type": "number", "minimum": 0, "maximum": 512},
        "pitch": {"type": "integer", "minimum": 0, "maximum": 127},
        "velocity": {"type": "integer", "minimum": 1, "maximum": 127},
        "duration_beats": {"type": "number", "exclusiveMinimum": 0, "maximum": 512},
        "channel": {"type": "integer", "minimum": 0, "maximum": 15},
    },
    "required": sorted(_NOTE_REQUIRED),
    "additionalProperties": False,
}
assert set(_NOTE["properties"]) == _NOTE_FIELDS


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> Tool:
    return Tool(name=name, description=description, inputSchema={
        "type": "object", "properties": properties, "required": required,
        "additionalProperties": False,
    })


def get_tools() -> list[Tool]:
    return [
        _tool("grid_clip_slots", "List the launcher clip slots of one main-bank track: content, name, playing, queued and recording state.", {
            "track_index": _TRACK,
        }, ["track_index"]),
        _tool("grid_clip_read_notes", "Read every note of one launcher clip with exact start beats, pitch, velocity, duration and expressions. Selects the clip in Bitwig's launcher to read it.", {
            "track_index": _TRACK, "slot_index": _SLOT,
        }, ["track_index", "slot_index"]),
        _tool("grid_clip_create", "Create an empty launcher clip in an empty slot, guarded by the current project token.", {
            "expected_project_token": _HASH, "track_index": _TRACK, "slot_index": _SLOT,
            "length_beats": {"type": "integer", "minimum": 1, "maximum": 512}, **_AUTH,
        }, ["expected_project_token", "track_index", "slot_index", "length_beats"]),
        _tool("grid_clip_write_notes", "Write notes into an existing launcher clip. mode=replace clears the clip first; mode=add keeps existing notes. Note starts must share a grid (auto-detected from 4 beats down to 1/64, including triplets) unless step_beats is given.", {
            "expected_project_token": _HASH, "track_index": _TRACK, "slot_index": _SLOT,
            "mode": {"type": "string", "enum": ["replace", "add"]},
            "notes": {"type": "array", "maxItems": MAX_NOTES, "items": _NOTE},
            "step_beats": {"type": "number", "minimum": 1 / 64, "maximum": 4}, **_AUTH,
        }, ["expected_project_token", "track_index", "slot_index", "mode", "notes"]),
        _tool("grid_clip_control", "Launch, stop, select (show in editor), clear all notes, duplicate content, or quantize (amount 0-1, to Bitwig's current editor grid) one launcher clip.", {
            "expected_project_token": _HASH, "track_index": _TRACK, "slot_index": _SLOT,
            "operation": {"type": "string", "enum": ["launch", "stop", "select", "clear", "duplicate", "quantize"]},
            "amount": {"type": "number", "minimum": 0, "maximum": 1}, **_AUTH,
        }, ["expected_project_token", "track_index", "slot_index", "operation"]),
        _tool("grid_automation_lanes", "List automation lanes of the selected track with their parameter and current value. The public API exposes lanes, not automation points.", {
            "filter": {"type": "string", "enum": ["all", "mixer"]},
        }, []),
        _tool("grid_list_modulation_sources", "List the selected device's modulation sources (built-in and inserted modulators) with mapped state and live output value.", {}, []),
        _tool("search_device_modulators", "Search installed Bitwig device modulators (LFO, ADSR, Steps, ...) for their package UUIDs.", {
            "query": {"type": "string"},
        }, []),
        _tool("grid_insert_device_modulator", "Insert a known device modulator into the selected device's modulator slots, guarded by the current selection token.", {
            "modulator_id": {"type": "string", "format": "uuid"},
            "expected_selection_token": _HASH, **_AUTH,
        }, ["modulator_id", "expected_selection_token"]),
        _tool("grid_browser_open", "Open Bitwig's browser to insert content before/after/replacing the selected device, into its modulator slots, or at the start/end of the track's chain. Continue with grid_browser_control.", {
            "expected_selection_token": _HASH,
            "target": {"type": "string", "enum": ["before", "after", "replace", "modulator", "start", "end"]},
            **_AUTH,
        }, ["expected_selection_token", "target"]),
        _tool("grid_browser_state", "Read the open browser: title, content types, search text, result count and the first 32 results.", {}, []),
        _tool("grid_browser_control", "Drive the open browser: search text, choose a content type or result index, then commit (inserts the selected result; requires confirm) or cancel.", {
            "operation": {"type": "string", "enum": ["search", "content_type", "select", "commit", "cancel"]},
            "text": {"type": "string", "maxLength": 256},
            "index": {"type": "integer", "minimum": 0, "maximum": 63}, **_AUTH,
        }, ["operation"]),
        _tool("grid_arranger_clip", "Read the arranger clip the user selected in Bitwig: track, play and loop range, and the arranger_clip_token that guards writes. The API cannot select or create arranger clips by position.", {}, []),
        _tool("grid_arranger_read_notes", "Read every note of the selected arranger clip with exact start beats (relative to the clip), pitch, velocity, duration and expressions.", {}, []),
        _tool("grid_arranger_write_notes", "Write notes into the selected arranger clip. mode=replace clears it first; mode=add keeps existing notes. Same note format and grid rules as grid_clip_write_notes.", {
            "expected_project_token": _HASH, "arranger_clip_token": _HASH,
            "mode": {"type": "string", "enum": ["replace", "add"]},
            "notes": {"type": "array", "maxItems": MAX_NOTES, "items": _NOTE},
            "step_beats": {"type": "number", "minimum": 1 / 64, "maximum": 4}, **_AUTH,
        }, ["expected_project_token", "arranger_clip_token", "mode", "notes"]),
        _tool("grid_arranger_clip_control", "Quantize (amount 0-1, to Bitwig's current editor grid), transpose (semitones), clear all notes, or duplicate the content of the selected arranger clip.", {
            "expected_project_token": _HASH, "arranger_clip_token": _HASH,
            "operation": {"type": "string", "enum": ["quantize", "transpose", "clear", "duplicate_content"]},
            "amount": {"type": "number", "minimum": 0, "maximum": 1},
            "semitones": {"type": "integer", "minimum": -48, "maximum": 48}, **_AUTH,
        }, ["expected_project_token", "arranger_clip_token", "operation"]),
    ]


_SCHEMAS = {tool.name: tool.inputSchema for tool in get_tools()}
TOOL_NAMES = frozenset(_SCHEMAS)
_READS = frozenset({
    "grid_clip_slots", "grid_clip_read_notes", "grid_automation_lanes",
    "grid_list_modulation_sources", "search_device_modulators", "grid_browser_state",
    "grid_browser_control",  # only commit mutates; checked below
    "grid_arranger_clip", "grid_arranger_read_notes",
})


def _step_for(starts: list[float], requested: float | None) -> Fraction:
    """Return the grid for the note starts: the requested one or the coarsest that fits."""
    if requested is not None:
        candidates: tuple[Fraction, ...] = (Fraction(requested).limit_denominator(192),)
    else:
        candidates = _STEP_CANDIDATES
    for step in candidates:
        if all(abs(start / float(step) - round(start / float(step))) * float(step) <= _GRID_TOLERANCE
               for start in starts):
            return step
    if requested is not None:
        raise ValueError(f"note starts are not multiples of step_beats={requested}")
    raise ValueError("note starts do not share a grid of 1/64 beat or coarser (including triplets)")


def encode_notes(notes: Any, step_beats: float | None) -> tuple[float, str]:
    """Validate notes and encode them as LiveAccess STEP,PITCH,VELOCITY,DURATION,CHANNEL items."""
    if not isinstance(notes, list) or len(notes) > MAX_NOTES:
        raise ValueError(f"notes must be a list of at most {MAX_NOTES} notes")
    parsed = []
    for index, note in enumerate(notes):
        if not isinstance(note, dict):
            raise ValueError(f"note {index} must be an object")
        unknown = set(note) - _NOTE_FIELDS
        missing = _NOTE_REQUIRED - note.keys()
        if unknown or missing:
            raise ValueError(f"note {index}: unknown={sorted(unknown)}, missing={sorted(missing)}")
        start = _number(note, "start_beats", 0, 512)
        duration = _number(note, "duration_beats", 0, 512)
        if duration <= 0:
            raise ValueError(f"note {index}: duration_beats must be positive")
        parsed.append((
            start,
            _integer(note, "pitch", 0, 127),
            _integer(note, "velocity", 1, 127),
            duration,
            _integer(note, "channel", 0, 15) if "channel" in note else 0,
        ))
    if not parsed:
        return float(step_beats or 0.25), "-"
    step = _step_for([p[0] for p in parsed], step_beats)
    items = []
    for start, pitch, velocity, duration, channel in parsed:
        x = round(start / float(step))
        if x >= GRID_STEPS:
            raise ValueError(f"note at {start} beats exceeds the {GRID_STEPS}-step grid at {float(step)} beats per step")
        items.append(f"{x},{pitch},{velocity},{duration!r},{channel}")
    return float(step), ";".join(items)


def execute(controller: BitwigOSCController, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    schema = _SCHEMAS.get(name)
    if schema is None:
        raise ValueError(f"unknown live tool: {name}")
    unknown = set(arguments) - schema["properties"].keys()
    missing = set(schema["required"]) - arguments.keys()
    if unknown or missing:
        raise ValueError(f"invalid fields: unknown={sorted(unknown)}, missing={sorted(missing)}")
    authorized = arguments.get("confirm") is True or arguments.get("cooperative") is True
    mutates = name not in _READS or (name == "grid_browser_control" and arguments.get("operation") == "commit")
    if mutates and not authorized:
        raise ValueError("confirm must be true unless cooperative work is authorized")

    if not controller._ensure_bridge_available():
        raise ValueError("Bitwig Grid bridge is unavailable")
    bridge = controller._require_bridge()
    track = lambda: _integer(arguments, "track_index", 0, 63)  # noqa: E731
    slot = lambda: _integer(arguments, "slot_index", 0, 15)  # noqa: E731

    if name == "grid_clip_slots":
        return bridge.request(f"clip-slots {track()}")
    if name == "grid_clip_read_notes":
        return bridge.request(f"clip-notes {track()} {slot()}")
    if name == "grid_clip_create":
        return bridge.request(
            f"clip-create {_hash(arguments, 'expected_project_token')} {track()} {slot()} "
            f"{_integer(arguments, 'length_beats', 1, 512)}"
        )
    if name == "grid_clip_write_notes":
        mode = arguments.get("mode")
        if mode not in {"replace", "add"}:
            raise ValueError("mode must be replace or add")
        requested = _number(arguments, "step_beats", 1 / 64, 4) if "step_beats" in arguments else None
        step, encoded = encode_notes(arguments.get("notes"), requested)
        if encoded == "-" and mode == "add":
            raise ValueError("add mode requires at least one note")
        result = bridge.request(
            f"clip-notes-write {_hash(arguments, 'expected_project_token')} {track()} {slot()} "
            f"{mode} {step!r} {encoded}"
        )
        result["next_step"] = "Call grid_clip_read_notes to verify the written notes."
        return result
    if name == "grid_clip_control":
        operation = arguments.get("operation")
        if operation not in {"launch", "stop", "select", "clear", "duplicate", "quantize"}:
            raise ValueError("unsupported clip operation")
        if (operation == "quantize") != ("amount" in arguments):
            raise ValueError("amount is required for quantize and only applies to quantize")
        command = f"clip-edit {_hash(arguments, 'expected_project_token')} {track()} {slot()} {operation}"
        if operation == "quantize":
            command += f" {_number(arguments, 'amount', 0, 1)}"
        return bridge.request(command)
    if name == "grid_automation_lanes":
        lane_filter = arguments.get("filter")
        if lane_filter is not None and lane_filter not in {"all", "mixer"}:
            raise ValueError("filter must be all or mixer")
        return bridge.request(f"automation-lanes {lane_filter}" if lane_filter else "automation-lanes")
    if name == "grid_list_modulation_sources":
        return bridge.request("modulation-sources")
    if name == "search_device_modulators":
        query = arguments.get("query", "")
        if not isinstance(query, str) or any(c in query for c in "\r\n\0"):
            raise ValueError("query must be a single-line string")
        return bridge.request(f"modulator-catalog {query}".rstrip())
    if name == "grid_insert_device_modulator":
        modulator_id = str(uuid.UUID(_word(arguments, "modulator_id")))
        return bridge.request(
            f"modulator-insert {_hash(arguments, 'expected_selection_token')} {modulator_id}"
        )
    if name == "grid_browser_open":
        target = arguments.get("target")
        if target not in {"before", "after", "replace", "modulator", "start", "end"}:
            raise ValueError("unsupported browser target")
        return bridge.request(f"browser-open {_hash(arguments, 'expected_selection_token')} {target}")
    if name == "grid_browser_state":
        return bridge.request("browser-state")
    if name == "grid_browser_control":
        operation = arguments.get("operation")
        fields = {"search": {"text"}, "content_type": {"index"}, "select": {"index"},
                  "commit": set(), "cancel": set()}
        if operation not in fields:
            raise ValueError("unsupported browser operation")
        extra = set(arguments) - fields[operation] - {"operation", "confirm", "cooperative"}
        if extra:
            raise ValueError(f"fields do not apply to {operation}: {sorted(extra)}")
        if operation == "search":
            text = arguments.get("text", "")
            if not isinstance(text, str) or len(text) > 256 or any(ord(c) < 32 for c in text):
                raise ValueError("text must contain at most 256 printable characters")
            encoded = base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")
            return bridge.request(f"browser-control search {encoded}" if text else "browser-control search")
        if operation in {"content_type", "select"}:
            if "index" not in arguments:
                raise ValueError(f"{operation} requires index")
            verb = "content-type" if operation == "content_type" else "select"
            return bridge.request(f"browser-control {verb} {_integer(arguments, 'index', 0, 63)}")
        return bridge.request(f"browser-control {operation}")
    if name == "grid_arranger_clip":
        return bridge.request("arranger-clip")
    if name == "grid_arranger_read_notes":
        return bridge.request("arranger-notes")
    if name == "grid_arranger_write_notes":
        mode = arguments.get("mode")
        if mode not in {"replace", "add"}:
            raise ValueError("mode must be replace or add")
        requested = _number(arguments, "step_beats", 1 / 64, 4) if "step_beats" in arguments else None
        step, encoded = encode_notes(arguments.get("notes"), requested)
        if encoded == "-" and mode == "add":
            raise ValueError("add mode requires at least one note")
        result = bridge.request(
            f"arranger-notes-write {_hash(arguments, 'expected_project_token')} "
            f"{_hash(arguments, 'arranger_clip_token')} {mode} {step!r} {encoded}"
        )
        result["next_step"] = "Call grid_arranger_read_notes to verify the written notes."
        return result
    if name == "grid_arranger_clip_control":
        operation = arguments.get("operation")
        values = {"quantize": "amount", "transpose": "semitones", "clear": None, "duplicate_content": None}
        if operation not in values:
            raise ValueError("unsupported arranger clip operation")
        for field in ("amount", "semitones"):
            if (field in arguments) != (values[operation] == field):
                raise ValueError(f"{field} is required for its operation and only applies to it")
        command = (f"arranger-clip-edit {_hash(arguments, 'expected_project_token')} "
                   f"{_hash(arguments, 'arranger_clip_token')} {operation}")
        if operation == "quantize":
            command += f" {_number(arguments, 'amount', 0, 1)}"
        elif operation == "transpose":
            semitones = _integer(arguments, "semitones", -48, 48)
            if semitones == 0:
                raise ValueError("semitones must not be 0")
            command += f" {semitones}"
        return bridge.request(command)
    raise ValueError(f"unhandled live tool: {name}")


__all__ = ["TOOL_NAMES", "encode_notes", "execute", "get_tools"]
