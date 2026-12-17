# Speed Up Videos Without Audio Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A video with no audio stream is sped up by `sounded_speed` (and honours remove ranges) instead of being re-encoded at 1×.

**Architecture:** When the input has no audio, the pipeline synthesises one sounded chunk covering every (trimmed) frame, applies remove ranges to it, maps it to output frames with a new pure helper in `chunks.py`, and writes the same `setpts` filter graph the audio path writes. No audio intermediate is produced, so the encode stays video-only.

**Tech Stack:** Python, FFmpeg filter scripts, pytest.

**Spec:** `docs/superpowers/specs/2026-12-17-no-audio-speedup-design.md`

## Global Constraints

- Speed path for no-audio inputs only when `sounded_speed` ≠ 1 (`math.isclose(..., 1.0, abs_tol=1e-9)`) or `remove_ranges` is non-empty; otherwise the existing scale-only graph is unchanged.
- Chunk speed index `1` = sounded, `2` = `REMOVED_SPEED_INDEX` (speed `math.inf`, zero output frames).
- mp3 output without audio still raises `ValueError("mp3 output requires an audio stream")`.
- Run `black` and `isort` before each commit; use `.venv`.

## Review Focus

- Silent input on default options (silent 4, sounded 1): filter text must stay exactly `fps=30.0` (existing spherical/trim tests already pin this — they must stay green untouched).
- Silent input with a cut trim and sounded 2: frame count comes from the trimmed span (3 s × 30 fps = 90 → 45 output frames).
- Remove range covering the whole input: output frame count 0 must not crash the expression builder (`get_tree_expression` handles zero-length chunks as `PTS`).
- Long pause speed set on a silent input with sounded 1: no speed path (long pause has no silences to act on).
- `vad=True` on a silent input: no engine load, no error.

---

### Task 1: Output-frame mapping helper

**Files:**
- Modify: `talks_reducer/chunks.py` (add function, export in `__all__`)
- Test: `tests/test_chunks.py`

**Interfaces:**
- Produces: `map_chunks_to_output_frames(chunks: Sequence[Sequence[int]], speeds: Sequence[float]) -> List[List[int]]` — input chunks `[start, end, speed_index]`, output `[start, end, out_start, out_end]`, same shape `audio.process_audio_chunks` returns. Running pointer in (float) output frames: a chunk adds `(end - start) / speeds[index]` (0 for `math.inf`); `out_start = ceil(pointer_before)`, `out_end = ceil(pointer_after)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_map_chunks_to_output_frames_halves_sounded_chunk():
    assert chunks.map_chunks_to_output_frames([[0, 300, 1]], [4.0, 2.0, math.inf, 4.0]) == [[0, 300, 0, 150]]

def test_map_chunks_to_output_frames_collapses_removed_piece():
    result = chunks.map_chunks_to_output_frames(
        [[0, 100, 1], [100, 200, 2], [200, 300, 1]], [4.0, 2.0, math.inf, 4.0]
    )
    assert result == [[0, 100, 0, 50], [100, 200, 50, 50], [200, 300, 50, 100]]

def test_map_chunks_to_output_frames_rounds_up_fractional_frames():
    assert chunks.map_chunks_to_output_frames([[0, 5, 1]], [1.0, 2.0])[0][3] == 3
```

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_chunks.py -k map_chunks -v` — Expected: FAIL (`AttributeError`).
- [ ] **Step 3: Implement** `map_chunks_to_output_frames` in `talks_reducer/chunks.py` with a docstring; add to `__all__`.
- [ ] **Step 4: Run** the same command — Expected: 3 passed.
- [ ] **Step 5: Commit** `feat: Add chunk-to-output-frame mapping without audio`

### Task 2: Pipeline speed path for inputs without audio

**Files:**
- Modify: `talks_reducer/pipeline.py:631-642` (no-audio log/remove-range warning), `:680` and `:814-827` (branching), `:899` (final frame count)
- Modify: `README.md` (one line where processing of inputs is described)
- Test: `tests/test_pipeline.py` (extend `_run_no_audio_pipeline` to also return `video_kwargs["filter_text"]`, already captured, and reporter log lines if needed)

**Interfaces:**
- Consumes: `chunk_utils.map_chunks_to_output_frames` (Task 1), `chunk_utils.apply_remove_ranges`, `chunk_utils.get_tree_expression`, `_speed_filter_graph`.

- [ ] **Step 1: Write the failing tests** (via `_run_no_audio_pipeline`, 300 frames at 30 fps)

```python
def test_no_audio_input_speeds_up_by_sounded_speed(tmp_path, monkeypatch):
    video_kwargs, encode_totals = _run_no_audio_pipeline(tmp_path, monkeypatch, {"silent_speed": 2.0, "sounded_speed": 2.0})
    assert "setpts=N*0.5" in video_kwargs["filter_text"]
    assert encode_totals == [150]
    assert video_kwargs["keep_input_audio"] is False

def test_no_audio_input_speedup_uses_trimmed_span(tmp_path, monkeypatch):
    _, encode_totals = _run_no_audio_pipeline(tmp_path, monkeypatch, {"sounded_speed": 2.0, "cut_start_seconds": 2.0, "cut_end_seconds": 5.0})
    assert encode_totals == [45]

def test_no_audio_input_applies_remove_ranges(tmp_path, monkeypatch):
    _, encode_totals = _run_no_audio_pipeline(tmp_path, monkeypatch, {"remove_ranges": ((2.0, 4.0),)})
    assert encode_totals == [240]

def test_no_audio_input_ignores_silent_and_long_pause_speeds(tmp_path, monkeypatch):
    video_kwargs, encode_totals = _run_no_audio_pipeline(tmp_path, monkeypatch, {"silent_speed": 10.0, "long_pause_speed": 20.0, "vad": True})
    assert video_kwargs["filter_text"] == "fps=30.0"
    assert encode_totals == [300]
```

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_pipeline.py -k no_audio_input -v` — Expected: first three FAIL, last passes (or fails only on `vad` engine load — it must not).
- [ ] **Step 3: Implement.** Compute `no_audio_speedup = not has_audio and not is_mp3_output and (not isclose(sounded_speed, 1) or remove_ranges)`. Remove the `remove_ranges = []` drop and its warning. Replace the no-audio log with `"No audio stream found. Speeding up the whole video at the sounded speed ({x}x)."` when `no_audio_speedup`, else keep the existing message. Add an `elif no_audio_speedup:` branch before the scale-only `else`: chunks `[[0, frame_count, 1]]` where `frame_count = estimated_total_frames` (trimmed), then `apply_remove_ranges`, `updated_chunks = map_chunks_to_output_frames(chunks, [silent, sounded, inf, silent])`, then the same filter-graph write as the audio branch (factor that write into a small `_write_speed_filter_graph(...) -> Path` helper used by both). Change the final-frame-count condition at `:899` from `has_audio and updated_chunks` to `updated_chunks`. If `options.vad` is on and there is no audio, log `"Voice detection skipped: no audio stream."`.
- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/test_pipeline.py tests/test_pipeline_service.py tests/test_chunks.py -q` — Expected: all pass, including the untouched spherical/trim no-audio tests.
- [ ] **Step 5: README** — add a sentence that a video without an audio track is sped up uniformly by the sounded speed and still honours remove ranges.
- [ ] **Step 6: Format and full suite** — `.venv/Scripts/python -m black talks_reducer tests && .venv/Scripts/python -m isort talks_reducer tests && .venv/Scripts/python -m pytest -q` — Expected: all pass.
- [ ] **Step 7: Commit** `fix: Speed up videos without an audio stream by the sounded speed`

### Task 3: Verify on the real file

- [ ] **Step 1:** `.venv/Scripts/python -m talks_reducer "V:/tmp/b2b-new-agencies-by-week-v2.mp4" --silent_speed 2 --sounded_speed 2 -o <scratchpad>/out.mp4` (check `--help` for exact flag names).
- [ ] **Step 2:** `ffprobe -v error -show_entries format=duration -of csv=p=0 <scratchpad>/out.mp4` — Expected: ≈ 29.3 s (source 58.65 s). Log contains the new "sounded speed (2x)" line.
