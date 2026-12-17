#!/usr/bin/env python3
"""Generate the source-level MCP tool reference.

The JSON schema in ``get_bitwig_tools`` is the contract for argument names and
constraints.  This module deliberately imports registrations only: it never
creates a controller, opens an OSC socket, or connects to Bitwig.

Run ``uv run python tools/tool_reference.py`` to write ``docs/agent/tools.md``;
pass ``--check`` in CI to fail when the checked-in guide is stale.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = ROOT / "docs" / "agent" / "tools.md"
EXPECTED_TOOL_COUNT = 80
TOKEN = "0" * 64
UUID = "00000000-0000-4000-8000-000000000000"

# Registration modules own these sets.  The family index is therefore derived
# from the same registrations used by the server rather than a second tool
# inventory maintained in this document.
from bitwig_mcp_server import grid_audio, grid_composition, grid_patch  # noqa: E402
from bitwig_mcp_server.mcp import host_tools, live_tools, project_tools  # noqa: E402
from bitwig_mcp_server.mcp.tools import get_bitwig_tools  # noqa: E402


FAMILY_ORDER: tuple[tuple[str, str], ...] = (
    ("Core and Grid", "core"),
    ("Native host", "host"),
    ("Live clips, modulators and browser (Bitwig 6.2)", "live"),
    ("Project structure, audition and remote controls", "project"),
    ("Guarded patch session", "patch"),
    ("Offline composition", "composition"),
    ("Offline audio", "audio"),
)
FAMILY_ANCHOR_PREFIX: dict[str, str] = {
    "core": "core-and-grid-tools",
    "host": "native-host-tools",
    "live": "live-tools",
    "project": "project-tools",
    "patch": "guarded-patch-session-tools",
    "composition": "offline-composition-tools",
    "audio": "offline-audio-tools",
}



PURPOSE_OVERRIDES: dict[str, str] = {
    "grid_track_plan": "Create an offline, bounded composition plan from a brief; this does not mutate Bitwig.",
    "grid_track_start": "Start a process-local reviewed composition session from an offline plan.",
}

# These are editorial explanations of implementation behavior, not replacements
# for schema facts.  Every generated section has one explicit recovery action.
RECOVERY: dict[str, str] = {
    "grid_arranger_clip": "If `exists` is false, ask the user to select an arranger clip in Bitwig; the API cannot select one by position.",
    "grid_arranger_read_notes": "If no clip is selected or the selection changes during the read, call `grid_arranger_clip` and retry; never infer notes from a failed read.",
    "grid_arranger_write_notes": "On a stale project or arranger clip token, call `grid_song_state` and `grid_arranger_clip` for fresh tokens; verify with `grid_arranger_read_notes`.",
    "grid_arranger_clip_control": "On a stale token, re-read `grid_song_state` and `grid_arranger_clip`; verify the edit with `grid_arranger_read_notes`.",
    "grid_track_structure": "On a stale project token call `grid_song_state` for a fresh one; verify the change with `grid_list_tracks`, and undo with `grid_project_undo` if it went wrong.",
    "grid_scenes": "Only the first 16 scenes are listed; if a scene is missing, check `scene_count`.",
    "grid_scene_control": "On a stale project token call `grid_song_state`; verify with `grid_scenes`. If `create` reports no action, check `grid_list_actions` for a scene action.",
    "grid_audition": "If notes keep sounding, call again with `stop: true`; an audition needs an instrument on the track to be audible.",
    "grid_remote_controls": "If `device_exists` is false, select a device with `grid_navigate_device` and read again.",
    "grid_remote_control_edit": "On a stale selection token call `get_selected_device_state` for a fresh one; verify with `grid_remote_controls`. Controls can only be set when `mapped` is true.",
    "grid_cue_markers": "On a stale project token call `grid_song_state`; verify with operation `list`. Marker indexes shift after add or delete, so list again before the next edit.",
    "grid_clip_slots": "Call `grid_song_state` or `grid_list_tracks` to confirm the track index still exists, then read the slots again.",
    "grid_clip_read_notes": "If the clip cursor does not bind or the selection changes, re-read `grid_clip_slots` and retry; never infer notes from a failed read.",
    "grid_clip_create": "On a stale project token or occupied slot, call `grid_song_state` and `grid_clip_slots`, then choose an empty slot with a fresh token.",
    "grid_clip_write_notes": "After any error or uncertain result, call `grid_clip_read_notes` before retrying; `replace` mode clears the clip first, so prefer `add` when unsure.",
    "grid_clip_control": "Read `grid_clip_slots` (and `grid_clip_read_notes` after clear/duplicate/quantize) to verify; stops honour launch quantization, so `playing` may stay true briefly.",
    "grid_automation_lanes": "Select the intended track with `grid_select_track`, then read again; automation points are not available through the public API.",
    "grid_list_modulation_sources": "If `device_exists` is false, select a device with `grid_navigate_device` and read again.",
    "search_device_modulators": "If no modulator matches, search with a shorter name; only installed Bitwig device modulators are listed.",
    "grid_insert_device_modulator": "On a stale selection token, call `grid_list_devices` for a fresh token; verify with `grid_list_modulation_sources`.",
    "grid_browser_open": "If a browser is already open, cancel it with `grid_browser_control`; on a stale selection token call `grid_list_devices`.",
    "grid_browser_state": "If `open` is false, call `grid_browser_open` first.",
    "grid_browser_control": "Always check `grid_browser_state` before `commit`; use `cancel` to abandon without inserting, then verify the device chain with `grid_list_devices`.",
    "get_selected_device_state": "If `available` or `graph_available` is false, call `get_grid_capabilities` and keep graph work unavailable until the bridge reports it; do not treat fallback device properties as a live Grid graph.",
    "get_grid_capabilities": "If the bridge is unavailable, do not attempt graph writes; restore the local bridge/runtime first and call this read again.",
    "get_grid_graph": "If the read is unavailable or returns an error, stop mutations, call `get_grid_capabilities`, then re-read the graph before reviewing a write.",
    "search_grid_modules": "Use an empty or narrower query when there are no matches; use only package IDs returned by a fresh catalog read, never a guessed alias.",
    "search_grid_modulators": "Broaden the query if the result is empty, then use the returned module and parameter metadata; do not invent a modulator ID or port.",
    "grid_soundscape_plan": "Treat `module_queries` as search terms, not a patch payload: resolve them with `search_grid_modules`, then follow the returned `resolution` steps.",
    "grid_list_soundscape_styles": "Use a returned style `id` or omit the style; an absent style is not evidence that a private preset is available.",
    "get_grid_host_modulators": "If unavailable or `sources` is empty, leave host mapping unresolved and re-read selected-device state rather than claiming a mapping.",
    "grid_insert_modulator": "On a stale revision, unavailable bridge, or failed read-back, call `get_grid_graph`, review the intended insertion, and submit a new exact revision; never replay the old request.",
    "grid_connect_modulator": "Re-read the graph and catalog for exact module IDs and symbolic ports after any rejection; use a new graph revision and do not replay an ambiguous connection.",
    "grid_set_modulator_parameter": "Read the live graph for the parameter's range/options and exact module ID, then retry only with a fresh graph revision and reviewed value.",
    "grid_insert_module": "On a stale revision or catalog rejection, search the catalog and re-read the graph before submitting a newly reviewed insertion; do not guess a package ID.",
    "grid_set_module_parameter": "Use `get_grid_graph` to resolve the native range or discrete options, then use its fresh revision; a failed write is not permission to clamp or guess.",
    "grid_connect_modules": "Re-read the graph for exact module IDs and port names/indices, review the route, and submit a new revision after any stale or ambiguous result.",
    "grid_disconnect_module": "Treat this as a topology mutation: re-read the graph, confirm the target input, and use a fresh revision instead of retrying after an uncertain response.",
    "grid_list_style_presets": "Use only the returned authored profile names and values; if a profile is missing, choose another returned profile rather than fabricating one.",
    "grid_shape_start": "If the selected device or bridge is unavailable, keep the draft unapplied and restore capability first; otherwise review the returned draft before composing or applying.",
    "grid_shape_compose": "For an unknown session, start a new draft; for a rejected compose, call `grid_shape_status` and use the current session state instead of reusing stale assumptions.",
    "grid_shape_status": "If the session ID is unknown, start a new shaping session; if state changed externally, discard the draft and re-read the selected device.",
    "grid_shape_apply": "On a stale revision or external state change, call `grid_shape_status`, review a current draft, and apply only that revision with explicit authority; never replay the old apply.",
    "grid_shape_undo": "If there is no completed apply in the session, keep the current state and start a reviewed draft; do not treat undo as project-wide history.",
    "grid_project_undo": "After an ambiguous or unavailable host response, read selected-device/project state before deciding whether another undo is safe; do not blindly repeat it.",
    "grid_project_redo": "After an ambiguous or unavailable host response, read selected-device/project state before deciding whether another redo is safe; do not blindly repeat it.",
    "grid_navigate_device": "If navigation fails, re-read selected-device state and use only `next`, `previous`, or `parent`; do not infer the resulting selection.",
    "grid_list_tracks": "Use the returned zero-based live bank indexes; if unavailable, restore bridge availability and read again rather than assuming track names or indexes.",
    "grid_select_track": "If selection fails, re-list tracks and submit the current zero-based index; then read state before acting on the selection.",
    "set_selected_device_parameters": "If a parameter write fails, re-read selected-device state and use its exposed indexes and 0–128 values; do not silently clamp or substitute native 0–1 values.",
    "save_parameter_snapshot": "If the selected device is unavailable, resolve that state first; snapshot names are process-local, so recreate a missing snapshot rather than assuming it persisted.",
    "compare_parameter_snapshots": "If either name is unknown, save or select an existing process-local snapshot; do not infer differences from a live read alone.",
    "apply_parameter_snapshot": "If the snapshot is missing or stale, re-read state and recreate a reviewed snapshot; applying a snapshot is not a project-wide undo.",
    "grid_song_state": "If the read is unavailable, call `get_grid_capabilities` and restore the bridge; never treat an absent token as authorization for transport writes.",
    "grid_song_transport": "After rejection, timeout, or an ambiguous submitted response, call `grid_song_state`, then use the fresh project token and only fields for the chosen operation.",
    "grid_set_track_state": "On a stale token or rejected recording/automation state, call `grid_song_state`, review the track, and submit a fresh token with at least one requested state field.",
    "grid_inspect_mix": "Re-read this track after a rejected or ambiguous mix operation; use the returned mix revision and control IDs, not cached values.",
    "grid_set_mix": "On a stale mix revision, automation rejection, or uncertain result, call `grid_inspect_mix` and submit a reviewed normalized value with fresh project and mix tokens.",
    "grid_list_devices": "Use the returned selection token and UUIDs; after any device change, list the bank again because its window and token may change.",
    "grid_insert_device": "On a stale selection token or uncertain response, call `grid_list_devices`, review the exact UUID and position, and submit a new guarded request.",
    "grid_remove_device": "This is destructive: after any stale or ambiguous result, list devices and inspect selection before deciding whether removal occurred; never repeat blindly.",
    "grid_move_module": "On a stale graph revision or uncertain response, call `get_grid_graph`, confirm the module coordinates, and submit a new reviewed move.",
    "grid_clear_graph": "Treat failure or timeout as ambiguous: call `get_grid_graph` and review the before/after topology; never repeat a destructive clear without a fresh explicit review.",
    "grid_resolve_parameter_value": "Re-read the graph for the exact module, parameter, and revision when resolution fails; this read resolves a value but does not apply it.",
    "search_grid_devices": "Use only returned factory package UUIDs; broaden the query or re-check bridge availability when no device matches, and do not substitute a plug-in ID.",
    "grid_list_actions": "Review the exact returned action IDs; if invocation later fails or state is unclear, list actions again before selecting another ID.",
    "grid_invoke_action": "After an action may have run, read the affected state and list actions again; do not retry an ambiguous action because actions can open dialogs or change global state.",
    "grid_analyze": "If the graph is unavailable, restore bridge capability and analyze again; topology reachability is not evidence that a patch sounds correct.",
    "grid_patch_start": "Fix the recipe using fresh catalog/graph identities, explicit coordinates, exact symbolic ports, and `feedback_review` for feedback; start a new reviewed session rather than replaying a rejected recipe.",
    "grid_patch_status": "If the session is frozen, stop it and re-read the selected Grid before starting a new patch; do not replay the frozen session's next action.",
    "grid_patch_step": "On a stale revision, failed read-back, or frozen session, call `grid_patch_status`, stop for review, and never replay the same step against a new revision without a new decision.",
    "grid_patch_control": "Use only a completed parameter-only session and the current integer session revision; if rejected, read status and keep the staged control unapplied.",
    "grid_patch_restore": "Use only the completed parameter-only session's recorded values; on rejection or stale revision, read status and preview again rather than restoring blindly.",
    "grid_track_plan": "Correct the brief or bounded controls named by the validation error; this offline plan cannot be repaired by connecting to Bitwig.",
    "grid_track_start": "If the process-local session limit is reached or inputs are rejected, adjust the bounded plan and retry after reviewing existing sessions; no Bitwig state is changed.",
    "grid_track_revise": "On a stale 64-hex revision or lock/target conflict, call `grid_track_status`, use the current revision and exact target, and keep `changes` flat.",
    "grid_track_status": "If the process-local session ID is unknown, start a new composition session; a status response is the authority for the current revision.",
    "grid_track_export": "On a stale revision, call `grid_track_status` and export only the current review; if the output directory fails, fix local permissions and verify the returned manifest before using the artifact.",
    "grid_audio_analyze": "Use a regular local file within the duration, size, and channel limits; if probing/decoding fails, fix the file or ffprobe/ffmpeg availability and do not claim a listening judgment.",
    "grid_audio_compare": "Use two regular bounded files and a writable output directory only when rendering is requested; if a rendered RMS verification fails, discard the output and do not accept it as matched.",
}

RESPONSE: dict[str, str] = {
    "grid_arranger_clip": "An object with `exists`; when true, `track_id`, `track_name`, loop and play range in beats, and the `arranger_clip_token` that guards writes.",
    "grid_arranger_read_notes": "The arranger clip state plus `count` and `notes` in the same format as `grid_clip_read_notes`; start beats are relative to the clip.",
    "grid_arranger_write_notes": "The submitted write object with `mode`, the chosen `step_beats` grid and `written` count; verify with `grid_arranger_read_notes`.",
    "grid_arranger_clip_control": "The submitted arranger clip operation object with `operation` and `track_name`.",
    "grid_track_structure": "The submitted track operation object; read `grid_list_tracks` to observe the result.",
    "grid_scenes": "An object with `scene_count`, `window` and `scenes`, each with `scene_index`, `name` and `clip_count`.",
    "grid_scene_control": "The submitted scene operation object; read `grid_scenes` to observe the result.",
    "grid_audition": "An object with `notes` sent and `duration_ms` before release, or `released` for `stop`.",
    "grid_remote_controls": "An object with `device_exists`, `page_count`, `selected_page_index`, `page_name`, `pages` and 8 `controls` with `slot`, `mapped`, `name`, `value` and `display_value`.",
    "grid_remote_control_edit": "The submitted remote-control operation object; read `grid_remote_controls` to observe the result.",
    "grid_cue_markers": "For `list`, an object with `marker_count`, `play_position_beats` and `markers` (`marker_index`, `name`, `position_beats`); otherwise a submitted operation object.",
    "grid_clip_slots": "An object with `track_index`, `track_name` and `slots`: one entry per launcher slot with `has_content`, `name`, `playing`, `playback_queued`, `recording` and `selected`.",
    "grid_clip_read_notes": "An object with loop/play range in beats, `count`, and `notes` with `start_beats`, `pitch`, `channel`, `velocity` (0-1), `duration_beats` and expression values; `observation` is a settled proxy read.",
    "grid_clip_create": "The bridge's submitted clip-creation object with `status: \"submitted\"`; confirm with `grid_clip_slots`.",
    "grid_clip_write_notes": "The submitted write object with `mode`, the chosen `step_beats` grid and `written` count; verify with `grid_clip_read_notes`.",
    "grid_clip_control": "The submitted clip-operation object; launch/stop state is observable in `grid_clip_slots`.",
    "grid_automation_lanes": "An object with the selected `track_name`, `track_id`, `lanes` (name, parameter, normalized value, display) and `points_available: false`.",
    "grid_list_modulation_sources": "An object with `device_name` and `sources`, each with `name`, `mapped`, `mapping_mode` and live `output`.",
    "search_device_modulators": "An object with `modulators`, each carrying a name and package UUID usable by `grid_insert_device_modulator`.",
    "grid_insert_device_modulator": "The submitted modulator-insertion object with `modulator_id` and `device_name`; confirm with `grid_list_modulation_sources`.",
    "grid_browser_open": "The submitted browser-open object with the requested `target`; follow with `grid_browser_state`.",
    "grid_browser_state": "An object with `open`, `title`, `content_types`, `content_type_index`, `search_text`, `result_count` and up to 32 `results` with `index`, `name` and `selected`.",
    "grid_browser_control": "For search/content_type/select, the refreshed browser state; for commit/cancel, a submitted object. Verify insertions with `grid_list_devices`.",
    "get_selected_device_state": "An object containing `available`, `graph_available`, `bridge`, `properties`, `parameters`, and `selection`; when graph data is available it may also contain `graph`, and unavailable fallback includes `error`.",
    "get_grid_capabilities": "An object with `available`, `bridge`, and (when available) `capabilities` and `inspection`; an unavailable response can include `graph_available` and `error`.",
    "get_grid_graph": "An object with `available`, `bridge`, and graph fields from the bridge, including the graph identity/revision, modules, ports, and connections; unavailable responses include capability flags and may include `error`.",
    "search_grid_modules": "An object with `available`, `bridge`, and `modules` (an array of catalog entries); unavailable or failed reads return an empty array and may include `error`.",
    "search_grid_modulators": "An object with `available`, `bridge`, and `modulators` (an array of semantic catalog entries); unavailable or failed reads return an empty array and may include `error`.",
    "grid_soundscape_plan": "An object with `ok`, normalized `brief`/`style`/`controls`, `principles`, `layers`, `module_queries`, `assembly_order`, `resolution`, and `guardrails`.",
    "grid_list_soundscape_styles": "An array of style objects with `id`, `aliases`, and `principles`.",
    "get_grid_host_modulators": "An object with `available`, `bridge`, and `sources`; unavailable or failed reads return an empty `sources` array and may include `error`.",
    "grid_insert_modulator": "The bridge's successful object payload, normally carrying `ok: true` plus the resulting graph-edit fields; the exact returned fields are host/runtime data.",
    "grid_connect_modulator": "The bridge's successful object payload, normally carrying `ok: true` plus the resulting graph-edit fields; the exact returned fields are host/runtime data.",
    "grid_set_modulator_parameter": "The bridge's successful object payload, normally carrying `ok: true` plus the resulting graph-edit fields; the exact returned fields are host/runtime data.",
    "grid_insert_module": "The bridge's successful object payload, normally carrying `ok: true` plus the resulting graph-edit fields; the exact returned fields are host/runtime data.",
    "grid_set_module_parameter": "The bridge's successful object payload, normally carrying `ok: true` plus the resulting graph-edit fields; the exact returned fields are host/runtime data.",
    "grid_connect_modules": "The bridge's successful object payload, normally carrying `ok: true` plus the resulting graph-edit fields; the exact returned fields are host/runtime data.",
    "grid_disconnect_module": "The bridge's successful object payload, normally carrying `ok: true` plus the resulting graph-edit fields; the exact returned fields are host/runtime data.",
    "grid_list_style_presets": "An array of authored style profile objects; the exact profile keys and values come from the current source implementation.",
    "grid_shape_start": "A shaping-session object containing a process-local `session_id`, integer `revision`, `status`, selected-device data, draft controls, and a preview of changes.",
    "grid_shape_compose": "The updated shaping-session object with the current integer `revision`, draft/status, selected-device data, and preview; it does not apply Bitwig changes.",
    "grid_shape_status": "The current shaping-session object with `session_id`, integer `revision`, `status`, selected-device data, draft controls, and history count.",
    "grid_shape_apply": "An applied-session object including `revision`, `changed`, `before`, and `after`, plus current session/status fields; application is guarded and should be verified by a fresh read.",
    "grid_shape_undo": "The updated shaping-session object including an `undone` summary (`changed` and `from_revision`) and a new integer revision.",
    "grid_project_undo": "The bridge's successful host-operation object, normally carrying `ok: true` and host history/state fields.",
    "grid_project_redo": "The bridge's successful host-operation object, normally carrying `ok: true` and host history/state fields.",
    "grid_navigate_device": "The bridge's successful selection/device-state object, normally carrying `ok: true` and the resulting selection fields.",
    "grid_list_tracks": "The bridge's track-bank object, or an unavailable object with `available: false` and `bridge: false`.",
    "grid_select_track": "The bridge's successful selection object, normally carrying `ok: true` and the resulting track/selection fields.",
    "set_selected_device_parameters": "A JSON array of changed parameter indexes; the server wraps this as `{\"changed\": [...]}` for MCP execution.",
    "save_parameter_snapshot": "An object with the snapshot `name` and a `parameters` map of exposed indexes to selected-device values.",
    "compare_parameter_snapshots": "An object with `first`, `second`, `changed` entries (`index`, `before`, `after`), and boolean `identical`.",
    "apply_parameter_snapshot": "A JSON array of changed parameter indexes; the server wraps this as `{\"changed\": [...]}` for MCP execution.",
    "grid_song_state": "The bridge's song-state object, normally carrying `ok: true` plus project token, transport, meter, loop, recording, and capability fields.",
    "grid_song_transport": "The bridge's submitted-operation object, normally carrying `ok: true`, `status: \"submitted\"`, and a proxy observation; verify completion with `grid_song_state`.",
    "grid_set_track_state": "The bridge's submitted track-operation object, normally carrying `ok: true`, `status: \"submitted\"`, and a proxy observation; read song state again.",
    "grid_inspect_mix": "The bridge's mix-state object, including the track's controls, automation/control capabilities, and exact mix revision.",
    "grid_set_mix": "The bridge's submitted mix-operation object, normally carrying `ok: true`, `status: \"submitted\"`, and a proxy observation; inspect the mix again.",
    "grid_list_devices": "The bridge's selected-device bank object, including device entries and the current selection token.",
    "grid_insert_device": "The bridge's submitted device-operation object, normally carrying `ok: true`, `status: \"submitted\"`, and a proxy observation; list devices again.",
    "grid_remove_device": "The bridge's submitted destructive-operation object, normally carrying `ok: true`, `status: \"submitted\"`, and a proxy observation; list devices again.",
    "grid_move_module": "The bridge's successful graph-edit object, normally carrying `ok: true` and the resulting graph revision/state fields.",
    "grid_clear_graph": "An object containing the bridge clear result plus `before`, the graph snapshot read before clearing; this is a destructive operation.",
    "grid_resolve_parameter_value": "The bridge's resolution object, normally carrying `ok: true` and a guarded native value/definition for a separate reviewed application.",
    "search_grid_devices": "The bridge's factory device-catalog object, normally carrying `ok: true` and matching package UUID entries.",
    "grid_list_actions": "The bridge's action-catalog object, normally carrying `ok: true` and the currently available exact action IDs.",
    "grid_invoke_action": "The bridge's successful action object, normally carrying `ok: true` and host action/result fields; it is not a project-delivery response.",
    "grid_analyze": "An object describing graph topology, edges/lanes, reachability, disconnected outputs, cycles, and uncertainty.",
    "grid_patch_start": "A patch-session object with `session_id`, integer `revision`, `status`, graph identity/revision, bindings, `next_action`, `completed`, `failure`, `preview`, `analysis`, and verification scope.",
    "grid_patch_status": "The current patch-session object with status, integer revision, graph identity/revision, bindings, next action, completed operations, failure/recovery state, and verification scope.",
    "grid_patch_step": "The updated patch-session object plus a `step` detail and fresh graph/read-back fields; a frozen session includes a structured failure and recovery message.",
    "grid_patch_control": "The updated patch-session object plus a staged control preview; this call does not write the control to Bitwig.",
    "grid_patch_restore": "The updated patch-session object plus a scoped restore preview or restore-step detail; restoration is one parameter at a time.",
    "grid_track_plan": "An offline plan object containing normalized controls, sections/phrases/roles, duration metadata, and a deterministic `plan_digest`; it does not touch Bitwig.",
    "grid_track_start": "A process-local composition-session object with `session_id`, 64-hex `revision`, `revision_number`, `plan`, `exports`, and `mutates_project: false`.",
    "grid_track_revise": "The updated composition-session object plus a `diff` describing scope/target, regeneration, changed note IDs, and preservation; prior exports become stale.",
    "grid_track_status": "The current composition-session object with session/revision authority, plan, export records, and `mutates_project: false`.",
    "grid_track_export": "An object with `ok`, artifact schema/digest, byte count, MIDI format, session/revision, output paths, duration metadata, note-track count, and `mutates_project: false`.",
    "grid_audio_analyze": "An object with `ok`, source path/size/SHA-256, sample/channel/duration metrics, RMS/peak/silence/clipping and envelope/tail/low-band/channel metrics, plus technical-pass scope.",
    "grid_audio_compare": "An object with `ok`, `first` and `second` analysis objects, `same_digest`, `differences`, `rms_match`, `artifacts`, and optional `output_dir`; matching is attenuation-only and verified.",
}


EXAMPLE_OVERRIDES: dict[str, dict[str, Any]] = {
    "grid_arranger_write_notes": {
        "expected_project_token": TOKEN, "arranger_clip_token": TOKEN, "mode": "add",
        "notes": [{"start_beats": 0, "pitch": 60, "velocity": 100, "duration_beats": 1}], "confirm": True,
    },
    "grid_arranger_clip_control": {"expected_project_token": TOKEN, "arranger_clip_token": TOKEN, "operation": "transpose", "semitones": 12, "confirm": True},
    "grid_track_structure": {"operation": "create", "expected_project_token": TOKEN, "kind": "instrument", "position": -1, "confirm": True},
    "grid_scene_control": {"operation": "rename", "expected_project_token": TOKEN, "scene_index": 0, "name": "Intro", "confirm": True},
    "grid_audition": {"track_index": 0, "notes": [{"pitch": 60}, {"pitch": 64}, {"pitch": 67}], "duration_ms": 1500},
    "grid_remote_control_edit": {"operation": "rename", "expected_selection_token": TOKEN, "slot": 0, "name": "Cutoff", "confirm": True},
    "grid_cue_markers": {"operation": "list"},
    "grid_clip_create": {"expected_project_token": TOKEN, "track_index": 0, "slot_index": 0, "length_beats": 4, "confirm": True},
    "grid_clip_write_notes": {
        "expected_project_token": TOKEN, "track_index": 0, "slot_index": 0, "mode": "replace",
        "notes": [{"start_beats": 0, "pitch": 60, "velocity": 100, "duration_beats": 0.5}], "confirm": True,
    },
    "grid_clip_control": {"expected_project_token": TOKEN, "track_index": 0, "slot_index": 0, "operation": "launch", "confirm": True},
    "grid_insert_device_modulator": {"modulator_id": UUID, "expected_selection_token": TOKEN, "confirm": True},
    "grid_browser_open": {"expected_selection_token": TOKEN, "target": "after", "confirm": True},
    "grid_browser_control": {"operation": "search", "text": "Delay"},
    "grid_soundscape_plan": {"brief": "A restrained, slowly moving one-voice texture.", "density": 0.35, "motion": 0.4},
    "grid_insert_modulator": {"package_id": UUID, "x": 0, "y": 0, "confirm": True},
    "grid_connect_modulator": {
        "source_module_id": "source-module-from-grid-graph",
        "source_port": 0,
        "target_module_id": "target-module-from-grid-graph",
        "target_port": 0,
        "confirm": True,
    },
    "grid_set_modulator_parameter": {
        "module_id": "module-from-grid-graph",
        "parameter_id": "parameter-from-grid-graph",
        "value": 0.5,
        "confirm": True,
    },
    "grid_insert_module": {"package_id": UUID, "x": 0, "y": 0, "confirm": True},
    "grid_set_module_parameter": {
        "module_id": "module-from-grid-graph",
        "parameter_id": "parameter-from-grid-graph",
        "value": 0.5,
        "confirm": True,
    },
    "grid_connect_modules": {
        "source_module_id": "source-module-from-grid-graph",
        "source_port": 0,
        "target_module_id": "target-module-from-grid-graph",
        "target_port": 0,
        "confirm": True,
    },
    "grid_disconnect_module": {
        "target_module_id": "module-from-grid-graph",
        "target_port": 0,
        "confirm": True,
    },
    "grid_shape_start": {
        "brief": "A restrained, slowly moving Grid texture.",
        "preset": "glass",
        "style": "slow-air",
        "intensity": 0.5,
        "controls": {"parameter-name-from-state": 0.5},
    },
    "grid_shape_compose": {"session_id": "session-id-from-grid-shape-start", "intensity": 0.45},
    "grid_shape_status": {"session_id": "session-id-from-grid-shape-start"},
    "grid_shape_apply": {"session_id": "session-id-from-grid-shape-start", "revision": 1, "confirm": True},
    "grid_shape_undo": {"session_id": "session-id-from-grid-shape-start"},
    "grid_navigate_device": {"direction": "next"},
    "grid_select_track": {"track_index": 0},
    "set_selected_device_parameters": {"parameters": {"1": 64}},
    "save_parameter_snapshot": {"name": "before-review"},
    "compare_parameter_snapshots": {"first": "before-review", "second": "after-review"},
    "apply_parameter_snapshot": {"name": "before-review"},
    "grid_song_transport": {"expected_project_token": TOKEN, "operation": "tempo", "tempo_bpm": 120, "confirm": True},
    "grid_set_track_state": {"expected_project_token": TOKEN, "track_index": 0, "muted": False, "confirm": True},
    "grid_inspect_mix": {"track_index": 0},
    "grid_set_mix": {
        "track_index": 0,
        "expected_project_token": TOKEN,
        "expected_mix_revision": TOKEN,
        "control_id": "control-id-from-grid-inspect-mix",
        "expected_normalized": 0.5,
        "normalized": 0.65,
        "confirm": True,
    },
    "grid_insert_device": {"device_id": UUID, "position": "before", "expected_selection_token": TOKEN, "confirm": True},
    "grid_remove_device": {"expected_selection_token": TOKEN, "confirm": True},
    "grid_move_module": {"module_id": "module-from-grid-graph", "x": 0, "y": 0, "expected_revision": TOKEN, "confirm": True},
    "grid_clear_graph": {"expected_revision": TOKEN, "confirm": True},
    "grid_resolve_parameter_value": {
        "module_id": "module-from-grid-graph",
        "parameter_id": "parameter-from-grid-graph",
        "display_value": "440 Hz",
        "expected_revision": TOKEN,
    },
    "grid_invoke_action": {"action_id": "action-id-from-grid-list-actions", "confirm": True},
    "grid_patch_start": {
        "nodes": [{"alias": "voice", "package_id": UUID, "coordinates": {"x": 0, "y": 0}}],
        "connections": [],
        "musical_intent": "One bounded voice; illustration only.",
    },
    "grid_patch_status": {"session_id": "patch-session-id-from-grid-patch-start"},
    "grid_patch_step": {"session_id": "patch-session-id-from-grid-patch-start", "revision": 1, "confirm": True},
    "grid_patch_control": {
        "session_id": "patch-session-id-from-grid-patch-start",
        "revision": 1,
        "control": "control-name-from-completed-session",
        "value": 0.5,
    },
    "grid_patch_restore": {"session_id": "patch-session-id-from-grid-patch-start", "revision": 1, "confirm": True},
    "grid_track_plan": {"brief": "A restrained pulse with one moving voice.", "tempo_bpm": 120, "bars": 8, "seed": 7},
    "grid_track_start": {"brief": "A restrained pulse with one moving voice.", "tempo_bpm": 120, "bars": 8, "seed": 7},
    "grid_track_revise": {
        "session_id": "song-session-id-from-grid-track-start",
        "revision": TOKEN,
        "scope": "arrangement",
        "changes": {"density": 0.55},
    },
    "grid_track_status": {"session_id": "song-session-id-from-grid-track-start"},
    "grid_track_export": {
        "session_id": "song-session-id-from-grid-track-start",
        "revision": TOKEN,
        "output_dir": "./illustrative-midi-output",
    },
    "grid_audio_analyze": {"path": "./illustrative-input.wav", "max_duration_seconds": 30.0, "max_channels": 2},
    "grid_audio_compare": {"first_path": "./illustrative-first.wav", "second_path": "./illustrative-second.wav", "max_duration_seconds": 30.0},
}


def _family_sets() -> dict[str, frozenset[str]]:
    feature_sets = {
        "host": host_tools.TOOL_NAMES,
        "live": live_tools.TOOL_NAMES,
        "project": project_tools.TOOL_NAMES,
        "patch": grid_patch.TOOL_NAMES,
        "composition": grid_composition.TOOL_NAMES,
        "audio": grid_audio.TOOL_NAMES,
    }
    claimed: set[str] = set()
    result: dict[str, frozenset[str]] = {}
    for key in ("host", "live", "project", "patch", "composition", "audio"):
        values = frozenset(feature_sets[key])
        if claimed.intersection(values):
            raise RuntimeError(f"tool appears in multiple feature families: {sorted(claimed.intersection(values))}")
        claimed.update(values)
        result[key] = values
    result["core"] = frozenset(tool.name for tool in get_bitwig_tools() if tool.name not in claimed)
    return result


def _tools() -> list[Any]:
    tools = list(get_bitwig_tools())
    names = [tool.name for tool in tools]
    if len(tools) != EXPECTED_TOOL_COUNT or len(set(names)) != len(names):
        raise RuntimeError(f"expected {EXPECTED_TOOL_COUNT} unique source tools, got {len(names)}")
    return tools


def _family_for(name: str, family_sets: Mapping[str, frozenset[str]]) -> str:
    for _, key in FAMILY_ORDER:
        if name in family_sets[key]:
            return key
    raise RuntimeError(f"tool is not assigned to a family: {name}")


def _type_name(schema: Mapping[str, Any]) -> str:
    if "anyOf" in schema:
        return " or ".join(_type_name(option) for option in schema["anyOf"])
    if "oneOf" in schema:
        return "one of: " + "; ".join(_type_name(option) for option in schema["oneOf"])
    raw_type = schema.get("type")
    if isinstance(raw_type, list):
        return " or ".join(str(item) for item in raw_type)
    if isinstance(raw_type, str):
        return raw_type
    if "properties" in schema:
        return "object"
    return "any JSON value"


def _constraint_text(schema: Mapping[str, Any]) -> list[str]:
    constraints: list[str] = []
    if "enum" in schema:
        constraints.append("enum: " + ", ".join(f"`{json.dumps(item, ensure_ascii=False)}`" for item in schema["enum"]))
    if "format" in schema:
        constraints.append(f"format: `{schema['format']}`")
    if "pattern" in schema:
        constraints.append(f"pattern: `{schema['pattern']}`")
    for key, label in (
        ("minLength", "min length"),
        ("maxLength", "max length"),
        ("minItems", "min items"),
        ("maxItems", "max items"),
        ("minimum", "minimum"),
        ("maximum", "maximum"),
        ("exclusiveMinimum", "greater than"),
        ("exclusiveMaximum", "less than"),
    ):
        if key in schema:
            constraints.append(f"{label}: `{schema[key]}`")
    return constraints


def _summary(schema: Mapping[str, Any]) -> str:
    pieces = [_type_name(schema)]
    pieces.extend(_constraint_text(schema))
    if isinstance(schema.get("description"), str) and schema["description"].strip():
        pieces.append(schema["description"].strip())
    return "; ".join(pieces)


def _render_nested(schema: Mapping[str, Any], indent: str) -> list[str]:
    lines: list[str] = []
    if "anyOf" in schema or "oneOf" in schema:
        key = "anyOf" if "anyOf" in schema else "oneOf"
        lines.append(f"{indent}- Alternatives (`{key}`):")
        for index, option in enumerate(schema[key], 1):
            lines.append(f"{indent}  - Option {index}: {_summary(option)}")
            lines.extend(_render_nested(option, indent + "    "))
        return lines
    raw_type = schema.get("type")
    types = raw_type if isinstance(raw_type, list) else [raw_type]
    if "array" in types:
        items = schema.get("items")
        if isinstance(items, Mapping):
            lines.append(f"{indent}- Items: {_summary(items)}")
            lines.extend(_render_nested(items, indent + "  "))
        else:
            lines.append(f"{indent}- Items: any JSON value (items are not constrained by registration).")
    if "object" in types or "properties" in schema:
        properties = schema.get("properties")
        if isinstance(properties, Mapping) and properties:
            required = set(schema.get("required", []))
            closure = schema.get("additionalProperties", "allowed by default")
            if closure is False:
                closure_text = "additional properties rejected"
            elif isinstance(closure, Mapping):
                closure_text = f"additional properties use `{_summary(closure)}`"
            else:
                closure_text = "additional properties allowed by registration"
            lines.append(f"{indent}- Object members ({closure_text}; required: {', '.join(f'`{item}`' for item in sorted(required)) or 'none'}):")
            for name, child in properties.items():
                if isinstance(child, Mapping):
                    marker = "required" if name in required else "optional"
                    lines.append(f"{indent}  - `{name}` — {marker}; {_summary(child)}")
                    lines.extend(_render_nested(child, indent + "    "))
        elif isinstance(schema.get("additionalProperties"), Mapping):
            lines.append(f"{indent}- Additional property values: {_summary(schema['additionalProperties'])}.")
        elif "object" in types:
            lines.append(f"{indent}- Object members are not constrained by this registration.")
    return lines


def _string_example(name: str, schema: Mapping[str, Any]) -> str:
    if schema.get("format") == "uuid" or name.endswith("_id") and name in {"device_id"}:
        return UUID
    if schema.get("pattern") == "^[0-9a-f]{64}$" or "revision" in name or name.endswith("_token"):
        return TOKEN
    if name in {"path", "first_path", "second_path"}:
        return f"./illustrative-{name.replace('_path', '') or 'input'}.wav"
    if name == "output_dir":
        return "./illustrative-output"
    if name in {"brief", "musical_intent"}:
        return "An illustrative bounded musical intent."
    if name in {"query"}:
        return ""
    if name in {"module_id", "source_module_id", "target_module_id"}:
        return f"{name}-from-grid-graph"
    if name == "parameter_id":
        return "parameter-from-grid-graph"
    if name == "control_id":
        return "control-id-from-grid-inspect-mix"
    if name == "action_id":
        return "action-id-from-grid-list-actions"
    if name == "session_id":
        return "session-id-from-previous-call"
    if name == "name":
        return "illustrative-snapshot"
    if name == "display_value":
        return "440 Hz"
    if name == "alias":
        return "voice"
    if name in {"source", "target"}:
        return "voice"
    if name in {"output", "input"}:
        return "port-name-from-grid-graph"
    return "example"


def _number_example(name: str, schema: Mapping[str, Any]) -> int | float:
    if name in {"x", "y", "source_port", "target_port", "track_index", "numerator", "revision", "revision_number"}:
        value: int | float = 0 if name not in {"revision", "revision_number", "numerator"} else (1 if name in {"revision", "revision_number"} else 4)
    elif name in {"tempo_bpm"}:
        value = 120
    elif name in {"seed"}:
        value = 7
    elif name in {"max_channels"}:
        value = 2
    elif name in {"max_duration_seconds"}:
        value = 30.0
    elif name in {"max_size_bytes"}:
        value = 1_000_000
    elif name in {"bars", "phrase_bars"}:
        value = 8 if name == "bars" else 4
    elif name in {"value", "density", "motion", "contrast", "temperature", "intensity", "normalized", "expected_normalized"}:
        value = 0.5
    elif name in {"duration_seconds", "duration_beats"}:
        value = 4.0
    else:
        value = 1
    minimum = schema.get("minimum")
    maximum = schema.get("maximum")
    if isinstance(minimum, (int, float)) and value < minimum:
        value = minimum
    if schema.get("exclusiveMinimum") is not None and value <= schema["exclusiveMinimum"]:
        value = float(schema["exclusiveMinimum"]) + 1.0
    if isinstance(maximum, (int, float)) and value > maximum:
        value = maximum
    if schema.get("exclusiveMaximum") is not None and value >= schema["exclusiveMaximum"]:
        value = float(schema["exclusiveMaximum"]) - 1.0
    if schema.get("type") == "integer" and isinstance(value, float):
        value = int(value)
    return value


def _example_value(name: str, schema: Mapping[str, Any], *, nested: bool = False) -> Any:
    if "enum" in schema and schema["enum"]:
        return copy.deepcopy(schema["enum"][0])
    if "anyOf" in schema:
        options = schema["anyOf"]
        # Boolean/string unions are more useful as explicit booleans in the
        # feedback-review field; otherwise use the first registered option.
        if name == "feedback_review":
            return True
        return _example_value(name, options[0], nested=nested)
    if "oneOf" in schema:
        return _example_value(name, schema["oneOf"][0], nested=nested)
    raw_type = schema.get("type")
    types = raw_type if isinstance(raw_type, list) else [raw_type]
    if "string" in types:
        return _string_example(name, schema)
    if "integer" in types or "number" in types:
        return _number_example(name, schema)
    if "boolean" in types:
        return True if name in {"confirm", "feedback_review", "enabled", "muted", "armed"} else False
    if "array" in types:
        items = schema.get("items")
        count = int(schema.get("minItems", 0))
        if count == 0 and not nested:
            return []
        if isinstance(items, Mapping):
            return [_example_value(name, items, nested=True) for _ in range(max(1, count))]
        return []
    if "object" in types or "properties" in schema:
        properties = schema.get("properties")
        result: dict[str, Any] = {}
        if isinstance(properties, Mapping):
            required = set(schema.get("required", []))
            for child_name, child in properties.items():
                if child_name in required:
                    result[child_name] = _example_value(child_name, child, nested=True)
        additional = schema.get("additionalProperties")
        if isinstance(additional, Mapping) and not result:
            result["1"] = _example_value("value", additional, nested=True)
        return result
    return None


def _deep_merge(left: dict[str, Any], right: Mapping[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(left)
    for key, value in right.items():
        result[key] = copy.deepcopy(value)
    return result


def _example_arguments(tool: Any) -> dict[str, Any]:
    schema = tool.inputSchema
    properties = schema.get("properties", {}) if isinstance(schema, Mapping) else {}
    required = schema.get("required", []) if isinstance(schema, Mapping) else []
    arguments = {
        name: _example_value(name, child)
        for name, child in properties.items()
        if name in required
    }
    # Add an explicit, safe authority field where the registration exposes one.
    if "confirm" in properties and tool.name not in EXAMPLE_OVERRIDES:
        arguments["confirm"] = True
    arguments = _deep_merge(arguments, EXAMPLE_OVERRIDES.get(tool.name, {}))
    unknown = set(arguments) - set(properties)
    if unknown:
        raise RuntimeError(f"example for {tool.name} has fields absent from schema: {sorted(unknown)}")
    _validate_example(schema, arguments, f"{tool.name}.arguments")
    return arguments


def _validate_example(schema: Mapping[str, Any], value: Any, path: str) -> None:
    """Small schema checker for generated examples, not a second validator."""
    if "anyOf" in schema or "oneOf" in schema:
        key = "anyOf" if "anyOf" in schema else "oneOf"
        if not any(_matches_schema(option, value) for option in schema[key]):
            raise RuntimeError(f"generated example does not match {path} alternatives")
        return
    if not _matches_schema(schema, value):
        raise RuntimeError(f"generated example does not match {path}: {value!r}")
    raw_type = schema.get("type")
    types = raw_type if isinstance(raw_type, list) else [raw_type]
    if "object" in types and isinstance(value, Mapping):
        required = schema.get("required", [])
        missing = set(required) - set(value)
        if missing:
            raise RuntimeError(f"generated example misses {path} fields: {sorted(missing)}")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            unknown = set(value) - set(properties)
            if unknown:
                raise RuntimeError(f"generated example has unknown {path} fields: {sorted(unknown)}")
        if isinstance(properties, Mapping):
            for name, child in properties.items():
                if name in value:
                    _validate_example(child, value[name], f"{path}.{name}")
        additional = schema.get("additionalProperties")
        if isinstance(additional, Mapping):
            for name in set(value) - set(properties):
                _validate_example(additional, value[name], f"{path}.{name}")
    if "array" in types and isinstance(value, list) and isinstance(schema.get("items"), Mapping):
        for index, item in enumerate(value):
            _validate_example(schema["items"], item, f"{path}[{index}]")


def _matches_schema(schema: Mapping[str, Any], value: Any) -> bool:
    raw_type = schema.get("type")
    if raw_type is None:
        return True
    types = raw_type if isinstance(raw_type, list) else [raw_type]
    type_ok = False
    for kind in types:
        if kind == "string" and isinstance(value, str):
            type_ok = True
        elif kind == "integer" and isinstance(value, int) and not isinstance(value, bool):
            type_ok = True
        elif kind == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            type_ok = True
        elif kind == "boolean" and isinstance(value, bool):
            type_ok = True
        elif kind == "object" and isinstance(value, Mapping):
            type_ok = True
        elif kind == "array" and isinstance(value, list):
            type_ok = True
    if not type_ok:
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            return False
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return False
        if "pattern" in schema and re.fullmatch(schema["pattern"], value) is None:
            return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            return False
        if "maximum" in schema and value > schema["maximum"]:
            return False
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            return False
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            return False
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            return False
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            return False
    if schema.get("format") == "uuid" and isinstance(value, str):
        if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}", value) is None:
            return False
    return True


def _authority(name: str, schema: Mapping[str, Any], family: str) -> str:
    properties = schema.get("properties", {}) if isinstance(schema, Mapping) else {}
    if family in {"composition", "audio"}:
        if family == "audio":
            return "Offline local-file analysis; it never uses Bitwig controller state or performs live capture."
        if name == "grid_track_export":
            return "Offline local filesystem write only; no Bitwig project mutation or native instrument assignment."
        return "Offline/process-local operation; it does not connect to or mutate the Bitwig project."
    if "confirm" in properties or "cooperative" in properties:
        if name in {"grid_patch_step", "grid_patch_restore"}:
            return "Guarded mutation path: pass `confirm: true` or explicitly authorized `cooperative: true`; use the current integer session revision."
        if name in {"grid_patch_control"}:
            return "Preview/staging only; it does not authorize or perform the eventual write."
        return "Guarded write path: pass `confirm: true` or explicitly authorized `cooperative: true`; use fresh observed identity/revision values."
    if "expected_revision" in properties:
        return "Requires the exact current lowercase 64-hex graph revision; review the graph immediately before this operation."
    if name in {"set_selected_device_parameters", "grid_project_undo", "grid_project_redo", "grid_navigate_device", "grid_select_track"}:
        return "No confirmation field is registered; this uses the existing selected-device/host shaping path. Read state back after the operation."
    if name == "apply_parameter_snapshot":
        return "Writes the selected device's exposed parameters; read selected-device state first and verify afterward."
    if name in {"grid_shape_start", "grid_shape_compose", "grid_patch_start", "grid_patch_control", "save_parameter_snapshot"}:
        return "Process-local preview or snapshot state only; this call does not apply a Bitwig parameter change."
    return "Read-only; no confirmation or mutation authority is registered."


def _render_tool(tool: Any, family: str) -> list[str]:
    schema = tool.inputSchema
    properties = schema.get("properties", {}) if isinstance(schema, Mapping) else {}
    required = list(schema.get("required", [])) if isinstance(schema, Mapping) else []
    optional = [name for name in properties if name not in required]
    lines = [f"### {tool.name}", ""]
    purpose = PURPOSE_OVERRIDES.get(tool.name) or (tool.description or "No description was supplied by the registration.")
    lines.append(f"**Purpose.** {purpose}")
    lines.append("")
    lines.append(f"**Authority / capability.** {_authority(tool.name, schema, family)}")
    lines.append("")
    lines.append("**Required arguments.** " + (", ".join(f"`{name}`" for name in required) if required else "None."))
    lines.append("**Optional arguments.** " + (", ".join(f"`{name}`" for name in optional) if optional else "None."))
    lines.append("")
    lines.append("**Registered argument contract.**")
    if properties:
        for name, child in properties.items():
            if isinstance(child, Mapping):
                marker = "required" if name in required else "optional"
                lines.append(f"- `{name}` — {marker}; {_summary(child)}")
                lines.extend(_render_nested(child, "  "))
    else:
        lines.append("- This registration declares no named arguments; the request is an empty object.")
    closure = schema.get("additionalProperties", "allowed by default")
    if closure is False:
        lines.append("- Top-level additional properties: rejected by registration.")
    elif isinstance(closure, Mapping):
        lines.append(f"- Top-level additional properties: {_summary(closure)}.")
    else:
        lines.append("- Top-level additional properties: allowed by registration; runtime dispatch may still reject unknown fields.")
    lines.append("")
    lines.append("**Example request.** Illustrative only. Replace identity, revision, path, and session values with your current observations; see [Calling and safety](#calling-and-safety).")
    lines.append("")
    lines.append("```json")
    lines.append(json.dumps({"name": tool.name, "arguments": _example_arguments(tool)}, indent=2, ensure_ascii=False))
    lines.append("```")
    lines.append("")
    lines.append("**Representative response shape (illustrative, not observed evidence).** " + RESPONSE[tool.name])
    lines.append("")
    lines.append("**Recovery.** " + RECOVERY[tool.name])
    lines.append("")
    return lines


def render_document() -> str:
    tools = _tools()
    family_sets = _family_sets()
    by_name = {tool.name: tool for tool in tools}
    lines: list[str] = [
        "# MCP tool reference",
        "",
        "Find a tool below for its arguments, example request, response, and recovery path. All 57 registered tools are documented; live availability depends on the connected bridge.",
        "",
        '<nav class="tool-index" aria-label="Tool families">',
        "",
    ]
    for title, key in FAMILY_ORDER:
        family_tools = [tool for tool in tools if _family_for(tool.name, family_sets) == key]
        count = len(family_tools)
        anchor = f"{FAMILY_ANCHOR_PREFIX[key]}-{count}"
        lines.append(f'  <a href="#{anchor}"><strong>{title}</strong> <span>{count} tools</span></a>')
    lines.extend(
        [
            "",
            "</nav>",
            "",
            "<details class=\"tool-safety\" id=\"calling-and-safety\">",
            "<summary>Calling and safety</summary>",
            "",
            "<p>The MCP server returns successful tool results as JSON text. A failed call returns an <code>Error: ...</code> result; that error alone is not proof that a preceding host request did or did not reach Bitwig. For timeouts or ambiguous submitted responses, read current state before retrying.</p>",
            "<p>Examples are illustrative, not recorded responses or executable project recipes. Replace every token, UUID, module, port, control, action, path, and session identifier with values from your current reads. Argument contracts are generated from source registrations by <code>tools/tool_reference.py</code>; response and recovery guidance is authored alongside them.</p>",
            "",
            "<p>A graph mutation uses the exact lowercase 64-hex <code>expected_revision</code> returned by a fresh graph read and, for guarded writes, <code>confirm: true</code> or explicitly authorized <code>cooperative: true</code>. Project, selection, mix, graph, shaping-session, and composition revisions/tokens are different authorities and must never be substituted for one another. Selected-device values are exposed as 0–128; normalized native controls use 0–1. Graph revisions are 64-hex strings; shaping and patch-session revisions are integers; composition revisions are 64-hex strings.</p>",
            "",
            "<p>The offline composition and audio families do not connect to Bitwig. Composition export writes a real Type-1 MIDI artifact and digest-bound manifest only; audio tools inspect bounded local files and do not record, render a project, or make perceptual quality claims.</p>",
            "",
            "</details>",
            "",
        ]
    )
    for title, key in FAMILY_ORDER:
        family_tools = [tool for tool in tools if _family_for(tool.name, family_sets) == key]
        lines.append(f"## {title} tools ({len(family_tools)})")
        lines.append("")
        for tool in family_tools:
            if tool.name not in by_name:
                raise RuntimeError(f"missing tool registration: {tool.name}")
            lines.extend(_render_tool(tool, key))
    lines.extend(
        [
            "## Explicitly unavailable capabilities",
            "",
            "The registered surface does not implement creating, selecting or moving arranger clips (notes of the arranger clip the user selected are editable with the `grid_arranger_*` tools), mapping parameters to remote controls, automation point reading or writing, MIDI file import or voice realization, live capture, audio rendering/export, or project save/new/load/delivery. Do not replace an unavailable capability with UI automation, a guessed private call, a fake success response, or an offline artifact claim.",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if docs/agent/tools.md differs from generated output")
    args = parser.parse_args(argv)
    generated = render_document()
    if args.check:
        try:
            current = DOC_PATH.read_text(encoding="utf-8")
        except FileNotFoundError:
            print(f"missing generated documentation: {DOC_PATH}", file=sys.stderr)
            return 1
        if current != generated:
            print(f"stale generated documentation: {DOC_PATH}", file=sys.stderr)
            return 1
        print(f"checked {DOC_PATH}")
        return 0
    DOC_PATH.parent.mkdir(parents=True, exist_ok=True)
    DOC_PATH.write_text(generated, encoding="utf-8")
    print(f"wrote {DOC_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
