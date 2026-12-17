"""Tests for helper routines in :mod:`talks_reducer.pipeline`."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from talks_reducer import audio as audio_module
from talks_reducer import ffmpeg as ffmpeg_module
from talks_reducer import pipeline, spherical
from talks_reducer.models import ProcessingOptions
from talks_reducer.progress import NullProgressReporter


@pytest.mark.parametrize(
    "filename, small, small_target_height, add_codec_suffix, video_codec, silent_speed, sounded_speed, expected",
    [
        (
            Path("video.mp4"),
            False,
            None,
            False,
            "hevc",
            None,
            None,
            Path("video_speedup.mp4"),
        ),
        (
            Path("video.mp4"),
            True,
            None,
            False,
            "hevc",
            None,
            None,
            Path("video_speedup_small.mp4"),
        ),
        (
            Path("video.mp4"),
            True,
            720,
            False,
            "hevc",
            None,
            None,
            Path("video_speedup_small.mp4"),
        ),
        (
            Path("video.mp4"),
            True,
            480,
            False,
            "hevc",
            None,
            None,
            Path("video_speedup_small_480.mp4"),
        ),
        (
            Path("video"),
            False,
            None,
            False,
            "hevc",
            None,
            None,
            Path("video_speedup.mp4"),
        ),
        (
            Path("video"),
            True,
            480,
            True,
            "h264",
            None,
            None,
            Path("video_speedup_small_480_h264.mp4"),
        ),
        (
            Path("clip.mov"),
            False,
            None,
            True,
            "AV1",
            None,
            None,
            Path("clip_speedup_av1.mp4"),
        ),
        (
            # ``small`` is off (e.g. ``--no-small`` overriding a 480p preset), so
            # no rescale happens and the name must not gain a stray ``480`` marker.
            Path("video.mp4"),
            False,
            480,
            False,
            "hevc",
            None,
            None,
            Path("video_speedup.mp4"),
        ),
        (
            Path("plain.mp4"),
            False,
            None,
            False,
            "hevc",
            1.0,
            1.0,
            Path("plain_hevc.mp4"),
        ),
        (
            Path("plain.mp4"),
            True,
            None,
            False,
            "hevc",
            1.0,
            1.0,
            Path("plain_small.mp4"),
        ),
        (
            Path("plain.mp4"),
            True,
            480,
            False,
            "hevc",
            1.0,
            1.0,
            Path("plain_small_480.mp4"),
        ),
        (
            Path("plain.mp4"),
            False,
            None,
            True,
            "H264",
            1.0,
            1.0,
            Path("plain_h264.mp4"),
        ),
        (
            Path("talk.mp4"),
            False,
            None,
            False,
            "mp3",
            None,
            None,
            Path("talk_speedup.mp3"),
        ),
        (
            Path("talk.mp4"),
            False,
            None,
            False,
            "mp3",
            1.0,
            1.0,
            Path("talk.mp3"),
        ),
        (
            Path("talk.mkv"),
            False,
            None,
            True,
            "MP3",
            None,
            None,
            Path("talk_speedup.mp3"),
        ),
    ],
)
def test_input_to_output_filename(
    filename: Path,
    small: bool,
    small_target_height: int | None,
    add_codec_suffix: bool,
    video_codec: str,
    silent_speed: float | None,
    sounded_speed: float | None,
    expected: Path,
) -> None:
    """Appending the speedup suffix should respect the ``small`` flag and extension."""

    output = pipeline._input_to_output_filename(
        filename,
        small,
        small_target_height,
        video_codec=video_codec,
        add_codec_suffix=add_codec_suffix,
        silent_speed=silent_speed,
        sounded_speed=sounded_speed,
    )
    assert output == expected


@pytest.mark.parametrize("video_codec", ["h264", "hevc", "av1", None])
def test_input_to_output_filename_non_mp3_stays_mp4(video_codec) -> None:
    """Only the ``mp3`` codec switches the output extension to ``.mp3``."""

    output = pipeline._input_to_output_filename(
        Path("talk.mkv"),
        False,
        None,
        video_codec=video_codec,
    )

    assert output.suffix == ".mp4"


def test_input_to_output_filename_adds_fast_suffix() -> None:
    """Disabling optimization on large runs appends the fast suffix."""

    output = pipeline._input_to_output_filename(
        Path("video.mp4"),
        False,
        None,
        optimize=False,
        video_codec="hevc",
        add_codec_suffix=False,
    )

    assert output == Path("video_speedup_fast.mp4")


def test_input_to_output_filename_orders_fast_before_codec() -> None:
    """The fast suffix should precede the optional codec suffix."""

    output = pipeline._input_to_output_filename(
        Path("clip.mp4"),
        False,
        None,
        optimize=False,
        video_codec="h264",
        add_codec_suffix=True,
    )

    assert output == Path("clip_speedup_fast_h264.mp4")


def test_input_to_output_filename_prefers_clean_mp3_name(tmp_path: Path) -> None:
    """MP3 outputs drop the suffixes when the clean name is free."""

    input_file = tmp_path / "talk.m4a"
    input_file.touch()

    output = pipeline._input_to_output_filename(
        input_file,
        True,
        480,
        video_codec="mp3",
        prefer_clean_audio_name=True,
    )

    assert output == tmp_path / "talk.mp3"


def test_input_to_output_filename_clean_mp3_name_taken(tmp_path: Path) -> None:
    """An existing clean-name file falls back to the suffixed name."""

    input_file = tmp_path / "talk.m4a"
    input_file.touch()
    (tmp_path / "talk.mp3").touch()

    output = pipeline._input_to_output_filename(
        input_file,
        False,
        None,
        video_codec="mp3",
        prefer_clean_audio_name=True,
    )

    assert output == tmp_path / "talk_speedup.mp3"


def test_input_to_output_filename_clean_mp3_name_protects_mp3_input(
    tmp_path: Path,
) -> None:
    """An mp3 input occupies the clean name, so the source is never overwritten."""

    input_file = tmp_path / "talk.mp3"
    input_file.touch()

    output = pipeline._input_to_output_filename(
        input_file,
        False,
        None,
        video_codec="mp3",
        prefer_clean_audio_name=True,
    )

    assert output == tmp_path / "talk_speedup.mp3"


def test_input_to_output_filename_clean_name_ignores_video_codecs(
    tmp_path: Path,
) -> None:
    """The clean-name preference only applies to mp3 outputs."""

    input_file = tmp_path / "video.mkv"
    input_file.touch()

    output = pipeline._input_to_output_filename(
        input_file,
        False,
        None,
        video_codec="h264",
        prefer_clean_audio_name=True,
    )

    assert output == tmp_path / "video_speedup.mp4"


def test_extract_video_metadata_uses_ffprobe(monkeypatch) -> None:
    """Metadata should be parsed from ffprobe output for the demo asset."""

    demo_path = Path("docs/assets/demo.mp4").resolve()

    monkeypatch.setattr(ffmpeg_module, "_FFPROBE_PATH", None, raising=False)
    monkeypatch.setattr(ffmpeg_module, "get_ffprobe_path", lambda: "ffprobe")

    captured_commands: list[list[str]] = []

    stdout = "\n".join(
        [
            "[STREAM]",
            "avg_frame_rate=25/1",
            "nb_frames=125",
            "width=1920",
            "height=1080",
            "[/STREAM]",
            "[FORMAT]",
            "duration=5.0",
            "[/FORMAT]",
        ]
    )

    def fake_run(command, *args, **kwargs):
        captured_commands.append(list(command))
        assert os.fspath(demo_path) in command
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)

    metadata = pipeline._extract_video_metadata(demo_path, frame_rate=30.0)

    assert captured_commands, "ffprobe should be invoked"
    assert metadata["frame_rate"] == pytest.approx(25.0)
    assert metadata["duration"] == pytest.approx(5.0)
    assert metadata["frame_count"] == 125
    assert metadata["width"] == pytest.approx(1920.0)
    assert metadata["height"] == pytest.approx(1080.0)


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [
        # FFmpeg 5.0's concat demuxer reports this for glued 30 fps parts;
        # hevc_qsv refuses the matching fps filter value.
        (130631680, 4354391, 30.0),
        (30000, 1001, 30000 / 1001),
        (24000, 1001, 24000 / 1001),
        (25, 1, 25.0),
        (120, 1, 120.0),
    ],
)
def test_normalize_frame_rate_snaps_noise_but_keeps_ntsc_rates(
    numerator: int, denominator: int, expected: float
) -> None:
    assert pipeline.normalize_frame_rate(
        numerator, denominator, fallback=0.0
    ) == pytest.approx(expected, abs=1e-12)


def test_normalize_frame_rate_falls_back_on_zero_terms() -> None:
    assert pipeline.normalize_frame_rate(0, 0, fallback=30.0) == 30.0
    assert pipeline.normalize_frame_rate(30, 0, fallback=24.0) == 24.0


def test_extract_video_metadata_snaps_noisy_concat_frame_rate(monkeypatch) -> None:
    """A glued file's noisy avg_frame_rate must reach the fps filter as 30."""

    monkeypatch.setattr(ffmpeg_module, "get_ffprobe_path", lambda: "ffprobe")

    monkeypatch.setattr(
        pipeline.subprocess,
        "run",
        lambda command, *args, **kwargs: subprocess.CompletedProcess(
            command,
            0,
            stdout="avg_frame_rate=130631680/4354391\nduration=1700.9\n",
            stderr="",
        ),
    )

    metadata = pipeline._extract_video_metadata(Path("glued.mp4"), frame_rate=25.0)

    assert metadata["frame_rate"] == 30.0
    assert f"fps={metadata['frame_rate']}" == "fps=30.0"


def test_extract_video_metadata_hides_console_on_windows(monkeypatch) -> None:
    """The start/end ffprobe must not flash a console window on Windows."""

    monkeypatch.setattr(ffmpeg_module, "get_ffprobe_path", lambda: "ffprobe")
    monkeypatch.setattr(sys, "platform", "win32")
    captured_kwargs: dict = {}

    def fake_run(command, *args, **kwargs):
        captured_kwargs.update(kwargs)
        return subprocess.CompletedProcess(
            command, 0, stdout="avg_frame_rate=30/1\n", stderr=""
        )

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)

    pipeline._extract_video_metadata(Path("input.mp4"), frame_rate=25.0)

    assert captured_kwargs.get("creationflags") == 0x08000000


def test_stop_requested_handles_callable_and_bool() -> None:
    """The stop helper should respect both callable and boolean flags."""

    assert pipeline._stop_requested(None) is False

    class ReporterWithMethod:
        def __init__(self) -> None:
            self.calls = 0

        def stop_requested(self) -> bool:
            self.calls += 1
            return True

    reporter_callable = ReporterWithMethod()
    assert pipeline._stop_requested(reporter_callable) is True
    assert reporter_callable.calls == 1

    reporter_true = SimpleNamespace(stop_requested=True)
    reporter_false = SimpleNamespace(stop_requested=False)

    assert pipeline._stop_requested(reporter_true) is True
    assert pipeline._stop_requested(reporter_false) is False


def test_raise_if_stopped_cleans_temp_and_raises(tmp_path) -> None:
    """Stopping should delete intermediates and raise ``ProcessingAborted``."""

    temp_path = tmp_path / "intermediates"
    temp_path.mkdir()

    deleted: list[Path] = []

    def record_delete(path: Path) -> None:
        deleted.append(path)

    class Reporter:
        def stop_requested(self) -> bool:
            return True

    dependencies = SimpleNamespace(delete_path=record_delete)

    with pytest.raises(pipeline.ProcessingAborted):
        pipeline._raise_if_stopped(
            Reporter(), temp_path=temp_path, dependencies=dependencies
        )

    assert deleted == [temp_path]


def test_ensure_two_dimensional_expands_mono_audio() -> None:
    """One-dimensional audio arrays should gain an explicit channel axis."""

    mono_audio = np.array([0.1, -0.2, 0.3], dtype=np.float32)

    result = pipeline._ensure_two_dimensional(mono_audio)

    assert result.shape == (3, 1)
    np.testing.assert_allclose(result[:, 0], mono_audio)


def test_prepare_output_audio_squeezes_single_channel() -> None:
    """Two-dimensional mono audio should be flattened for writing."""

    mono_audio = np.array([[0.5], [-0.5], [1.0]], dtype=np.float32)

    result = pipeline._prepare_output_audio(mono_audio)

    assert result.ndim == 1
    np.testing.assert_allclose(result, mono_audio[:, 0])


def test_resolve_trim_no_trim_returns_original() -> None:
    """With both bounds at zero the source duration/frame count pass through."""

    options = ProcessingOptions(input_file=Path("video.mp4"))
    reporter = NullProgressReporter()

    result = pipeline._resolve_trim(options, 10.0, 300, 30.0, reporter)

    assert result == (0.0, 0.0, 10.0, 300)


def test_resolve_trim_full_range_scales_effective_span() -> None:
    """A `[start, end]` range yields the trimmed duration and frame count."""

    options = ProcessingOptions(
        input_file=Path("video.mp4"),
        cut_start_seconds=2.0,
        cut_end_seconds=5.0,
    )
    reporter = NullProgressReporter()

    cut_start, cut_end, effective_duration, effective_frames = pipeline._resolve_trim(
        options, 10.0, 300, 30.0, reporter
    )

    assert cut_start == pytest.approx(2.0)
    assert cut_end == pytest.approx(5.0)
    assert effective_duration == pytest.approx(3.0)
    assert effective_frames == 90


def test_resolve_trim_start_only_keeps_until_eof() -> None:
    """A start-only trim keeps everything from the start to the end of file."""

    options = ProcessingOptions(
        input_file=Path("video.mp4"),
        cut_start_seconds=4.0,
    )
    reporter = NullProgressReporter()

    cut_start, cut_end, effective_duration, effective_frames = pipeline._resolve_trim(
        options, 10.0, 300, 30.0, reporter
    )

    assert cut_start == pytest.approx(4.0)
    assert cut_end == pytest.approx(0.0)
    assert effective_duration == pytest.approx(6.0)
    assert effective_frames == 180


def test_resolve_trim_caps_end_at_eof() -> None:
    """An end beyond the duration is capped at the end of the file."""

    options = ProcessingOptions(
        input_file=Path("video.mp4"),
        cut_start_seconds=2.0,
        cut_end_seconds=99.0,
    )
    reporter = NullProgressReporter()

    cut_start, cut_end, effective_duration, effective_frames = pipeline._resolve_trim(
        options, 10.0, 300, 30.0, reporter
    )

    assert cut_start == pytest.approx(2.0)
    assert cut_end == pytest.approx(10.0)
    assert effective_duration == pytest.approx(8.0)
    assert effective_frames == 240


def test_resolve_trim_ignores_empty_range() -> None:
    """A range that collapses to <= 0 length is ignored with a warning."""

    options = ProcessingOptions(
        input_file=Path("video.mp4"),
        cut_start_seconds=8.0,
        cut_end_seconds=3.0,
    )
    reporter = NullProgressReporter()

    result = pipeline._resolve_trim(options, 10.0, 300, 30.0, reporter)

    assert result == (0.0, 0.0, 10.0, 300)


def test_resolve_trim_ignores_start_beyond_duration() -> None:
    """A start at or beyond the duration disables the trim."""

    options = ProcessingOptions(
        input_file=Path("video.mp4"),
        cut_start_seconds=12.0,
    )
    reporter = NullProgressReporter()

    result = pipeline._resolve_trim(options, 10.0, 300, 30.0, reporter)

    assert result == (0.0, 0.0, 10.0, 300)


def test_resolve_trim_unknown_duration_uses_requested_range() -> None:
    """When the source duration is unknown the requested span drives the trim."""

    options = ProcessingOptions(
        input_file=Path("video.mp4"),
        cut_start_seconds=2.0,
        cut_end_seconds=5.0,
    )
    reporter = NullProgressReporter()

    cut_start, cut_end, effective_duration, effective_frames = pipeline._resolve_trim(
        options, 0.0, 0, 30.0, reporter
    )

    assert cut_start == pytest.approx(2.0)
    assert cut_end == pytest.approx(5.0)
    assert effective_duration == pytest.approx(3.0)
    assert effective_frames == 90


def test_resolve_trim_unknown_duration_ignores_empty_range() -> None:
    """An inverted range is ignored even when the source duration is unknown."""

    options = ProcessingOptions(
        input_file=Path("video.mp4"),
        cut_start_seconds=8.0,
        cut_end_seconds=3.0,
    )
    reporter = NullProgressReporter()

    result = pipeline._resolve_trim(options, 0.0, 0, 30.0, reporter)

    assert result == (0.0, 0.0, 0.0, 0)


def _run_no_audio_pipeline(
    tmp_path, monkeypatch, options_kwargs, metadata_overrides=None
):
    """Drive ``speed_up_video`` through the no-audio branch with mocks.

    Returns ``(video_kwargs, encode_totals)`` captured from the stubbed
    dependencies so callers can assert on trim wiring and frame estimation.
    """

    input_file = tmp_path / "input.mp4"
    input_file.write_bytes(b"fake")

    metadata = {
        "frame_rate": 30.0,
        "duration": 10.0,
        "frame_count": 300,
        "width": 1920.0,
        "height": 1080.0,
    }
    metadata.update(metadata_overrides or {})

    def fake_metadata(path, frame_rate):
        return dict(metadata)

    monkeypatch.setattr(pipeline, "_extract_video_metadata", fake_metadata)
    monkeypatch.setattr(audio_module, "has_audio_stream", lambda path: False)

    video_kwargs = {}

    def fake_build_video_commands(*args, **kwargs):
        video_kwargs.update(kwargs)
        filter_script = args[2]
        video_kwargs["filter_text"] = (
            Path(filter_script).read_text(encoding="utf-8") if filter_script else ""
        )
        return "video-command", None, False

    encode_totals = []

    def fake_run_timed(command, **kwargs):
        encode_totals.append(kwargs.get("total"))

    dependencies = pipeline.PipelineDependencies(
        get_ffmpeg_path=lambda prefer_global=False: "ffmpeg",
        detect_hardware_backend=lambda _codec, _path: None,
        build_video_commands=fake_build_video_commands,
        run_timed_ffmpeg_command=fake_run_timed,
    )

    options = ProcessingOptions(
        input_file=input_file,
        output_file=tmp_path / "output.mp4",
        temp_folder=tmp_path / "temp",
        **options_kwargs,
    )

    pipeline.speed_up_video(options, dependencies=dependencies)

    return video_kwargs, encode_totals


def test_speed_up_video_passes_trim_to_video_command(tmp_path, monkeypatch) -> None:
    """An active trim reaches the video builder and shrinks the frame estimate."""

    video_kwargs, encode_totals = _run_no_audio_pipeline(
        tmp_path,
        monkeypatch,
        {"cut_start_seconds": 2.0, "cut_end_seconds": 5.0},
    )

    assert video_kwargs["cut_start_seconds"] == pytest.approx(2.0)
    assert video_kwargs["cut_end_seconds"] == pytest.approx(5.0)
    # 3s effective span at 30 fps -> 90 frames.
    assert encode_totals == [90]


def test_speed_up_video_no_trim_uses_full_frame_count(tmp_path, monkeypatch) -> None:
    """Without trim the builder receives zeros and the full frame count is used."""

    video_kwargs, encode_totals = _run_no_audio_pipeline(tmp_path, monkeypatch, {})

    assert video_kwargs["cut_start_seconds"] == pytest.approx(0.0)
    assert video_kwargs["cut_end_seconds"] == pytest.approx(0.0)
    assert encode_totals == [300]


def test_speed_up_video_caps_trim_at_eof(tmp_path, monkeypatch) -> None:
    """An end beyond EOF is capped before reaching the video builder."""

    video_kwargs, encode_totals = _run_no_audio_pipeline(
        tmp_path,
        monkeypatch,
        {"cut_start_seconds": 2.0, "cut_end_seconds": 99.0},
    )

    assert video_kwargs["cut_end_seconds"] == pytest.approx(10.0)
    # 8s effective span at 30 fps -> 240 frames.
    assert encode_totals == [240]


def test_no_audio_input_speeds_up_by_sounded_speed(tmp_path, monkeypatch) -> None:
    """A video without audio plays at the sounded speed from start to end."""

    video_kwargs, encode_totals = _run_no_audio_pipeline(
        tmp_path, monkeypatch, {"silent_speed": 2.0, "sounded_speed": 2.0}
    )

    assert "setpts=N*0.5" in video_kwargs["filter_text"]
    assert encode_totals == [150]
    assert video_kwargs["keep_input_audio"] is False


def test_no_audio_input_speedup_uses_trimmed_span(tmp_path, monkeypatch) -> None:
    """The sounded speed applies to the trimmed span: 3s at 30 fps, halved."""

    _, encode_totals = _run_no_audio_pipeline(
        tmp_path,
        monkeypatch,
        {"sounded_speed": 2.0, "cut_start_seconds": 2.0, "cut_end_seconds": 5.0},
    )

    assert encode_totals == [45]


def test_no_audio_input_applies_remove_ranges(tmp_path, monkeypatch) -> None:
    """Remove ranges cut a video without audio instead of being dropped."""

    video_kwargs, encode_totals = _run_no_audio_pipeline(
        tmp_path, monkeypatch, {"remove_ranges": ((2.0, 4.0),)}
    )

    assert "setpts=" in video_kwargs["filter_text"]
    assert encode_totals == [240]


def test_no_audio_input_ignores_silent_and_long_pause_speeds(
    tmp_path, monkeypatch
) -> None:
    """Without audio there is no silence, so only the sounded speed counts."""

    video_kwargs, encode_totals = _run_no_audio_pipeline(
        tmp_path,
        monkeypatch,
        {"silent_speed": 10.0, "long_pause_speed": 20.0, "vad": True},
    )

    assert video_kwargs["filter_text"] == "fps=30.0"
    assert encode_totals == [300]


def test_speed_up_video_mp3_uses_audio_only_command(tmp_path, monkeypatch) -> None:
    """With ``video_codec="mp3"`` the pipeline renders via the audio-only builder."""

    input_file = tmp_path / "input.mp4"
    input_file.write_bytes(b"fake")

    metadata = {
        "frame_rate": 30.0,
        "duration": 10.0,
        "frame_count": 300,
        "width": 1920.0,
        "height": 1080.0,
    }

    monkeypatch.setattr(
        pipeline, "_extract_video_metadata", lambda path, frame_rate: dict(metadata)
    )
    monkeypatch.setattr(audio_module, "has_audio_stream", lambda path: True)

    audio_kwargs = {}
    audio_args = {}

    def fake_build_audio_only(input_arg, audio_arg, output_arg, **kwargs):
        audio_args["input"] = input_arg
        audio_args["audio"] = audio_arg
        audio_args["output"] = output_arg
        audio_kwargs.update(kwargs)
        return "audio-only-command"

    def fail_build_video_commands(*args, **kwargs):  # pragma: no cover - must not run
        raise AssertionError("build_video_commands should not be called for mp3")

    commands_run = []

    def fake_run_timed(command, **kwargs):
        commands_run.append(command)

    dependencies = pipeline.PipelineDependencies(
        get_ffmpeg_path=lambda prefer_global=False: "ffmpeg",
        detect_hardware_backend=lambda _codec, _path: None,
        build_video_commands=fail_build_video_commands,
        build_audio_only_command=fake_build_audio_only,
        run_timed_ffmpeg_command=fake_run_timed,
    )

    output_file = tmp_path / "output.mp3"
    options = ProcessingOptions(
        input_file=input_file,
        output_file=output_file,
        temp_folder=tmp_path / "temp",
        video_codec="mp3",
        silent_speed=1.0,
        sounded_speed=1.0,
        cut_start_seconds=2.0,
        cut_end_seconds=5.0,
    )

    result = pipeline.speed_up_video(options, dependencies=dependencies)

    assert commands_run == ["audio-only-command"]
    assert audio_args["output"] == os.fspath(output_file)
    assert str(audio_args["output"]).endswith(".mp3")
    # Neutral speeds skip audio processing, so the builder reads the original
    # input (audio_file is None) with the resolved trim forwarded to it.
    assert audio_args["audio"] is None
    assert audio_args["input"] == os.fspath(input_file)
    assert audio_kwargs["cut_start_seconds"] == pytest.approx(2.0)
    assert audio_kwargs["cut_end_seconds"] == pytest.approx(5.0)
    assert result.output_file == output_file
    assert result.used_gpu is False


def test_speed_up_video_mp3_uses_processed_wav(tmp_path, monkeypatch) -> None:
    """Non-neutral speeds feed the processed ``audioNew.wav`` to the builder."""

    input_file = tmp_path / "input.mp4"
    input_file.write_bytes(b"fake")

    metadata = {
        "frame_rate": 30.0,
        "duration": 10.0,
        "frame_count": 300,
        "width": 1920.0,
        "height": 1080.0,
    }

    monkeypatch.setattr(
        pipeline, "_extract_video_metadata", lambda path, frame_rate: dict(metadata)
    )
    monkeypatch.setattr(audio_module, "has_audio_stream", lambda path: True)

    # Stub the audio-analysis chain so a processed ``audioNew.wav`` path is
    # produced without running real ffmpeg/scipy work.
    monkeypatch.setattr(
        pipeline.wavfile,
        "read",
        lambda path: (48000, np.zeros((48000, 2), dtype=np.int16)),
    )
    monkeypatch.setattr(
        pipeline.wavfile,
        "write",
        lambda path, *args, **kwargs: Path(path).write_bytes(b""),
    )
    monkeypatch.setattr(audio_module, "get_max_volume", lambda data: 1.0)
    monkeypatch.setattr(
        pipeline.chunk_utils, "detect_loud_frames", lambda *args, **kwargs: [True]
    )
    monkeypatch.setattr(
        pipeline.chunk_utils,
        "build_chunks",
        lambda *args, **kwargs: ([[0, 1, 1]], None),
    )
    monkeypatch.setattr(
        audio_module,
        "process_audio_chunks",
        lambda *args, **kwargs: (np.zeros((10, 2)), [[0, 30, 1, 30]]),
    )
    monkeypatch.setattr(
        pipeline.chunk_utils, "get_tree_expression", lambda chunks: "0/TB/FR"
    )

    audio_args = {}

    def fake_build_audio_only(input_arg, audio_arg, output_arg, **kwargs):
        audio_args["input"] = input_arg
        audio_args["audio"] = audio_arg
        audio_args["output"] = output_arg
        return "audio-only-command"

    def fail_build_video_commands(*args, **kwargs):  # pragma: no cover - must not run
        raise AssertionError("build_video_commands should not be called for mp3")

    commands_run = []

    dependencies = pipeline.PipelineDependencies(
        get_ffmpeg_path=lambda prefer_global=False: "ffmpeg",
        detect_hardware_backend=lambda _codec, _path: None,
        build_extract_audio_command=lambda *args, **kwargs: "extract-command",
        build_video_commands=fail_build_video_commands,
        build_audio_only_command=fake_build_audio_only,
        run_timed_ffmpeg_command=lambda command, **kwargs: commands_run.append(command),
    )

    output_file = tmp_path / "output.mp3"
    options = ProcessingOptions(
        input_file=input_file,
        output_file=output_file,
        temp_folder=tmp_path / "temp",
        video_codec="mp3",
        silent_speed=5.0,
        sounded_speed=1.5,
    )

    result = pipeline.speed_up_video(options, dependencies=dependencies)

    # The extraction command runs, then the audio-only encode of the processed
    # WAV — never the video builder.
    assert commands_run == ["extract-command", "audio-only-command"]
    assert audio_args["audio"] is not None
    assert str(audio_args["audio"]).endswith("audioNew.wav")
    assert str(audio_args["output"]).endswith(".mp3")
    assert result.output_file == output_file


def test_speed_up_video_mp3_without_audio_raises(tmp_path, monkeypatch) -> None:
    """Requesting mp3 output on a file without audio raises a clear error."""

    input_file = tmp_path / "input.mp4"
    input_file.write_bytes(b"fake")

    metadata = {
        "frame_rate": 30.0,
        "duration": 10.0,
        "frame_count": 300,
        "width": 1920.0,
        "height": 1080.0,
    }

    monkeypatch.setattr(
        pipeline, "_extract_video_metadata", lambda path, frame_rate: dict(metadata)
    )
    monkeypatch.setattr(audio_module, "has_audio_stream", lambda path: False)

    dependencies = pipeline.PipelineDependencies(
        get_ffmpeg_path=lambda prefer_global=False: "ffmpeg",
        detect_hardware_backend=lambda _codec, _path: None,
    )

    options = ProcessingOptions(
        input_file=input_file,
        output_file=tmp_path / "output.mp3",
        temp_folder=tmp_path / "temp",
        video_codec="mp3",
    )

    with pytest.raises(ValueError, match="mp3 output requires an audio stream"):
        pipeline.speed_up_video(options, dependencies=dependencies)


def test_speed_up_video_mp3_accepts_audio_only_input(tmp_path, monkeypatch) -> None:
    """An audio-only input (no video stream) renders an mp3 with a fallback fps."""

    input_file = tmp_path / "talk.m4a"
    input_file.write_bytes(b"fake")

    # Audio-only inputs report zero dimensions and no frame rate.
    metadata = {
        "frame_rate": 0.0,
        "duration": 12.0,
        "frame_count": 0,
        "width": 0.0,
        "height": 0.0,
    }

    monkeypatch.setattr(
        pipeline, "_extract_video_metadata", lambda path, frame_rate: dict(metadata)
    )
    monkeypatch.setattr(audio_module, "has_audio_stream", lambda path: True)

    audio_args = {}

    def fake_build_audio_only(input_arg, audio_arg, output_arg, **kwargs):
        audio_args["input"] = input_arg
        audio_args["audio"] = audio_arg
        audio_args["output"] = output_arg
        return "audio-only-command"

    def fail_build_video_commands(*args, **kwargs):  # pragma: no cover - must not run
        raise AssertionError("build_video_commands should not be called for mp3")

    commands_run = []

    dependencies = pipeline.PipelineDependencies(
        get_ffmpeg_path=lambda prefer_global=False: "ffmpeg",
        detect_hardware_backend=lambda _codec, _path: None,
        build_video_commands=fail_build_video_commands,
        build_audio_only_command=fake_build_audio_only,
        run_timed_ffmpeg_command=lambda command, **kwargs: commands_run.append(command),
    )

    output_file = tmp_path / "output.mp3"
    options = ProcessingOptions(
        input_file=input_file,
        output_file=output_file,
        temp_folder=tmp_path / "temp",
        video_codec="mp3",
        silent_speed=1.0,
        sounded_speed=1.0,
    )

    result = pipeline.speed_up_video(options, dependencies=dependencies)

    assert commands_run == ["audio-only-command"]
    assert str(audio_args["output"]).endswith(".mp3")
    assert result.output_file == output_file


def test_speed_up_video_rejects_audio_only_for_video_codec(
    tmp_path, monkeypatch
) -> None:
    """Audio-only input with a non-mp3 codec raises a clear error."""

    input_file = tmp_path / "talk.m4a"
    input_file.write_bytes(b"fake")

    metadata = {
        "frame_rate": 0.0,
        "duration": 12.0,
        "frame_count": 0,
        "width": 0.0,
        "height": 0.0,
    }

    monkeypatch.setattr(
        pipeline, "_extract_video_metadata", lambda path, frame_rate: dict(metadata)
    )

    dependencies = pipeline.PipelineDependencies(
        get_ffmpeg_path=lambda prefer_global=False: "ffmpeg",
        detect_hardware_backend=lambda _codec, _path: None,
    )

    options = ProcessingOptions(
        input_file=input_file,
        output_file=tmp_path / "output.mp4",
        temp_folder=tmp_path / "temp",
        video_codec="hevc",
    )

    with pytest.raises(ValueError, match="no video stream"):
        pipeline.speed_up_video(options, dependencies=dependencies)


def test_create_path_builds_nested_directories(tmp_path) -> None:
    """The helper should create the requested directory tree if missing."""

    target = tmp_path / "nested" / "dir"

    assert not target.exists()

    pipeline._create_path(target)

    assert target.exists()
    assert target.is_dir()


def _run_spherical_pipeline(tmp_path, monkeypatch, *, info, small=True, width=7680.0):
    """Drive the no-audio branch with a stubbed spherical probe.

    Returns ``(video_kwargs, filter_text, log_lines)``.
    """

    input_file = tmp_path / "input.mp4"
    input_file.write_bytes(b"fake")
    metadata = {
        "frame_rate": 30.0,
        "duration": 10.0,
        "frame_count": 300,
        "width": width,
        "height": 3840.0,
    }
    monkeypatch.setattr(
        pipeline, "_extract_video_metadata", lambda path, frame_rate: dict(metadata)
    )
    monkeypatch.setattr(audio_module, "has_audio_stream", lambda path: False)

    captured = {}

    def fake_build_video_commands(*args, **kwargs):
        captured.update(kwargs)
        filter_script = args[2]
        captured["filter_text"] = (
            Path(filter_script).read_text(encoding="utf-8") if filter_script else ""
        )
        return "video-command", None, False

    dependencies = pipeline.PipelineDependencies(
        get_ffmpeg_path=lambda prefer_global=False: "ffmpeg",
        detect_hardware_backend=lambda _codec, _path: None,
        build_video_commands=fake_build_video_commands,
        run_timed_ffmpeg_command=lambda command, **kwargs: None,
        probe_spherical=lambda path: info,
    )

    class _Reporter(NullProgressReporter):
        def __init__(self):
            super().__init__()
            self.lines = []

        def log(self, message):
            self.lines.append(message)

    reporter = _Reporter()
    options = ProcessingOptions(
        input_file=input_file,
        output_file=tmp_path / "output.mp4",
        temp_folder=tmp_path / "temp",
        small=small,
        small_target_height=720,
    )

    pipeline.speed_up_video(options, reporter=reporter, dependencies=dependencies)

    return captured, captured["filter_text"], reporter.lines


def test_speed_up_video_scales_equirectangular_with_v360(tmp_path, monkeypatch):
    info = spherical.SphericalInfo(projection="equirectangular", stereo="2D")

    kwargs, filter_text, lines = _run_spherical_pipeline(
        tmp_path, monkeypatch, info=info
    )

    assert "gblur=sigma=2,v360=e:e:w=1440:h=720" in filter_text
    assert "scale=" not in filter_text
    assert kwargs["preserve_spherical"] is True
    assert "360° video detected (equirectangular)" in lines
    assert not any("will not be preserved" in line for line in lines)


def test_speed_up_video_flat_video_keeps_scale_filter(tmp_path, monkeypatch):
    kwargs, filter_text, lines = _run_spherical_pipeline(
        tmp_path, monkeypatch, info=None
    )

    assert "scale=-2:720" in filter_text
    assert "v360" not in filter_text and "gblur" not in filter_text
    assert kwargs["preserve_spherical"] is False
    assert not any("360°" in line for line in lines)


def test_speed_up_video_warns_for_unsupported_projection(tmp_path, monkeypatch):
    info = spherical.SphericalInfo(projection="cubemap")

    kwargs, filter_text, lines = _run_spherical_pipeline(
        tmp_path, monkeypatch, info=info
    )

    assert "scale=-2:720" in filter_text
    assert kwargs["preserve_spherical"] is True
    assert "360° video detected (cubemap)" in lines
    assert (
        "360° metadata will not be preserved: "
        "scaling a cubemap projection is not supported." in lines
    )
    assert not any("Preserving 360°" in line for line in lines)


def test_speed_up_video_warns_when_equirectangular_width_is_unknown(
    tmp_path, monkeypatch
):
    info = spherical.SphericalInfo(projection="equirectangular")

    _, filter_text, lines = _run_spherical_pipeline(
        tmp_path, monkeypatch, info=info, width=0.0
    )

    assert "scale=-2:720" in filter_text
    assert "360° metadata will not be preserved: the source width is unknown." in lines
    assert not any("projection is not supported" in line for line in lines)


def test_speed_up_video_spherical_without_scaling_keeps_flag(tmp_path, monkeypatch):
    info = spherical.SphericalInfo(projection="equirectangular")

    kwargs, filter_text, _ = _run_spherical_pipeline(
        tmp_path, monkeypatch, info=info, small=False
    )

    assert "v360" not in filter_text and "scale=" not in filter_text
    assert kwargs["preserve_spherical"] is True


@pytest.mark.parametrize(
    "source, cap, expected",
    [
        (60.0, None, 60.0),
        (60.0, 30.0, 30.0),
        (30.0, 60.0, 30.0),
        (59.94, 60.0, 59.94),
        (60.0, 60.0, 60.0),
        (25.0, 0.0, 25.0),
    ],
)
def test_resolve_output_frame_rate_only_lowers(source, cap, expected) -> None:
    assert pipeline.resolve_output_frame_rate(source, cap) == pytest.approx(expected)


def test_speed_filter_graph_caps_after_setpts() -> None:
    """The cap must follow ``setpts``: its expression counts source frames."""

    text = pipeline._speed_filter_graph(
        "scale=-2:1080", 60.0, 30.0, "if(lt(N,5),N,PTS)"
    )

    assert text == "scale=-2:1080,fps=60.0,setpts=if(lt(N\\,5)\\,N\\,PTS),fps=30.0"


def test_speed_filter_graph_without_cap_is_unchanged() -> None:
    text = pipeline._speed_filter_graph(None, 30.0, 30.0, "N")

    assert text == "fps=30.0,setpts=N"


def test_scale_output_frames() -> None:
    assert pipeline._scale_output_frames(600, 60.0, 30.0) == 300
    assert pipeline._scale_output_frames(601, 60.0, 30.0) == 301
    assert pipeline._scale_output_frames(300, 30.0, 30.0) == 300
    assert pipeline._scale_output_frames(0, 60.0, 30.0) == 0


def test_speed_up_video_caps_fps_in_scale_only_graph(tmp_path, monkeypatch) -> None:
    video_kwargs, encode_totals = _run_no_audio_pipeline(
        tmp_path,
        monkeypatch,
        {"max_frame_rate": 30.0},
        metadata_overrides={"frame_rate": 60.0, "frame_count": 600},
    )

    assert video_kwargs["filter_text"] == "fps=30.0"
    assert video_kwargs["frame_rate"] == pytest.approx(30.0)
    assert encode_totals == [300]


def test_speed_up_video_does_not_raise_fps(tmp_path, monkeypatch) -> None:
    video_kwargs, encode_totals = _run_no_audio_pipeline(
        tmp_path, monkeypatch, {"max_frame_rate": 60.0}
    )

    assert video_kwargs["filter_text"] == "fps=30.0"
    assert encode_totals == [300]


def test_speed_up_video_1080_target_skips_scale_for_1080_source(
    tmp_path, monkeypatch
) -> None:
    video_kwargs, _ = _run_no_audio_pipeline(
        tmp_path, monkeypatch, {"small": True, "small_target_height": 1080}
    )

    assert "scale=" not in video_kwargs["filter_text"]


def test_speed_up_video_1080_target_scales_4k(tmp_path, monkeypatch) -> None:
    video_kwargs, _ = _run_no_audio_pipeline(
        tmp_path,
        monkeypatch,
        {"small": True, "small_target_height": 1080},
        metadata_overrides={"width": 3840.0, "height": 2160.0},
    )

    assert video_kwargs["filter_text"].startswith("scale=-2:1080,")


def test_input_to_output_filename_marks_1080() -> None:
    output = pipeline._input_to_output_filename(
        Path("talk.mp4"), True, 1080, silent_speed=10.0, sounded_speed=1.0
    )

    assert output == Path("talk_speedup_small_1080.mp4")


def test_resolve_remove_ranges_shifts_and_clips_to_trim_window() -> None:
    logs: list[str] = []
    reporter = SimpleNamespace(log=logs.append)
    options = ProcessingOptions(
        input_file=Path("in.mp4"),
        remove_ranges=((5.0, 15.0), (25.0, 40.0), (100.0, 110.0), (1.0, 2.0)),
    )

    result = pipeline._resolve_remove_ranges(
        options, cut_start=10.0, effective_duration=20.0, reporter=reporter
    )

    assert result == [(0.0, 5.0), (15.0, 20.0)]
    assert any("Ignoring 2 remove range" in line for line in logs)


def test_resolve_remove_ranges_empty_when_unset() -> None:
    reporter = SimpleNamespace(log=lambda _m: None)
    options = ProcessingOptions(input_file=Path("in.mp4"))

    assert pipeline._resolve_remove_ranges(options, 0.0, 10.0, reporter) == []


@pytest.mark.parametrize(
    "name, speeds, expected",
    [
        ("lecture.mp4", (10.0, 1.0), "lecture_speedup_cut.mp4"),
        ("lecture_speedup.mp4", (1.0, 1.0), "lecture_speedup_cut.mp4"),
    ],
)
def test_input_to_output_filename_adds_cut_token(name, speeds, expected) -> None:
    output = pipeline._input_to_output_filename(
        Path(name), silent_speed=speeds[0], sounded_speed=speeds[1], has_cut=True
    )

    assert output.name == expected


class _RecordingReporter(NullProgressReporter):
    """Reporter that records log lines and task descriptions."""

    def __init__(self) -> None:
        self.logs: list[str] = []
        self.tasks: list[tuple[str, object, str]] = []

    def log(self, message: str) -> None:
        self.logs.append(message)

    def task(self, *, desc: str = "", total=None, unit: str = ""):
        self.tasks.append((desc, total, unit))
        return super().task(desc=desc, total=total, unit=unit)


class _FakeVadEngine:
    name = "fake"
    hop_samples = 512


def _run_vad_pipeline(
    tmp_path,
    monkeypatch,
    *,
    vad,
    mask=None,
    detect_error=None,
    load_engine=None,
    ffmpeg_calls=None,
    **option_overrides,
):
    """Run ``speed_up_video`` with stubbed audio analysis and a fake VAD.

    *load_engine* replaces ``vad.load_engine`` and *ffmpeg_calls*, when given,
    records every ``run_timed_ffmpeg_command`` invocation as ``(desc, command)``.
    """

    from talks_reducer import vad as vad_module

    input_file = tmp_path / "input.mp4"
    input_file.write_bytes(b"fake")
    metadata = {
        "frame_rate": 30.0,
        "duration": 1.0,
        "frame_count": 30,
        "width": 1920.0,
        "height": 1080.0,
    }
    monkeypatch.setattr(
        pipeline, "_extract_video_metadata", lambda path, frame_rate: dict(metadata)
    )
    monkeypatch.setattr(audio_module, "has_audio_stream", lambda path: True)
    monkeypatch.setattr(
        pipeline.wavfile,
        "read",
        lambda path: (48000, np.zeros((48000, 2), dtype=np.int16)),
    )
    monkeypatch.setattr(
        pipeline.wavfile,
        "write",
        lambda path, *args, **kwargs: Path(path).write_bytes(b""),
    )
    monkeypatch.setattr(audio_module, "get_max_volume", lambda data: 1.0)

    state = {"loud_calls": 0, "vad_calls": 0, "mask_seen": None, "chunks": None}
    voice_mask = np.ones(30, dtype=bool) if mask is None else mask

    def fake_loud(*args, **kwargs):
        state["loud_calls"] += 1
        return np.ones(30, dtype=bool) if mask is None else mask

    def fake_detect(audio, rate, frame_rate, frame_count, settings, **kwargs):
        state["vad_calls"] += 1
        state["settings"] = settings
        state["engine"] = kwargs.get("engine")
        if detect_error is not None:
            raise detect_error
        if kwargs.get("progress"):
            kwargs["progress"](3)
        return vad_module.VadResult(
            mask=voice_mask,
            intervals=[(0.0, 0.5), (0.75, 1.0)],
            engine="fake",
            seconds=0.25,
            speech_ratio=0.5,
        )

    real_build_chunks = pipeline.chunk_utils.build_chunks

    def spy_build_chunks(mask_arg, spreadage):
        state["mask_seen"] = np.asarray(mask_arg)
        return real_build_chunks(mask_arg, spreadage)

    monkeypatch.setattr(pipeline.chunk_utils, "detect_loud_frames", fake_loud)
    monkeypatch.setattr(pipeline.chunk_utils, "build_chunks", spy_build_chunks)
    monkeypatch.setattr(vad_module, "detect_voice_frames", fake_detect)
    monkeypatch.setattr(
        vad_module, "load_engine", load_engine or (lambda: _FakeVadEngine())
    )

    def fake_process_chunks(audio, chunks, *args, **kwargs):
        state["chunks"] = chunks
        state["speeds"] = args[1]
        return np.zeros((10, 2)), [[0, 30, 1, 30]]

    monkeypatch.setattr(
        audio_module,
        "process_audio_chunks",
        fake_process_chunks,
    )
    monkeypatch.setattr(
        pipeline.chunk_utils, "get_tree_expression", lambda chunks: "0/TB/FR"
    )

    dependencies = pipeline.PipelineDependencies(
        get_ffmpeg_path=lambda prefer_global=False: "ffmpeg",
        detect_hardware_backend=lambda _codec, _path: None,
        build_extract_audio_command=lambda *args, **kwargs: "extract-command",
        build_video_commands=lambda *args, **kwargs: ("ffmpeg", "cmd", False),
        build_audio_only_command=lambda *args, **kwargs: "audio-only-command",
        run_timed_ffmpeg_command=lambda command, **kwargs: (
            None
            if ffmpeg_calls is None
            else ffmpeg_calls.append((kwargs.get("desc"), command))
        ),
    )
    options = ProcessingOptions(
        input_file=input_file,
        output_file=tmp_path / "out" / "output.mp3",
        temp_folder=tmp_path / "temp",
        video_codec="mp3",
        vad=vad,
        **option_overrides,
    )
    reporter = _RecordingReporter()
    result = pipeline.speed_up_video(
        options, reporter=reporter, dependencies=dependencies
    )
    return result, state, reporter, options


def test_vad_off_uses_loud_frame_detection(tmp_path, monkeypatch) -> None:
    _, state, _, _ = _run_vad_pipeline(tmp_path, monkeypatch, vad=False)

    assert state["vad_calls"] == 0
    assert state["loud_calls"] == 1


def test_vad_on_replaces_loud_frame_detection(tmp_path, monkeypatch) -> None:
    mask = np.zeros(30, dtype=bool)
    mask[5:20] = True
    _, state, reporter, _ = _run_vad_pipeline(
        tmp_path, monkeypatch, vad=True, mask=mask
    )

    assert state["loud_calls"] == 0
    assert state["vad_calls"] == 1
    assert state["mask_seen"].tolist() == mask.tolist()
    assert any(line.startswith("Voice detection (fake):") for line in reporter.logs)
    assert ("Voice detection:", 32, "windows") in reporter.tasks


def test_vad_all_noise_produces_single_silent_chunk(tmp_path, monkeypatch) -> None:
    _, state, _, _ = _run_vad_pipeline(
        tmp_path, monkeypatch, vad=True, mask=np.zeros(30, dtype=bool)
    )

    assert len(state["chunks"]) == 1
    assert all(chunk[2] == 0 for chunk in state["chunks"])


def test_vad_with_remove_ranges_keeps_removed_chunks(tmp_path, monkeypatch) -> None:
    _, state, _, _ = _run_vad_pipeline(
        tmp_path, monkeypatch, vad=True, remove_ranges=((0.2, 0.4),)
    )

    assert any(
        chunk[2] == pipeline.chunk_utils.REMOVED_SPEED_INDEX
        for chunk in state["chunks"]
    )


def test_vad_unavailable_propagates(tmp_path, monkeypatch) -> None:
    from talks_reducer import vad as vad_module

    with pytest.raises(vad_module.VadUnavailableError):
        _run_vad_pipeline(
            tmp_path,
            monkeypatch,
            vad=True,
            detect_error=vad_module.VadUnavailableError("pip install silero-vad-lite"),
        )


def test_vad_missing_engine_fails_before_audio_extraction(
    tmp_path, monkeypatch
) -> None:
    from talks_reducer import vad as vad_module

    def missing_engine():
        raise vad_module.VadUnavailableError("pip install silero-vad-lite")

    ffmpeg_calls: list = []
    with pytest.raises(vad_module.VadUnavailableError):
        _run_vad_pipeline(
            tmp_path,
            monkeypatch,
            vad=True,
            load_engine=missing_engine,
            ffmpeg_calls=ffmpeg_calls,
        )

    assert ffmpeg_calls == []
    assert list((tmp_path / "temp").glob("job_*")) == []


def test_vad_engine_is_loaded_once_and_reused(tmp_path, monkeypatch) -> None:
    loaded: list = []

    def load_engine():
        engine = _FakeVadEngine()
        loaded.append(engine)
        return engine

    ffmpeg_calls: list = []
    _, state, _, _ = _run_vad_pipeline(
        tmp_path,
        monkeypatch,
        vad=True,
        load_engine=load_engine,
        ffmpeg_calls=ffmpeg_calls,
    )

    assert len(loaded) == 1
    assert state["engine"] is loaded[0]
    assert ffmpeg_calls[0][0] == "Extracting audio:"


def test_vad_engine_not_loaded_when_audio_is_not_analysed(
    tmp_path, monkeypatch
) -> None:
    def unexpected_load():
        raise AssertionError("engine loaded for a run that never analyses audio")

    _run_vad_pipeline(
        tmp_path,
        monkeypatch,
        vad=True,
        load_engine=unexpected_load,
        silent_speed=1.0,
        sounded_speed=1.0,
    )


def _long_pause_mask() -> np.ndarray:
    """30 frames: speech, a silence, speech.

    The helper's clip is one second long, shorter than the 2-second sound
    tolerance, so absorbed blips are covered by ``tests/test_chunks.py``.
    """

    mask = np.zeros(30, dtype=bool)
    mask[0:3] = True
    mask[27:30] = True
    return mask


def test_long_pause_relabels_long_silence(tmp_path, monkeypatch) -> None:
    _, state, reporter, _ = _run_vad_pipeline(
        tmp_path,
        monkeypatch,
        vad=False,
        mask=_long_pause_mask(),
        silent_speed=10.0,
        long_pause_speed=20.0,
        long_pause_seconds=0.5,
    )

    long_chunks = [
        chunk
        for chunk in state["chunks"]
        if chunk[2] == pipeline.chunk_utils.LONG_PAUSE_SPEED_INDEX
    ]
    assert len(long_chunks) == 1
    assert state["speeds"][pipeline.chunk_utils.LONG_PAUSE_SPEED_INDEX] == 20.0
    assert any(line.startswith("Long pauses: 1 stretch,") for line in reporter.logs)


def test_long_pause_off_by_default_keeps_chunks(tmp_path, monkeypatch) -> None:
    _, state, reporter, _ = _run_vad_pipeline(
        tmp_path, monkeypatch, vad=False, mask=_long_pause_mask(), silent_speed=10.0
    )

    assert all(
        chunk[2] != pipeline.chunk_utils.LONG_PAUSE_SPEED_INDEX
        for chunk in state["chunks"]
    )
    assert not any(line.startswith("Long pauses:") for line in reporter.logs)


def test_long_pause_none_longer_than_threshold_is_logged(tmp_path, monkeypatch) -> None:
    _, state, reporter, _ = _run_vad_pipeline(
        tmp_path,
        monkeypatch,
        vad=False,
        mask=_long_pause_mask(),
        silent_speed=10.0,
        long_pause_speed=20.0,
        long_pause_seconds=60.0,
    )

    assert all(
        chunk[2] != pipeline.chunk_utils.LONG_PAUSE_SPEED_INDEX
        for chunk in state["chunks"]
    )
    assert "Long pauses: none longer than 60 s" in reporter.logs


def test_long_pause_not_faster_than_silent_is_skipped(tmp_path, monkeypatch) -> None:
    _, state, reporter, _ = _run_vad_pipeline(
        tmp_path,
        monkeypatch,
        vad=False,
        mask=_long_pause_mask(),
        silent_speed=10.0,
        long_pause_speed=5.0,
        long_pause_seconds=0.5,
    )

    assert all(
        chunk[2] != pipeline.chunk_utils.LONG_PAUSE_SPEED_INDEX
        for chunk in state["chunks"]
    )
    assert any(line.startswith("Long pauses: skipped") for line in reporter.logs)


def test_long_pause_runs_with_neutral_speeds(tmp_path, monkeypatch) -> None:
    _, state, _, _ = _run_vad_pipeline(
        tmp_path,
        monkeypatch,
        vad=False,
        mask=_long_pause_mask(),
        silent_speed=1.0,
        sounded_speed=1.0,
        long_pause_speed=20.0,
        long_pause_seconds=0.5,
    )

    assert state["chunks"] is not None
    assert any(
        chunk[2] == pipeline.chunk_utils.LONG_PAUSE_SPEED_INDEX
        for chunk in state["chunks"]
    )


def test_long_pause_keeps_remove_ranges_removed(tmp_path, monkeypatch) -> None:
    _, state, _, _ = _run_vad_pipeline(
        tmp_path,
        monkeypatch,
        vad=False,
        mask=_long_pause_mask(),
        silent_speed=10.0,
        long_pause_speed=20.0,
        long_pause_seconds=0.5,
        remove_ranges=((0.4, 0.5),),
    )

    kinds = {chunk[2] for chunk in state["chunks"]}
    assert pipeline.chunk_utils.LONG_PAUSE_SPEED_INDEX in kinds
    assert pipeline.chunk_utils.REMOVED_SPEED_INDEX in kinds


def test_output_name_marks_long_pause_only_run_as_speedup() -> None:
    name = pipeline._input_to_output_filename(
        Path("a.mp4"), silent_speed=1.0, sounded_speed=1.0, long_pause_speed=20.0
    )

    assert name.name == "a_speedup.mp4"


def test_output_name_ignores_long_pause_not_faster_than_silent() -> None:
    name = pipeline._input_to_output_filename(
        Path("a.mp4"), silent_speed=1.0, sounded_speed=1.0, long_pause_speed=1.0
    )

    assert name.name == "a_h264.mp4"


def test_resolve_output_path_passes_long_pause(tmp_path) -> None:
    options = ProcessingOptions(
        input_file=tmp_path / "a.mp4",
        silent_speed=1.0,
        sounded_speed=1.0,
        long_pause_speed=20.0,
    )

    assert pipeline.resolve_output_path(options).name == "a_speedup.mp4"
