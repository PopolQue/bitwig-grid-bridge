from unittest.mock import MagicMock, patch

import pytest

from bitwig_mcp_server.bridge import GridBridgeClient, GridBridgeError
from bitwig_mcp_server.mcp.server import BitwigMCPServer
from bitwig_mcp_server.settings import Settings


def test_mcp_server_uses_bridge_only_by_default():
    """Default MCP startup must not bind or send on legacy OSC ports."""
    with (
        patch("bitwig_mcp_server.mcp.server.MCPServer"),
        patch(
            "bitwig_mcp_server.mcp.server.BitwigOSCController"
        ) as controller_class,
    ):
        BitwigMCPServer(Settings())

    assert controller_class.call_args.kwargs["bridge_enabled"] is True
    assert controller_class.call_args.kwargs["osc_enabled"] is False




def test_bridge_client_track_commands():
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.makefile.return_value.readline.return_value = '{"ok":true}'

    with patch("socket.create_connection", return_value=connection):
        client = GridBridgeClient()
        client.tracks()
        client.select_track(2)

    calls = [call.args[0] for call in connection.sendall.call_args_list]
    assert calls == [b"tracks\n", b"track 2\n"]


def test_bridge_client_atomic_parameter_batch():
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.makefile.return_value.readline.return_value = (
        '{"ok":true,"changed":[1,2]}'
    )
    with patch("socket.create_connection", return_value=connection):
        result = GridBridgeClient().set_parameters_atomic({1: 64, 2: 32})

    assert result["changed"] == [1, 2]
    connection.sendall.assert_called_once_with(b"batch 1=0.5 2=0.25\n")


def test_bridge_client_rejects_bridge_error():
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.makefile.return_value.readline.return_value = (
        '{"ok":false,"error":"parameter does not exist"}'
    )
    with patch("socket.create_connection", return_value=connection):
        try:
            GridBridgeClient().state()
        except GridBridgeError as error:
            assert str(error) == "parameter does not exist"
        else:
            raise AssertionError("expected GridBridgeError")




@pytest.mark.parametrize("command", ["ping\nundo", "ping\rundo", "ping\0", ""])
def test_bridge_rejects_multiple_or_ambiguous_command_frames(command):
    with patch("socket.create_connection") as connect:
        with pytest.raises(ValueError, match="one command line"):
            GridBridgeClient().request(command)
    connect.assert_not_called()


@pytest.mark.parametrize("revision", ["", "0" * 63, "G" * 64, None])
def test_graph_write_requires_a_well_formed_reviewed_revision(revision):
    with patch("socket.create_connection") as connect:
        with pytest.raises(ValueError, match="expected_revision"):
            GridBridgeClient().graph_clear(revision)
    connect.assert_not_called()
