import hashlib
import json
import struct

import pytest

from bitwig_mcp_server.grid_composition import (
    PPQ,
    GridCompositionManager,
    grid_track_plan,
)


def _read_vlq(data, offset):
    value = 0
    while True:
        byte = data[offset]
        offset += 1
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return value, offset


def _read_smf(data):
    magic, header_length, fmt, track_count, division = struct.unpack(
        ">4sIHHH", data[:14]
    )
    assert magic == b"MThd"
    assert header_length == 6
    tracks = []
    offset = 14
    for _ in range(track_count):
        assert data[offset : offset + 4] == b"MTrk"
        length = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
        payload = data[offset + 8 : offset + 8 + length]
        offset += 8 + length
        tick = 0
        cursor = 0
        events = []
        while cursor < len(payload):
            delta, cursor = _read_vlq(payload, cursor)
            tick += delta
            status = payload[cursor]
            cursor += 1
            if status == 0xFF:
                meta_type = payload[cursor]
                cursor += 1
                size, cursor = _read_vlq(payload, cursor)
                value = payload[cursor : cursor + size]
                cursor += size
                events.append((tick, "meta", meta_type, value))
                if meta_type == 0x2F:
                    break
            elif status & 0xF0 in (0x80, 0x90):
                pitch, velocity = payload[cursor : cursor + 2]
                cursor += 2
                events.append((tick, status, pitch, velocity))
            else:  # The writer currently emits only note and meta events.
                raise AssertionError(f"unexpected MIDI status {status:#x}")
        tracks.append(events)
    assert offset == len(data)
    return fmt, track_count, division, tracks


def _musical_notes(plan):
    return [
        note
        for role in plan["roles"]
        if role["kind"] != "percussion"
        for note in role["notes"]
    ]


def test_plan_is_multitrack_bounded_and_scale_aware():
    plan = grid_track_plan(
        brief="Techno, 140 BPM, D minor, 4/4, 28 seconds, 8-bar phrases",
        seed=42,
        density=0.72,
        motion=0.55,
    )

    assert plan["schema"] == "bitwig-midi-composition-plan/1"
    assert plan["tempo_bpm"] == 140
    assert plan["key"] == "D"
    assert plan["scale"] == "minor"
    assert plan["duration_ticks"] == round(28 * 140 * PPQ / 60)
    assert plan["duration_seconds"] == pytest.approx(28.0)
    assert len(plan["roles"]) >= 3
    assert {role["id"] for role in plan["roles"]} >= {"percussion", "bass", "harmony"}
    assert plan["sections"][0]["start_tick"] == 0
    assert plan["sections"][-1]["end_tick"] == plan["duration_ticks"]
    assert sum(section["duration_ticks"] for section in plan["sections"]) == plan["duration_ticks"]
    assert all(section["start_tick"] % plan["bar_ticks"] == 0 for section in plan["sections"])
    assert all(
        left["end_tick"] == right["start_tick"]
        for left, right in zip(plan["sections"], plan["sections"][1:])
    )

    scale_pitches = {(plan["root_pitch_class"] + interval) % 12 for interval in plan["scale_intervals"]}
    assert {note["role_id"] for note in _musical_notes(plan)} == {"bass", "harmony", "melody"}
    assert all(note["pitch"] % 12 in scale_pitches for note in _musical_notes(plan))
    assert all(
        0 <= note["start_tick"] < note["start_tick"] + note["duration_ticks"] <= plan["duration_ticks"]
        for role in plan["roles"]
        for note in role["notes"]
    )


def test_duration_quantization_and_seed_are_deterministic():
    arguments = {
        "brief": "140 BPM techno in D minor",
        "tempo_bpm": 140,
        "duration_seconds": 28.003,
        "seed": 1234,
    }
    first = grid_track_plan(**arguments)
    second = grid_track_plan(**arguments)
    assert first == second
    assert first["duration_ticks"] == round(28.003 * 140 * PPQ / 60)
    assert first["duration_seconds"] == pytest.approx(
        first["duration_ticks"] * 60 / (140 * PPQ)
    )

    changed = grid_track_plan(**{**arguments, "seed": 1235})
    assert changed["seed"] != first["seed"]
    assert changed["roles"] != first["roles"]


def test_plan_rejects_noncanonical_arguments() -> None:
    with pytest.raises(ValueError, match="unsupported plan argument"):
        grid_track_plan(brief="Techno, 140 BPM, D minor, 4 bars", tempo=140)

def test_scoped_section_and_role_revisions_preserve_unrelated_notes():
    manager = GridCompositionManager()
    started = manager.start(
        None,
        brief="Techno, 140 BPM, D minor, 16 bars",
        seed=7,
        density=0.5,
    )
    plan_before = started["plan"]
    section_id = plan_before["sections"][1]["id"]
    notes_before = {
        note["id"]: note
        for role in plan_before["roles"]
        for note in role["notes"]
    }

    revised = manager.revise(
        None,
        started["session_id"],
        started["revision"],
        scope="section",
        target=section_id,
        changes={"density": 0.9},
        regenerate=True,
    )
    assert revised["diff"]["regenerated"] is True
    notes_after_section = {
        note["id"]: note
        for role in revised["plan"]["roles"]
        for note in role["notes"]
    }
    for note_id, note in notes_before.items():
        if note["section_id"] != section_id:
            assert notes_after_section[note_id] == note

    bass_before = {
        note["id"]: note
        for role in revised["plan"]["roles"]
        if role["id"] == "bass"
        for note in role["notes"]
    }
    unrelated_before = {
        note["id"]: note
        for role in revised["plan"]["roles"]
        if role["id"] != "bass"
        for note in role["notes"]
    }
    role_revision = manager.revise(
        None,
        started["session_id"],
        revised["revision"],
        scope="role",
        target="bass",
        changes={"density": 0.85},
        regenerate=True,
    )
    assert role_revision["diff"]["target"] == "bass"
    after_role = {
        note["id"]: note
        for role in role_revision["plan"]["roles"]
        for note in role["notes"]
    }
    assert any(after_role.get(note_id) != note for note_id, note in bass_before.items())
    assert all(after_role[note_id] == note for note_id, note in unrelated_before.items())


def test_export_is_type1_midi_with_digest_bound_manifest_and_stale_rejection(tmp_path):
    manager = GridCompositionManager()
    started = manager.start(
        None,
        brief="Techno, 140 BPM, D minor, 28 seconds",
        seed=42,
        density=0.7,
    )
    exported = manager.export(
        None,
        started["session_id"],
        started["revision"],
        output_dir=tmp_path,
    )
    midi = open(exported["midi_path"], "rb").read()
    fmt, track_count, division, tracks = _read_smf(midi)
    assert fmt == 1
    assert division == PPQ
    assert track_count == 1 + len(started["plan"]["roles"])
    assert len([event for track in tracks for event in track if isinstance(event[1], int) and event[1] & 0xF0 == 0x90]) > 20
    assert {event[1] & 0x0F for track in tracks[1:] for event in track if isinstance(event[1], int) and event[1] & 0xF0 == 0x90} >= {0, 1, 2, 9}
    for track in tracks:
        eot = [event for event in track if event[1] == "meta" and event[2] == 0x2F]
        assert eot and eot[-1][0] == started["plan"]["duration_ticks"]

    with open(exported["manifest_path"], encoding="utf-8") as handle:
        manifest = json.load(handle)
    assert manifest["schema"] == "bitwig-midi-artifact/1"
    assert manifest["revision"] == started["revision"]
    assert manifest["artifact_sha256"] == hashlib.sha256(midi).hexdigest()
    assert manifest["source_artifact_sha256"] == exported["artifact_sha256"]
    assert manifest["duration_ticks"] == started["plan"]["duration_ticks"]
    assert manifest["mutates_project"] is False
    assert manifest["audio_rendered"] is False

    revised = manager.revise(
        None,
        started["session_id"],
        started["revision"],
        scope="arrangement",
        target="arrangement",
        changes={"motion": 0.8},
        regenerate=False,
    )
    with pytest.raises(ValueError, match="stale composition revision"):
        manager.export(None, started["session_id"], started["revision"], output_dir=tmp_path)
    fresh = manager.export(None, started["session_id"], revised["revision"], output_dir=tmp_path)
    assert fresh["output_directory"] != exported["output_directory"]


def test_explicit_unsupported_intent_is_rejected():
    with pytest.raises(ValueError, match="unsupported"):
        grid_track_plan(brief="Techno with samples and rendered audio")
    with pytest.raises(ValueError, match="unsupported style"):
        grid_track_plan(brief="jazz score", style="jazz")
