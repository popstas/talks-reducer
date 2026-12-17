"""High-level pipeline orchestration for Talks Reducer."""

from __future__ import annotations

import math
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable, Dict, Optional

import numpy as np

from talks_reducer.version_utils import resolve_version

from . import audio as audio_utils
from . import chunks as chunk_utils
from . import spherical as spherical_utils
from . import vad as vad_utils
from . import wav_io as wavfile
from .cut_marks import normalize_ranges
from .ffmpeg import (
    HARDWARE_BACKEND_LABELS,
    build_audio_only_command,
    build_extract_audio_command,
    build_video_commands,
    detect_hardware_backend,
    get_ffmpeg_path,
    invalidate_hardware_backend_cache,
    normalize_video_codec,
    run_timed_ffmpeg_command,
)
from .models import ProcessingOptions, ProcessingResult
from .progress import NullProgressReporter, ProgressReporter
from .spherical import SphericalInfo
from .subprocess_utils import hidden_subprocess_kwargs


class ProcessingAborted(RuntimeError):
    """Raised when processing is cancelled by the caller."""


@dataclass
class PipelineDependencies:
    """Bundle of external dependencies used by :func:`speed_up_video`."""

    get_ffmpeg_path: Callable[[bool], str] = get_ffmpeg_path
    detect_hardware_backend: Callable[[str, str], str | None] = detect_hardware_backend
    invalidate_hardware_backend_cache: Callable[[str, str], None] = (
        invalidate_hardware_backend_cache
    )
    build_extract_audio_command: Callable[..., str] = build_extract_audio_command
    build_video_commands: Callable[..., tuple[str, str | None, bool]] = (
        build_video_commands
    )
    build_audio_only_command: Callable[..., str] = build_audio_only_command
    run_timed_ffmpeg_command: Callable[..., None] = run_timed_ffmpeg_command
    create_path: Callable[[Path], None] | None = None
    delete_path: Callable[[Path], None] | None = None
    probe_spherical: Callable[[Path], SphericalInfo | None] | None = None

    def __post_init__(self) -> None:
        if self.create_path is None:
            self.create_path = _create_path
        if self.delete_path is None:
            self.delete_path = _delete_path
        if self.probe_spherical is None:
            # Looked up now, not at class definition, so tests can stub it.
            self.probe_spherical = spherical_utils.probe_spherical


def _invoke_get_ffmpeg_path(
    getter: Callable[..., str], prefer_global: bool
) -> tuple[str, str]:
    """Call a ``get_ffmpeg_path`` dependency while handling legacy signatures.

    Some callables still expect the ``prefer_global`` flag as a positional
    argument, while newer implementations accept only a keyword. This helper
    normalises the call and reports which style ultimately succeeded.
    """

    try:
        path = getter(prefer_global=prefer_global)
    except TypeError as exc:
        # Fallback to positional calls when the dependency rejects the keyword
        # argument. Re-raise unexpected ``TypeError`` instances so we do not hide
        # bugs raised from within the callable itself.
        if "unexpected keyword" not in str(exc):
            raise
        path = getter(prefer_global)
        return path, "positional"

    return path, "keyword"


def _stop_requested(reporter: ProgressReporter | None) -> bool:
    """Return ``True`` when *reporter* indicates that processing should stop."""

    if reporter is None:
        return False

    flag = getattr(reporter, "stop_requested", None)
    if callable(flag):
        try:
            flag = flag()
        except Exception:  # pragma: no cover - defensive
            flag = False
    return bool(flag)


def _raise_if_stopped(
    reporter: ProgressReporter | None,
    *,
    temp_path: Path | None = None,
    dependencies: PipelineDependencies | None = None,
) -> None:
    """Abort processing when the user has requested a stop."""

    if not _stop_requested(reporter):
        return

    if temp_path is not None and temp_path.exists():
        if dependencies is not None:
            dependencies.delete_path(temp_path)
        else:
            _delete_path(temp_path)
    raise ProcessingAborted("Processing aborted by user request.")


def _scale_filter_part(
    options: ProcessingOptions,
    *,
    original_width: float,
    original_height: float,
    spherical_info: SphericalInfo | None,
    reporter: ProgressReporter,
) -> str | None:
    """Return the downscale filter for ``--small``, or ``None`` when not scaling.

    Flat videos get ``scale=-2:H``. Equirectangular 360° sources get a
    ``gblur`` + ``v360`` chain instead, because ``scale`` drops their Spherical
    Mapping metadata; other 360° projections still use ``scale`` and the loss
    is logged. A source already at the target height is not rescaled, which also
    keeps CUDA decoding on for it.
    """

    if not options.small:
        return None
    target_height = options.small_target_height or 720
    if target_height <= 0:
        target_height = 720
    if not (original_height > 0 and original_height > target_height):
        reporter.log(
            f"Keeping original resolution {int(original_height)}p (not larger than target {target_height}p)"
        )
        return None

    reporter.log(f"Scaling down from {int(original_height)}p to {target_height}p")
    if spherical_info is not None:
        if spherical_info.projection != spherical_utils.EQUIRECTANGULAR:
            reporter.log(
                "360° metadata will not be preserved: scaling a "
                f"{spherical_info.projection} projection is not supported."
            )
        elif original_width <= 0:
            reporter.log(
                "360° metadata will not be preserved: the source width is unknown."
            )
        else:
            return spherical_utils.spherical_scale_filter(
                int(original_width), int(original_height), target_height
            )
    return f"scale=-2:{target_height}"


def _build_scale_only_filter_graph(
    *,
    job_temp_path: Path,
    options: ProcessingOptions,
    original_height: int,
    frame_rate: float,
    reporter: ProgressReporter,
    original_width: float = 0.0,
    spherical_info: SphericalInfo | None = None,
) -> Path | None:
    """Write a filter graph that only rescales (when ``--small`` is requested).

    Used when no speed-based ``setpts`` filter is needed — either because the
    input has no audio stream, or because both speeds are 1.0. The graph also
    pins the output to ``frame_rate`` so sources with a misleading nominal
    ``r_frame_rate`` (e.g. ``120/1`` for ~30 fps content) don't cause ffmpeg to
    duplicate frames into the encoder. Returns the path to the filter script,
    or ``None`` if no filters are required.
    """

    filter_parts: list[str] = []
    scale_part = _scale_filter_part(
        options,
        original_width=original_width,
        original_height=original_height,
        spherical_info=spherical_info,
        reporter=reporter,
    )
    if scale_part:
        filter_parts.append(scale_part)

    if frame_rate and frame_rate > 0:
        filter_parts.append(f"fps={frame_rate}")

    if not filter_parts:
        return None

    filter_graph_path = job_temp_path / "filterGraph.txt"
    with open(filter_graph_path, "w", encoding="utf-8") as filter_graph_file:
        filter_graph_file.write(",".join(filter_parts))
    return filter_graph_path


def resolve_output_frame_rate(
    source_fps: float, max_frame_rate: Optional[float]
) -> float:
    """Return the frame rate the output is encoded at.

    The cap only lowers the rate: a source at or below *max_frame_rate* (within
    a small tolerance, so 59.94 fps under a 60 cap is kept) is left alone, and an
    unset or non-positive cap means "orig".
    """

    if max_frame_rate and max_frame_rate > 0 and source_fps > max_frame_rate + 1e-3:
        return float(max_frame_rate)
    return source_fps


def _speed_filter_graph(
    scale_part: Optional[str], source_fps: float, output_fps: float, expression: str
) -> str:
    """Build the speed-path filter graph text.

    The ``setpts`` expression indexes **source** frames (``N``) and divides by
    the link's frame rate, so the source-rate ``fps`` must precede it and the
    cap must follow it; lowering the rate first would shift every chunk edge.
    """

    escaped = expression.replace(",", "\\,")
    parts: list[str] = []
    if scale_part:
        parts.append(scale_part)
    parts.append(f"fps={source_fps}")
    parts.append(f"setpts={escaped}")
    if output_fps != source_fps:
        parts.append(f"fps={output_fps}")
    return ",".join(parts)


def _write_speed_filter_graph(
    updated_chunks: list[list[int]],
    *,
    job_temp_path: Path,
    options: ProcessingOptions,
    frame_rate: float,
    output_frame_rate: float,
    original_width: float,
    original_height: int,
    spherical_info: SphericalInfo | None,
    reporter: ProgressReporter,
) -> Path:
    """Write the ``setpts`` filter script that retimes *updated_chunks*.

    Shared by inputs whose chunks come from their audio and by inputs without
    audio, whose single sounded chunk is synthesised from the frame count.
    """

    expression = chunk_utils.get_tree_expression(updated_chunks)
    scale_part = _scale_filter_part(
        options,
        original_width=original_width,
        original_height=original_height,
        spherical_info=spherical_info,
        reporter=reporter,
    )
    filter_graph_path = job_temp_path / "filterGraph.txt"
    with open(filter_graph_path, "w", encoding="utf-8") as filter_graph_file:
        filter_graph_file.write(
            _speed_filter_graph(scale_part, frame_rate, output_frame_rate, expression)
        )
    return filter_graph_path


def _scale_output_frames(frames: int, source_fps: float, output_fps: float) -> int:
    """Convert a source-rate frame count into output frames under an fps cap."""

    if frames <= 0 or source_fps <= 0 or output_fps >= source_fps:
        return frames
    return int(math.ceil(frames * output_fps / source_fps))


def _resolve_trim(
    options: ProcessingOptions,
    original_duration: float,
    frame_count: int,
    frame_rate: float,
    reporter: ProgressReporter,
) -> tuple[float, float, float, int]:
    """Resolve the requested keep-range trim against the source metadata.

    Returns ``(cut_start, cut_end, effective_duration, effective_frame_count)``
    where ``cut_start``/``cut_end`` are the (clamped) values to feed the FFmpeg
    command builders and the effective duration/frame count describe the trimmed
    span used for progress and final-encode estimation. When no trim is
    requested — or the requested range would yield a non-positive span — the
    original duration/frame count are returned and no trim is applied (a warning
    is logged for invalid ranges) so behaviour stays byte-for-byte unchanged.
    """

    cut_start = max(0.0, float(getattr(options, "cut_start_seconds", 0.0) or 0.0))
    cut_end = max(0.0, float(getattr(options, "cut_end_seconds", 0.0) or 0.0))

    if cut_start <= 0 and cut_end <= 0:
        return 0.0, 0.0, original_duration, frame_count

    if original_duration > 0:
        if cut_start >= original_duration:
            reporter.log(
                "Cut start {start:.2f}s is at or beyond the video duration "
                "{dur:.2f}s; ignoring trim.".format(
                    start=cut_start, dur=original_duration
                )
            )
            return 0.0, 0.0, original_duration, frame_count

        effective_end = cut_end if cut_end > 0 else original_duration
        if effective_end > original_duration:
            reporter.log(
                "Cut end {end:.2f}s exceeds the video duration {dur:.2f}s; "
                "capping at end of file.".format(end=cut_end, dur=original_duration)
            )
            effective_end = original_duration
            cut_end = original_duration

        if effective_end <= cut_start:
            reporter.log(
                "Cut range [{start:.2f}s, {end:.2f}s] is empty; ignoring trim.".format(
                    start=cut_start, end=effective_end
                )
            )
            return 0.0, 0.0, original_duration, frame_count

        effective_duration = effective_end - cut_start
    else:
        if cut_end > 0 and cut_end <= cut_start:
            reporter.log(
                "Cut range [{start:.2f}s, {end:.2f}s] is empty; ignoring trim.".format(
                    start=cut_start, end=cut_end
                )
            )
            return 0.0, 0.0, original_duration, frame_count
        effective_duration = (cut_end - cut_start) if cut_end > 0 else original_duration

    if frame_rate > 0 and effective_duration > 0:
        effective_frame_count = int(math.ceil(effective_duration * frame_rate))
    else:
        effective_frame_count = frame_count

    reporter.log(
        "Trimming to keep-range [{start:.2f}s, {end}] (effective duration "
        "{dur:.2f}s).".format(
            start=cut_start,
            end=("{:.2f}s".format(cut_end) if cut_end > 0 else "end of file"),
            dur=effective_duration,
        )
    )
    return cut_start, cut_end, effective_duration, effective_frame_count


def _resolve_remove_ranges(
    options: ProcessingOptions,
    cut_start: float,
    effective_duration: float,
    reporter: ProgressReporter,
) -> list[tuple[float, float]]:
    """Return the remove ranges in the timeline of the trimmed input.

    Ranges are given in seconds of the input file; the keep-range trim starts
    the processed audio at ``cut_start``, so each range is shifted by it and
    clipped to ``[0, effective_duration]``. Ranges left empty are dropped and
    counted in the log.
    """

    ranges = normalize_ranges(getattr(options, "remove_ranges", ()) or ())
    if not ranges:
        return []

    shifted: list[tuple[float, float]] = []
    dropped = 0
    for start, end in ranges:
        start = max(0.0, start - cut_start)
        end = end - cut_start
        if effective_duration > 0:
            end = min(end, effective_duration)
        if end <= start:
            dropped += 1
            continue
        shifted.append((start, end))

    if dropped:
        reporter.log(f"Ignoring {dropped} remove range(s) outside the kept fragment")
    if shifted:
        total = sum(end - start for start, end in shifted)
        reporter.log(f"Removing {len(shifted)} fragment(s), {total:.2f}s in total")
    return shifted


def _load_vad_engine(
    job_temp_path: Path,
    dependencies: PipelineDependencies,
) -> vad_utils.VadEngine:
    """Load the VAD engine before any audio is extracted.

    Loading first makes a missing or broken engine fail in a moment instead of
    after a long extraction. ``VadUnavailableError`` still propagates -- a
    missing engine must fail the run rather than silently fall back to loudness
    detection -- but the job's temp folder is removed first, like the pipeline's
    other early exits.
    """

    try:
        return vad_utils.load_engine()
    except Exception:
        dependencies.delete_path(job_temp_path)
        raise


def _apply_long_pauses(
    options: ProcessingOptions,
    chunks: list[list[int]],
    frame_rate: float,
    reporter: ProgressReporter,
) -> list[list[int]]:
    """Tag long silent stretches with the long-pause speed and log the outcome.

    Every call logs a line starting with ``Long pauses:``; the remote client
    relies on it to tell a server that applied the setting from one that
    silently dropped it. A long-pause speed that is not faster than the silent
    speed is skipped, since long pauses would otherwise play slower than short
    ones.
    """

    speed = float(options.long_pause_speed or 0.0)
    if speed <= options.silent_speed:
        reporter.log(
            f"Long pauses: skipped, x{speed:g} is not faster than silent "
            f"x{options.silent_speed:g}"
        )
        return chunks
    seconds = float(options.long_pause_seconds)
    result = chunk_utils.apply_long_pauses(
        chunks,
        max(1, int(math.ceil(seconds * frame_rate))),
        int(round(chunk_utils.LONG_PAUSE_SOUND_TOLERANCE_SECONDS * frame_rate)),
    )
    long_chunks = [
        chunk for chunk in result if chunk[2] == chunk_utils.LONG_PAUSE_SPEED_INDEX
    ]
    if not long_chunks:
        reporter.log(f"Long pauses: none longer than {seconds:g} s")
        return result
    frames = sum(chunk[1] - chunk[0] for chunk in long_chunks)
    minutes = frames / frame_rate / 60.0 if frame_rate > 0 else 0.0
    count = len(long_chunks)
    noun = "stretch" if count == 1 else "stretches"
    reporter.log(f"Long pauses: {count} {noun}, {minutes:.1f} min at x{speed:g}")
    return result


def _detect_voice_mask(
    options: ProcessingOptions,
    engine: vad_utils.VadEngine,
    audio_data: np.ndarray,
    sample_rate: int,
    frame_rate: float,
    frame_count: int,
    reporter: ProgressReporter,
) -> np.ndarray:
    """Return the per-frame speech mask produced by Silero VAD.

    *engine* comes from :func:`_load_vad_engine`, loaded before extraction; its
    hop size sets the progress total.
    """

    settings = vad_utils.VadSettings(
        threshold=options.vad_threshold,
        padding_ms=options.vad_padding_ms,
        min_silence_ms=options.vad_min_silence_ms,
    )
    samples_16k = math.ceil(
        audio_data.shape[0] * vad_utils.VAD_SAMPLE_RATE / sample_rate
    )
    total_windows = vad_utils.count_windows(samples_16k, engine.hop_samples)

    with reporter.task(
        desc="Voice detection:", total=total_windows, unit="windows"
    ) as vad_task:
        result = vad_utils.detect_voice_frames(
            audio_data,
            sample_rate,
            frame_rate,
            frame_count,
            settings,
            engine=engine,
            progress=vad_task.advance,
        )

    reporter.log(
        f"Voice detection ({result.engine}): {result.seconds:.1f} s, "
        f"speech {result.speech_ratio:.0%} of audio"
    )
    return result.mask


def resolve_output_path(options: ProcessingOptions, source: Path | None = None) -> Path:
    """Return the output path *options* writes to.

    ``source`` overrides the file the name is derived from, which is what lets
    a glued temporary file produce the output name of the first original part
    instead of one buried in the temporary directory.
    """

    if options.output_file:
        return Path(options.output_file)

    return _input_to_output_filename(
        Path(source or options.input_file),
        options.small,
        options.small_target_height,
        optimize=options.optimize,
        video_codec=options.video_codec,
        add_codec_suffix=options.add_codec_suffix,
        silent_speed=options.silent_speed,
        sounded_speed=options.sounded_speed,
        prefer_clean_audio_name=True,
        has_cut=bool(getattr(options, "remove_ranges", ())),
        long_pause_speed=options.long_pause_speed,
    )


def speed_up_video(
    options: ProcessingOptions,
    reporter: ProgressReporter | None = None,
    dependencies: PipelineDependencies | None = None,
) -> ProcessingResult:
    """Speed up a video by shortening silent sections while keeping sounded sections intact."""

    reporter = reporter or NullProgressReporter()
    dependencies = dependencies or PipelineDependencies()

    input_path = Path(options.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    ffmpeg_path, ffmpeg_call_style = _invoke_get_ffmpeg_path(
        dependencies.get_ffmpeg_path,
        options.prefer_global_ffmpeg,
    )
    preference_label = (
        "global PATH" if options.prefer_global_ffmpeg else "bundled/static"
    )
    reporter.log(
        (
            "FFmpeg preference: {preference} (resolved via {style} call -> {path})"
        ).format(
            preference=preference_label,
            style=ffmpeg_call_style,
            path=ffmpeg_path,
        )
    )

    output_path = resolve_output_path(options)

    base_temp_path = Path(options.temp_folder)
    dependencies.create_path(base_temp_path)
    job_temp_path = Path(tempfile.mkdtemp(prefix="job_", dir=os.fspath(base_temp_path)))

    metadata = _extract_video_metadata(input_path, options.frame_rate)
    frame_rate = metadata["frame_rate"]
    original_duration = metadata["duration"]
    frame_count = metadata.get("frame_count", 0)
    original_width = metadata.get("width", 0)
    original_height = metadata.get("height", 0)

    # Audio-only inputs report no video stream (zero dimensions, no frames) and
    # therefore no frame rate; fall back to a sane default so the chunk/sample
    # math stays valid.
    has_video_stream = original_width > 0 or original_height > 0 or frame_count > 0
    if not frame_rate or frame_rate <= 0:
        frame_rate = 30.0

    app_version = resolve_version()
    if app_version and app_version != "unknown":
        reporter.log(f"talks-reducer v{app_version}")

    reporter.log(
        (
            "Source metadata: duration: {duration:.2f}s, frame rate: {fps:.3f} fps,"
            " frames: {frames}, resolution: {width}x{height}"
        ).format(
            duration=original_duration,
            fps=frame_rate,
            frames=frame_count if frame_count > 0 else "unknown",
            width=original_width if original_width > 0 else "unknown",
            height=original_height if original_height > 0 else "unknown",
        )
    )

    (
        cut_start_seconds,
        cut_end_seconds,
        effective_duration,
        effective_frame_count,
    ) = _resolve_trim(
        options,
        original_duration,
        frame_count,
        frame_rate,
        reporter,
    )
    remove_ranges = _resolve_remove_ranges(
        options, cut_start_seconds, effective_duration, reporter
    )

    if options.optimize:
        reporter.log("Optimized encoding enabled")
    else:
        reporter.log("Optimization disabled: using speed-focused encoder preset")
    if options.small:
        target_height = options.small_target_height or 720
        if target_height <= 0:
            target_height = 720
        reporter.log("Small mode scaling to %dp" % target_height)

    is_mp3_output = str(options.video_codec).strip().lower() == "mp3"
    output_frame_rate = resolve_output_frame_rate(frame_rate, options.max_frame_rate)
    if output_frame_rate != frame_rate and has_video_stream and not is_mp3_output:
        reporter.log(
            f"Capping frame rate from {frame_rate:.3f} to {output_frame_rate:g} fps"
        )
    spherical_info = (
        dependencies.probe_spherical(input_path)
        if has_video_stream and not is_mp3_output
        else None
    )
    if spherical_info is not None:
        reporter.log(f"360° video detected ({spherical_info.projection})")

    # Audio-only inputs can only produce the audio-only mp3 output; every other
    # codec needs a video stream to render.
    if not has_video_stream and not is_mp3_output:
        dependencies.delete_path(job_temp_path)
        raise ValueError(
            "input has no video stream; select the mp3 codec to process audio-only files"
        )

    # Check if the video has an audio stream
    has_audio = audio_utils.has_audio_stream(os.fspath(input_path))
    # Without audio there is no silence to find, so the whole video counts as
    # sounded: only the sounded speed and remove ranges can change it.
    no_audio_speedup = not has_audio and (
        not math.isclose(options.sounded_speed, 1.0, rel_tol=1e-9, abs_tol=1e-9)
        or bool(remove_ranges)
    )
    if not has_audio:
        if is_mp3_output:
            dependencies.delete_path(job_temp_path)
            raise ValueError("mp3 output requires an audio stream")
        if no_audio_speedup:
            reporter.log(
                "No audio stream found. Speeding up the whole video at the "
                f"sounded speed ({options.sounded_speed:g}x)."
            )
        else:
            reporter.log(
                "No audio stream found. Video will be re-encoded without speed modification."
            )
        if options.vad:
            reporter.log("Voice detection skipped: no audio stream.")

    # Detected per codec (not every GPU encodes AV1) and only once the job is
    # known to need a video encode, so mp3 exports never spawn a probe.
    encode_codec = normalize_video_codec(options.video_codec)
    hardware_backend = (
        None
        if is_mp3_output
        else dependencies.detect_hardware_backend(encode_codec, ffmpeg_path)
    )
    gpu_backend: str | None = (
        HARDWARE_BACKEND_LABELS.get(hardware_backend) if hardware_backend else None
    )

    neutral_speeds = (
        math.isclose(options.silent_speed, 1.0, rel_tol=1e-9, abs_tol=1e-9)
        and math.isclose(options.sounded_speed, 1.0, rel_tol=1e-9, abs_tol=1e-9)
        and options.long_pause_speed is None
    )

    hwaccel = (
        ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
        if hardware_backend == "cuda"
        else []
    )
    process_callback = getattr(reporter, "process_callback", None)
    stop_cb: Callable[[], bool] | None = None
    if hasattr(reporter, "stop_requested") and callable(reporter.stop_requested):
        stop_cb = reporter.stop_requested
    estimated_total_frames = effective_frame_count
    if estimated_total_frames <= 0 and effective_duration > 0 and frame_rate > 0:
        estimated_total_frames = int(math.ceil(effective_duration * frame_rate))

    audio_new_path: Path | None = None
    filter_graph_path: Path | None = None
    updated_chunks: list[list[int]] = []
    max_audio_volume = 0.0

    if has_audio and (not neutral_speeds or remove_ranges):
        # Process with audio-based speed modification
        audio_bitrate = "128k" if options.optimize else "160k"
        audio_wav = job_temp_path / "audio.wav"
        extraction_sample_rate = options.sample_rate
        vad_engine = (
            _load_vad_engine(job_temp_path, dependencies) if options.vad else None
        )

        extract_command = dependencies.build_extract_audio_command(
            os.fspath(input_path),
            os.fspath(audio_wav),
            extraction_sample_rate,
            audio_bitrate,
            hwaccel,
            ffmpeg_path=ffmpeg_path,
            cut_start_seconds=cut_start_seconds,
            cut_end_seconds=cut_end_seconds,
        )

        _raise_if_stopped(reporter, temp_path=job_temp_path, dependencies=dependencies)
        reporter.log("Extracting audio...")

        if estimated_total_frames > 0:
            reporter.log(f"Extract audio target frames: {estimated_total_frames}")
        else:
            reporter.log("Extract audio target frames: unknown")

        dependencies.run_timed_ffmpeg_command(
            extract_command,
            reporter=reporter,
            total=estimated_total_frames if estimated_total_frames > 0 else None,
            unit="frames",
            desc="Extracting audio:",
            process_callback=process_callback,
            stop_requested=stop_cb,
        )

        wav_sample_rate, audio_data = wavfile.read(os.fspath(audio_wav))
        audio_data = _ensure_two_dimensional(audio_data)
        audio_sample_count = audio_data.shape[0]
        max_audio_volume = audio_utils.get_max_volume(audio_data)

        reporter.log(f"Max Audio Volume: {max_audio_volume}")

        samples_per_frame = wav_sample_rate / frame_rate
        audio_frame_count = int(math.ceil(audio_sample_count / samples_per_frame))

        _raise_if_stopped(reporter, temp_path=job_temp_path, dependencies=dependencies)

        if vad_engine is not None:
            has_loud_audio = _detect_voice_mask(
                options,
                vad_engine,
                audio_data,
                wav_sample_rate,
                frame_rate,
                audio_frame_count,
                reporter,
            )
        else:
            has_loud_audio = chunk_utils.detect_loud_frames(
                audio_data,
                audio_frame_count,
                samples_per_frame,
                max_audio_volume,
                options.silent_threshold,
            )

        chunks, _ = chunk_utils.build_chunks(has_loud_audio, options.frame_spreadage)
        if options.long_pause_speed is not None:
            chunks = _apply_long_pauses(options, chunks, frame_rate, reporter)
        if remove_ranges:
            chunks = chunk_utils.apply_remove_ranges(chunks, remove_ranges, frame_rate)

        reporter.log(f"Processing {len(chunks)} chunks...")

        _raise_if_stopped(reporter, temp_path=job_temp_path, dependencies=dependencies)

        # Index 2 is chunk_utils.REMOVED_SPEED_INDEX: removed fragments emit
        # nothing. Index 3 is chunk_utils.LONG_PAUSE_SPEED_INDEX.
        new_speeds = [
            options.silent_speed,
            options.sounded_speed,
            math.inf,
            options.long_pause_speed or options.silent_speed,
        ]
        # Counted in chunks: see ``process_audio_chunks`` for why sample counts
        # stopped tracking elapsed time.
        audio_chunk_total = len(chunks) if chunks else None
        with reporter.task(
            desc="Audio processing:",
            total=audio_chunk_total,
            unit="chunks",
        ) as audio_task:
            output_audio_data, updated_chunks = audio_utils.process_audio_chunks(
                audio_data,
                chunks,
                samples_per_frame,
                new_speeds,
                options.audio_fade_envelope_size,
                max_audio_volume,
                progress_callback=audio_task.advance,
                check_stop=lambda: _raise_if_stopped(
                    reporter, temp_path=job_temp_path, dependencies=dependencies
                ),
            )

        audio_new_path = job_temp_path / "audioNew.wav"
        # Use the sample rate that was actually used for processing
        output_sample_rate = extraction_sample_rate
        wavfile.write(
            os.fspath(audio_new_path),
            output_sample_rate,
            _prepare_output_audio(output_audio_data),
        )

        _raise_if_stopped(reporter, temp_path=job_temp_path, dependencies=dependencies)

        filter_graph_path = _write_speed_filter_graph(
            updated_chunks,
            job_temp_path=job_temp_path,
            options=options,
            frame_rate=frame_rate,
            output_frame_rate=output_frame_rate,
            original_width=original_width,
            original_height=original_height,
            spherical_info=spherical_info,
            reporter=reporter,
        )
    elif no_audio_speedup:
        chunks = [[0, max(0, estimated_total_frames), 1]]
        if remove_ranges:
            chunks = chunk_utils.apply_remove_ranges(chunks, remove_ranges, frame_rate)
        updated_chunks = chunk_utils.map_chunks_to_output_frames(
            chunks,
            [
                options.silent_speed,
                options.sounded_speed,
                math.inf,
                options.silent_speed,
            ],
        )
        filter_graph_path = _write_speed_filter_graph(
            updated_chunks,
            job_temp_path=job_temp_path,
            options=options,
            frame_rate=frame_rate,
            output_frame_rate=output_frame_rate,
            original_width=original_width,
            original_height=original_height,
            spherical_info=spherical_info,
            reporter=reporter,
        )
    else:
        if has_audio and neutral_speeds:
            reporter.log(
                "Speeds are 1.0 — skipping audio processing, passing original audio through."
            )
        filter_graph_path = _build_scale_only_filter_graph(
            job_temp_path=job_temp_path,
            options=options,
            original_height=original_height,
            frame_rate=output_frame_rate,
            reporter=reporter,
            original_width=original_width,
            spherical_info=spherical_info,
        )

    keep_input_audio = has_audio and neutral_speeds and not remove_ranges
    if is_mp3_output:
        # Audio-only render: encode the processed WAV (trim/speed already baked
        # in) when available, otherwise the original input with trim applied.
        command_str = dependencies.build_audio_only_command(
            os.fspath(input_path),
            os.fspath(audio_new_path) if audio_new_path else None,
            os.fspath(output_path),
            ffmpeg_path=ffmpeg_path,
            cut_start_seconds=cut_start_seconds,
            cut_end_seconds=cut_end_seconds,
        )
        fallback_command_str = None
        use_gpu_encoder = False
    else:
        command_str, fallback_command_str, use_gpu_encoder = (
            dependencies.build_video_commands(
                os.fspath(input_path),
                os.fspath(audio_new_path) if audio_new_path else None,
                os.fspath(filter_graph_path) if filter_graph_path else None,
                os.fspath(output_path),
                ffmpeg_path=ffmpeg_path,
                hardware_backend=hardware_backend,
                optimize=options.optimize,
                small=options.small,
                frame_rate=output_frame_rate,
                keyframe_interval_seconds=options.keyframe_interval_seconds,
                video_codec=options.video_codec,
                keep_input_audio=keep_input_audio,
                cut_start_seconds=cut_start_seconds,
                cut_end_seconds=cut_end_seconds,
                preserve_spherical=spherical_info is not None,
            )
        )
    # Logged only once the plan is known: a backend can be available yet unused,
    # because not every codec is faster on it.
    reporter.log(
        "Processing on: {}".format(f"GPU ({gpu_backend})" if use_gpu_encoder else "CPU")
    )
    reporter.log(
        (
            "Encoder plan: codec={codec} | GPU backend available={backend} | "
            "using GPU encoder={using_gpu} | fallback prepared={has_fallback}"
        ).format(
            codec=options.video_codec,
            backend=gpu_backend or "none",
            using_gpu=use_gpu_encoder,
            has_fallback=bool(fallback_command_str),
        )
    )

    output_dir = output_path.parent.resolve()
    if output_dir and not output_dir.exists():
        reporter.log(f"Creating output directory: {output_dir}")
        output_dir.mkdir(parents=True, exist_ok=True)

    reporter.log("\nExecuting FFmpeg command:")
    reporter.log(command_str)

    if has_audio and audio_new_path and not audio_new_path.exists():
        dependencies.delete_path(job_temp_path)
        raise FileNotFoundError("Audio intermediate file was not generated")

    if filter_graph_path and not filter_graph_path.exists():
        dependencies.delete_path(job_temp_path)
        raise FileNotFoundError("Filter graph file was not generated")

    _raise_if_stopped(reporter, temp_path=job_temp_path, dependencies=dependencies)

    try:
        if updated_chunks:
            final_total_frames = updated_chunks[-1][3] if updated_chunks else 0
        else:
            # No retiming - use the (possibly trimmed) effective frame count
            final_total_frames = (
                effective_frame_count if effective_frame_count > 0 else 0
            )
            if final_total_frames <= 0 and effective_duration > 0 and frame_rate > 0:
                final_total_frames = int(math.ceil(effective_duration * frame_rate))

        final_total_frames = _scale_output_frames(
            final_total_frames, frame_rate, output_frame_rate
        )

        if final_total_frames > 0:
            reporter.log(f"Final encode target frames: {final_total_frames}")
            if output_frame_rate > 0:
                final_duration_seconds = final_total_frames / output_frame_rate
                reporter.log(
                    (
                        "Final encode target duration: {duration:.2f}s at {fps:.3f} fps"
                    ).format(duration=final_duration_seconds, fps=output_frame_rate)
                )
            else:
                reporter.log(
                    "Final encode target duration: unknown (missing frame rate)"
                )
        else:
            reporter.log("Final encode target frames: unknown")

        total_frames_arg = final_total_frames if final_total_frames > 0 else None

        dependencies.run_timed_ffmpeg_command(
            command_str,
            reporter=reporter,
            total=total_frames_arg,
            unit="frames",
            desc="Generating final:",
            process_callback=process_callback,
            stop_requested=stop_cb,
        )
    except subprocess.CalledProcessError:
        if fallback_command_str:
            _raise_if_stopped(
                reporter, temp_path=job_temp_path, dependencies=dependencies
            )

            if use_gpu_encoder:
                reporter.log(
                    f"{gpu_backend} encoding failed, retrying with CPU encoder..."
                )
                # The cached detection said this GPU works; it just did not.
                dependencies.invalidate_hardware_backend_cache(
                    encode_codec, ffmpeg_path
                )
            else:
                reporter.log(
                    "Primary encoder failed, retrying with fallback settings..."
                )
            if final_total_frames > 0:
                reporter.log(
                    f"Final encode target frames (fallback): {final_total_frames}"
                )
            else:
                reporter.log("Final encode target frames (fallback): unknown")
            if final_total_frames > 0 and output_frame_rate > 0:
                reporter.log(
                    (
                        "Final encode target duration (fallback): {duration:.2f}s at {fps:.3f} fps"
                    ).format(
                        duration=final_total_frames / output_frame_rate,
                        fps=output_frame_rate,
                    )
                )
            reporter.log("Executing FFmpeg fallback command:")
            reporter.log(fallback_command_str)
            dependencies.run_timed_ffmpeg_command(
                fallback_command_str,
                reporter=reporter,
                total=total_frames_arg,
                unit="frames",
                desc="Generating final (fallback):",
                process_callback=process_callback,
                stop_requested=stop_cb,
            )
            # The fallback plan is always the CPU encoder, so the reported
            # backend must not keep claiming the GPU was used.
            use_gpu_encoder = False
            gpu_backend = None
        else:
            raise
    finally:
        dependencies.delete_path(job_temp_path)

    output_metadata = _extract_video_metadata(output_path, output_frame_rate)
    output_duration = output_metadata.get("duration", 0.0)
    time_ratio = output_duration / original_duration if original_duration > 0 else None

    input_size = input_path.stat().st_size if input_path.exists() else 0
    output_size = output_path.stat().st_size if output_path.exists() else 0
    size_ratio = (output_size / input_size) if input_size > 0 else None

    return ProcessingResult(
        input_file=input_path,
        output_file=output_path,
        frame_rate=output_frame_rate,
        original_duration=original_duration,
        output_duration=output_duration,
        chunk_count=len(updated_chunks) if updated_chunks else 0,
        used_gpu=use_gpu_encoder,
        gpu_backend=gpu_backend if use_gpu_encoder else None,
        max_audio_volume=max_audio_volume,
        time_ratio=time_ratio,
        size_ratio=size_ratio,
    )


_DEFAULT_SILENT_SPEED = ProcessingOptions.__dataclass_fields__[  # type: ignore[index]
    "silent_speed"
].default
_DEFAULT_SOUNDED_SPEED = ProcessingOptions.__dataclass_fields__[  # type: ignore[index]
    "sounded_speed"
].default


def _normalize_speed(value: float | None, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):  # pragma: no cover - defensive fallback
        return fallback


def _input_to_output_filename(
    filename: Path,
    small: bool = False,
    small_target_height: int | None = None,
    *,
    optimize: bool = True,
    video_codec: str | None = None,
    add_codec_suffix: bool = False,
    silent_speed: float | None = None,
    sounded_speed: float | None = None,
    prefer_clean_audio_name: bool = False,
    has_cut: bool = False,
    long_pause_speed: float | None = None,
) -> Path:
    dot_index = filename.name.rfind(".")
    normalized_silent = _normalize_speed(silent_speed, _DEFAULT_SILENT_SPEED)
    normalized_sounded = _normalize_speed(sounded_speed, _DEFAULT_SOUNDED_SPEED)
    neutral_silent = math.isclose(normalized_silent, 1.0, rel_tol=1e-9, abs_tol=1e-9)
    neutral_sounded = math.isclose(normalized_sounded, 1.0, rel_tol=1e-9, abs_tol=1e-9)
    # A long-pause speed the pipeline actually applies speeds the video up even
    # when both regular speeds are 1, so the name must not collide with a plain
    # compress run (``_h264``) or be mistaken for an unprocessed recording.
    long_pause_applies = (
        long_pause_speed is not None and float(long_pause_speed) > normalized_silent
    )
    include_speed_marker = (
        not (neutral_silent and neutral_sounded) or long_pause_applies
    )

    normalized_codec = str(video_codec or "h264").strip().lower()
    is_audio_only = normalized_codec == "mp3"
    force_codec_suffix = not include_speed_marker and not small and not has_cut
    include_codec_suffix = (
        (add_codec_suffix or force_codec_suffix)
        and normalized_codec
        and not is_audio_only
    )

    suffix_tokens: list[str] = []

    if include_speed_marker:
        suffix_tokens.append("speedup")

    if small:
        suffix_tokens.append("small")

    if small and small_target_height in (480, 1080):
        suffix_tokens.append(str(small_target_height))

    if not optimize and not small:
        suffix_tokens.append("fast")

    if has_cut:
        suffix_tokens.append("cut")

    if include_codec_suffix:
        suffix_tokens.append(normalized_codec)

    suffix = f"_{'_'.join(suffix_tokens)}" if suffix_tokens else ""
    extension = ".mp3" if is_audio_only else ".mp4"
    stem = filename.name[:dot_index] if dot_index != -1 else filename.name

    if prefer_clean_audio_name and is_audio_only and suffix_tokens:
        # Audio extraction keeps the input's clean name when it is not taken;
        # an mp3 input occupies that name itself, so the suffixed fallback
        # also protects the source file from being overwritten.
        candidate = filename.with_name(stem + extension)
        if not candidate.exists():
            return candidate

    return filename.with_name(stem + suffix + extension)


def _create_path(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:  # pragma: no cover - defensive logging
        raise AssertionError(
            "Creation of the directory failed. (The TEMP folder may already exist. Delete or rename it, and try again.)"
        ) from exc


def _delete_path(path: Path) -> None:
    import time
    from shutil import rmtree

    if not path.exists():
        return

    try:
        rmtree(path, ignore_errors=False)
        for i in range(5):
            if not path.exists():
                return
            time.sleep(0.01 * i)
    except OSError as exc:  # pragma: no cover - defensive logging
        print(f"Deletion of the directory {path} failed")
        print(exc)


FRAME_RATE_MAX_DENOMINATOR = 1001


def normalize_frame_rate(numerator: int, denominator: int, *, fallback: float) -> float:
    """Return ``numerator/denominator`` snapped to a rate encoders accept.

    A stream-copied concat (FFmpeg 5.0's demuxer in particular) can report an
    ``avg_frame_rate`` such as ``130631680/4354391`` for 30 fps footage. Fed
    into the ``fps`` filter, that becomes a rational with huge terms which
    ``hevc_qsv`` rejects ("Current frame rate is unsupported"), forcing the CPU
    fallback. Limiting the denominator to 1001 snaps that noise to ``30`` while
    keeping the NTSC rates (``30000/1001`` …) exact. A zero term returns
    *fallback*.
    """

    if numerator <= 0 or denominator <= 0:
        return fallback
    snapped = Fraction(numerator, denominator).limit_denominator(
        FRAME_RATE_MAX_DENOMINATOR
    )
    return float(snapped)


def _extract_video_metadata(input_file: Path, frame_rate: float) -> Dict[str, float]:
    from .ffmpeg import get_ffprobe_path

    ffprobe_path = get_ffprobe_path()
    command = [
        ffprobe_path,
        "-i",
        os.fspath(input_file),
        "-hide_banner",
        "-loglevel",
        "error",
        "-select_streams",
        "v",
        "-show_entries",
        "format=duration:stream=avg_frame_rate,nb_frames,width,height",
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        **hidden_subprocess_kwargs(),
    )
    stdout = result.stdout

    match_frame_rate = re.search(r"frame_rate=(\d+)/(\d+)", str(stdout))
    if match_frame_rate is not None:
        frame_rate = normalize_frame_rate(
            int(match_frame_rate.group(1)),
            int(match_frame_rate.group(2)),
            fallback=frame_rate,
        )

    match_duration = re.search(r"duration=([\d.]*)", str(stdout))
    original_duration = float(match_duration.group(1)) if match_duration else 0.0

    match_frames = re.search(r"nb_frames=(\d+)", str(stdout))
    frame_count = int(match_frames.group(1)) if match_frames else 0

    match_width = re.search(r"width=(\d+)", str(stdout))
    width = int(match_width.group(1)) if match_width else 0

    match_height = re.search(r"height=(\d+)", str(stdout))
    height = int(match_height.group(1)) if match_height else 0

    return {
        "frame_rate": frame_rate,
        "duration": original_duration,
        "frame_count": frame_count,
        "width": float(width),
        "height": float(height),
    }


def _ensure_two_dimensional(audio_data: np.ndarray) -> np.ndarray:
    if audio_data.ndim == 1:
        return audio_data[:, np.newaxis]
    return audio_data


def _prepare_output_audio(output_audio_data: np.ndarray) -> np.ndarray:
    if output_audio_data.ndim == 2 and output_audio_data.shape[1] == 1:
        return output_audio_data[:, 0]
    return output_audio_data
