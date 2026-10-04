"""
Tests for the Bitwig MCP Server tools module.
"""

from unittest.mock import MagicMock

import pytest

from bitwig_mcp_server.mcp.tools import execute_tool, get_bitwig_tools


def test_get_bitwig_tools():
    """Test that get_bitwig_tools returns the expected tools."""
    tools = get_bitwig_tools()

    # Get all tool names
    tool_names = {tool.name for tool in tools}

    # Check the supported Grid Bridge tool surface.
    expected_core_names = {
        "get_selected_device_state",
        "set_selected_device_parameters",
        "save_parameter_snapshot",
        "compare_parameter_snapshots",
        "apply_parameter_snapshot",
        "grid_list_style_presets",
        "grid_list_soundscape_styles",
        "grid_soundscape_plan",
        "get_grid_host_modulators",
        "grid_shape_start",
        "grid_shape_compose",
        "grid_shape_status",
        "grid_shape_apply",
        "grid_shape_undo",
        "grid_insert_device",
        "grid_insert_module",
        "grid_insert_modulator",
        "grid_set_modulator_parameter",
        "grid_set_module_parameter",
        "grid_connect_modules",
        "grid_connect_modulator",
        "grid_disconnect_module",
        "get_grid_graph",
        "search_grid_modules",
        "search_grid_modulators",
        "grid_project_undo",
        "grid_project_redo",
        "grid_navigate_device",
        "grid_list_tracks",
        "grid_select_track",
    }
    for tool_name in expected_core_names:
        assert tool_name in tool_names, f"Missing core tool: {tool_name}"
    assert tool_names.isdisjoint(
        {
            "transport_play",
            "set_tempo",
            "set_track_volume",
            "set_track_pan",
            "toggle_track_mute",
            "set_device_parameter",
            "toggle_device_bypass",
            "select_device_sibling",
            "navigate_device",
            "enter_device_layer",
            "exit_device_layer",
            "toggle_device_window",
        }
    )

    # Check schema structure
    for tool in tools:
        assert hasattr(tool, "inputSchema")
        assert isinstance(tool.inputSchema, dict)
        assert "type" in tool.inputSchema
        assert tool.inputSchema["type"] == "object"


@pytest.mark.asyncio
async def test_execute_tool_set_selected_device_parameters():
    """Batch parameter writes preserve integer indexes and values."""
    controller = MagicMock()
    controller.set_selected_device_parameters.return_value = [1, 2]

    result = await execute_tool(
        controller,
        "set_selected_device_parameters",
        {"parameters": {"1": 64, "2": 96}},
    )

    controller.set_selected_device_parameters.assert_called_once_with({1: 64, 2: 96})
    assert '"changed": [1, 2]' in result[0].text


@pytest.mark.asyncio
async def test_execute_tool_compare_parameter_snapshots():
    """Snapshot comparison is returned as structured JSON."""
    controller = MagicMock()
    controller.compare_parameter_snapshots.return_value = {
        "identical": False,
        "changed": [{"index": 1, "before": 64, "after": 96}],
    }

    result = await execute_tool(
        controller,
        "compare_parameter_snapshots",
        {"first": "dry", "second": "bright"},
    )

    controller.compare_parameter_snapshots.assert_called_once_with("dry", "bright")
    assert '"identical": false' in result[0].text


@pytest.mark.asyncio
async def test_execute_tool_grid_shape_style_preview():
    controller = MagicMock()
    controller.get_selected_device_state.return_value = {
        "available": True,
        "properties": {"name": "Poly Grid"},
        "parameters": [
            {"index": 2, "name": "PW", "exists": True, "value": 64.0},
        ],
    }

    result = await execute_tool(
        controller,
        "grid_shape_start",
        {"brief": "slow evolving air", "style": "slow-air"},
    )

    assert "slow-air" in result[0].text
    assert "mutates" in result[0].text
    assert controller.set_selected_device_parameters.call_count == 0


@pytest.mark.asyncio
async def test_execute_tool_lists_style_presets():
    result = await execute_tool(MagicMock(), "grid_list_style_presets", {})

    assert "slow-air" in result[0].text
    assert "percussive contrast" in result[0].text










@pytest.mark.asyncio
async def test_execute_tool_soundscape_plan_is_non_mutating():
    controller = MagicMock()

    result = await execute_tool(
        controller,
        "grid_soundscape_plan",
        {
            "brief": "A sparse rainy night with distant tonal events",
            "density": 0.2,
            "motion": 0.4,
        },
    )

    assert '"style": "weather-texture"' in result[0].text
    assert '"mutates"' not in result[0].text
    controller.assert_not_called()


@pytest.mark.asyncio
async def test_execute_tool_host_modulator_inspection():
    controller = MagicMock()
    controller.get_grid_host_modulators.return_value = {
        "available": True,
        "sources": [{"source_index": 0, "name": "Random", "mapped": False}],
    }

    result = await execute_tool(controller, "get_grid_host_modulators", {})

    assert '"Random"' in result[0].text
    controller.get_grid_host_modulators.assert_called_once_with()


@pytest.mark.asyncio
async def test_execute_tool_lists_and_selects_grid_track():
    controller = MagicMock()
    controller.grid_tracks.return_value = {
        "ok": True,
        "tracks": [{"index": 2, "name": "Poly Grid"}],
    }
    controller.grid_select_track.return_value = {
        "ok": True,
        "selection": "track",
        "index": 2,
    }

    tracks = await execute_tool(controller, "grid_list_tracks", {})
    selected = await execute_tool(
        controller, "grid_select_track", {"track_index": 2}
    )

    assert '"Poly Grid"' in tracks[0].text
    assert '"index": 2' in selected[0].text
    controller.grid_tracks.assert_called_once_with()
    controller.grid_select_track.assert_called_once_with(2)



@pytest.mark.asyncio
@pytest.mark.parametrize("authority", [
    {}, {"confirm": False}, {"confirm": "true"}, {"confirm": 1},
    {"cooperative": "true"}, {"cooperative": 1},
])
async def test_graph_write_does_not_reach_controller_without_boolean_authority(authority):
    controller = MagicMock()
    await execute_tool(controller, "grid_connect_modules", {
        "source_module_id": "2", "source_port": 0,
        "target_module_id": "1", "target_port": 0,
        "expected_revision": "0" * 64, **authority,
    })
    controller.grid_connect_modules.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("revision", [None, "", "0" * 63, "g" * 64])
async def test_graph_write_does_not_reach_controller_with_invalid_revision(revision):
    controller = MagicMock()
    await execute_tool(controller, "grid_set_module_parameter", {
        "module_id": "2", "parameter_id": "LEVEL", "value": 0.25,
        "expected_revision": revision, "confirm": True,
    })
    controller.grid_set_module_parameter.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("index", [True, -1, 64, 1.5, "2"])
async def test_track_selection_rejects_noninteger_and_out_of_window_targets(index):
    controller = MagicMock()
    await execute_tool(controller, "grid_select_track", {"track_index": index})
    controller.grid_select_track.assert_not_called()
