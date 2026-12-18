# Bitwig Grid Bridge

Inspect, build, and shape native Bitwig Grid patches through a local bridge that
shows guarded changes before they are applied.

[Install and activate](quickstart.md){ .md-button .md-button--primary }
[Current boundaries](agent/tools.md){ .md-button }

[![Version 0.2.1 documentation](https://img.shields.io/badge/docs-0.2.1-d9ff74?style=flat-square&labelColor=12232d)](release-0.2.1.md)
[![Bitwig Studio 6.1.1 · 6.1.4 · 6.2 Beta 1/3](https://img.shields.io/badge/Bitwig-6.1.1_·_6.1.4_·_6.2_Beta_1%2F3-48e9df?style=flat-square&labelColor=12232d)](installation.md)
[![MIT license](https://img.shields.io/badge/license-MIT-48e9df?style=flat-square&labelColor=12232d)](https://github.com/PopolQue/bitwig-grid-bridge/blob/main/LICENSE)
{ .bridge-badges }

## First, make the connection

Install the extension and use the read-only inspection procedure in the
[quickstart](quickstart.md). The source builds for **Bitwig Studio 6.2 Beta 1/3** (Controller API 26, all features)
and **6.1.1 / 6.1.4** (API 25, without the 6.2 live features). Python 3.10 or newer is required for the example script;
an MCP client is optional. The running native endpoint must report protocol 4
and the running MCP server's `tools/list` response is authoritative.

## Then, make music

- **Shape a sound.** Use [musical styling](musical-styling.md) for bounded
  selected-device parameter changes.
- **Build a Grid patch.** Use the [minimal techno guide](techno-quickstart.md)
  with fresh graph identities and read-backs.
- **Export an offline score.** Use [offline composition and export](agent/workflows.md#9-offline-composition-and-export).
  This produces Type-1 MIDI and a manifest; it does not import or realize a
  Bitwig project.
- **Prepare a performance.** [Live-set construction](live-set.md) covers
  transport, track, mix, device, and action boundaries.

## Keep control of the session

Use **observe → preview → authorize → apply → verify**. A preview is not a
mutation, and a submitted host operation is not proof of completion or sound
quality.

- Work in a project copy for experiments.
- Re-read project, selection, mix, and graph identities before changing them.
- Treat `graph_available: false` as a hard boundary; do not invent modules,
  ports, or cables.
- After an ambiguous timeout, inspect the result before retrying.
- Keep backups; session restore and Bitwig's global undo are different scopes.

## Go deeper

| You want to… | Start here |
| --- | --- |
| Run a repeatable script | [Python automation](scripting.md) |
| Connect an AI or MCP client | [Integration overview](agent/index.md) |
| Find an operation quickly | [Cheat sheet](cheatsheet.md) · [Tool reference](agent/tools.md) |
| Understand identity, ranges, and safety | [Data and safety](agent/models.md) |
| Look up modules or modulation sources | [Device inventory](grid-device-inventory.md) · [Modulator catalog](grid-modulator-catalog.md) |

All bridge traffic stays local. The bridge intentionally does not implement
arranger clip/note editing, automation points, MIDI file import or voice
realization, live capture, audio rendering/export, or project save/new/load/
delivery. Read the [integration boundaries](agent/index.md) before building
automation around it.
