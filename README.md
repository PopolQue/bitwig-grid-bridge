<div align="center">
  <img src="site/assets/bridge-logo.svg" width="256" height="144" alt="Bitwig Grid Bridge">
  <h1>Bitwig Grid Bridge</h1>
</div>

Inspect, build, and shape native Bitwig Grid patches through a local bridge. Use Python scripts directly, or connect an MCP client for preview-first musical work.

[![Version 0.2.0 documentation](https://img.shields.io/badge/docs-0.2.0-d9ff74?style=flat-square&labelColor=12232d)](docs/release-0.2.0.md)
[![Bitwig Studio 6.1.1](https://img.shields.io/badge/Bitwig-6.1.1-48e9df?style=flat-square&labelColor=12232d)](docs/installation.md)
[![CI status](https://img.shields.io/github/actions/workflow/status/critx-jt/bitwig-grid-bridge/main.yml?branch=main&style=flat-square&labelColor=12232d&label=checks)](https://github.com/critx-jt/bitwig-grid-bridge/actions/workflows/main.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-48e9df?style=flat-square&labelColor=12232d)](LICENSE)

**[Start with the quickstart](docs/quickstart.md)** · [Documentation](https://critx-jt.github.io/bitwig-grid-bridge/) · [0.2.0 release notes](docs/release-0.2.0.md)

## Make the connection

Version **0.2.0 supports Bitwig Studio 6.1.1 exactly**, using Controller API 25. Python 3.10 or newer runs the example script. No MCP client is needed for the first connection.

1. Download the matching `bitwig-grid-bridge-VERSION.zip` from [GitHub Releases](https://github.com/critx-jt/bitwig-grid-bridge/releases). The bundle includes the extension, scripts, and public examples. If 0.2.0 assets are not published yet, follow the [source-build instructions](docs/installation.md#build-from-source).
2. Copy `BitwigGridBridge.bwextension` into your Bitwig Studio `Extensions` directory. See [platform paths](docs/installation.md).
3. Restart Bitwig, then add and enable **Bitwig Grid Bridge** under **Settings → Controllers**.
4. Open a project copy, select a device, and run this from the extracted bundle or checkout:

```bash
python examples/automation/grid_bridge_demo.py inspect
```

Look for `ok: true`, the runtime version, and the selected device. This is a read-only check. Silence is the expected soundtrack.

For a selected supported Grid device:

```bash
python examples/automation/grid_bridge_demo.py graph
```

If `graph_available` is false, stop graph editing and use the [troubleshooting guide](docs/quickstart.md#if-something-fails). Copying an extension file is not proof that Bitwig loaded it.

## Make music

- [Shape a sound](docs/musical-styling.md) with bounded, previewed parameter changes.
- [Build a native techno patch](docs/techno-quickstart.md) with kick and bass roles.
- [Compose and deliver a track](docs/workflows.md#compose-and-deliver-a-complete-song): plan notes and sections, realize native voices, then verify the result. MIDI alone is not an audio production.
- [Prepare a live set](docs/live-set.md) with deliberate scenes and performance controls.
- [Automate with Python](docs/scripting.md) or consult the [tool reference](docs/agent/tools.md).

## Optional MCP integration

From a checkout with `uv` installed:

```bash
uv sync --frozen
BITWIG_MCP_GRID_BRIDGE_ENABLED=true uv run bitwig-mcp
```

Configure your client using [MCP installation](docs/installation.md). The bridge is local; offline score planning does not require Bitwig. Importing a score does not create its instruments or prove that it sounds right.

## Work safely

Observe → preview → authorize → apply → verify. Preserve existing routing unless a change explicitly calls for replacing it. After an ambiguous timeout, inspect the result before retrying a mutation.

Use project copies and backups. Shaping-session rollback restores parameters; Bitwig’s global undo applies to host operations. Neither is a substitute for a backup.

See [workflow recovery](docs/agent/workflows.md#recovery-selection) and [data and safety](docs/agent/models.md) for exact identity, revision, and authorization rules.

## Contribute

Read [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and checks. Report reproducible problems through [GitHub Issues](https://github.com/critx-jt/bitwig-grid-bridge/issues), without attaching private projects, credentials, or recordings.

Licensed under [MIT](LICENSE). Bundled font notices are in [site/assets/fonts](site/assets/fonts).
