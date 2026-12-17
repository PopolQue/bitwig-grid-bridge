"""Tests for the Bitwig 6.2 live tools (clips, notes, modulators, browser, key/scale)."""

import base64
import json
from unittest.mock import MagicMock

import pytest

from bitwig_mcp_server.mcp import live_tools
from bitwig_mcp_server.mcp.tools import execute_tool, get_bitwig_tools

TOKEN = "0" * 64


def _controller():
    controller = MagicMock()
    controller._ensure_bridge_available.return_value = True
    bridge = MagicMock()
    bridge.request.return_value = {"ok": True}
    controller._require_bridge.return_value = bridge
    return controller, bridge


def _note(start, pitch=60, velocity=100, duration=0.25, **extra):
    return {"start_beats": start, "pitch": pitch, "velocity": velocity, "duration_beats": duration, **extra}


def test_live_tools_are_registered_once():
    names = [tool.name for tool in get_bitwig_tools()]
    assert len(names) == len(set(names)) == 80
    assert live_tools.TOOL_NAMES <= set(names)
    assert len(live_tools.TOOL_NAMES) == 16


@pytest.mark.parametrize(("starts", "step"), [
    ([0, 1, 2], 1.0),
    ([0, 0.25, 0.75], 0.25),
    ([0, 1 / 3, 2 / 3], 1 / 3),
    ([0, 1 / 3, 1.25], 1 / 12),
])
def test_note_grid_is_the_coarsest_that_fits(starts, step):
    chosen, encoded = live_tools.encode_notes([_note(s) for s in starts], None)
    assert chosen == pytest.approx(step)
    steps = [int(item.split(",")[0]) for item in encoded.split(";")]
    assert [s * chosen for s in steps] == pytest.approx(starts)


def test_notes_encode_every_field():
    _, encoded = live_tools.encode_notes([_note(0.5, pitch=64, velocity=90, duration=1.5, channel=3)], 0.5)
    assert encoded == "1,64,90,1.5,3"
    assert live_tools.encode_notes([], None) == (0.25, "-")


@pytest.mark.parametrize(("notes", "step"), [
    ([_note(0.1)], None),
    ([_note(0.5)], 1.0),
    ([_note(0, velocity=0)], None),
    ([_note(0, pitch=128)], None),
    ([_note(0, duration=0)], None),
    ([{"start_beats": 0, "pitch": 60}], None),
    ([_note(0, extra_field=1)], None),
    ([_note(511, duration=1)], 1 / 64),
])
def test_invalid_notes_are_rejected(notes, step):
    with pytest.raises(ValueError):
        live_tools.encode_notes(notes, step)


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "arguments"), [
    ("grid_clip_create", {"expected_project_token": TOKEN, "track_index": 0, "slot_index": 0, "length_beats": 4}),
    ("grid_clip_write_notes", {"expected_project_token": TOKEN, "track_index": 0, "slot_index": 0,
                               "mode": "add", "notes": [_note(0)]}),
    ("grid_clip_control", {"expected_project_token": TOKEN, "track_index": 0, "slot_index": 0, "operation": "clear"}),
    ("grid_insert_device_modulator", {"modulator_id": "00000000-0000-4000-8000-000000000000",
                                      "expected_selection_token": TOKEN}),
    ("grid_browser_open", {"expected_selection_token": TOKEN, "target": "after"}),
    ("grid_browser_control", {"operation": "commit"}),
    ("grid_arranger_write_notes", {"expected_project_token": TOKEN, "arranger_clip_token": TOKEN,
                                   "mode": "add", "notes": [_note(0)]}),
    ("grid_arranger_clip_control", {"expected_project_token": TOKEN, "arranger_clip_token": TOKEN,
                                    "operation": "clear"}),
])
@pytest.mark.parametrize("authority", [{}, {"confirm": False}, {"confirm": "true"}])
async def test_live_writes_need_boolean_authority(name, arguments, authority):
    controller, bridge = _controller()
    await execute_tool(controller, name, {**arguments, **authority})
    bridge.request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "arguments", "command"), [
    ("grid_clip_slots", {"track_index": 2}, "clip-slots 2"),
    ("grid_clip_read_notes", {"track_index": 1, "slot_index": 3}, "clip-notes 1 3"),
    ("grid_clip_create", {"expected_project_token": TOKEN, "track_index": 0, "slot_index": 1,
                          "length_beats": 8, "confirm": True}, f"clip-create {TOKEN} 0 1 8"),
    ("grid_clip_write_notes", {"expected_project_token": TOKEN, "track_index": 0, "slot_index": 0,
                               "mode": "replace", "notes": [_note(0), _note(0.5, pitch=67)], "confirm": True},
     f"clip-notes-write {TOKEN} 0 0 replace 0.5 0,60,100,0.25,0;1,67,100,0.25,0"),
    ("grid_clip_control", {"expected_project_token": TOKEN, "track_index": 0, "slot_index": 0,
                           "operation": "quantize", "amount": 0.5, "confirm": True},
     f"clip-edit {TOKEN} 0 0 quantize 0.5"),
    ("grid_automation_lanes", {"filter": "mixer"}, "automation-lanes mixer"),
    ("grid_list_modulation_sources", {}, "modulation-sources"),
    ("search_device_modulators", {"query": "LFO"}, "modulator-catalog LFO"),
    ("grid_browser_open", {"expected_selection_token": TOKEN, "target": "modulator", "cooperative": True},
     f"browser-open {TOKEN} modulator"),
    ("grid_browser_control", {"operation": "select", "index": 2}, "browser-control select 2"),
    ("grid_browser_control", {"operation": "search", "text": "Delay-2"},
     "browser-control search " + base64.urlsafe_b64encode(b"Delay-2").decode()),
    ("grid_song_transport", {"expected_project_token": TOKEN, "operation": "scale", "value": "Dorian",
                             "confirm": True},
     f"song-transport {TOKEN} scale " + base64.urlsafe_b64encode(b"Dorian").decode()),
    ("grid_arranger_clip", {}, "arranger-clip"),
    ("grid_arranger_read_notes", {}, "arranger-notes"),
    ("grid_arranger_write_notes", {"expected_project_token": TOKEN, "arranger_clip_token": "1" * 64,
                                   "mode": "add", "notes": [_note(1, pitch=62, duration=1)], "confirm": True},
     f"arranger-notes-write {TOKEN} {'1' * 64} add 1.0 1,62,100,1.0,0"),
    ("grid_arranger_clip_control", {"expected_project_token": TOKEN, "arranger_clip_token": TOKEN,
                                    "operation": "transpose", "semitones": -12, "confirm": True},
     f"arranger-clip-edit {TOKEN} {TOKEN} transpose -12"),
    ("grid_arranger_clip_control", {"expected_project_token": TOKEN, "arranger_clip_token": TOKEN,
                                    "operation": "duplicate_content", "cooperative": True},
     f"arranger-clip-edit {TOKEN} {TOKEN} duplicate_content"),
])
async def test_live_tools_send_exact_bridge_commands(name, arguments, command):
    controller, bridge = _controller()
    result = await execute_tool(controller, name, arguments)
    bridge.request.assert_called_once_with(command)
    assert json.loads(result[0].text)["ok"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [
    {"operation": "quantize"},
    {"operation": "launch", "amount": 0.5},
    {"operation": "explode"},
])
async def test_clip_control_rejects_mismatched_fields(arguments):
    controller, bridge = _controller()
    await execute_tool(controller, "grid_clip_control", {
        "expected_project_token": TOKEN, "track_index": 0, "slot_index": 0, "confirm": True, **arguments,
    })
    bridge.request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [
    {"operation": "transpose"},
    {"operation": "transpose", "semitones": 0},
    {"operation": "quantize", "semitones": 2},
    {"operation": "clear", "amount": 0.5},
])
async def test_arranger_clip_control_rejects_mismatched_fields(arguments):
    controller, bridge = _controller()
    await execute_tool(controller, "grid_arranger_clip_control", {
        "expected_project_token": TOKEN, "arranger_clip_token": TOKEN, "confirm": True, **arguments,
    })
    bridge.request.assert_not_called()
