# Speed up videos without an audio stream — design

## Intent

A screen recording with no audio track (e.g. `b2b-new-agencies-by-week-v2.mp4`, AV1, 1 fps,
58.6 s, video stream only) comes out at 100% speed even with silent = 2 and sounded = 2.
`pipeline.py` detects the missing stream, logs "No audio stream found. Video will be re-encoded
without speed modification" and takes the scale-only branch. The output is still named with
`_speedup`, so the result looks broken. The user wants such videos sped up by the **sounded**
speed.

## Goals

- No audio stream + non-neutral speeds → the whole video plays at `sounded_speed`.
- Remove ranges keep working on such videos instead of being dropped with a warning.
- fps cap, scaling, 360° handling and the final-encode frame count behave as on the audio path.

## Non-goals

- No synthetic audio track; output stays video-only (`-an`).
- Presets are not changed. The defaults carry sounded ×1, so a silent recording on Compatible /
  Optimal stays at 1× — accepted by the user.
- Long pause speed and VAD have nothing to act on; they are ignored (VAD is noted in the log,
  never raised).

## Approaches

1. **Synthetic single sounded chunk (chosen).** Build one chunk covering every frame with speed
   index 1 and feed it through the existing chunk path (`apply_remove_ranges` →
   `get_tree_expression` → `_speed_filter_graph`). Reuses fps cap, frame counting and remove
   ranges with no parallel logic.
2. Uniform `setpts=PTS/sounded` in the scale-only graph. Smaller diff, but duplicates the fps-cap
   ordering rule and frame-count maths, and still cannot apply remove ranges.
3. Treat no audio as silence (`silent_speed`). Rejected: contradicts the request.

## Design

- In `pipeline.py`, when `has_audio` is false and `sounded_speed` ≠ 1 (or remove ranges are
  set), build chunks. Silent and long-pause speeds play no part here, so a silent input on the
  default options (silent 4, sounded 1) keeps today's scale-only graph. Build chunks `[[0, frame_count, 1]]` from the effective (cut-trimmed) frame count, apply
  remove ranges, and compute `updated_chunks` without touching audio — the same
  `[start, end, new_start, new_end]` output-frame mapping `process_audio_chunks` produces
  (`chunk[:2] + [start_output_frame, end_output_frame]`, removed chunks collapsing to zero
  length), so `get_tree_expression` and the final frame count (`updated_chunks[-1][3]`) work
  unchanged.
- Replace the "without speed modification" log with one naming the applied sounded speed; drop
  the "Remove ranges need an audio stream" warning.
- `audio_new_path` stays `None`, so `build_video_commands` encodes without audio.
- Neutral speeds and no remove ranges → unchanged scale-only path.
- mp3 output without audio still raises.

## Left to the builder

Exact helper name/location for computing `updated_chunks` without audio (likely a small
function in `chunks.py` mirroring how `process_audio_chunks` derives output frame positions);
README note; tests covering sounded=2 halving the encode frame count, remove ranges on a
silent input, and the neutral-speed path staying scale-only.
