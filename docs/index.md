
# Bitwig Grid Bridge

Inspect, build, and shape native Bitwig Grid patches—with a local bridge that lets you see what will change before you change it.
{ .bridge-lead }

[Install and verify](quickstart.md){ .md-button .md-button--primary }
[What’s new in 0.2.0](release-0.2.0.md){ .md-button }

[![Version 0.2.0 documentation](https://img.shields.io/badge/docs-0.2.0-d9ff74?style=flat-square&labelColor=12232d)](release-0.2.0.md)
[![Bitwig Studio 6.1.1](https://img.shields.io/badge/Bitwig-6.1.1-48e9df?style=flat-square&labelColor=12232d)](installation.md)
[![MIT license](https://img.shields.io/badge/license-MIT-48e9df?style=flat-square&labelColor=12232d)](https://github.com/critx-jt/bitwig-grid-bridge/blob/main/LICENSE)
{ .bridge-badges }

## First, make the connection

Install the extension, select a device, and run the read-only inspection command. A working connection returns `ok: true`, the runtime version, and the selected device. Nothing plays. Nothing moves. For once, that is the point.

The bridge supports **Bitwig Studio 6.1.1 exactly**, using Controller API 25. You need Python 3.10 or newer for the example script; an AI client is optional. Follow the [quickstart](quickstart.md) for the shortest path, or [installation](installation.md) for platform paths and troubleshooting.

## Then, make music

- **Shape a sound.** Start with [musical styling](musical-styling.md): choose a role and motion, preview a small parameter change, then apply it.
- **Build a groove.** The [minimal techno guide](techno-quickstart.md) walks through a native kick and bass patch.
- **Arrange a track.** [Composition and delivery](workflows.md#compose-and-deliver-a-complete-song) covers score planning, MIDI export, native realization, and verification. MIDI is a score, not a finished recording.
- **Prepare a performance.** [Live-set construction](live-set.md) organizes scenes, roles, and bounded performance controls.
{ .bridge-paths }

## Keep control of the session

Use **observe → preview → authorize → apply → verify**. A preview is not a mutation, and an accepted command is not proof that the sound is right.

- Work in a project copy for experiments. Re-read the selected device and graph before changing them.
- Treat `graph_available: false` as a hard boundary: do not invent modules, ports, or cables.
- After an ambiguous timeout, inspect the result before retrying. See [recovery](agent/workflows.md#recovery-selection).
- Keep project backups. Session parameter rollback and Bitwig’s global undo are different operations.

## Go deeper

| You want to… | Start here |
| --- | --- |
| Run a repeatable script | [Python automation](scripting.md) |
| Connect an AI or MCP client | [Integration overview](agent/index.md) |
| Find an operation quickly | [Cheat sheet](cheatsheet.md) · [Tool reference](agent/tools.md) |
| Understand identity, ranges, and safety | [Data and safety](agent/models.md) |
| Look up modules or modulation sources | [Device inventory](grid-device-inventory.md) · [Modulator catalog](grid-modulator-catalog.md) |

All bridge traffic stays local. Optional Nitro inspection supplies static DSP evidence; it does not establish a live module’s identity. [Read the integration boundaries](agent/index.md) before building automation around them.
