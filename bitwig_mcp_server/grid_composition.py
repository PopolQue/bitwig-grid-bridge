"""Deterministic, offline multitrack MIDI composition and reviewed export.

This module deliberately stops at a source MIDI score.  It does not assign native
Bitwig instruments, edit a project, import notes, render audio, or make claims
about an audible result.  Plans are deterministic for the same normalized brief
and controls; reviewed sessions add process-local revision authority around a
plan so stale exports cannot be reused accidentally.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import struct
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Any, Mapping, cast

from mcp.types import Tool

PPQ = 480
MAX_BARS = 2048
MAX_SECONDS = 1800.0
MAX_NOTES = 200_000
MAX_SESSIONS = 32

# The supported vocabulary is intentionally finite.  A plan never treats an
# unknown style as a generic fallback, since that would hide an unsupported
# request in an apparently successful score.
SUPPORTED_STYLES = (
    "techno",
    "psytrance",
    "hardgroove",
    "electro",
    "deep-ambient",
    "weather-texture",
    "distant-events",
    "harmonic-drift",
    "artifact-bed",
    "generative-percussion",
)
_STYLE_ALIASES = {
    "ambient": "deep-ambient",
    "soft-drift": "deep-ambient",
    "deep ambient": "deep-ambient",
    "deep_ambient": "deep-ambient",
    "weather": "weather-texture",
    "rain": "weather-texture",
    "distant signals": "distant-events",
    "signals": "distant-events",
    "modal": "harmonic-drift",
    "generative percussion": "generative-percussion",
    "percussion": "generative-percussion",
    "rhythm": "generative-percussion",
    "drums": "generative-percussion",
}
_UNSUPPORTED_STYLE_WORDS = (
    "jazz",
    "classical",
    "orchestral",
    "rock",
    "metal",
    "dubstep",
    "drum and bass",
    "dnb",
    "hip hop",
    "hip-hop",
    "trap",
    "rnb",
    "r&b",
    "reggae",
    "folk",
)

_SCALE_INTERVALS: dict[str, tuple[int, ...]] = {
    "minor": (0, 2, 3, 5, 7, 8, 10),
    "major": (0, 2, 4, 5, 7, 9, 11),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "phrygian": (0, 1, 3, 5, 7, 8, 10),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10),
    "harmonic minor": (0, 2, 3, 5, 7, 8, 11),
    "minor pentatonic": (0, 3, 5, 7, 10),
    "major pentatonic": (0, 2, 4, 7, 9),
}
_SCALE_ALIASES = {
    "aeolian": "minor",
    "natural minor": "minor",
    "ionian": "major",
    "m": "minor",
    "min": "minor",
    "maj": "major",
}
_NOTE_TO_PC = {
    "C": 0,
    "C#": 1,
    "DB": 1,
    "D": 2,
    "D#": 3,
    "EB": 3,
    "E": 4,
    "F": 5,
    "F#": 6,
    "GB": 6,
    "G": 7,
    "G#": 8,
    "AB": 8,
    "A": 9,
    "A#": 10,
    "BB": 10,
    "B": 11,
}
_PC_TO_NOTE = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

# Role IDs are stable score identities.  The generated MIDI channel is a source
# score detail only; it is not an instrument assignment.
_ROLE_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "percussion",
        "name": "Percussion",
        "kind": "percussion",
        "midi_channel": 9,
        "voice_id": "voice-percussion",
        "default_density": 0.62,
        "default_motion": 0.35,
        "base_pitch": 36,
    },
    {
        "id": "bass",
        "name": "Bass",
        "kind": "bass",
        "midi_channel": 0,
        "voice_id": "voice-bass",
        "default_density": 0.48,
        "default_motion": 0.28,
        "base_pitch": 36,
    },
    {
        "id": "harmony",
        "name": "Harmony",
        "kind": "harmony",
        "midi_channel": 1,
        "voice_id": "voice-harmony",
        "default_density": 0.32,
        "default_motion": 0.2,
        "base_pitch": 60,
    },
    {
        "id": "melody",
        "name": "Melody",
        "kind": "melody",
        "midi_channel": 2,
        "voice_id": "voice-melody",
        "default_density": 0.28,
        "default_motion": 0.48,
        "base_pitch": 72,
    },
)
_ROLE_ALIASES = {
    "drums": "percussion",
    "drum": "percussion",
    "percussion": "percussion",
    "kick": "percussion",
    "sub": "bass",
    "bass": "bass",
    "chords": "harmony",
    "chord": "harmony",
    "harmony": "harmony",
    "pad": "harmony",
    "lead": "melody",
    "melody": "melody",
}

_NEGATIVE_CONSTRAINTS = {
    "kick",
    "bass",
    "drums",
    "percussion",
    "melody",
    "chords",
    "texture",
    "vocals",
    "delay",
    "reverb",
    "distortion",
    "randomness",
    "modulation",
    "swing",
    "samples",
    "vsts",
    "plugins",
    "external sources",
    "imported wavetables",
    "voice models",
}
_NEGATIVE_ALIASES = {
    "drum": "drums",
    "percussion": "percussion",
    "kick drums": "drums",
    "vocals": "vocals",
    "vocal": "vocals",
    "melodic": "melody",
    "melodies": "melody",
    "chord": "chords",
    "samples": "samples",
    "sample": "samples",
    "vst": "vsts",
    "plugins": "plugins",
    "plugin": "plugins",
    "external source": "external sources",
    "imported wavetable": "imported wavetables",
    "imported wavetables": "imported wavetables",
    "voice model": "voice models",
    "voices": "vocals",
}

_DEFAULT_SOURCE_POLICY = {
    "mode": "native-only",
    "dependencies": ["oscillator", "noise", "procedural", "effect"],
}


def _canonical_json(value: Any) -> str:
    """Serialize JSON with stable ordering and no platform-dependent spacing."""

    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _unit(value: Any, name: str) -> float:
    result = _finite_number(value, name)
    if not 0.0 <= result <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1")
    return round(result, 6)


def _integer(value: Any, name: str, minimum: int | None = None, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be at most {maximum}")
    return value


def _normalize_style(style: Any, brief: str) -> str:
    brief_lower = brief.lower()
    detected: list[str] = []
    for candidate in SUPPORTED_STYLES:
        pattern = re.escape(candidate).replace(r"\-", r"[\s_-]+")
        if re.search(rf"(?<![a-z]){pattern}(?![a-z])", brief_lower):
            detected.append(candidate)
    for alias, canonical in _STYLE_ALIASES.items():
        pattern = re.escape(alias).replace(r"\ ", r"[\s_-]+")
        if re.search(rf"(?<![a-z]){pattern}(?![a-z])", brief_lower):
            detected.append(canonical)
    for unsupported in _UNSUPPORTED_STYLE_WORDS:
        unsupported_match = re.search(rf"(?<![a-z]){re.escape(unsupported)}(?![a-z])", brief_lower)
        if unsupported_match:
            prefix = brief_lower[max(0, unsupported_match.start() - 18) : unsupported_match.start()]
            if re.search(r"(?:no|without|avoid)\s*$", prefix):
                continue
            raise ValueError(f"unsupported style in brief: {unsupported}")
    if len(set(detected)) > 1:
        raise ValueError(f"brief requests conflicting styles: {sorted(set(detected))}")
    if style is None:
        if detected:
            return detected[0]
        return "techno"
    if not isinstance(style, str) or not style.strip():
        raise ValueError("style must be a non-empty string")
    key = " ".join(style.strip().lower().replace("_", " ").split())
    canonical = _STYLE_ALIASES.get(key, key.replace(" ", "-") if key not in _STYLE_ALIASES else _STYLE_ALIASES[key])
    if canonical not in SUPPORTED_STYLES:
        choices = ", ".join(SUPPORTED_STYLES)
        raise ValueError(f"unsupported style {style!r}; choose one of {choices}")
    if detected and detected[0] != canonical:
        raise ValueError(f"style {canonical!r} conflicts with brief style {detected[0]!r}")
    return canonical


def _parse_tempo_from_brief(brief: str) -> float | None:
    match = re.search(
        r"(?<![\w.])([0-9]+(?:\.[0-9]+)?)\s*(?:bpm|beats\s*per\s*minute)\b",
        brief,
        re.I,
    )
    if not match:
        match = re.search(
            r"\b(?:tempo|bpm)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)\b",
            brief,
            re.I,
        )
    if match:
        return float(match.group(1))
    if re.search(r"\b(?:tempo|bpm)\b", brief, re.I):
        raise ValueError("tempo requests must include a numeric BPM")
    return None


def _parse_meter_from_brief(brief: str) -> tuple[int, int] | None:
    candidates = re.findall(r"(?<![\w.])(\d{1,2})\s*/\s*(\d{1,2})(?![\w.])", brief)
    if not candidates:
        return None
    meters: list[tuple[int, int]] = []
    for numerator_text, denominator_text in candidates:
        numerator, denominator = int(numerator_text), int(denominator_text)
        if denominator not in (4, 8) or not 2 <= numerator <= 12:
            raise ValueError("meter must have a numerator 2-12 and denominator 4 or 8")
        meters.append((numerator, denominator))
    if len(set(meters)) > 1:
        raise ValueError("brief requests conflicting meters")
    return meters[0]


def _normalize_meter(meter: Any, brief: str) -> tuple[int, int]:
    parsed = _parse_meter_from_brief(brief)
    if meter is None:
        return parsed or (4, 4)
    if isinstance(meter, str):
        match = re.fullmatch(r"\s*(\d{1,2})\s*/\s*(\d{1,2})\s*", meter)
        if not match:
            raise ValueError("meter must look like '4/4' or '7/8'")
        value = (int(match.group(1)), int(match.group(2)))
    elif isinstance(meter, Mapping):
        value = (
            _integer(meter.get("numerator"), "meter numerator", 2, 12),
            _integer(meter.get("denominator"), "meter denominator"),
        )
    elif isinstance(meter, (tuple, list)) and len(meter) == 2:
        value = (_integer(meter[0], "meter numerator", 2, 12), _integer(meter[1], "meter denominator"))
    else:
        raise ValueError("meter must be a 4/4-style string or numerator/denominator object")
    if value[1] not in (4, 8):
        raise ValueError("meter denominator must be 4 or 8")
    if parsed is not None and parsed != value:
        raise ValueError("meter argument conflicts with meter in brief")
    return value


def _normalize_key_name(value: str) -> tuple[str, int]:
    text = value.strip().replace("♯", "#").replace("♭", "b")
    match = re.fullmatch(r"([A-Ga-g](?:#|b)?)", text)
    if not match:
        raise ValueError("key must be a pitch class A-G with optional # or b")
    token = match.group(1)
    lookup = token.upper() if token[-1:] in "bB" else token.upper()
    if token[-1:] == "b":
        lookup = token[:-1].upper() + "B"
    if lookup not in _NOTE_TO_PC:
        raise ValueError(f"unsupported key pitch class: {value}")
    pc = _NOTE_TO_PC[lookup]
    return _PC_TO_NOTE[pc], pc


def _normalize_scale(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("scale must be a supported scale name")
    key = " ".join(value.strip().lower().replace("_", " ").split())
    key = _SCALE_ALIASES.get(key, key)
    if key not in _SCALE_INTERVALS:
        choices = ", ".join(_SCALE_INTERVALS)
        raise ValueError(f"unsupported scale {value!r}; choose one of {choices}")
    return key


def _brief_key_scale(brief: str) -> tuple[str, int, str] | None:
    # Explicit key clauses and the compact ``D minor`` form are both accepted.
    scale_names = sorted((*_SCALE_INTERVALS, *_SCALE_ALIASES), key=len, reverse=True)
    scale_pattern = "|".join(re.escape(name) for name in scale_names)
    match = re.search(
        rf"(?<![A-Za-z])([A-Ga-g](?:#|b|♯|♭)?)\s+({scale_pattern})(?![A-Za-z])",
        brief,
        re.I,
    )
    if match:
        root, pc = _normalize_key_name(match.group(1))
        return root, pc, _normalize_scale(match.group(2))
    match = re.search(r"\bkey\s*[:=]\s*([A-Ga-g](?:#|b|♯|♭)?)", brief, re.I)
    if match:
        root, pc = _normalize_key_name(match.group(1))
        tail = brief[match.end() : match.end() + 24]
        scale_match = re.search(rf"\b({scale_pattern})\b", tail, re.I)
        return root, pc, _normalize_scale(scale_match.group(1)) if scale_match else "minor"
    unsupported = re.search(
        r"(?<![A-Za-z])([A-Ga-g](?:#|b|♯|♭)?)\s+(lydian|locrian|whole\s+tone|blues)(?![A-Za-z])",
        brief,
        re.I,
    )
    if unsupported:
        raise ValueError(f"unsupported scale in brief: {unsupported.group(2)}")
    return None


def _normalize_key_scale(key: Any, scale: Any, brief: str) -> tuple[str, int, str]:
    parsed = _brief_key_scale(brief)
    parsed_key: tuple[str, int, str] | None = parsed
    if key is None:
        root, pc, inferred_scale = parsed_key or ("C", 0, "minor")
    else:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("key must be a pitch-class string")
        key_text = key.strip().replace("♯", "#").replace("♭", "b")
        parts = key_text.split(None, 1)
        root, pc = _normalize_key_name(parts[0])
        embedded_scale = _normalize_scale(parts[1]) if len(parts) == 2 else None
        inferred_scale = embedded_scale or (parsed_key[2] if parsed_key else "minor")
        if parsed_key and (pc != parsed_key[1] or (embedded_scale and embedded_scale != parsed_key[2])):
            raise ValueError("key argument conflicts with key or scale in brief")
    normalized_scale = _normalize_scale(scale) if scale is not None else inferred_scale
    if parsed_key and normalized_scale != parsed_key[2]:
        raise ValueError("scale argument conflicts with scale in brief")
    return root, pc, normalized_scale


def _parse_duration_from_brief(brief: str) -> tuple[float | None, int | None]:
    if re.search(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen)\s+(?:hours?|minutes?|seconds?)\b", brief, re.I):
        raise ValueError("duration must use numeric seconds/minutes, not written numbers")
    seconds: float | None = None
    matches = re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*[-]?\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", brief, re.I)
    if matches:
        natural_seconds = 0.0
        for amount_text, unit in matches:
            amount = float(amount_text)
            unit_lower = unit.lower()
            if unit_lower.startswith(("hour", "hr")) or unit_lower == "h":
                natural_seconds += amount * 3600.0
            elif unit_lower.startswith("min") or unit_lower == "m":
                natural_seconds += amount * 60.0
            else:
                natural_seconds += amount
        seconds = natural_seconds
    field_match = re.search(
        r"\bduration_seconds\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)\b",
        brief,
        re.I,
    )
    if field_match:
        field_seconds = float(field_match.group(1))
        if seconds is not None and not math.isclose(seconds, field_seconds, rel_tol=0.0, abs_tol=1e-9):
            raise ValueError("brief requests conflicting durations")
        seconds = field_seconds
    bars_match = re.search(r"(?<![\w.])(\d+)\s*bars?\b|\bbars?\s*[:=]\s*(\d+)\b", brief, re.I)
    return seconds, int(bars_match.group(1) or bars_match.group(2)) if bars_match else None


def _parse_phrase_from_brief(brief: str) -> int | None:
    match = re.search(r"(?<![\w.])(\d+)\s*[- ]?bar\s+phrases?\b|\bphrase_bars?\s*[:=]\s*(\d+)\b", brief, re.I)
    return int(match.group(1) or match.group(2)) if match else None


def _parse_number_field_from_brief(brief: str, field: str) -> float | int | None:
    match = re.search(rf"\b{re.escape(field)}\s*[:=]\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\b", brief, re.I)
    if not match:
        return None
    text = match.group(1)
    return float(text) if any(c in text for c in ".eE") else int(text)


def _normalize_duration(
    duration_seconds: Any,
    bars: Any,
    brief: str,
    tempo_bpm: float,
    bar_ticks: int,
) -> tuple[int, float | None, int | None]:
    brief_seconds, brief_bars = _parse_duration_from_brief(brief)
    requested_seconds: float | None
    normalized_bars: int | None
    if duration_seconds is not None:
        requested_seconds = _finite_number(duration_seconds, "duration_seconds")
        if requested_seconds <= 0 or requested_seconds > MAX_SECONDS:
            raise ValueError(f"duration_seconds must be greater than 0 and at most {MAX_SECONDS:g}")
    else:
        requested_seconds = brief_seconds
    if bars is not None:
        normalized_bars = _integer(bars, "bars", 1, MAX_BARS)
    else:
        normalized_bars = brief_bars
    if brief_seconds is not None and duration_seconds is not None and requested_seconds is not None and not math.isclose(
        brief_seconds, requested_seconds, rel_tol=0.0, abs_tol=1e-9
    ):
        raise ValueError("duration_seconds argument conflicts with duration in brief")
    if brief_bars is not None and bars is not None and brief_bars != normalized_bars:
        raise ValueError("bars argument conflicts with bars in brief")
    ticks_per_second = tempo_bpm * PPQ / 60.0
    seconds_ticks = round(requested_seconds * ticks_per_second) if requested_seconds is not None else None
    bars_ticks = normalized_bars * bar_ticks if normalized_bars is not None else None
    if seconds_ticks is not None and seconds_ticks <= 0:
        raise ValueError("duration_seconds is too short for one MIDI tick at this tempo")
    if seconds_ticks is not None and bars_ticks is not None and seconds_ticks != bars_ticks:
        raise ValueError("bars and duration_seconds must agree after MIDI tick quantization")
    if seconds_ticks is None and bars_ticks is None:
        # A useful deterministic default while keeping the score bounded.
        normalized_bars = 16
        bars_ticks = normalized_bars * bar_ticks
    duration_ticks = seconds_ticks if seconds_ticks is not None else bars_ticks
    assert duration_ticks is not None
    actual_seconds = duration_ticks * 60.0 / (tempo_bpm * PPQ)
    implied_bars = math.ceil(duration_ticks / bar_ticks)
    if duration_ticks > MAX_BARS * bar_ticks:
        raise ValueError(f"duration is longer than {MAX_BARS} bars for this meter")
    if actual_seconds > MAX_SECONDS + 1e-9:
        raise ValueError(f"duration is longer than {MAX_SECONDS:g} seconds")
    return duration_ticks, requested_seconds, normalized_bars or implied_bars


def _normalize_negative_constraints(value: Any, brief: str) -> list[str]:
    values: list[str] = []
    if value is not None:
        if not isinstance(value, (list, tuple)):
            raise ValueError("negative_constraints must be a list of strings")
        values.extend(value)
    # Parse only explicit no/without/avoid clauses.  This keeps ordinary prose
    # from accidentally becoming a constraint.
    for match in re.finditer(r"\b(?:no|without|avoid)\s+([^.;]+)", brief, re.I):
        clause = re.split(
            r"\b(?:but|while|with|for|at|in|tempo|bpm|duration|bars?)\b|(?=\d)",
            match.group(1),
            maxsplit=1,
            flags=re.I,
        )[0]
        values.extend(re.split(r"\s*(?:,|\band\b|\bor\b)\s*", clause, flags=re.I))
    result: list[str] = []
    for raw in values:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("negative_constraints entries must be non-empty strings")
        token = " ".join(raw.strip().lower().replace("_", " ").split())
        token = _NEGATIVE_ALIASES.get(token, token)
        if token not in _NEGATIVE_CONSTRAINTS:
            raise ValueError(f"unsupported negative constraint: {raw}")
        if token not in result:
            result.append(token)
        if len(result) > 32:
            raise ValueError("at most 32 negative constraints are supported")
    return result


def _has_positive_unsupported_request(brief: str, negative: list[str]) -> None:
    # A negative clause such as "no vocals" is supported and must not trip the
    # positive request check.  Explicit ``intent`` values are checked separately.
    patterns = {
        "samples": r"\bsamples?\b",
        "plugins": r"\b(?:vst|vsts|plugins?)\b",
        "external sources": r"\bexternal\s+sources?\b",
        "imported wavetables": r"\bimported\s+wavetable(?:s)?\b",
        "voice models": r"\bvoice\s+models?\b",
        "recorded audio": r"\brecorded\s+(?:audio|voice|vocals?)\b",
    }
    for name, pattern in patterns.items():
        if name in negative:
            continue
        match = re.search(pattern, brief, re.I)
        if not match:
            continue
        prefix = brief[max(0, match.start() - 18) : match.start()].lower()
        if re.search(r"(?:no|without|avoid)\s*$", prefix):
            continue
        raise ValueError(f"unsupported intent in brief: {name}")
    if re.search(r"\b(?:render|rendered|rendering|audio\s+import|import\s+audio)\b", brief, re.I):
        raise ValueError("audio rendering/import is outside MIDI composition")


def _validate_intent(intent: Any) -> dict[str, Any]:
    if intent is None:
        return {"rhythm": {}, "timbre": {}, "articulation": {}, "arrangement": {}, "mix": {}}
    if not isinstance(intent, Mapping):
        raise ValueError("intent must be an object with rhythm, timbre, articulation, arrangement, or mix domains")
    allowed_domains = {"rhythm", "timbre", "articulation", "arrangement", "mix"}
    unknown_domains = set(intent) - allowed_domains
    if unknown_domains:
        raise ValueError(f"unsupported intent domain(s): {sorted(unknown_domains)}")
    allowed_fields = {
        "rhythm": {"swing", "syncopation", "kick_pattern", "snare_pattern", "bass_pattern", "density"},
        "timbre": {"brightness", "warmth", "drive", "character", "family"},
        "articulation": {"gate_ratio", "accent", "velocity", "staccato"},
        "arrangement": {"energy_curve", "contrast", "transition"},
        "mix": {"contrast", "headroom", "low_end_clearance"},
    }
    normalized: dict[str, Any] = {domain: {} for domain in allowed_domains}
    forbidden = re.compile(r"\b(?:sample|plugin|vst|recorded|voice\s+model|audio\s+render|import(?:ed)?\s+audio)\b", re.I)
    for domain, raw_values in intent.items():
        if not isinstance(raw_values, Mapping):
            raise ValueError(f"intent.{domain} must be an object")
        unknown = set(raw_values) - allowed_fields[domain]
        if unknown:
            raise ValueError(f"unsupported intent.{domain} field(s): {sorted(unknown)}")
        for field_name, field_value in raw_values.items():
            if isinstance(field_value, str) and forbidden.search(field_value):
                raise ValueError(f"unsupported intent value for {domain}.{field_name}")
            if field_name in {"swing", "syncopation", "brightness", "warmth", "drive", "gate_ratio", "accent", "velocity", "staccato", "contrast", "headroom", "low_end_clearance"}:
                normalized[domain][field_name] = _unit(field_value, f"intent.{domain}.{field_name}")
            else:
                normalized[domain][field_name] = deepcopy(field_value)
    return normalized


def _normalize_source_policy(source_policy: Any) -> dict[str, Any]:
    if source_policy is None:
        return deepcopy(_DEFAULT_SOURCE_POLICY)
    if not isinstance(source_policy, Mapping):
        raise ValueError("source_policy must be an object")
    mode = source_policy.get("mode", "native-only")
    if mode != "native-only":
        raise ValueError("only source_policy.mode='native-only' is supported for MIDI composition")
    dependencies = source_policy.get("dependencies", _DEFAULT_SOURCE_POLICY["dependencies"])
    if not isinstance(dependencies, (list, tuple)) or not dependencies:
        raise ValueError("source_policy.dependencies must be a non-empty list")
    allowed = {"oscillator", "noise", "procedural", "effect", "envelope"}
    normalized_dependencies: list[str] = []
    for value in dependencies:
        if not isinstance(value, str) or value not in allowed:
            raise ValueError(f"unsupported native-only dependency: {value!r}")
        if value not in normalized_dependencies:
            normalized_dependencies.append(value)
    return {"mode": "native-only", "dependencies": normalized_dependencies}


def _normalize_sections(
    sections: Any,
    duration_ticks: int,
    bar_ticks: int,
    tempo_bpm: float,
    role_ids: list[str],
) -> list[dict[str, Any]]:
    if sections is None:
        names = ("intro", "development", "break", "build", "peak", "outro")
        weights = (1, 2, 2, 2, 4, 1)
        total_weight = sum(weights)
        boundaries = [0]
        cumulative = 0
        for weight in weights[:-1]:
            cumulative += weight
            boundary = round(duration_ticks * cumulative / (total_weight * bar_ticks)) * bar_ticks
            boundaries.append(min(duration_ticks, boundary))
        boundaries.append(duration_ticks)
        normalized: list[dict[str, Any]] = []
        profile_energy = (0.38, 0.62, 0.28, 0.72, 1.0, 0.42)
        for index, name in enumerate(names):
            start, end = boundaries[index], boundaries[index + 1]
            if end <= start:
                continue
            normalized.append(
                {
                    "id": f"section-{name}",
                    "name": name,
                    "index": index,
                    "start_tick": start,
                    "end_tick": end,
                    "duration_ticks": end - start,
                    "bars": round((end - start) / bar_ticks, 6),
                    "energy": profile_energy[index],
                    "active_roles": list(role_ids),
                    "transition": "crossfade" if index else "start",
                }
            )
        return normalized
    if not isinstance(sections, (list, tuple)) or not sections:
        raise ValueError("sections must be a non-empty list")
    if len(sections) > 128:
        raise ValueError("sections may contain at most 128 entries")
    raw_durations: list[int] = []
    normalized_meta: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, section in enumerate(sections):
        if not isinstance(section, Mapping):
            raise ValueError("each section must be an object")
        has_bars = "bars" in section
        has_seconds = "seconds" in section or "duration_seconds" in section
        if has_bars == has_seconds:
            raise ValueError("each section must provide exactly one of bars or seconds")
        if has_bars:
            section_bars = _finite_number(section["bars"], f"sections[{index}].bars")
            if section_bars <= 0:
                raise ValueError("section bars must be greater than 0")
            duration = round(section_bars * bar_ticks)
        else:
            section_seconds = _finite_number(section.get("seconds", section.get("duration_seconds")), f"sections[{index}].seconds")
            if section_seconds <= 0:
                raise ValueError("section seconds must be greater than 0")
            duration = round(section_seconds * tempo_bpm * PPQ / 60.0)
        if duration <= 0:
            raise ValueError("section duration must contain at least one MIDI tick")
        section_id = section.get("id", f"section-{index + 1:02d}")
        if not isinstance(section_id, str) or not section_id.strip():
            raise ValueError("section id must be a non-empty string")
        section_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", section_id.strip())
        if section_id in seen_ids:
            raise ValueError(f"duplicate section id: {section_id}")
        seen_ids.add(section_id)
        name = section.get("name", section_id)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("section name must be a non-empty string")
        energy = _unit(section.get("energy", 0.5), f"sections[{index}].energy")
        active = section.get("active_roles", role_ids)
        if not isinstance(active, (list, tuple)) or not active:
            raise ValueError("section active_roles must be a non-empty list")
        active_roles: list[str] = []
        for raw_role in active:
            if not isinstance(raw_role, str):
                raise ValueError("section active_roles entries must be strings")
            role_id = _ROLE_ALIASES.get(raw_role.strip().lower(), raw_role.strip().lower())
            if role_id not in role_ids:
                raise ValueError(f"section references unavailable role: {raw_role}")
            if role_id not in active_roles:
                active_roles.append(role_id)
        normalized_meta.append(
            {
                "id": section_id,
                "name": name.strip(),
                "index": index,
                "energy": energy,
                "active_roles": active_roles,
                "transition": section.get("transition", "crossfade" if index else "start"),
            }
        )
        raw_durations.append(duration)
    total = sum(raw_durations)
    if total != duration_ticks:
        raise ValueError("custom section durations must sum to the normalized duration_ticks")
    result: list[dict[str, Any]] = []
    cursor = 0
    for meta, section_duration in zip(normalized_meta, raw_durations):
        end = cursor + section_duration
        result.append(
            {
                **meta,
                "start_tick": cursor,
                "end_tick": end,
                "duration_ticks": section_duration,
                "bars": round(section_duration / bar_ticks, 6),
            }
        )
        cursor = end
    return result


def _normalize_locks(locks: Any) -> list[dict[str, Any]]:
    if locks is None:
        return []
    if not isinstance(locks, (list, tuple)):
        raise ValueError("locks must be a list")
    if len(locks) > 128:
        raise ValueError("at most 128 locks are supported")
    result: list[dict[str, Any]] = []
    allowed_aspects = {"notes", "rhythm", "tuning", "sound", "arrangement"}
    for lock in locks:
        if not isinstance(lock, Mapping):
            raise ValueError("each lock must be an object")
        target = lock.get("target", lock.get("id"))
        if not isinstance(target, str) or not target.strip():
            raise ValueError("lock target must be a non-empty string")
        aspects = lock.get("aspects", lock.get("aspect", ["notes"]))
        if isinstance(aspects, str):
            aspects = [aspects]
        if not isinstance(aspects, (list, tuple)) or not aspects:
            raise ValueError("lock aspects must be a non-empty list")
        normalized_aspects = []
        for aspect in aspects:
            if not isinstance(aspect, str) or aspect not in allowed_aspects:
                raise ValueError(f"unsupported lock aspect: {aspect!r}")
            if aspect not in normalized_aspects:
                normalized_aspects.append(aspect)
        result.append({"target": target.strip(), "aspects": normalized_aspects})
    return result


def _seed_value(seed: Any, style: str, root: str, scale: str, meter: tuple[int, int]) -> int:
    if seed is not None:
        return _integer(seed, "seed", 0, 4_294_967_295)
    source = f"{style}|{root}|{scale}|{meter[0]}/{meter[1]}"
    return int.from_bytes(hashlib.sha256(source.encode("utf-8")).digest()[:4], "big")


def _scale_pitch(root_pc: int, intervals: tuple[int, ...], degree: int, octave: int = 0) -> int:
    span, index = divmod(degree, len(intervals))
    return root_pc + intervals[index] + (span + octave) * 12


def _bounded_note(
    note_id: str,
    role: dict[str, Any],
    section_id: str,
    phrase_id: str,
    start_tick: int,
    duration_ticks: int,
    pitch: int,
    velocity: int,
    total_ticks: int,
) -> dict[str, Any] | None:
    if duration_ticks <= 0 or start_tick < 0 or start_tick >= total_ticks:
        return None
    duration_ticks = min(duration_ticks, total_ticks - start_tick)
    if duration_ticks <= 0:
        return None
    return {
        "id": note_id,
        "note_id": note_id,
        "role_id": role["id"],
        "section_id": section_id,
        "phrase_id": phrase_id,
        "start_tick": int(start_tick),
        "duration_ticks": int(duration_ticks),
        "end_tick": int(start_tick + duration_ticks),
        "pitch": max(0, min(127, int(pitch))),
        "velocity": max(1, min(127, int(velocity))),
        "midi_channel": int(role["midi_channel"]),
    }


def _phrase_for_tick(phrases: list[dict[str, Any]], tick: int) -> dict[str, Any]:
    for phrase in phrases:
        if phrase["start_tick"] <= tick < phrase["end_tick"]:
            return phrase
    return phrases[-1]


def _section_energy(section: Mapping[str, Any], style: str) -> float:
    base = float(section.get("energy", 0.5))
    if style in {"deep-ambient", "weather-texture", "distant-events", "harmonic-drift"}:
        return round(base * 0.82, 6)
    if style in {"hardgroove", "psytrance", "generative-percussion"}:
        return round(min(1.0, base * 1.08), 6)
    return base


def _generate_role_notes(
    plan: Mapping[str, Any],
    role: Mapping[str, Any],
    *,
    section_ids: set[str] | None = None,
    phrase_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    total_ticks = int(plan["duration_ticks"])
    bar_ticks = int(plan["bar_ticks"])
    role_id = str(role["id"])
    density = float(role.get("density", plan["controls"]["density"]))
    motion = float(role.get("motion", plan["controls"]["motion"]))
    gate_ratio = float(role.get("gate_ratio", 0.68))
    velocity_bias = float(role.get("velocity", 0.72))
    octave = int(role.get("octave", 0))
    intervals = tuple(int(value) for value in plan["scale_intervals"])
    root_pc = int(plan["root_pitch_class"])
    rng_seed = int(plan["seed"])
    no_randomness = "randomness" in plan["negative_constraints"]
    notes: list[dict[str, Any]] = []
    ordinal_by_section: dict[tuple[str, str], int] = {}

    def emit(section: Mapping[str, Any], tick: int, length: int, pitch: int, velocity: float) -> None:
        if section_ids is not None and section["id"] not in section_ids:
            return
        phrase = _phrase_for_tick(plan["phrases"], tick)
        ordinal_key = (str(section["id"]), str(phrase["id"]))
        index = ordinal_by_section.get(ordinal_key, 0)
        # Phrase-scoped regeneration uses a phrase-local ordinal so changing
        # one phrase cannot collide with notes retained in later phrases.
        ordinal_by_section[ordinal_key] = index + 1
        if phrase_ids is not None and phrase["id"] not in phrase_ids:
            return
        start = max(int(section["start_tick"]), int(tick))
        end = min(int(section["end_tick"]), int(tick + length), total_ticks)
        if end <= start:
            return
        note_id = f"{role_id}-{section['id']}-p{int(phrase['index']):03d}-n{index:04d}"
        note = _bounded_note(
            note_id,
            dict(role),
            str(section["id"]),
            str(phrase["id"]),
            start,
            end - start,
            pitch,
            round(velocity),
            total_ticks,
        )
        if note is not None:
            notes.append(note)
    for section in plan["sections"]:
        if role_id not in section["active_roles"]:
            continue
        if section_ids is not None and section["id"] not in section_ids:
            continue
        energy = _section_energy(section, str(plan["style"]))
        section_density = float(section.get("density", density))
        section_motion = float(section.get("motion", motion))
        section_velocity = float(section.get("velocity", velocity_bias))

        def phrase_values(tick: int) -> tuple[float, float, float]:
            phrase = _phrase_for_tick(plan["phrases"], tick)
            return (
                float(phrase.get("density", section_density)),
                float(phrase.get("motion", section_motion)),
                float(phrase.get("velocity", section_velocity)),
            )

        activity = max(0.15, min(1.0, section_density * (0.55 + 0.65 * energy)))
        if role_id == "percussion":
            step = max(1, bar_ticks // 16)
            cursor = int(section["start_tick"])
            local_step = 0
            while cursor < int(section["end_tick"]):
                current_density, current_motion, current_velocity = phrase_values(cursor)
                activity = max(0.15, min(1.0, current_density * (0.55 + 0.65 * energy)))
                position = local_step % 16
                # Core kick/snare remains at low density; hats and fills respond
                # to density/motion.  A deterministic hash supplies bounded
                # variation without depending on global random state.
                event_kind: str | None = None
                if position in (0, 8):
                    event_kind = "kick"
                elif position in (4, 12):
                    event_kind = "snare" if position == 12 else "clap"
                elif position % 2 == 1 and activity >= 0.30:
                    event_kind = "hat"
                elif current_motion >= 0.55 and position in (6, 14) and activity >= 0.45:
                    event_kind = "tom"
                elif activity >= 0.78 and position in (3, 11):
                    event_kind = "metal"
                if event_kind is not None:
                    keep = True
                    if event_kind in {"hat", "tom", "metal"} and activity < 0.6:
                        keep = (local_step + rng_seed + int(energy * 100)) % 3 != 0
                    if not no_randomness and event_kind in {"tom", "metal"}:
                        keep = keep and ((rng_seed + local_step * 17 + int(energy * 31)) % 5 != 0)
                    if keep:
                        pitch = {"kick": 36, "snare": 38, "clap": 39, "hat": 42, "tom": 45, "metal": 51}[event_kind]
                        velocity = 54 + 42 * (0.55 * energy + 0.45 * current_velocity)
                        if event_kind in {"kick", "snare"}:
                            velocity += 12
                        emit(section, cursor, max(1, int(step * 0.42)), pitch, velocity)
                cursor += step
                local_step += 1
        elif role_id == "bass":
            step = max(1, bar_ticks // 8)
            cursor = int(section["start_tick"])
            local_step = 0
            degree_pattern = (0, 0, 3, 0, 4, 0, 2, 4)
            while cursor < int(section["end_tick"]):
                _current_density, current_motion, current_velocity = phrase_values(cursor)
                pos = local_step % 8
                include = pos in (0, 4)
                if _current_density >= 0.42:
                    include = include or pos in (2, 6)
                if _current_density >= 0.62:
                    include = include or pos in (1, 5)
                if _current_density >= 0.82:
                    include = include or pos == 7
                if current_motion >= 0.55:
                    include = include or pos == 3
                if include:
                    degree = degree_pattern[(local_step + (0 if no_randomness else rng_seed % len(degree_pattern))) % len(degree_pattern)]
                    if current_motion >= 0.65 and local_step % 8 == 6:
                        degree += 2
                    pitch = 36 + _scale_pitch(root_pc, intervals, degree, octave=0)
                    emit(section, cursor, max(1, int(step * max(0.3, min(0.95, gate_ratio)))), pitch, 58 + 40 * (0.5 * energy + 0.5 * current_velocity))
                cursor += step
                local_step += 1
        elif role_id == "harmony":
            chord_span = max(1, bar_ticks)
            cursor = int(section["start_tick"])
            chord_index = 0
            while cursor < int(section["end_tick"]):
                _current_density, current_motion, current_velocity = phrase_values(cursor)
                root_degree = (chord_index * (2 if current_motion >= 0.45 else 0)) % len(intervals)
                chord_degrees = (root_degree, root_degree + 2, root_degree + 4)
                for voice_index, degree in enumerate(chord_degrees):
                    pitch = _scale_pitch(root_pc, intervals, degree, octave=5 + octave) - (12 if voice_index == 0 else 0)
                    emit(section, cursor, max(1, int(chord_span * max(0.4, min(0.98, gate_ratio)))), pitch, 46 + 42 * (energy * 0.65 + current_velocity * 0.35))
                cursor += chord_span
                chord_index += 1
        elif role_id == "melody":
            step = max(1, bar_ticks // 8)
            cursor = int(section["start_tick"])
            local_step = 0
            degree_pattern = (4, 2, 3, 6, 5, 3, 1, 4)
            while cursor < int(section["end_tick"]):
                current_density, current_motion, current_velocity = phrase_values(cursor)
                pos = local_step % 8
                include = pos in (1, 3, 5, 7) if current_density < 0.5 else pos in (0, 1, 3, 4, 5, 7)
                if current_motion >= 0.65 and pos in (2, 6):
                    include = True
                if include:
                    offset = 0 if no_randomness else (rng_seed + local_step) % len(degree_pattern)
                    degree = degree_pattern[(local_step + offset) % len(degree_pattern)]
                    if (local_step // 8) % 2:
                        degree += 1
                    pitch = _scale_pitch(root_pc, intervals, degree, octave=6 + octave)
                    emit(section, cursor, max(1, int(step * max(0.25, min(0.88, gate_ratio)))), pitch, 48 + 40 * (energy * 0.45 + current_velocity * 0.55))
                cursor += step
                local_step += 1

    notes.sort(key=lambda note: (note["start_tick"], note["pitch"], note["id"]))
    return notes


def _validate_notes(plan: Mapping[str, Any]) -> None:
    total_ticks = int(plan["duration_ticks"])
    count = 0
    identities: set[str] = set()
    by_channel_pitch: dict[tuple[int, int], list[tuple[int, int, str]]] = {}
    for role in plan["roles"]:
        for note in role["notes"]:
            count += 1
            if count > MAX_NOTES:
                raise ValueError(f"score exceeds the {MAX_NOTES} note limit")
            start = int(note["start_tick"])
            end = start + int(note["duration_ticks"])
            pitch = int(note["pitch"])
            channel = int(note["midi_channel"])
            if note["id"] in identities:
                raise ValueError(f"duplicate note identity: {note['id']}")
            identities.add(note["id"])
            if start < 0 or end > total_ticks or start >= end or not 0 <= pitch <= 127 or not 0 <= channel <= 15:
                raise ValueError(f"note outside score bounds: {note['id']}")
            by_channel_pitch.setdefault((channel, pitch), []).append((start, end, note["id"]))
    for identity, entries in by_channel_pitch.items():
        entries.sort()
        previous_end = -1
        previous_id = ""
        for start, end, note_id in entries:
            if start < previous_end:
                raise ValueError(f"overlapping MIDI releases for channel/pitch {identity}: {previous_id}, {note_id}")
            previous_end = end
            previous_id = note_id
    if count == 0:
        raise ValueError("composition produced no notes; remove a role exclusion or lower constraints")


def _rebuild_score(plan: dict[str, Any]) -> None:
    for role in plan["roles"]:
        role["note_count"] = len(role["notes"])
    plan["score"] = {
        "format": "multitrack-midi-score",
        "tracks": [
            {
                "id": role["id"],
                "name": role["name"],
                "midi_channel": role["midi_channel"],
                "role_id": role["id"],
                "notes": deepcopy(role["notes"]),
            }
            for role in plan["roles"]
        ],
    }
    plan["role_activity"] = {role["id"]: role["note_count"] for role in plan["roles"]}
    plan["note_count"] = sum(plan["role_activity"].values())
    plan["resolution"] = {
        "notes_generated": plan["note_count"],
        "scale_checked": True,
        "duration_checked": True,
        "same_channel_pitch_overlap_checked": True,
        "native_instrument_assignment": False,
        "audio_rendered": False,
    }


def _build_plan(arguments: Mapping[str, Any]) -> dict[str, Any]:
    allowed_arguments = {
        "brief",
        "style",
        "tempo_bpm",
        "key",
        "scale",
        "meter",
        "bars",
        "duration_seconds",
        "phrase_bars",
        "density",
        "motion",
        "seed",
        "negative_constraints",
        "sections",
        "intent",
        "locks",
        "source_policy",
    }
    unknown_arguments = set(arguments).difference(allowed_arguments)
    if unknown_arguments:
        names = ", ".join(sorted(map(str, unknown_arguments)))
        raise ValueError(f"unsupported plan argument(s): {names}")
    brief = arguments.get("brief")
    if not isinstance(brief, str) or not brief.strip():
        raise ValueError("brief must be a non-empty string")
    brief = brief.strip()
    if len(brief) > 8192:
        raise ValueError("brief may contain at most 8192 characters")
    style = _normalize_style(arguments.get("style"), brief)
    brief_tempo = _parse_tempo_from_brief(brief)
    tempo_value = arguments.get("tempo_bpm")
    if tempo_value is not None:
        tempo_bpm = _finite_number(tempo_value, "tempo_bpm")
        if brief_tempo is not None and not math.isclose(tempo_bpm, brief_tempo, rel_tol=0.0, abs_tol=1e-9):
            raise ValueError("tempo_bpm argument conflicts with tempo in brief")
    else:
        tempo_bpm = brief_tempo or 120.0
    if not 40.0 <= tempo_bpm <= 220.0:
        raise ValueError("tempo_bpm must be between 40 and 220")
    tempo_bpm = round(tempo_bpm, 6)
    meter = _normalize_meter(arguments.get("meter"), brief)
    bar_ticks = PPQ * 4 * meter[0] // meter[1]
    if bar_ticks <= 0:
        raise ValueError("meter does not produce a positive MIDI bar")
    root_name, root_pc, scale = _normalize_key_scale(arguments.get("key"), arguments.get("scale"), brief)
    phrase_from_brief = _parse_phrase_from_brief(brief)
    if arguments.get("phrase_bars") is not None:
        phrase_bars = _integer(arguments["phrase_bars"], "phrase_bars")
        if phrase_from_brief is not None and phrase_from_brief != phrase_bars:
            raise ValueError("phrase_bars argument conflicts with phrase length in brief")
    else:
        phrase_bars = phrase_from_brief or 8
    if phrase_bars not in (2, 4, 8, 16, 32):
        raise ValueError("phrase_bars must be one of 2, 4, 8, 16, or 32")
    duration_ticks, requested_seconds, normalized_bars = _normalize_duration(
        arguments.get("duration_seconds"), arguments.get("bars"), brief, tempo_bpm, bar_ticks
    )
    density = arguments.get("density")
    brief_density = _parse_number_field_from_brief(brief, "density")
    if density is None:
        density = brief_density if brief_density is not None else (0.25 if re.search(r"\b(?:minimal|sparse)\b", brief, re.I) else 0.45)
    density = _unit(density, "density")
    motion = arguments.get("motion")
    brief_motion = _parse_number_field_from_brief(brief, "motion")
    if motion is None:
        motion = brief_motion if brief_motion is not None else 0.35
    motion = _unit(motion, "motion")
    seed = _seed_value(arguments.get("seed"), style, root_name, scale, meter)
    negative_constraints = _normalize_negative_constraints(arguments.get("negative_constraints"), brief)
    _has_positive_unsupported_request(brief, negative_constraints)
    intent = _validate_intent(arguments.get("intent"))
    source_policy = _normalize_source_policy(arguments.get("source_policy"))
    locks = _normalize_locks(arguments.get("locks"))
    if "modulation" in negative_constraints and motion > 0:
        raise ValueError("motion must be zero when modulation is explicitly excluded")
    if "swing" in negative_constraints and intent["rhythm"].get("swing", 0.0) > 0:
        raise ValueError("rhythm swing conflicts with the swing exclusion")
    if "randomness" in negative_constraints and intent["rhythm"].get("swing", 0.0) > 0:
        raise ValueError("randomized swing is unavailable when randomness is excluded")
    excluded_roles: set[str] = set()
    if "drums" in negative_constraints:
        excluded_roles.update(("percussion",))
    if "percussion" in negative_constraints or "kick" in negative_constraints:
        excluded_roles.add("percussion")
    if "bass" in negative_constraints:
        excluded_roles.add("bass")
    if "melody" in negative_constraints:
        excluded_roles.add("melody")
    if "chords" in negative_constraints or "texture" in negative_constraints:
        excluded_roles.add("harmony")
    role_ids = [template["id"] for template in _ROLE_TEMPLATES if template["id"] not in excluded_roles]
    if not role_ids:
        raise ValueError("constraints remove every supported musical role")
    sections = _normalize_sections(arguments.get("sections"), duration_ticks, bar_ticks, tempo_bpm, role_ids)
    phrases: list[dict[str, Any]] = []
    phrase_cursor = 0
    phrase_index = 1
    phrase_ticks = phrase_bars * bar_ticks
    while phrase_cursor < duration_ticks:
        phrase_end = min(duration_ticks, phrase_cursor + phrase_ticks)
        phrases.append(
            {
                "id": f"phrase-{phrase_index:03d}",
                "index": phrase_index - 1,
                "start_tick": phrase_cursor,
                "end_tick": phrase_end,
                "duration_ticks": phrase_end - phrase_cursor,
                "bars": round((phrase_end - phrase_cursor) / bar_ticks, 6),
            }
        )
        phrase_cursor = phrase_end
        phrase_index += 1
    controls = {"density": density, "motion": motion}
    plan: dict[str, Any] = {
        "schema": "bitwig-midi-composition-plan/1",
        "artifact_schema": "bitwig-midi-artifact/1",
        "brief": brief,
        "brief_provenance": {"source": "user", "text": brief},
        "provenance": {"kind": "explicit-brief", "source": "user", "brief": brief},
        "style": style,
        "family": style,
        "seed": seed,
        "controls": controls,
        "negative_constraints": negative_constraints,
        "tempo_bpm": tempo_bpm,
        "tempo_microseconds": round(60_000_000 / tempo_bpm),
        "ppq": PPQ,
        "meter": f"{meter[0]}/{meter[1]}",
        "time_signature": {"numerator": meter[0], "denominator": meter[1]},
        "key": root_name,
        "key_signature": f"{root_name} {scale}",
        "root_pitch_class": root_pc,
        "scale": scale,
        "scale_intervals": list(_SCALE_INTERVALS[scale]),
        "scale_pitch_classes": sorted({(root_pc + interval) % 12 for interval in _SCALE_INTERVALS[scale]}),
        "phrase_bars": phrase_bars,
        "bar_ticks": bar_ticks,
        "bars": normalized_bars,
        "complete_bars": duration_ticks // bar_ticks,
        "duration_ticks": duration_ticks,
        "duration_seconds": duration_ticks * 60.0 / (tempo_bpm * PPQ),
        "requested_duration_seconds": requested_seconds,
        "final_bar_partial": duration_ticks % bar_ticks != 0,
        "phrases": phrases,
        "sections": sections,
        "intent": intent,
        "source_policy": source_policy,
        "locks": locks,
        "unresolved_requests": [],
        "inferences": [
            "style defaults to techno when no supported style is named",
            "duration_seconds is rounded to the nearest MIDI tick",
            "pitched roles use the requested scale; percussion uses GM note numbers",
        ],
        "synthesis_spec": {
            "disclaimer": "intentions only; no native Bitwig instrument is assigned",
            "roles": {
                "percussion": "procedural transient/noise voices",
                "bass": "native oscillator family intention",
                "harmony": "native oscillator and envelope intention",
                "melody": "native oscillator and envelope intention",
            },
        },
        "automation_spec": {
            "disclaimer": "intentions only; no native automation or MIDI CC is emitted",
            "motion": motion,
            "routes": [] if "modulation" in negative_constraints or motion == 0 else [
                {"id": "filter-motion", "destination": "role timbre", "depth": round(motion * 0.35, 6)}
            ],
        },
    }
    roles: list[dict[str, Any]] = []
    for template in _ROLE_TEMPLATES:
        if template["id"] in excluded_roles:
            continue
        role = deepcopy(template)
        role["density"] = density * (0.92 if role["id"] == "percussion" else 0.85 if role["id"] == "bass" else 0.7)
        role["density"] = round(min(1.0, role["density"]), 6)
        role["motion"] = motion * (1.0 if role["id"] in {"bass", "melody"} else 0.72)
        role["motion"] = round(min(1.0, role["motion"]), 6)
        role["gate_ratio"] = round(float(intent["articulation"].get("gate_ratio", 0.68)), 6)
        role["velocity"] = round(float(intent["articulation"].get("velocity", 0.72)), 6)
        role["octave"] = 0
        role["notes"] = _generate_role_notes(plan, role)
        roles.append(role)
    plan["roles"] = roles
    _rebuild_score(plan)
    _validate_notes(plan)
    # Content digest excludes itself so it remains stable and useful for clients
    # comparing stateless plans.  Session revision digests are salted separately.
    plan["plan_digest"] = _digest(plan)
    return plan


def _role_by_id(plan: Mapping[str, Any], role_id: str) -> dict[str, Any]:
    for role in plan["roles"]:
        if role["id"] == role_id:
            return cast(dict[str, Any], role)
    raise ValueError(f"unknown composition role: {role_id}")


def _resolve_target(scope: str, target: Any) -> str:
    if isinstance(target, str) and target.strip():
        return target.strip()
    if isinstance(target, Mapping):
        for key in ("id", "role_id", "section_id", "phrase_id", scope):
            value = target.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    raise ValueError(f"{scope} revision requires an exact target identifier")


def _lock_conflict(plan: Mapping[str, Any], target: str, scope: str, changes: Mapping[str, Any]) -> str | None:
    if not plan.get("locks"):
        return None
    aspect_by_field = {
        "density": "rhythm",
        "motion": "rhythm",
        "gate_ratio": "notes",
        "velocity": "notes",
        "octave": "tuning",
        "timbre": "sound",
        "sound": "sound",
        "energy": "arrangement",
        "active_roles": "arrangement",
        "bars": "arrangement",
        "seconds": "arrangement",
    }
    for lock in plan["locks"]:
        lock_target = str(lock["target"])
        if lock_target not in {"*", target}:
            continue
        locked_aspects = set(lock["aspects"])
        for field_name in changes:
            aspect = aspect_by_field.get(field_name, "sound" if scope == "role" else "arrangement")
            if aspect in locked_aspects:
                return f"{target} is locked for {aspect}"
    return None


def _recompute_plan_digest(plan: dict[str, Any]) -> None:
    plan.pop("plan_digest", None)
    plan["plan_digest"] = _digest(plan)


def _replace_scope_notes(
    plan: dict[str, Any],
    *,
    role_ids: set[str] | None = None,
    section_ids: set[str] | None = None,
    phrase_ids: set[str] | None = None,
) -> tuple[set[str], set[str]]:
    removed: set[str] = set()
    added: set[str] = set()
    for role in plan["roles"]:
        if role_ids is not None and role["id"] not in role_ids:
            continue
        retained: list[dict[str, Any]] = []
        for note in role["notes"]:
            selected = (section_ids is None or note["section_id"] in section_ids) and (
                phrase_ids is None or note["phrase_id"] in phrase_ids
            )
            if selected:
                removed.add(note["id"])
            else:
                retained.append(note)
        replacement = _generate_role_notes(plan, role, section_ids=section_ids, phrase_ids=phrase_ids)
        for note in replacement:
            added.add(note["id"])
        role["notes"] = sorted(retained + replacement, key=lambda item: (item["start_tick"], item["pitch"], item["id"]))
    _rebuild_score(plan)
    _validate_notes(plan)
    return removed, added


def _revision_digest(plan: Mapping[str, Any], revision_number: int) -> str:
    salt = secrets.token_bytes(16)
    payload = salt + _canonical_json({"plan": plan, "revision_number": revision_number}).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


@dataclass
class _CompositionSession:
    session_id: str
    plan: dict[str, Any]
    revision: str
    revision_number: int = 1
    exports: list[dict[str, Any]] = field(default_factory=list)


class GridCompositionManager:
    """Own bounded, process-local reviewed composition sessions per controller."""

    def __init__(self, max_sessions: int = MAX_SESSIONS) -> None:
        self._sessions: OrderedDict[str, _CompositionSession] = OrderedDict()
        self._lock = RLock()
        self._max_sessions = _integer(max_sessions, "max_sessions", 1, MAX_SESSIONS)

    def plan(self, brief: str | None = None, **arguments: Any) -> dict[str, Any]:
        if brief is not None:
            if "brief" in arguments:
                raise ValueError("brief was supplied both positionally and by keyword")
            arguments["brief"] = brief
        return _build_plan(arguments)

    def start(self, controller: Any = None, brief: str | None = None, **arguments: Any) -> dict[str, Any]:
        if brief is not None:
            arguments["brief"] = brief
        with self._lock:
            if len(self._sessions) >= self._max_sessions:
                raise ValueError(f"composition session limit reached ({self._max_sessions})")
            plan = _build_plan(arguments)
            session_id = f"song-{secrets.token_urlsafe(9)}"
            revision = _revision_digest(plan, 1)
            self._sessions[session_id] = _CompositionSession(session_id, plan, revision)
            return self._payload(self._sessions[session_id])

    def revise(
        self,
        controller: Any = None,
        session_id: str = "",
        revision: str = "",
        scope: str = "",
        target: Any = None,
        changes: Mapping[str, Any] | None = None,
        regenerate: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(changes, Mapping) or not changes:
            raise ValueError("changes must be a non-empty flat object")
        if any(isinstance(value, Mapping) for value in changes.values()):
            raise ValueError("changes must be flat; nested overrides are unsupported")
        with self._lock:
            session = self._get(session_id)
            self._check_revision(session, revision)
            scope_key = str(scope).strip().lower().replace("_", "-")
            if scope_key not in {"role", "section", "phrase", "arrangement"}:
                raise ValueError("scope must be role, section, phrase, or arrangement")
            target_id = _resolve_target(scope_key, target) if scope_key != "arrangement" else (str(target).strip() if isinstance(target, str) and target.strip() else "arrangement")
            conflict = _lock_conflict(session.plan, target_id, scope_key, changes)
            if conflict:
                raise ValueError(f"revision conflicts with lock: {conflict}")
            plan = deepcopy(session.plan)
            before_notes = {note["id"]: note for role in plan["roles"] for note in role["notes"]}
            note_affecting = False
            if scope_key == "role":
                role = _role_by_id(plan, target_id)
                allowed = {"density", "motion", "velocity", "gate_ratio", "octave", "timbre", "sound", "articulation"}
                unknown = set(changes) - allowed
                if unknown:
                    raise ValueError(f"unsupported role revision field(s): {sorted(unknown)}")
                for field_name, value in changes.items():
                    if field_name in {"density", "motion", "velocity", "gate_ratio"}:
                        role[field_name] = _unit(value, f"role {field_name}")
                        note_affecting = True
                    elif field_name == "octave":
                        role[field_name] = _integer(value, "role octave", -2, 2)
                        note_affecting = True
                    else:
                        role[field_name] = deepcopy(value)
                if regenerate and note_affecting:
                    _replace_scope_notes(plan, role_ids={target_id})
            elif scope_key == "section":
                section = next((item for item in plan["sections"] if item["id"] == target_id), None)
                if section is None:
                    raise ValueError(f"unknown composition section: {target_id}")
                allowed = {"energy", "density", "motion", "active_roles", "transition"}
                unknown = set(changes) - allowed
                if unknown:
                    raise ValueError(f"unsupported section revision field(s): {sorted(unknown)}")
                for field_name, value in changes.items():
                    if field_name in {"energy", "density", "motion"}:
                        section[field_name] = _unit(value, f"section {field_name}")
                        note_affecting = True
                    elif field_name == "active_roles":
                        if not isinstance(value, (list, tuple)) or not value:
                            raise ValueError("section active_roles must be a non-empty list")
                        active_roles: list[str] = []
                        for raw_role in value:
                            if not isinstance(raw_role, str):
                                raise ValueError("section active_roles entries must be strings")
                            role_id = _ROLE_ALIASES.get(raw_role.strip().lower(), raw_role.strip().lower())
                            _role_by_id(plan, role_id)
                            if role_id not in active_roles:
                                active_roles.append(role_id)
                        section[field_name] = active_roles
                        note_affecting = True
                    else:
                        if not isinstance(value, str) or not value.strip():
                            raise ValueError("section transition must be a non-empty string")
                        section[field_name] = value.strip()
                if regenerate and note_affecting:
                    _replace_scope_notes(plan, section_ids={target_id})
            elif scope_key == "phrase":
                if not any(phrase["id"] == target_id for phrase in plan["phrases"]):
                    raise ValueError(f"unknown composition phrase: {target_id}")
                allowed = {"density", "motion", "velocity"}
                unknown = set(changes) - allowed
                if unknown:
                    raise ValueError(f"unsupported phrase revision field(s): {sorted(unknown)}")
                phrase = next(phrase for phrase in plan["phrases"] if phrase["id"] == target_id)
                for field_name, value in changes.items():
                    phrase[field_name] = _unit(value, f"phrase {field_name}")
                    note_affecting = True
                if regenerate and note_affecting:
                    _replace_scope_notes(plan, phrase_ids={target_id})
            else:
                allowed = {"density", "motion"}
                unknown = set(changes) - allowed
                if unknown:
                    raise ValueError(f"unsupported arrangement revision field(s): {sorted(unknown)}")
                for field_name, value in changes.items():
                    plan["controls"][field_name] = _unit(value, f"arrangement {field_name}")
                if "density" in changes or "motion" in changes:
                    for role in plan["roles"]:
                        if "density" in changes:
                            factor = 0.92 if role["id"] == "percussion" else 0.85 if role["id"] == "bass" else 0.7
                            role["density"] = round(min(1.0, float(plan["controls"]["density"]) * factor), 6)
                        if "motion" in changes:
                            factor = 1.0 if role["id"] in {"bass", "melody"} else 0.72
                            role["motion"] = round(min(1.0, float(plan["controls"]["motion"]) * factor), 6)
                if regenerate:
                    _replace_scope_notes(plan)
            _recompute_plan_digest(plan)
            after_notes = {note["id"]: note for role in plan["roles"] for note in role["notes"]}
            removed = sorted(set(before_notes) - set(after_notes))
            added = sorted(set(after_notes) - set(before_notes))
            changed = sorted(
                identity
                for identity in set(before_notes).intersection(after_notes)
                if before_notes[identity] != after_notes[identity]
            )
            session.revision_number += 1
            session.revision = _revision_digest(plan, session.revision_number)
            session.plan = plan
            for export in session.exports:
                export["current"] = False
                export["stale"] = True
            return self._payload(
                session,
                diff={
                    "scope": scope_key,
                    "target": target_id,
                    "regenerated": bool(regenerate and note_affecting),
                    "added_note_ids": added,
                    "removed_note_ids": removed,
                    "changed_note_ids": changed,
                    "preserved_note_count": len(set(before_notes).intersection(after_notes)) - len(changed),
                    "midi_bytes_preserved": not bool(regenerate and note_affecting),
                },
            )

    def status(self, controller: Any = None, session_id: str = "") -> dict[str, Any]:
        with self._lock:
            return self._payload(self._get(session_id))

    def export(
        self,
        controller: Any = None,
        session_id: str = "",
        revision: str = "",
        output_dir: str | os.PathLike[str] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            session = self._get(session_id)
            self._check_revision(session, revision)
            plan = deepcopy(session.plan)
            destination = output_dir or os.environ.get("BITWIG_MCP_SONG_OUTPUT_DIR")
            if not destination:
                raise ValueError("output_dir is required unless BITWIG_MCP_SONG_OUTPUT_DIR is configured")
            root = Path(destination).expanduser()
            root.mkdir(parents=True, exist_ok=True)
            output_path: Path | None = None
            for _ in range(12):
                candidate = root / f"bitwig-midi-{secrets.token_hex(8)}"
                try:
                    candidate.mkdir(mode=0o700)
                except FileExistsError:
                    continue
                output_path = candidate
                break
            if output_path is None:
                raise FileExistsError("could not allocate a unique private MIDI output directory")
            midi_bytes = _build_smf(plan)
            midi_path = output_path / "song.mid"
            manifest_path = output_path / "manifest.json"
            _write_exclusive(midi_path, midi_bytes)
            artifact_sha256 = hashlib.sha256(midi_bytes).hexdigest()
            manifest = {
                "schema": "bitwig-midi-artifact/1",
                "artifact_schema": "bitwig-midi-artifact/1",
                "artifact_sha256": artifact_sha256,
                "source_artifact_sha256": artifact_sha256,
                "byte_count": len(midi_bytes),
                "midi_format": 1,
                "midi_path": str(midi_path),
                "manifest_path": str(manifest_path),
                "output_directory": str(output_path),
                "session_id": session.session_id,
                "revision": session.revision,
                "duration_ticks": plan["duration_ticks"],
                "duration_seconds": plan["duration_seconds"],
                "tempo_bpm": plan["tempo_bpm"],
                "tempo_microseconds": plan["tempo_microseconds"],
                "meter": plan["meter"],
                "ppq": plan["ppq"],
                "sections": deepcopy(plan["sections"]),
                "roles": [
                    {
                        "id": role["id"],
                        "name": role["name"],
                        "midi_channel": role["midi_channel"],
                        "note_count": len(role["notes"]),
                        "first_tick": min((note["start_tick"] for note in role["notes"]), default=0),
                        "last_tick": max((note["end_tick"] for note in role["notes"]), default=0),
                    }
                    for role in plan["roles"]
                ],
                "plan": plan,
                "mutates_project": False,
                "native_instrument_assignment": False,
                "audio_rendered": False,
            }
            _write_exclusive(manifest_path, (_canonical_json(manifest) + "\n").encode("utf-8"))
            record = {
                "revision": session.revision,
                "artifact_sha256": artifact_sha256,
                "output_directory": str(output_path),
                "midi_path": str(midi_path),
                "manifest_path": str(manifest_path),
                "current": True,
                "stale": False,
            }
            session.exports.append(record)
            return {
                "ok": True,
                "schema": "bitwig-midi-artifact/1",
                "artifact_schema": "bitwig-midi-artifact/1",
                "artifact_sha256": artifact_sha256,
                "byte_count": len(midi_bytes),
                "midi_format": 1,
                "session_id": session.session_id,
                "revision": session.revision,
                "output_directory": str(output_path),
                "midi_path": str(midi_path),
                "manifest_path": str(manifest_path),
                "duration_ticks": plan["duration_ticks"],
                "duration_seconds": plan["duration_seconds"],
                "note_track_count": len(plan["roles"]),
                "mutates_project": False,
            }

    def _get(self, session_id: str) -> _CompositionSession:
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"unknown composition session: {session_id}")
        self._sessions.move_to_end(session_id)
        return session

    @staticmethod
    def _check_revision(session: _CompositionSession, revision: str) -> None:
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{64}", revision):
            raise ValueError("revision must be the current lowercase 64-hex review digest")
        if revision != session.revision:
            raise ValueError("stale composition revision; review the current session status")

    @staticmethod
    def _payload(session: _CompositionSession, **extra: Any) -> dict[str, Any]:
        return {
            "session_id": session.session_id,
            "revision": session.revision,
            "revision_number": session.revision_number,
            "plan": deepcopy(session.plan),
            "exports": deepcopy(session.exports),
            "mutates_project": False,
            **extra,
        }


def _write_exclusive(path: Path, data: bytes) -> None:
    with path.open("xb") as handle:
        handle.write(data)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _vlq(value: int) -> bytes:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("MIDI delta time must be a non-negative integer")
    buffer = value & 0x7F
    encoded = bytearray((buffer,))
    while value := value >> 7:
        buffer = (value & 0x7F) | 0x80
        encoded.insert(0, buffer)
    return bytes(encoded)


def _track(events: list[tuple[int, int, bytes]], duration_ticks: int) -> bytes:
    ordered = sorted(events, key=lambda item: (item[0], item[1], item[2]))
    payload = bytearray()
    previous_tick = 0
    for tick, _priority, event in ordered:
        if tick < previous_tick or tick > duration_ticks:
            raise ValueError("MIDI event outside track duration")
        payload.extend(_vlq(tick - previous_tick))
        payload.extend(event)
        previous_tick = tick
    payload.extend(_vlq(duration_ticks - previous_tick))
    payload.extend(b"\xff\x2f\x00")
    return b"MTrk" + struct.pack(">I", len(payload)) + bytes(payload)


def _meta(meta_type: int, value: bytes) -> bytes:
    return b"\xff" + bytes((meta_type,)) + _vlq(len(value)) + value


def _build_smf(plan: Mapping[str, Any]) -> bytes:
    duration_ticks = int(plan["duration_ticks"])
    tempo = int(plan["tempo_microseconds"])
    meter = str(plan["meter"])
    numerator_text, denominator_text = meter.split("/", 1)
    numerator, denominator = int(numerator_text), int(denominator_text)
    denominator_power = int(math.log2(denominator))
    conductor: list[tuple[int, int, bytes]] = [
        (0, 0, _meta(0x03, b"Conductor")),
        (0, 1, _meta(0x51, tempo.to_bytes(3, "big"))),
        (0, 2, _meta(0x58, bytes((numerator, denominator_power, 24, 8)))),
    ]
    for section in plan["sections"]:
        marker = str(section["name"]).encode("utf-8")
        conductor.append((int(section["start_tick"]), 3, _meta(0x06, marker)))
    tracks = [_track(conductor, duration_ticks)]
    for role in plan["roles"]:
        channel = int(role["midi_channel"])
        name_event = _meta(0x03, str(role["name"]).encode("utf-8"))
        events: list[tuple[int, int, bytes]] = [(0, 0, name_event)]
        for note in role["notes"]:
            start = int(note["start_tick"])
            end = start + int(note["duration_ticks"])
            pitch = int(note["pitch"])
            velocity = int(note["velocity"])
            events.append((start, 2, bytes((0x90 | channel, pitch, velocity))))
            # Note-off has priority before a same-tick note-on for unambiguous
            # releases while retaining deterministic event order.
            events.append((end, 1, bytes((0x80 | channel, pitch, 0))))
        tracks.append(_track(events, duration_ticks))
    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), PPQ)
    return header + b"".join(tracks)


def get_grid_composition_manager(controller: Any) -> GridCompositionManager:
    """Return the process-local composition manager attached to a controller."""

    manager = getattr(controller, "grid_composition_manager", None)
    if not isinstance(manager, GridCompositionManager):
        manager = GridCompositionManager()
        controller.grid_composition_manager = manager
    return manager


def grid_track_plan(brief: str | None = None, **arguments: Any) -> dict[str, Any]:
    """Create a stateless deterministic MIDI composition plan."""
    if brief is not None:
        if "brief" in arguments:
            raise ValueError("brief was supplied both positionally and by keyword")
        arguments["brief"] = brief
    return _build_plan(arguments)


def get_tools() -> list[Tool]:
    """Return the five offline composition/review/export MCP tool schemas."""

    brief_properties: dict[str, Any] = {
        "brief": {"type": "string", "minLength": 1, "maxLength": 8192},
        "style": {"type": "string"},
        "tempo_bpm": {"type": "number", "minimum": 40, "maximum": 220},
        "key": {"type": "string"},
        "scale": {"type": "string"},
        "meter": {"type": ["string", "object"]},
        "bars": {"type": "integer", "minimum": 1, "maximum": MAX_BARS},
        "duration_seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": MAX_SECONDS},
        "phrase_bars": {"type": "integer", "enum": [2, 4, 8, 16, 32]},
        "density": {"type": "number", "minimum": 0, "maximum": 1},
        "motion": {"type": "number", "minimum": 0, "maximum": 1},
        "seed": {"type": "integer", "minimum": 0, "maximum": 4_294_967_295},
        "negative_constraints": {"type": "array", "items": {"type": "string"}, "maxItems": 32},
        "sections": {"type": "array", "maxItems": 128},
        "intent": {"type": "object"},
        "locks": {"type": "array"},
        "source_policy": {"type": "object"},
    }
    return [
        Tool(
            name="grid_track_plan",
            inputSchema={"type": "object", "additionalProperties": False, "properties": brief_properties, "required": ["brief"]},
        ),
        Tool(
            name="grid_track_start",
            inputSchema={"type": "object", "additionalProperties": False, "properties": brief_properties, "required": ["brief"]},
        ),
        Tool(
            name="grid_track_revise",
            description="Apply a scoped role, section, phrase, or arrangement revision to the current reviewed score.",
            inputSchema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "session_id": {"type": "string"},
                    "revision": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                    "scope": {"type": "string", "enum": ["role", "section", "phrase", "arrangement"]},
                    "target": {"anyOf": [{"type": "string"}, {"type": "object"}]},
                    "changes": {"type": "object"},
                    "regenerate": {"type": "boolean"},
                },
                "required": ["session_id", "revision", "scope", "changes"],
            },
        ),
        Tool(
            name="grid_track_status",
            description="Read the current reviewed MIDI score, revision, and export authority without mutating Bitwig.",
            inputSchema={
                "type": "object",
                "additionalProperties": False,
                "properties": {"session_id": {"type": "string"}},
                "required": ["session_id"],
            },
        ),
        Tool(
            name="grid_track_export",
            description="Write a real type-1 Standard MIDI File and digest-bound manifest into a unique private directory.",
            inputSchema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "session_id": {"type": "string"},
                    "revision": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                    "output_dir": {"type": "string"},
                },
                "required": ["session_id", "revision"],
            },
        ),
    ]


TOOL_NAMES = frozenset(tool.name for tool in get_tools())


def execute(controller: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute one composition tool and return a JSON-serializable dictionary."""

    if not isinstance(arguments, dict):
        raise ValueError("tool arguments must be an object")
    if name == "grid_track_plan":
        return grid_track_plan(**arguments)
    manager = get_grid_composition_manager(controller)
    if name == "grid_track_start":
        return manager.start(controller, **arguments)
    if name == "grid_track_revise":
        return manager.revise(controller, **arguments)
    if name == "grid_track_status":
        return manager.status(controller, **arguments)
    if name == "grid_track_export":
        return manager.export(controller, **arguments)
    raise ValueError(f"unknown composition tool: {name}")


__all__ = [
    "PPQ",
    "SUPPORTED_STYLES",
    "TOOL_NAMES",
    "GridCompositionManager",
    "execute",
    "get_grid_composition_manager",
    "get_tools",
    "grid_track_plan",
]
