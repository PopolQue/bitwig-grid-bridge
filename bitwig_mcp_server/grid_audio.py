"""Bounded offline audio measurements for the Grid bridge.

This module intentionally deals only with regular local files.  It never opens a
recorder, talks to a device, or asks the host for audio.  ``ffprobe`` validates
the stream and ``ffmpeg`` decodes it to little-endian float samples; all
measurements are made from those decoded samples rather than from container
metadata alone.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import select
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from array import array
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from typing import Any

from mcp.types import Tool

# These are deliberately conservative hard limits.  A caller may request a
# lower limit, but may not turn an analysis call into an unbounded decoder.
MAX_DURATION_SECONDS = 1_800.0
MAX_INPUT_SIZE_BYTES = 512 * 1024 * 1024
MAX_CHANNELS = 2
MAX_SAMPLE_RATE = 384_000
MAX_DECODED_BYTES = 512 * 1024 * 1024
MAX_ENVELOPE_POINTS = 4_096
SILENCE_THRESHOLD = 1.0e-8
LOW_BAND_CUTOFF_HZ = 120.0
FFPROBE_TIMEOUT_SECONDS = 30.0
COMMAND_TIMEOUT_SECONDS = 300.0
STREAM_OUTPUT_LIMIT = 64 * 1024
ERROR_OUTPUT_LIMIT = 16 * 1024
DECODE_CHUNK_BYTES = 256 * 1024

TOOL_NAMES = frozenset({"grid_audio_analyze", "grid_audio_compare"})


class AudioAnalysisError(ValueError):
    """Raised when a file cannot be safely probed, decoded, or measured."""


@dataclass(frozen=True)
class _Limits:
    max_duration_seconds: float
    max_size_bytes: int
    max_channels: int


@dataclass(frozen=True)
class _Probe:
    sample_rate: int
    channels: int
    duration_seconds: float | None
    nb_frames: int | None
    codec_name: str | None
    sample_format: str | None
    bits_per_raw_sample: int | None


@dataclass(frozen=True)
class _Snapshot:
    path: Path
    size_bytes: int
    sha256: str

@dataclass
class _StreamResult:
    returncode: int
    stdout: bytes
    stderr: bytes
    output_truncated: bool = False


@dataclass
class _Metrics:
    sample_rate: int
    channels: int
    clip_positive_threshold: float = 1.0
    clip_negative_threshold: float = -1.0

    def __post_init__(self) -> None:
        self.frames = 0
        self.finite_samples = 0
        self.non_finite_samples = 0
        self.clipped_samples = 0
        self.silent_samples = 0
        self.peak = 0.0
        self.sum_squares = 0.0
        self.channel_finite = [0 for _ in range(self.channels)]
        self.channel_peak = [0.0 for _ in range(self.channels)]
        self.channel_sum_squares = [0.0 for _ in range(self.channels)]
        self.channel_clipped = [0 for _ in range(self.channels)]
        self.channel_silent = [0 for _ in range(self.channels)]
        self._envelope_window_frames = max(1, int(round(self.sample_rate * 0.010)))
        self._envelope_values: list[float] = []
        self._envelope_frames = 0
        self._envelope_peak = 0.0
        self._tail: deque[tuple[float, int]] = deque()
        self._tail_sum_squares = 0.0
        self._tail_finite_samples = 0
        self._tail_max_frames = max(1, self.sample_rate)
        self._low_alpha = 1.0 - math.exp(
            -2.0 * math.pi * LOW_BAND_CUTOFF_HZ / float(self.sample_rate)
        )
        self._low_left = 0.0
        self._low_right = 0.0
        self._low_cross_sum = 0.0
        self._low_left_sum_squares = 0.0
        self._low_right_sum_squares = 0.0
        self._low_mid = 0.0
        self._low_side = 0.0
        self._low_mid_sum_squares = 0.0
        self._low_side_sum_squares = 0.0
        self._low_frames = 0

    def feed(self, raw: bytes) -> None:
        """Consume an interleaved little-endian float32 block."""
        values = array("f")
        values.frombytes(raw)
        if sys.byteorder != "little":
            values.byteswap()
        expected = len(raw) // 4
        if len(values) != expected:
            raise AudioAnalysisError("ffmpeg returned an invalid float sample block")
        if len(values) % self.channels:
            raise AudioAnalysisError("decoded audio ended on a partial frame")

        for offset in range(0, len(values), self.channels):
            frame_peak = 0.0
            frame_sum_squares = 0.0
            frame_finite = 0
            stereo_values: tuple[float, float] | None = None
            if self.channels == 2:
                left = float(values[offset])
                right = float(values[offset + 1])
                if math.isfinite(left) and math.isfinite(right):
                    stereo_values = (left, right)

            for channel in range(self.channels):
                value = float(values[offset + channel])
                if not math.isfinite(value):
                    self.non_finite_samples += 1
                    continue
                absolute = abs(value)
                square = value * value
                self.finite_samples += 1
                frame_finite += 1
                frame_peak = max(frame_peak, absolute)
                self.peak = max(self.peak, absolute)
                self.sum_squares += square
                self.channel_finite[channel] += 1
                self.channel_peak[channel] = max(
                    self.channel_peak[channel], absolute
                )
                self.channel_sum_squares[channel] += square
                if (
                    value >= self.clip_positive_threshold
                    or value <= self.clip_negative_threshold
                ):
                    self.clipped_samples += 1
                    self.channel_clipped[channel] += 1
                if absolute <= SILENCE_THRESHOLD:
                    self.silent_samples += 1
                    self.channel_silent[channel] += 1
                if absolute > frame_peak:
                    frame_peak = absolute
                frame_sum_squares += square

            self._envelope_peak = max(self._envelope_peak, frame_peak)
            self._envelope_frames += 1
            if self._envelope_frames >= self._envelope_window_frames:
                self._envelope_values.append(self._envelope_peak)
                self._envelope_frames = 0
                self._envelope_peak = 0.0

            self._tail.append((frame_sum_squares, frame_finite))
            self._tail_sum_squares += frame_sum_squares
            self._tail_finite_samples += frame_finite
            while len(self._tail) > self._tail_max_frames:
                old_sum, old_finite = self._tail.popleft()
                self._tail_sum_squares -= old_sum
                self._tail_finite_samples -= old_finite

            if stereo_values is not None:
                left, right = stereo_values
                self._low_left += self._low_alpha * (left - self._low_left)
                self._low_right += self._low_alpha * (right - self._low_right)
                self._low_cross_sum += self._low_left * self._low_right
                self._low_left_sum_squares += self._low_left * self._low_left
                self._low_right_sum_squares += self._low_right * self._low_right
                mid = (left + right) * 0.5
                side = (left - right) * 0.5
                self._low_mid += self._low_alpha * (mid - self._low_mid)
                self._low_side += self._low_alpha * (side - self._low_side)
                self._low_mid_sum_squares += self._low_mid * self._low_mid
                self._low_side_sum_squares += self._low_side * self._low_side
                self._low_frames += 1

            self.frames += 1

    def finish(self) -> dict[str, Any]:
        if self._envelope_frames:
            self._envelope_values.append(self._envelope_peak)

        envelope_values = _bound_envelope(self._envelope_values)
        rms = _safe_sqrt_ratio(self.sum_squares, self.finite_samples)
        crest = _safe_ratio(self.peak, rms)
        tail_rms = _safe_sqrt_ratio(
            self._tail_sum_squares, self._tail_finite_samples
        )
        is_silent = bool(self.finite_samples) and self.peak <= SILENCE_THRESHOLD

        channels: list[dict[str, Any]] = []
        for index in range(self.channels):
            channel_rms = _safe_sqrt_ratio(
                self.channel_sum_squares[index], self.channel_finite[index]
            )
            channels.append(
                {
                    "index": index,
                    "sample_count": self.channel_finite[index],
                    "peak": _json_float(self.channel_peak[index]),
                    "rms": _json_float(channel_rms),
                    "clipped_samples": self.channel_clipped[index],
                    "silent_samples": self.channel_silent[index],
                }
            )

        if self.channels == 2 and self._low_frames:
            mid_energy = _safe_ratio(
                self._low_mid_sum_squares, float(self._low_frames)
            )
            side_energy = _safe_ratio(
                self._low_side_sum_squares, float(self._low_frames)
            )
            left_energy = _safe_ratio(
                self._low_left_sum_squares, float(self._low_frames)
            )
            right_energy = _safe_ratio(
                self._low_right_sum_squares, float(self._low_frames)
            )
            cross_energy = _safe_ratio(
                self._low_cross_sum, float(self._low_frames)
            )
            phase_denominator = None
            if left_energy is not None and right_energy is not None:
                product = left_energy * right_energy
                if math.isfinite(product) and product > 0.0:
                    phase_denominator = math.sqrt(product)
            phase_coherence = _safe_ratio(cross_energy, phase_denominator)
            mid_side_balance = None
            if mid_energy is not None and side_energy is not None:
                balance_denominator = mid_energy + side_energy
                if balance_denominator > 0.0:
                    mid_side_balance = _safe_ratio(mid_energy - side_energy, balance_denominator)
            low_band: dict[str, Any] = {
                "available": True,
                "cutoff_hz": LOW_BAND_CUTOFF_HZ,
                "frames_measured": self._low_frames,
                "mid_rms": _json_float(_safe_sqrt_ratio(
                    self._low_mid_sum_squares, self._low_frames
                )),
                "side_rms": _json_float(_safe_sqrt_ratio(
                    self._low_side_sum_squares, self._low_frames
                )),
                "mid_energy": _json_float(mid_energy),
                "side_energy": _json_float(side_energy),
                "left_energy": _json_float(left_energy),
                "right_energy": _json_float(right_energy),
                "cross_energy": _json_float(cross_energy),
                "phase_coherence": _json_float(phase_coherence),
                "mid_side_balance": _json_float(mid_side_balance),
            }
        else:
            low_band = {
                "available": False,
                "cutoff_hz": LOW_BAND_CUTOFF_HZ,
                "frames_measured": 0,
                "mid_rms": None,
                "side_rms": None,
                "mid_energy": None,
                "side_energy": None,
                "left_energy": None,
                "right_energy": None,
                "cross_energy": None,
                "phase_coherence": None,
                "mid_side_balance": None,
            }

        return {
            "sample_count": self.frames,
            "total_samples": self.frames * self.channels,
            "peak": _json_float(self.peak if self.finite_samples else None),
            "rms": _json_float(rms),
            "crest_factor": _json_float(crest),
            "non_finite_samples": self.non_finite_samples,
            "clipped_samples": self.clipped_samples,
            "clipping": bool(self.clipped_samples),
            "silence_threshold": SILENCE_THRESHOLD,
            "silent_samples": self.silent_samples,
            "silent": is_silent,
            "tail_rms": _json_float(tail_rms),
            "envelope": {
                "window_ms": 10.0,
                "values": [_json_float(value) for value in envelope_values],
                "point_count": len(envelope_values),
                "limited": len(envelope_values) < len(self._envelope_values),
            },
            "low_band": low_band,
            "channel_metrics": channels,
        }


def get_tools() -> list[Tool]:
    """Return the offline audio-analysis MCP tools."""
    return [
        Tool(
            name="grid_audio_analyze",
            description=(
                "Probe, decode, and measure a bounded local mono/stereo audio file. "
                "This is technical evidence only; it does not capture audio or make "
                "a listening-quality judgment."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "minLength": 1},
                    "max_duration_seconds": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "maximum": MAX_DURATION_SECONDS,
                    },
                    "max_size_bytes": {
                        "type": "integer",
                        "exclusiveMinimum": 0,
                        "maximum": MAX_INPUT_SIZE_BYTES,
                    },
                    "max_channels": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_CHANNELS,
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        ),
        Tool(
            name="grid_audio_compare",
            description=(
                "Measure two bounded local audio files, report observed technical "
                "differences, and optionally render unique WAVs using attenuation-only "
                "whole-file RMS matching. This is not LUFS normalization or perceptual "
                "quality approval."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "first_path": {"type": "string", "minLength": 1},
                    "second_path": {"type": "string", "minLength": 1},
                    "output_dir": {"type": "string", "minLength": 1},
                    "max_duration_seconds": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "maximum": MAX_DURATION_SECONDS,
                    },
                    "max_size_bytes": {
                        "type": "integer",
                        "exclusiveMinimum": 0,
                        "maximum": MAX_INPUT_SIZE_BYTES,
                    },
                    "max_channels": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_CHANNELS,
                    },
                },
                "required": ["first_path", "second_path"],
                "additionalProperties": False,
            },
        ),
    ]


def execute(
    controller: Any, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Execute one audio tool.

    ``controller`` is accepted to keep the feature-module contract uniform, but
    audio analysis never uses the Bitwig controller or any host state.
    """
    del controller
    if not isinstance(arguments, dict):
        raise ValueError("arguments must be an object")
    if name == "grid_audio_analyze":
        path = arguments.get("path")
        if path is None:
            raise ValueError("path is required")
        return grid_audio_analyze(
            path,
            max_duration_seconds=_argument_or_default(
                arguments, "max_duration_seconds", MAX_DURATION_SECONDS
            ),
            max_size_bytes=_argument_or_default(
                arguments, "max_size_bytes", MAX_INPUT_SIZE_BYTES
            ),
            max_channels=_argument_or_default(
                arguments, "max_channels", MAX_CHANNELS
            ),
        )
    if name == "grid_audio_compare":
        first_path = arguments.get("first_path")
        second_path = arguments.get("second_path")
        if first_path is None or second_path is None:
            raise ValueError("first_path and second_path are required")
        return grid_audio_compare(
            first_path,
            second_path,
            output_dir=arguments.get("output_dir"),
            max_duration_seconds=_argument_or_default(
                arguments, "max_duration_seconds", MAX_DURATION_SECONDS
            ),
            max_size_bytes=_argument_or_default(
                arguments, "max_size_bytes", MAX_INPUT_SIZE_BYTES
            ),
            max_channels=_argument_or_default(
                arguments, "max_channels", MAX_CHANNELS
            ),
        )
    raise ValueError(f"Unknown audio tool: {name}")


def grid_audio_analyze(
    path: str | os.PathLike[str],
    *,
    max_duration_seconds: float = MAX_DURATION_SECONDS,
    max_size_bytes: int = MAX_INPUT_SIZE_BYTES,
    max_channels: int = MAX_CHANNELS,
) -> dict[str, Any]:
    """Analyze decoded samples from one bounded regular local audio file."""
    limits = _validate_limits(
        max_duration_seconds, max_size_bytes, max_channels
    )
    source = _regular_file(path, "audio path")
    snapshot = _snapshot_source(source, limits.max_size_bytes)
    try:
        return _analyze_snapshot(source, snapshot, limits)
    finally:
        _remove_snapshot(snapshot)


def _analyze_snapshot(
    source: Path, snapshot: _Snapshot, limits: _Limits
) -> dict[str, Any]:
    _check_riff_integrity(snapshot.path)
    probe = _probe(snapshot.path, limits)
    metrics = _decode(snapshot.path, probe, limits)
    if metrics.frames <= 0:
        raise AudioAnalysisError("decoded audio contains no samples")
    duration = metrics.frames / float(probe.sample_rate)
    if duration > limits.max_duration_seconds + 1.0 / float(probe.sample_rate):
        raise AudioAnalysisError(
            f"decoded audio exceeds max_duration_seconds ({duration:.6f} > "
            f"{limits.max_duration_seconds:.6f})"
        )
    _check_probe_duration(probe, metrics.frames)

    measured = metrics.finish()
    technical_pass = (
        measured["non_finite_samples"] == 0
        and measured["clipped_samples"] == 0
        and not measured["silent"]
    )
    measured.update(
        {
            "finite_samples": metrics.finite_samples,
            "sample_rate": probe.sample_rate,
            "channels": probe.channels,
            "duration_seconds": _json_float(duration),
            "technical_pass": technical_pass,
            "technical_pass_scope": (
                "finite, non-silent, unclipped decoded samples only"
            ),
            "clipping_evidence_scope": (
                "decoded full-scale rail hits only; this is technical evidence "
                "and does not prove audible distortion"
            ),
            "probe_duration_seconds": _json_float(probe.duration_seconds),
        }
    )
    return {
        "ok": True,
        "path": str(source),
        "file_size_bytes": snapshot.size_bytes,
        "sha256": snapshot.sha256,
        **measured,
    }


def grid_audio_compare(
    first_path: str | os.PathLike[str],
    second_path: str | os.PathLike[str],
    *,
    output_dir: str | os.PathLike[str] | None = None,
    max_duration_seconds: float = MAX_DURATION_SECONDS,
    max_size_bytes: int = MAX_INPUT_SIZE_BYTES,
    max_channels: int = MAX_CHANNELS,
) -> dict[str, Any]:
    """Compare two files and optionally render attenuation-only RMS matches."""
    limits = _validate_limits(
        max_duration_seconds, max_size_bytes, max_channels
    )
    output = _prepare_output_dir(output_dir) if output_dir is not None else None
    first_source = _regular_file(first_path, "first audio path")
    second_source = _regular_file(second_path, "second audio path")
    first_snapshot = _snapshot_source(first_source, limits.max_size_bytes)
    second_snapshot: _Snapshot | None = None
    try:
        second_snapshot = _snapshot_source(second_source, limits.max_size_bytes)
        first = _analyze_snapshot(first_source, first_snapshot, limits)
        second = _analyze_snapshot(second_source, second_snapshot, limits)

        first_rms = _number_or_none(first.get("rms"))
        second_rms = _number_or_none(second.get("rms"))
        matching = _rms_match(first_rms, second_rms)
        differences = _differences(first, second)
        artifacts: list[dict[str, Any]] = []
        if output is not None and matching["possible"]:
            created: list[Path] = []
            try:
                for label, source_snapshot, gain in (
                    ("first", first_snapshot, matching["first_gain"]),
                    ("second", second_snapshot, matching["second_gain"]),
                ):
                    destination = _render_match(
                        source_snapshot.path,
                        output,
                        label,
                        float(gain),
                        limits,
                    )
                    created.append(destination)
                    verified = grid_audio_analyze(
                        destination,
                        max_duration_seconds=limits.max_duration_seconds,
                        max_size_bytes=limits.max_size_bytes,
                        max_channels=limits.max_channels,
                    )
                    target_rms = _number_or_none(matching["target_rms"])
                    verified_rms = _number_or_none(verified.get("rms"))
                    tolerance = (
                        max(1.0e-6, target_rms * 0.005)
                        if target_rms is not None
                        else None
                    )
                    if (
                        target_rms is None
                        or verified_rms is None
                        or tolerance is None
                        or abs(verified_rms - target_rms) > tolerance
                    ):
                        raise AudioAnalysisError(
                            f"{label} RMS render did not reach the measured "
                            f"target ({verified_rms!r} vs {target_rms!r})"
                        )
                    artifacts.append(
                        {
                            "label": label,
                            "path": str(destination),
                            "sha256": verified["sha256"],
                            "gain": float(gain),
                            "gain_db": _db_gain(float(gain)),
                            "rms": verified_rms,
                            "target_rms": target_rms,
                            "rms_error": verified_rms - target_rms,
                            "verified": True,
                        }
                    )
            except Exception:
                for destination in created:
                    try:
                        destination.unlink()
                    except OSError:
                        pass
                raise

        matching["artifacts_written"] = bool(artifacts)
        return {
            "ok": True,
            "first": first,
            "second": second,
            "same_digest": first["sha256"] == second["sha256"],
            "differences": differences,
            "rms_match": matching,
            "artifacts": artifacts,
            **({"output_dir": str(output)} if output is not None else {}),
        }
    finally:
        _remove_snapshot(first_snapshot)
        if second_snapshot is not None:
            _remove_snapshot(second_snapshot)


def _argument_or_default(
    arguments: dict[str, Any], key: str, default: Any
) -> Any:
    value = arguments.get(key, default)
    return default if value is None else value


def _validate_limits(
    max_duration_seconds: Any, max_size_bytes: Any, max_channels: Any
) -> _Limits:
    if (
        isinstance(max_duration_seconds, bool)
        or not isinstance(max_duration_seconds, (int, float))
        or not math.isfinite(float(max_duration_seconds))
        or float(max_duration_seconds) <= 0.0
        or float(max_duration_seconds) > MAX_DURATION_SECONDS
    ):
        raise ValueError(
            f"max_duration_seconds must be finite and between 0 and "
            f"{MAX_DURATION_SECONDS}"
        )
    if (
        isinstance(max_size_bytes, bool)
        or not isinstance(max_size_bytes, int)
        or max_size_bytes <= 0
        or max_size_bytes > MAX_INPUT_SIZE_BYTES
    ):
        raise ValueError(
            f"max_size_bytes must be an integer between 1 and "
            f"{MAX_INPUT_SIZE_BYTES}"
        )
    if (
        isinstance(max_channels, bool)
        or not isinstance(max_channels, int)
        or max_channels < 1
        or max_channels > MAX_CHANNELS
    ):
        raise ValueError(
            f"max_channels must be an integer between 1 and {MAX_CHANNELS}"
        )
    return _Limits(
        float(max_duration_seconds), max_size_bytes, max_channels
    )


def _regular_file(path: str | os.PathLike[str], label: str) -> Path:
    if isinstance(path, bytes) or not isinstance(path, (str, os.PathLike)):
        raise ValueError(f"{label} must be a path string")
    try:
        raw_path = os.fspath(path)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a path string") from exc
    if isinstance(raw_path, bytes):
        raise ValueError(f"{label} must be a text path")
    if not raw_path or "\x00" in raw_path:
        raise ValueError(f"{label} must be a non-empty path without NUL bytes")
    candidate = Path(raw_path)
    try:
        info = candidate.stat()
    except OSError as exc:
        raise ValueError(f"{label} is not readable: {exc.strerror or exc}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{label} must name a regular file")
    return candidate.resolve()


def _prepare_output_dir(path: str | os.PathLike[str]) -> Path:
    output = _regular_output_path(path)
    try:
        output.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(
            f"output_dir could not be created: {exc.strerror or exc}"
        ) from exc
    try:
        if not stat.S_ISDIR(output.stat().st_mode):
            raise ValueError("output_dir must name a directory")
    except OSError as exc:
        raise ValueError(f"output_dir is not usable: {exc.strerror or exc}") from exc
    return output


def _regular_output_path(path: str | os.PathLike[str]) -> Path:
    if isinstance(path, bytes) or not isinstance(path, (str, os.PathLike)):
        raise ValueError("output_dir must be a path string")
    try:
        raw_path = os.fspath(path)
    except (TypeError, ValueError) as exc:
        raise ValueError("output_dir must be a path string") from exc
    if isinstance(raw_path, bytes) or not raw_path or "\x00" in raw_path:
        raise ValueError("output_dir must be a non-empty path without NUL bytes")
    return Path(raw_path).resolve()


def _snapshot_source(source: Path, max_size_bytes: int) -> _Snapshot:
    digest = hashlib.sha256()
    snapshot_path: Path | None = None
    destination: Any = None
    success = False
    try:
        with source.open("rb") as handle:
            source_info = os.fstat(handle.fileno())
            if not stat.S_ISREG(source_info.st_mode):
                raise ValueError("audio path must name a regular file")
            expected_size = int(source_info.st_size)
            if expected_size > max_size_bytes:
                raise AudioAnalysisError(
                    f"audio file exceeds max_size_bytes ({expected_size} > "
                    f"{max_size_bytes})"
                )
            destination = tempfile.NamedTemporaryFile(
                mode="wb",
                prefix="grid-audio-snapshot-",
                suffix=source.suffix,
                delete=False,
            )
            snapshot_path = Path(destination.name)
            copied_size = 0
            while True:
                block = handle.read(1024 * 1024)
                if not block:
                    break
                copied_size += len(block)
                if copied_size > max_size_bytes:
                    raise AudioAnalysisError(
                        "audio file exceeds max_size_bytes while being copied"
                    )
                destination.write(block)
                digest.update(block)
            destination.flush()
            os.fsync(destination.fileno())
            final_size = int(os.fstat(handle.fileno()).st_size)
        destination.close()
        destination = None
        if copied_size != expected_size or final_size != copied_size:
            raise AudioAnalysisError("audio file changed while it was being copied")
        success = True
        return _Snapshot(snapshot_path, copied_size, digest.hexdigest())
    except (OSError, ValueError) as exc:
        if isinstance(exc, AudioAnalysisError):
            raise
        raise AudioAnalysisError(f"could not snapshot audio file: {exc}") from exc
    finally:
        if destination is not None:
            try:
                destination.close()
            except OSError:
                pass
        if not success and snapshot_path is not None:
            try:
                snapshot_path.unlink()
            except OSError:
                pass


def _remove_snapshot(snapshot: _Snapshot) -> None:
    try:
        snapshot.path.unlink()
    except OSError:
        pass


def _check_riff_integrity(path: Path) -> None:
    try:
        file_size = int(path.stat().st_size)
        with path.open("rb") as handle:
            header = handle.read(12)
            if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
                return
            declared_size = struct.unpack("<I", header[4:8])[0]
            if declared_size == 0xFFFFFFFF:
                return
            declared_end = 8 + declared_size
            if declared_end > file_size:
                raise AudioAnalysisError(
                    "audio file has truncated RIFF container data"
                )
            if declared_end < file_size:
                raise AudioAnalysisError(
                    "audio file has inconsistent RIFF container size"
                )
            cursor = 12
            scan_end = min(file_size, declared_end)
            while cursor + 8 <= scan_end:
                handle.seek(cursor)
                chunk_header = handle.read(8)
                if len(chunk_header) != 8:
                    raise AudioAnalysisError(
                        "audio file has truncated RIFF chunk header"
                    )
                chunk_size = struct.unpack("<I", chunk_header[4:8])[0]
                payload_end = cursor + 8 + chunk_size
                if payload_end > file_size or payload_end > declared_end:
                    raise AudioAnalysisError(
                        "audio file has truncated RIFF chunk data"
                    )
                cursor = payload_end + (chunk_size & 1)
            if cursor != declared_end:
                raise AudioAnalysisError(
                    "audio file has truncated RIFF chunk header"
                )
    except OSError as exc:
        raise AudioAnalysisError(f"could not inspect RIFF container: {exc}") from exc


def _pcm_bit_depth(sample_format: str | None, codec_name: str | None) -> int | None:
    # The codec name carries the meaningful depth for packed PCM such as
    # pcm_s24le, whose ffprobe sample_fmt is often the wider s32 container.
    if isinstance(codec_name, str):
        for prefix in ("pcm_s", "pcm_u"):
            if not codec_name.startswith(prefix):
                continue
            digits = []
            for character in codec_name[len(prefix):]:
                if not character.isdigit():
                    break
                digits.append(character)
            if digits:
                bits = int("".join(digits))
                if 1 <= bits <= 32:
                    return bits
    if isinstance(sample_format, str) and len(sample_format) > 1:
        if sample_format[0] in {"s", "u"}:
            digits = []
            for character in sample_format[1:]:
                if not character.isdigit():
                    break
                digits.append(character)
            if digits:
                bits = int("".join(digits))
                if 1 <= bits <= 32:
                    return bits
    return None


def _clip_thresholds(probe: _Probe) -> tuple[float, float]:
    codec_name = probe.codec_name
    sample_format = probe.sample_format
    if not isinstance(codec_name, str) or not codec_name.startswith("pcm_"):
        return 1.0, -1.0
    if (
        sample_format in {"flt", "fltp", "dbl", "dblp"}
        or codec_name.startswith(("pcm_f32", "pcm_f64"))
    ):
        return 1.0, -1.0
    bits = probe.bits_per_raw_sample
    if bits is None:
        bits = _pcm_bit_depth(sample_format, codec_name)
    if bits is None or bits < 1 or bits > 32:
        return 1.0, -1.0
    positive_rail = float((1 << (bits - 1)) - 1) / float(1 << (bits - 1))
    return positive_rail, -1.0


def _probe(path: Path, limits: _Limits) -> _Probe:
    executable = shutil.which("ffprobe") or "ffprobe"
    args = [
        executable,
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=codec_name,sample_fmt,bits_per_raw_sample,channels,"
        "sample_rate,duration,nb_frames:format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        completed = _run_capture(args, FFPROBE_TIMEOUT_SECONDS, STREAM_OUTPUT_LIMIT)
    except FileNotFoundError as exc:
        raise ValueError("ffprobe is required but was not found on PATH") from exc
    if completed.returncode != 0:
        detail = _error_detail(completed.stderr)
        raise AudioAnalysisError(
            f"ffprobe rejected the audio file{': ' + detail if detail else ''}"
        )
    if completed.output_truncated:
        raise AudioAnalysisError("ffprobe output exceeded the bounded limit")
    try:
        payload = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AudioAnalysisError("ffprobe returned invalid metadata") from exc
    streams = payload.get("streams")
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], dict):
        raise AudioAnalysisError("audio file contains no audio stream")
    stream = streams[0]
    sample_rate = _parse_positive_int(stream.get("sample_rate"))
    channels = _parse_positive_int(stream.get("channels"))
    if sample_rate is None or channels is None:
        raise AudioAnalysisError("ffprobe did not report a valid sample rate/channels")
    if sample_rate > MAX_SAMPLE_RATE:
        raise AudioAnalysisError(
            f"sample rate exceeds supported bound ({sample_rate} > {MAX_SAMPLE_RATE})"
        )
    if channels > limits.max_channels:
        raise AudioAnalysisError(
            f"audio has too many channels ({channels} > {limits.max_channels})"
        )
    duration = _parse_nonnegative_float(stream.get("duration"))
    if duration is None:
        format_data = payload.get("format")
        if isinstance(format_data, dict):
            duration = _parse_nonnegative_float(format_data.get("duration"))
    if duration is not None and duration > limits.max_duration_seconds + 1.0 / float(
        sample_rate
    ):
        raise AudioAnalysisError(
            f"audio exceeds max_duration_seconds ({duration:.6f} > "
            f"{limits.max_duration_seconds:.6f})"
        )
    nb_frames = _parse_positive_int(stream.get("nb_frames"))
    if duration is not None:
        estimated_bytes = duration * sample_rate * channels * 4.0
        if estimated_bytes > MAX_DECODED_BYTES:
            raise AudioAnalysisError("decoded audio exceeds the bounded resource limit")
    codec_name = stream.get("codec_name")
    if not isinstance(codec_name, str) or not codec_name:
        codec_name = None
    sample_format = stream.get("sample_fmt")
    if not isinstance(sample_format, str) or not sample_format:
        sample_format = None
    bits_per_raw_sample = _parse_positive_int(stream.get("bits_per_raw_sample"))
    return _Probe(
        sample_rate,
        channels,
        duration,
        nb_frames,
        codec_name,
        sample_format,
        bits_per_raw_sample,
    )


def _decode(path: Path, probe: _Probe, limits: _Limits) -> _Metrics:
    executable = shutil.which("ffmpeg") or "ffmpeg"
    args = [
        executable,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-f",
        "f32le",
        "-acodec",
        "pcm_f32le",
        "-",
    ]
    try:
        process = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            close_fds=True,
        )
    except FileNotFoundError as exc:
        raise ValueError("ffmpeg is required but was not found on PATH") from exc
    if process.stdout is None or process.stderr is None:
        process.kill()
        raise AudioAnalysisError("ffmpeg did not provide decode streams")

    stderr_buffer = bytearray()
    stderr_thread = Thread(
        target=_drain_limited,
        args=(process.stderr, stderr_buffer, ERROR_OUTPUT_LIMIT),
        daemon=True,
    )
    stderr_thread.start()
    clip_positive_threshold, clip_negative_threshold = _clip_thresholds(probe)
    metrics = _Metrics(
        probe.sample_rate,
        probe.channels,
        clip_positive_threshold,
        clip_negative_threshold,
    )
    frame_bytes = probe.channels * 4
    pending = b""
    decoded_bytes = 0
    timeout = min(
        COMMAND_TIMEOUT_SECONDS,
        max(30.0, limits.max_duration_seconds * 4.0 + 30.0),
    )
    deadline = time.monotonic() + timeout
    timed_out = False
    limit_error: str | None = None
    try:
        fd = process.stdout.fileno()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                timed_out = True
                _terminate(process)
                break
            readable, _, _ = select.select([fd], [], [], min(0.5, remaining))
            if not readable:
                if process.poll() is not None:
                    # One more select/read cycle observes EOF and any buffered
                    # bytes without loading an unbounded stdout stream.
                    continue
                continue
            block = os.read(fd, DECODE_CHUNK_BYTES)
            if not block:
                break
            decoded_bytes += len(block)
            if decoded_bytes > MAX_DECODED_BYTES:
                limit_error = "decoded audio exceeds the bounded resource limit"
                _terminate(process)
                break
            data = pending + block
            complete_length = len(data) - (len(data) % frame_bytes)
            if complete_length:
                metrics.feed(data[:complete_length])
                pending = data[complete_length:]
                if metrics.frames > int(
                    math.floor(limits.max_duration_seconds * probe.sample_rate + 1.0e-9)
                ):
                    limit_error = (
                        "decoded audio exceeds max_duration_seconds "
                        f"({limits.max_duration_seconds:.6f})"
                    )
                    _terminate(process)
                    break
            else:
                pending = data
    except (OSError, ValueError, select.error) as exc:
        _terminate(process)
        raise AudioAnalysisError(f"ffmpeg decode failed: {exc}") from exc
    finally:
        try:
            process.stdout.close()
        except OSError:
            pass

    if timed_out:
        _terminate(process)
        stderr_thread.join(timeout=1.0)
        raise AudioAnalysisError("ffmpeg decode exceeded the bounded time limit")
    try:
        returncode = process.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        _terminate(process)
        returncode = process.returncode if process.returncode is not None else -1
    stderr_thread.join(timeout=1.0)
    if limit_error is not None:
        raise AudioAnalysisError(limit_error)
    if pending:
        raise AudioAnalysisError("ffmpeg returned a truncated sample frame")
    if returncode != 0:
        detail = _error_detail(bytes(stderr_buffer))
        raise AudioAnalysisError(
            f"ffmpeg could not decode the audio file{': ' + detail if detail else ''}"
        )
    warning_text = bytes(stderr_buffer).lower()
    if any(marker in warning_text for marker in (b"truncat", b"corrupt", b"invalid")):
        raise AudioAnalysisError(
            "ffmpeg reported a truncated or malformed audio stream"
        )
    return metrics


def _render_match(
    source: Path,
    output_dir: Path,
    label: str,
    gain: float,
    limits: _Limits,
) -> Path:
    if not math.isfinite(gain) or gain < 0.0 or gain > 1.0 + 1.0e-12:
        raise AudioAnalysisError("RMS match gain is not attenuation-only")
    executable = shutil.which("ffmpeg") or "ffmpeg"
    # Reserve a unique path before invoking ffmpeg.  The name is intentionally
    # opaque so a caller cannot cause an overwrite through a path fragment.
    for _ in range(8):
        destination = output_dir / (
            f"grid-audio-rms-match-{label}-{uuid.uuid4().hex}.wav"
        )
        try:
            fd = os.open(
                destination,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
            os.close(fd)
            break
        except FileExistsError:
            continue
        except OSError as exc:
            raise AudioAnalysisError(
                f"could not reserve matched WAV output: {exc}"
            ) from exc
    else:
        raise AudioAnalysisError("could not allocate a unique matched WAV name")

    args = [
        executable,
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-af",
        f"volume={gain:.17g}",
        "-c:a",
        "pcm_f32le",
        "-f",
        "wav",
        str(destination),
    ]
    try:
        completed = _run_capture(
            args,
            min(COMMAND_TIMEOUT_SECONDS, max(30.0, limits.max_duration_seconds * 4.0 + 30.0)),
            ERROR_OUTPUT_LIMIT,
        )
        if completed.returncode != 0:
            detail = _error_detail(completed.stderr)
            raise AudioAnalysisError(
                f"ffmpeg could not render matched WAV{': ' + detail if detail else ''}"
            )
        info = destination.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 44:
            raise AudioAnalysisError("ffmpeg rendered an invalid matched WAV")
        return destination
    except AudioAnalysisError:
        try:
            destination.unlink()
        except OSError:
            pass
        raise
    except (OSError, subprocess.SubprocessError) as exc:
        try:
            destination.unlink()
        except OSError:
            pass
        raise AudioAnalysisError(f"matched WAV render failed: {exc}") from exc


def _run_capture(
    args: list[str], timeout: float, output_limit: int
) -> _StreamResult:
    process = subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        close_fds=True,
    )
    if process.stdout is None or process.stderr is None:
        process.kill()
        raise AudioAnalysisError("subprocess did not provide output streams")
    stdout_buffer = bytearray()
    stderr_buffer = bytearray()
    stdout_thread = Thread(
        target=_drain_limited,
        args=(process.stdout, stdout_buffer, output_limit),
        daemon=True,
    )
    stderr_thread = Thread(
        target=_drain_limited,
        args=(process.stderr, stderr_buffer, ERROR_OUTPUT_LIMIT),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _terminate(process)
        stdout_thread.join(timeout=1.0)
        stderr_thread.join(timeout=1.0)
        raise AudioAnalysisError("subprocess exceeded the bounded time limit") from exc
    stdout_thread.join(timeout=1.0)
    stderr_thread.join(timeout=1.0)
    return _StreamResult(
        process.returncode if process.returncode is not None else -1,
        bytes(stdout_buffer),
        bytes(stderr_buffer),
        len(stdout_buffer) >= output_limit,
    )


def _drain_limited(stream: Any, buffer: bytearray, limit: int) -> None:
    try:
        while True:
            block = stream.read(4096)
            if not block:
                return
            if len(buffer) < limit:
                buffer.extend(block[: limit - len(buffer)])
    except (OSError, ValueError):
        return


def _terminate(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        try:
            process.kill()
            process.wait(timeout=2.0)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _error_detail(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").strip()[:ERROR_OUTPUT_LIMIT]


def _parse_positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer() and value > 0:
        return int(value)
    if isinstance(value, str):
        try:
            parsed = int(value)
        except ValueError:
            if "/" in value:
                numerator, denominator = value.split("/", 1)
                try:
                    parsed_float = float(numerator) / float(denominator)
                except (ValueError, ZeroDivisionError):
                    return None
                return int(parsed_float) if parsed_float > 0 and parsed_float.is_integer() else None
            return None
        return parsed if parsed > 0 else None
    return None


def _parse_nonnegative_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0.0 else None


def _duration_tolerance(expected: float, sample_rate: int) -> float:
    return max(0.05, 2.0 / float(sample_rate), expected * 0.01)


def _check_probe_duration(probe: _Probe, actual_frames: int) -> None:
    actual = actual_frames / float(probe.sample_rate)
    if (
        probe.nb_frames is not None
        and probe.codec_name is not None
        and probe.codec_name.startswith("pcm_")
    ):
        frame_tolerance = max(1, int(round(probe.nb_frames * 0.001)))
        if abs(probe.nb_frames - actual_frames) > frame_tolerance:
            raise AudioAnalysisError(
                "decoded sample count does not match the probed PCM frame count; "
                "the file may be truncated or malformed"
            )
    expected = probe.duration_seconds
    if expected is None or expected <= 0.0:
        return
    tolerance = _duration_tolerance(expected, probe.sample_rate)
    if abs(expected - actual) > tolerance:
        raise AudioAnalysisError(
            "decoded duration does not match the probed duration; the file may "
            "be truncated or malformed"
        )


def _safe_sqrt_ratio(numerator: float, denominator: int | float) -> float | None:
    if not denominator or not math.isfinite(float(numerator)) or numerator < 0.0:
        return None
    ratio = numerator / float(denominator)
    if not math.isfinite(ratio) or ratio < 0.0:
        return None
    value = math.sqrt(ratio)
    return value if math.isfinite(value) else None


def _safe_ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator == 0.0:
        return None
    try:
        value = float(numerator) / float(denominator)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _json_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        converted = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return converted if math.isfinite(converted) else None


def _number_or_none(value: Any) -> float | None:
    return _json_float(value)


def _bound_envelope(values: list[float]) -> list[float]:
    if len(values) <= MAX_ENVELOPE_POINTS:
        return values
    group_size = math.ceil(len(values) / MAX_ENVELOPE_POINTS)
    return [
        max(values[index : index + group_size])
        for index in range(0, len(values), group_size)
    ][:MAX_ENVELOPE_POINTS]


def _db_gain(gain: float) -> float | None:
    if gain <= 0.0:
        return None
    value = 20.0 * math.log10(gain)
    return value if math.isfinite(value) else None


def _rms_match(first_rms: float | None, second_rms: float | None) -> dict[str, Any]:
    if (
        first_rms is None
        or second_rms is None
        or first_rms <= 0.0
        or second_rms <= 0.0
    ):
        return {
            "method": "whole_file_rms_attenuation",
            "possible": False,
            "reason": "both files need finite, non-zero whole-file RMS",
            "attenuation_only": True,
            "first_gain": 1.0,
            "second_gain": 1.0,
            "first_gain_db": 0.0,
            "second_gain_db": 0.0,
            "target_rms": None,
        }
    target = min(first_rms, second_rms)
    first_gain = min(1.0, target / first_rms)
    second_gain = min(1.0, target / second_rms)
    return {
        "method": "whole_file_rms_attenuation",
        "possible": True,
        "reason": None,
        "attenuation_only": first_gain <= 1.0 and second_gain <= 1.0,
        "first_gain": first_gain,
        "second_gain": second_gain,
        "first_gain_db": _db_gain(first_gain),
        "second_gain_db": _db_gain(second_gain),
        "target_rms": target,
    }


def _differences(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    def delta(key: str) -> float | None:
        left = _number_or_none(first.get(key))
        right = _number_or_none(second.get(key))
        if left is None or right is None:
            return None
        return right - left

    first_rms = _number_or_none(first.get("rms"))
    second_rms = _number_or_none(second.get("rms"))
    return {
        "file_size_bytes": delta("file_size_bytes"),
        "duration_seconds": delta("duration_seconds"),
        "sample_count": delta("sample_count"),
        "total_samples": delta("total_samples"),
        "sample_rate": {
            "first": first.get("sample_rate"),
            "second": second.get("sample_rate"),
            "equal": first.get("sample_rate") == second.get("sample_rate"),
        },
        "channels": {
            "first": first.get("channels"),
            "second": second.get("channels"),
            "equal": first.get("channels") == second.get("channels"),
        },
        "peak": delta("peak"),
        "rms": delta("rms"),
        "rms_ratio": (
            _safe_ratio(second_rms, first_rms)
            if first_rms is not None
            and second_rms is not None
            and first_rms > 0.0
            else None
        ),
        "crest_factor": delta("crest_factor"),
        "tail_rms": delta("tail_rms"),
        "clipped_samples": delta("clipped_samples"),
        "non_finite_samples": delta("non_finite_samples"),
        "silent_samples": delta("silent_samples"),
        "silent": {
            "first": first.get("silent"),
            "second": second.get("silent"),
            "equal": first.get("silent") == second.get("silent"),
        },
        "technical_pass": {
            "first": first.get("technical_pass"),
            "second": second.get("technical_pass"),
            "equal": first.get("technical_pass") == second.get("technical_pass"),
        },
    }


__all__ = [
    "AudioAnalysisError",
    "TOOL_NAMES",
    "get_tools",
    "execute",
    "grid_audio_analyze",
    "grid_audio_compare",
]
