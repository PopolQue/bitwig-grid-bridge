<div align="center">
  <img src="site/assets/bridge-logo.svg" width="256" height="144" alt="Bitwig Grid Bridge">
  <h1>Bitwig Grid Bridge</h1>
</div>

Inspect and shape native Bitwig Grid patches through a local bridge. Use Python scripts directly, or connect an MCP client for preview-first musical work.

[![Bitwig Studio 6.2 Beta 1/3 · 6.1.4](https://img.shields.io/badge/Bitwig-6.2_Beta_1%2F3_·_6.1.4-48e9df?style=flat-square&labelColor=12232d)](docs/installation.md)
[![CI status](https://img.shields.io/github/actions/workflow/status/PopolQue/bitwig-grid-bridge/main.yml?branch=main&style=flat-square&labelColor=12232d&label=checks)](https://github.com/PopolQue/bitwig-grid-bridge/actions/workflows/main.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-48e9df?style=flat-square&labelColor=12232d)](LICENSE)

> This is a fork of [critx-jeti/bitwig-grid-bridge](https://github.com/critx-jeti/bitwig-grid-bridge) (MIT). It adds Bitwig 6.1.4 and 6.2 Beta 1/3 support, a Bitwig 6.2 build with launcher clips/notes, device modulators, browser insertion and key/scale tools, and [tooling to support new Bitwig builds](tools/bitwig_remap/README.md).

**[Start with the quickstart](docs/quickstart.md)** · [Documentation](https://bgb.jeti.cc/) · [Installation](docs/installation.md)

## Scope at a glance

The source builds two extensions: **Bitwig Studio 6.2 Beta 1/3** (Controller API 26 with Bitwig's beta-API flag; all features) and **Bitwig Studio 6.1.1 / 6.1.4** (API 25; everything except the launcher-clip, arranger-note, modulator, browser, automation-lane and key/scale features). The MCP server source registers 80 tools in seven groups: native song/transport (including root key and scale), track, mix, device, action, and Grid graph helpers; launcher clips and notes, notes of the selected arranger clip, automation-lane inventory, device modulators, and the insertion browser; project structure (create/delete/rename tracks and scenes, cue markers), note audition and remote-control pages; guarded Grid patch sessions; staged sound-shaping sessions; offline MIDI composition; and offline audio analysis. The source registration is a catalog, not a claim that a live Bitwig session has been accepted. The running server's `tools/list` response and the native `capabilities` response are authoritative for the session.

Available native operations include:

- read-only song/transport, track, mix, device, action, Grid capability, graph, catalog, and parameter-resolution state;
- guarded transport, track arm/mute, mix gain/pan/send, device insertion/removal, and Grid graph move/clear/edit operations;
- preview-first Grid analysis and patch sessions, including scoped parameter restore;
- launcher clip creation, note read/write (any grid down to 1/64, including triplets), launch/stop/clear/duplicate/quantize;
- device-modulator insertion, live modulation-source output, browser search/insert, and project root key/scale;
- offline Type-1 MIDI planning/export with a digest-bound manifest; and
- offline audio-file analysis and attenuation-only RMS comparison.

The bridge does **not** provide arranger clip/note editing, automation point reading or writing (Controller API 26 exposes automation lanes only), MIDI file import or voice realization, live capture, audio rendering/export, or project save/new/load/delivery. Offline MIDI export is an artifact; it does not create Bitwig instruments, import a project, render audio, or prove that a result sounds right. See the [tool reference](docs/agent/tools.md) and [workflow boundaries](docs/agent/workflows.md).

## Install and connect

1. Read the [installation and activation guide](docs/installation.md). Build the extension from source when the current native runtime is required; an older copied `.bwextension` is not evidence that the running controller loaded the current code.
2. Source builds can use `make install-extension` to build and install both variants. For a release bundle, copy `BitwigGridBridge.bwextension` (Bitwig 6.2) and/or `BitwigGridBridge-6.1.bwextension` (Bitwig 6.1.x) into the platform directory described in the installation guide; both can share the folder.
3. Save work, restart Bitwig, then add **Bitwig Grid Bridge** (6.2) or **Bitwig Grid Bridge (Bitwig 6.1)** under **Settings → Controllers**. Enable only one; both use port 8765. A ControllerHost restart alone is not a reliable proof of code reload.
4. Confirm the native direct endpoint reports protocol 4 and the expected capability flags. Then inspect the MCP server's `tools/list`; do not infer a running session from a copied file or a historical inventory.

The direct native endpoint is local and bound to `127.0.0.1:8765` when the extension is running. The native graph API is private and version/signature checked, so graph capability flags can be unavailable even when public host controls work. Do not use a throwaway native attach probe as an installation test.

## Make music safely

- [Shape a sound](docs/musical-styling.md) with bounded, previewed parameter changes.
- [Build a native Grid patch](docs/techno-quickstart.md) with fresh graph identity and revision reads.
- [Plan and export an offline MIDI artifact](docs/agent/workflows.md#9-offline-composition-and-export); then import or realize it manually in a DAW if desired.
- [Analyze or compare audio files](docs/agent/workflows.md#10-audio-file-analysis-and-rms-comparison) without implying live capture or rendering.
- [Automate with Python](docs/scripting.md) or consult the [MCP tool reference](docs/agent/tools.md).

## Optional MCP integration

From a checkout with `uv` installed:

```bash
uv sync --frozen
BITWIG_MCP_GRID_BRIDGE_ENABLED=true uv run bitwig-mcp
```

Configure the client using [MCP installation](docs/installation.md#mcp-server). Offline score planning and audio analysis do not require Bitwig. Native public writes return a submitted/immediate proxy observation; they are not complete until a fresh read-back reports the new state. Keep project copies and inspect after every guarded mutation.

## Work safely

Observe → preview → authorize → apply → verify. Fresh project, selection, mix, and graph tokens are required for guarded operations. A stale revision or token freezes/rejects the operation rather than guessing. After an ambiguous timeout, read current state before retrying. Bitwig's global undo applies to host operations; patch-session restore is scoped to the parameters recorded by that session, and neither is a substitute for a backup.

See [workflow recovery](docs/agent/workflows.md#recovery-and-ambiguous-results) and [data and safety](docs/agent/models.md) for exact identity, revision, and authorization rules.

## Contribute

Read [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and checks. Report reproducible problems through [GitHub Issues](https://github.com/PopolQue/bitwig-grid-bridge/issues), without attaching private projects, credentials, or recordings.

Licensed under [MIT](LICENSE). Bundled font notices are in [site/assets/fonts](site/assets/fonts).
