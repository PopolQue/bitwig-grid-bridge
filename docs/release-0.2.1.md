# Version 0.2.1

Bugfix release for reliable Bitwig 6.1.1 control and documentation that can be
used directly beside the DAW. The black-and-amber reading identity is unchanged.

## Documentation fixes

- All 57 registered MCP tools have individual anchors, source-derived argument
  contracts, illustrative requests, response guidance, and recovery instructions.
  `tools/tool_reference.py --check` detects registration/documentation drift.
- Quickstart includes macOS, Linux, and Windows installation paths, read-only
  verification, stop conditions, and a clear next step. Source builds and
  historical verification evidence are disclosed separately from the main path.
- Search decodes text entities, prioritizes exact tool names, and links directly
  to the relevant contract. The existing keyboard shortcut is visible.
- Keyboard users can skip navigation and focus the article. Search help and code
  comments meet AA text contrast; navigation and platform disclosures have
  touch targets of at least 44px.
- Prose uses a narrower reading measure while tables and code retain room.
  Mobile readers reach the tool-family index without a long safety preface.

## Runtime corrections

- Use current Controller API 25 accessors and reject deprecated SDK calls at
  compilation rather than discovering incompatible methods in a live session.
- Guard device edits against selection changes at execution time; expose public
  transport, track, mix, device, and action controls with explicit read-back.
- Correct pan-versus-gain targeting and apply programmatic mix writes without
  waiting for hardware pickup. Register mix observers only during initialization.
- Read native host-modulator names and mappings without misrepresenting the
  owning device name as a unique modulation-source identity.
- Guard Grid edits with fresh revisions; resolve display values using native
  definitions; preserve staged patch boundaries and scoped parameter restoration.
- Keep generated composition section starts on bar boundaries while preserving
  the requested final duration. Offline MIDI and audio-file workflows remain
  separate from live project operations.
- Correct Python type narrowing across graph traversal, composition duration,
  audio metrics, and host dispatch without weakening runtime identity guards.

## Compatibility and upgrade

Package and extension version: **0.2.1**. Native protocol: **4**. Controller API:
**25**. Private Grid bindings require **Bitwig Studio 6.1.1** and fail closed on
unsupported runtimes. Public controls can remain available without a selected
Grid graph.

Install the matching extension and MCP adapter together. Save work and restart
Bitwig after replacing the extension; copying the file alone is not activation
proof. Follow [Quickstart](https://bgb.jeti.cc/quickstart/) and inspect capabilities before writes.

This release does not provide native arranger/automation editing, MIDI import or
voice realization, live capture, rendering/export, or project save/load. Offline
artifacts are not evidence of those capabilities. The earlier macOS live
verification remains explicitly labelled as a tested **0.2.0** build in
[Installation](https://bgb.jeti.cc/installation/#local-macos-verification); it is not promoted to
verification of newly packaged bytes.
