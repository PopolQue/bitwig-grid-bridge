"""Tests for the project structure tools (tracks, scenes, audition, remote controls, markers)."""

import base64
import json
from unittest.mock import MagicMock

import pytest

from bitwig_mcp_server.mcp import project_tools
from bitwig_mcp_server.mcp.tools import execute_tool, get_bitwig_tools

TOKEN = "0" * 64


def _controller():
    controller = MagicMock()
    controller._ensure_bridge_available.return_value = True
    bridge = MagicMock()
    bridge.request.return_value = {"ok": True}
    controller._require_bridge.return_value = bridge
    return controller, bridge


def _b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode()


def test_project_tools_are_registered_once():
    names = [tool.name for tool in get_bitwig_tools()]
    assert len(names) == len(set(names))
    assert project_tools.TOOL_NAMES <= set(names)
    assert len(project_tools.TOOL_NAMES) == 7


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "arguments", "command"), [
    ("grid_track_structure", {"operation": "create", "expected_project_token": TOKEN, "kind": "audio",
                              "confirm": True}, f"track-create {TOKEN} audio -1"),
    ("grid_track_structure", {"operation": "create", "expected_project_token": TOKEN, "kind": "instrument",
                              "position": 2, "cooperative": True}, f"track-create {TOKEN} instrument 2"),
    ("grid_track_structure", {"operation": "delete", "expected_project_token": TOKEN, "track_index": 3,
                              "confirm": True}, f"track-delete {TOKEN} 3"),
    ("grid_track_structure", {"operation": "duplicate", "expected_project_token": TOKEN, "track_index": 0,
                              "confirm": True}, f"track-duplicate {TOKEN} 0"),
    ("grid_track_structure", {"operation": "rename", "expected_project_token": TOKEN, "track_index": 1,
                              "name": " Lead Synth ", "confirm": True},
     f"track-rename {TOKEN} 1 {_b64('Lead Synth')}"),
    ("grid_track_structure", {"operation": "color", "expected_project_token": TOKEN, "track_index": 1,
                              "color": "#FF8800", "confirm": True}, f"track-color {TOKEN} 1 ff8800"),
    ("grid_track_structure", {"operation": "send_enable", "expected_project_token": TOKEN, "track_index": 1,
                              "send_index": 0, "enabled": False, "confirm": True},
     f"send-enable {TOKEN} 1 0 false"),
    ("grid_scenes", {}, "scenes"),
    ("grid_scene_control", {"operation": "launch", "scene_index": 2, "confirm": True}, "scene-launch 2"),
    ("grid_scene_control", {"operation": "rename", "scene_index": 0, "name": "Drop",
                            "expected_project_token": TOKEN, "confirm": True},
     f"scene-rename {TOKEN} 0 {_b64('Drop')}"),
    ("grid_scene_control", {"operation": "create", "expected_project_token": TOKEN, "confirm": True},
     f"scene-create {TOKEN}"),
    ("grid_scene_control", {"operation": "delete", "scene_index": 4, "expected_project_token": TOKEN,
                            "confirm": True}, f"scene-delete {TOKEN} 4"),
    ("grid_audition", {"track_index": 0, "notes": [{"pitch": 60}, {"pitch": 64, "velocity": 80}],
                       "duration_ms": 1500}, "audition 0 1500 60,100;64,80"),
    ("grid_audition", {"stop": True}, "audition-stop"),
    ("grid_remote_controls", {}, "remote-controls"),
    ("grid_remote_control_edit", {"operation": "select_page", "page_index": 1, "confirm": True},
     "remote-page-select 1"),
    ("grid_remote_control_edit", {"operation": "create_page", "expected_selection_token": TOKEN,
                                  "cooperative": True}, f"remote-page-create {TOKEN}"),
    ("grid_remote_control_edit", {"operation": "delete_page", "expected_selection_token": TOKEN,
                                  "confirm": True}, f"remote-page-delete {TOKEN}"),
    ("grid_remote_control_edit", {"operation": "rename", "expected_selection_token": TOKEN, "slot": 7,
                                  "name": "Cutoff", "confirm": True},
     f"remote-control-rename {TOKEN} 7 {_b64('Cutoff')}"),
    ("grid_remote_control_edit", {"operation": "set", "expected_selection_token": TOKEN, "slot": 0,
                                  "value": 0.25, "confirm": True}, f"remote-control-set {TOKEN} 0 0.25"),
    ("grid_cue_markers", {"operation": "list"}, "markers"),
    ("grid_cue_markers", {"operation": "add", "expected_project_token": TOKEN, "confirm": True},
     f"marker-add {TOKEN}"),
    ("grid_cue_markers", {"operation": "rename", "expected_project_token": TOKEN, "marker_index": 1,
                          "name": "Verse", "confirm": True}, f"marker-rename {TOKEN} 1 {_b64('Verse')}"),
    ("grid_cue_markers", {"operation": "move", "expected_project_token": TOKEN, "marker_index": 1,
                          "position_beats": 16, "confirm": True}, f"marker-move {TOKEN} 1 16.0"),
    ("grid_cue_markers", {"operation": "jump", "marker_index": 0, "cooperative": True}, "marker-jump 0"),
    ("grid_cue_markers", {"operation": "delete", "expected_project_token": TOKEN, "marker_index": 0,
                          "confirm": True}, f"marker-delete {TOKEN} 0"),
])
async def test_project_tools_send_exact_bridge_commands(name, arguments, command):
    controller, bridge = _controller()
    result = await execute_tool(controller, name, arguments)
    bridge.request.assert_called_once_with(command)
    assert json.loads(result[0].text)["ok"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "arguments"), [
    ("grid_track_structure", {"operation": "create", "expected_project_token": TOKEN, "kind": "audio"}),
    ("grid_track_structure", {"operation": "rename", "expected_project_token": TOKEN, "track_index": 0,
                              "name": "x", "confirm": "true"}),
    ("grid_scene_control", {"operation": "launch", "scene_index": 0}),
    ("grid_remote_control_edit", {"operation": "set", "expected_selection_token": TOKEN, "slot": 0,
                                  "value": 0.5}),
    ("grid_cue_markers", {"operation": "add", "expected_project_token": TOKEN, "confirm": False}),
])
async def test_project_writes_need_authority(name, arguments):
    controller, bridge = _controller()
    await execute_tool(controller, name, arguments)
    bridge.request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "arguments"), [
    ("grid_track_structure", {"operation": "delete", "expected_project_token": TOKEN, "track_index": 0}),
    ("grid_scene_control", {"operation": "delete", "expected_project_token": TOKEN, "scene_index": 0}),
    ("grid_remote_control_edit", {"operation": "delete_page", "expected_selection_token": TOKEN}),
    ("grid_cue_markers", {"operation": "delete", "expected_project_token": TOKEN, "marker_index": 0}),
])
async def test_deletes_need_confirm_not_cooperative(name, arguments):
    controller, bridge = _controller()
    await execute_tool(controller, name, {**arguments, "cooperative": True})
    bridge.request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "arguments"), [
    ("grid_track_structure", {"operation": "rename", "expected_project_token": TOKEN, "track_index": 0}),
    ("grid_track_structure", {"operation": "delete", "expected_project_token": TOKEN, "track_index": 0,
                              "name": "x"}),
    ("grid_track_structure", {"operation": "color", "expected_project_token": TOKEN, "track_index": 0,
                              "color": "red"}),
    ("grid_scene_control", {"operation": "rename", "scene_index": 0, "name": "x"}),
    ("grid_remote_control_edit", {"operation": "rename", "expected_selection_token": TOKEN, "slot": 0,
                                  "name": "bad\nname"}),
    ("grid_cue_markers", {"operation": "jump"}),
    ("grid_cue_markers", {"operation": "list", "marker_index": 0}),
])
async def test_operation_fields_are_checked(name, arguments):
    controller, bridge = _controller()
    await execute_tool(controller, name, {**arguments, "confirm": True})
    bridge.request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [
    {"track_index": 0, "notes": [{"pitch": 60}] * 17, "duration_ms": 500},
    {"track_index": 0, "notes": [{"pitch": 128}], "duration_ms": 500},
    {"track_index": 0, "notes": [{"pitch": 60, "velocity": 0}], "duration_ms": 500},
    {"track_index": 0, "notes": [{"pitch": 60}], "duration_ms": 9000},
    {"track_index": 0, "notes": [], "duration_ms": 500},
    {"track_index": 0, "notes": [{"pitch": 60}]},
    {"stop": True, "track_index": 0},
])
async def test_audition_limits(arguments):
    controller, bridge = _controller()
    await execute_tool(controller, "grid_audition", arguments)
    bridge.request.assert_not_called()


def test_names_are_encoded_base64url():
    assert project_tools.encode_name({"name": "Bass / Sub?"}) == _b64("Bass / Sub?")
    with pytest.raises(ValueError):
        project_tools.encode_name({"name": "   "})
    with pytest.raises(ValueError):
        project_tools.encode_name({"name": "x" * 257})
