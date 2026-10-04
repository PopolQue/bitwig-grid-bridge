"""Behavioral tests for bounded offline Grid audio measurements."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import struct
import wave
from pathlib import Path

import pytest

from bitwig_mcp_server.grid_audio import (
    grid_audio_analyze,
    grid_audio_compare,
)


pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="grid audio tests require installed ffmpeg and ffprobe",
)


def _pcm16(value: float) -> int:
    scaled = round(max(-1.0, min(1.0, value)) * 32768.0)
    return max(-32768, min(32767, scaled))


def _write_wav(
    path: Path,
    frames: list[tuple[float, ...]],
    *,
    sample_rate: int = 1_000,
) -> None:
    if not frames:
        raise ValueError("fixture needs at least one frame")
    channels = len(frames[0])
    assert channels in {1, 2}
    assert all(len(frame) == channels for frame in frames)
    payload = bytearray()
    for frame in frames:
        for value in frame:
            payload.extend(struct.pack("<h", _pcm16(value)))
    with wave.open(str(path), "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(payload)


def test_analyze_reports_exact_digest_duration_and_silence(tmp_path: Path):
    source = tmp_path / "silence.wav"
    _write_wav(source, [(0.0,)] * 25, sample_rate=1_000)

    result = grid_audio_analyze(source)

    expected_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert result["ok"] is True
    assert result["sha256"] == expected_digest
    assert result["sample_count"] == 25
    assert result["total_samples"] == 25
    assert result["sample_rate"] == 1_000
    assert result["channels"] == 1
    assert result["duration_seconds"] == pytest.approx(0.025)
    assert result["peak"] == 0.0
    assert result["rms"] == 0.0
    assert result["crest_factor"] is None
    assert result["silent"] is True
    assert result["technical_pass"] is False
    assert result["low_band"]["available"] is False
    json.dumps(result, allow_nan=False)


def test_analyze_measures_numeric_peak_rms_crest_and_envelope(tmp_path: Path):
    source = tmp_path / "numeric.wav"
    # PCM16 quantization is deterministic; use values whose expected decoded
    # values are easy to express and compare with a small tolerance.
    values = [(0.5,), (-0.5,), (0.25,), (-0.25,)]
    _write_wav(source, values, sample_rate=1_000)

    result = grid_audio_analyze(source)

    decoded = [_pcm16(value[0]) / 32768.0 for value in values]
    expected_rms = math.sqrt(sum(value * value for value in decoded) / len(decoded))
    assert result["peak"] == pytest.approx(max(abs(value) for value in decoded))
    assert result["rms"] == pytest.approx(expected_rms)
    assert result["crest_factor"] == pytest.approx(result["peak"] / expected_rms)
    assert result["envelope"]["window_ms"] == 10.0
    assert result["envelope"]["values"]
    assert result["envelope"]["point_count"] <= 4_096
    assert result["technical_pass"] is True


def test_analyze_reports_stereo_low_band_and_channel_evidence(tmp_path: Path):
    source = tmp_path / "stereo.wav"
    frames = [(0.75, -0.25), (0.5, -0.5), (0.25, -0.75)] * 100
    _write_wav(source, frames, sample_rate=1_000)

    result = grid_audio_analyze(source)

    assert result["channels"] == 2
    assert result["sample_count"] == len(frames)
    assert result["total_samples"] == len(frames) * 2
    assert len(result["channel_metrics"]) == 2
    assert result["channel_metrics"][0]["peak"] > 0.7
    assert result["channel_metrics"][1]["peak"] > 0.7
    low_band = result["low_band"]
    assert low_band["available"] is True
    assert low_band["frames_measured"] == len(frames)
    assert low_band["mid_rms"] is not None
    assert low_band["side_rms"] is not None
    assert -1.0 <= low_band["phase_coherence"] <= 1.0


def test_analyze_counts_clipping_and_rejects_bounds(tmp_path: Path):
    source = tmp_path / "clipping.wav"
    _write_wav(source, [(1.0,), (-1.0,), (0.2,)], sample_rate=1_000)

    result = grid_audio_analyze(source)

    assert result["clipped_samples"] == 2
    assert "full-scale rail hits" in result["clipping_evidence_scope"]
    with pytest.raises(ValueError, match="max_duration_seconds"):
        grid_audio_analyze(source, max_duration_seconds=0.001)
    with pytest.raises(ValueError, match="max_size_bytes"):
        grid_audio_analyze(source, max_size_bytes=1)
    with pytest.raises(ValueError, match="channels"):
        grid_audio_analyze(source, max_channels=3)


def test_compare_matches_rms_using_attenuation_only_and_renders_verified_wavs(
    tmp_path: Path,
):
    first_path = tmp_path / "loud.wav"
    second_path = tmp_path / "quiet.wav"
    values = [(0.4,), (-0.2,), (0.1,), (-0.3,)] * 50
    _write_wav(first_path, values, sample_rate=2_000)
    _write_wav(second_path, [(value[0] * 0.5,) for value in values], sample_rate=2_000)

    output_dir = tmp_path / "matched"
    comparison = grid_audio_compare(first_path, second_path, output_dir=output_dir)

    assert comparison["ok"] is True
    match = comparison["rms_match"]
    assert match["possible"] is True
    assert match["method"] == "whole_file_rms_attenuation"
    assert match["attenuation_only"] is True
    assert match["first_gain"] == pytest.approx(0.5, rel=1e-3)
    assert match["second_gain"] == pytest.approx(1.0)
    assert len(comparison["artifacts"]) == 2
    artifact_paths = [Path(item["path"]) for item in comparison["artifacts"]]
    assert len(set(artifact_paths)) == 2
    assert all(path.is_file() and path.stat().st_size > 44 for path in artifact_paths)
    for item in comparison["artifacts"]:
        assert item["sha256"] == hashlib.sha256(Path(item["path"]).read_bytes()).hexdigest()
        assert item["verified"] is True
    assert comparison["artifacts"][0]["rms"] == pytest.approx(
        comparison["artifacts"][1]["rms"], rel=2e-3
    )
    json.dumps(comparison, allow_nan=False)


def test_compare_silence_reports_matching_unavailable_without_artifacts(tmp_path: Path):
    first_path = tmp_path / "silence-a.wav"
    second_path = tmp_path / "silence-b.wav"
    _write_wav(first_path, [(0.0,)] * 10)
    _write_wav(second_path, [(0.0,)] * 10)

    comparison = grid_audio_compare(
        first_path, second_path, output_dir=tmp_path / "output"
    )

    assert comparison["rms_match"]["possible"] is False
    assert comparison["rms_match"]["artifacts_written"] is False
    assert comparison["artifacts"] == []
    assert list((tmp_path / "output").iterdir()) == []
    json.dumps(comparison, allow_nan=False)


def test_invalid_truncated_and_unsafe_inputs_are_explicit_errors(tmp_path: Path):
    invalid = tmp_path / "invalid.wav"
    invalid.write_bytes(b"not an audio file")
    truncated = tmp_path / "truncated.wav"
    _write_wav(truncated, [(0.2,)] * 100)
    truncated.write_bytes(truncated.read_bytes()[:-20])

    with pytest.raises(ValueError, match="ffprobe|decode|audio"):
        grid_audio_analyze(invalid)
    with pytest.raises(ValueError, match="ffprobe|truncated|decode|duration"):
        grid_audio_analyze(truncated)
    with pytest.raises(ValueError, match="NUL"):
        grid_audio_analyze(str(tmp_path / "unsafe;touch PWNED\x00.wav"))
    with pytest.raises(ValueError, match="regular file|readable"):
        grid_audio_analyze(tmp_path)


