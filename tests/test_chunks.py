"""Tests for the chunk detection and expression utilities."""

from __future__ import annotations

import math

import numpy as np
import pytest

from talks_reducer.chunks import (
    LONG_PAUSE_SPEED_INDEX,
    REMOVED_SPEED_INDEX,
    apply_long_pauses,
    apply_remove_ranges,
    build_chunks,
    detect_loud_frames,
    get_tree_expression,
    map_chunks_to_output_frames,
)


def test_detect_loud_frames_respects_thresholds():
    """`detect_loud_frames` should honour the configured silence threshold."""

    samples_per_frame = 2
    audio_frame_count = 6
    audio_data = np.array(
        [
            0.95,
            0.9,
            0.1,
            0.2,
            0.6,
            0.55,
            0.05,
            0.1,
            -0.7,
            -0.8,
            0.0,
            0.02,
        ],
        dtype=np.float32,
    )
    max_volume = float(np.max(np.abs(audio_data)))

    loud_mask = detect_loud_frames(
        audio_data,
        audio_frame_count,
        samples_per_frame,
        max_audio_volume=max_volume,
        silent_threshold=0.5,
    )
    high_threshold_mask = detect_loud_frames(
        audio_data,
        audio_frame_count,
        samples_per_frame,
        max_audio_volume=max_volume,
        silent_threshold=0.75,
    )

    np.testing.assert_array_equal(
        loud_mask,
        np.array([True, False, True, False, True, False], dtype=bool),
    )
    np.testing.assert_array_equal(
        high_threshold_mask,
        np.array([True, False, False, False, True, False], dtype=bool),
    )


@pytest.mark.parametrize(
    "has_loud_audio, frame_spreadage, expected_chunks, expected_inclusion",
    [
        (
            np.array([False, False, True, True, False, False], dtype=bool),
            0,
            [[0, 2, 0], [2, 4, 1], [4, 6, 0]],
            np.array([False, False, True, True, False, False], dtype=bool),
        ),
        (
            np.array([False, False, True, True, False, False], dtype=bool),
            1,
            [[0, 1, 0], [1, 5, 1], [5, 6, 0]],
            np.array([False, True, True, True, True, False], dtype=bool),
        ),
        (
            np.array([False, True, False, True, False], dtype=bool),
            0,
            [[0, 1, 0], [1, 2, 1], [2, 3, 0], [3, 4, 1], [4, 5, 0]],
            np.array([False, True, False, True, False], dtype=bool),
        ),
    ],
)
def test_build_chunks_spread_and_transitions(
    has_loud_audio: np.ndarray,
    frame_spreadage: int,
    expected_chunks: list[list[int]],
    expected_inclusion: np.ndarray,
) -> None:
    """`build_chunks` should widen loud regions and split transitions correctly."""

    chunks, inclusion = build_chunks(has_loud_audio, frame_spreadage)

    assert chunks == expected_chunks
    np.testing.assert_array_equal(inclusion, expected_inclusion)


def test_get_tree_expression_single_chunk() -> None:
    """A single chunk should render a direct linear mapping expression."""

    chunks = [[0, 4, 0, 4]]

    expression = get_tree_expression(chunks)

    assert expression == "N*1.0+0.0/TB/FR"


def test_get_tree_expression_balances_multiple_chunks() -> None:
    """A multi-chunk tree should encode local speedups in each branch."""

    chunks = [
        [0, 3, 0, 3],
        [3, 5, 3, 4],
        [5, 6, 4, 5],
    ]

    expression = get_tree_expression(chunks)

    assert expression == "if(lt(N,3),N*1.0+0.0,if(lt(N,5),N*0.5+1.5,N*1.0-1.0))/TB/FR"
    speeds = [(chunk[3] - chunk[2]) / (chunk[1] - chunk[0]) for chunk in chunks]
    assert speeds == pytest.approx([1.0, 0.5, 1.0])


R = REMOVED_SPEED_INDEX


def test_apply_remove_ranges_no_ranges_returns_copy() -> None:
    chunks = [[0, 10, 1]]

    result = apply_remove_ranges(chunks, [], 10.0)

    assert result == [[0, 10, 1]]
    assert result[0] is not chunks[0]


def test_apply_remove_ranges_inside_one_chunk() -> None:
    assert apply_remove_ranges([[0, 100, 1]], [(2.0, 3.0)], 10.0) == [
        [0, 20, 1],
        [20, 30, R],
        [30, 100, 1],
    ]


def test_apply_remove_ranges_spanning_chunks_merges_removed_pieces() -> None:
    chunks = [[0, 20, 1], [20, 40, 0], [40, 60, 1]]

    assert apply_remove_ranges(chunks, [(1.5, 4.5)], 10.0) == [
        [0, 15, 1],
        [15, 45, R],
        [45, 60, 1],
    ]


def test_apply_remove_ranges_at_start_and_end() -> None:
    assert apply_remove_ranges([[0, 50, 1]], [(0.0, 1.0), (4.0, 9.0)], 10.0) == [
        [0, 10, R],
        [10, 40, 1],
        [40, 50, R],
    ]


def test_apply_remove_ranges_ignores_ranges_past_the_end() -> None:
    assert apply_remove_ranges([[0, 50, 1]], [(6.0, 8.0)], 10.0) == [[0, 50, 1]]


def test_apply_remove_ranges_unsorted_input() -> None:
    assert apply_remove_ranges([[0, 100, 1]], [(5.0, 6.0), (1.0, 2.0)], 10.0) == [
        [0, 10, 1],
        [10, 20, R],
        [20, 50, 1],
        [50, 60, R],
        [60, 100, 1],
    ]


def test_apply_long_pauses_merges_across_short_sound():
    chunks = [[0, 10, 1], [10, 100, 0], [100, 105, 1], [105, 200, 0], [200, 210, 1]]

    result = apply_long_pauses(chunks, min_frames=150, tolerance_frames=10)

    assert result == [[0, 10, 1], [10, 200, LONG_PAUSE_SPEED_INDEX], [200, 210, 1]]


def test_apply_long_pauses_sound_longer_than_tolerance_splits_stretch():
    chunks = [[0, 100, 0], [100, 130, 1], [130, 200, 0]]

    assert apply_long_pauses(chunks, min_frames=150, tolerance_frames=10) == chunks


def test_apply_long_pauses_single_silence_over_threshold():
    chunks = [[0, 5, 1], [5, 205, 0], [205, 210, 1]]

    result = apply_long_pauses(chunks, min_frames=200, tolerance_frames=10)

    assert result[1] == [5, 205, LONG_PAUSE_SPEED_INDEX]


def test_apply_long_pauses_short_stretch_left_unchanged():
    chunks = [[0, 50, 0], [50, 55, 1], [55, 100, 0]]

    assert apply_long_pauses(chunks, min_frames=150, tolerance_frames=10) == chunks


def test_apply_long_pauses_edge_sounds_not_absorbed():
    # Short sounds at the ends of the recording are outside any silent stretch.
    chunks = [[0, 3, 1], [3, 200, 0], [200, 203, 1]]

    result = apply_long_pauses(chunks, min_frames=150, tolerance_frames=10)

    assert result == [[0, 3, 1], [3, 200, LONG_PAUSE_SPEED_INDEX], [200, 203, 1]]


def test_apply_long_pauses_threshold_is_inclusive_and_returns_copies():
    chunks = [[0, 150, 0]]

    result = apply_long_pauses(chunks, min_frames=150, tolerance_frames=10)

    assert result == [[0, 150, LONG_PAUSE_SPEED_INDEX]]
    assert chunks == [[0, 150, 0]]


def test_apply_long_pauses_trailing_short_sound_stays_outside_stretch():
    # A short sound right before speech resumes is not followed by silence.
    chunks = [[0, 200, 0], [200, 203, 1]]

    result = apply_long_pauses(chunks, min_frames=150, tolerance_frames=10)

    assert result == [[0, 200, LONG_PAUSE_SPEED_INDEX], [200, 203, 1]]


def test_apply_long_pauses_keeps_short_word_before_resumed_speech():
    # Long silence, "So." (24 frames), a 12-frame gap, then speech: the word
    # belongs to the speech, not to the pause.
    chunks = [
        [0, 300, 1],
        [300, 9300, 0],
        [9300, 9324, 1],
        [9324, 9336, 0],
        [9336, 12000, 1],
    ]

    result = apply_long_pauses(chunks, min_frames=1800, tolerance_frames=60)

    assert result == [
        [0, 300, 1],
        [300, 9300, LONG_PAUSE_SPEED_INDEX],
        [9300, 9324, 1],
        [9324, 9336, 0],
        [9336, 12000, 1],
    ]


def test_apply_long_pauses_keeps_short_word_after_speech_ends():
    # Speech, a 12-frame gap, "Okay." (24 frames), then a long silence.
    chunks = [
        [0, 300, 1],
        [300, 312, 0],
        [312, 336, 1],
        [336, 9336, 0],
        [9336, 9400, 1],
    ]

    result = apply_long_pauses(chunks, min_frames=1800, tolerance_frames=60)

    assert result == [
        [0, 300, 1],
        [300, 312, 0],
        [312, 336, 1],
        [336, 9336, LONG_PAUSE_SPEED_INDEX],
        [9336, 9400, 1],
    ]


def test_apply_long_pauses_merges_double_notification_mid_silence():
    # ding, short gap, ding inside a long silence: still one long pause.
    chunks = [
        [0, 4000, 0],
        [4000, 4020, 1],
        [4020, 4035, 0],
        [4035, 4055, 1],
        [4055, 9000, 0],
    ]

    result = apply_long_pauses(chunks, min_frames=1800, tolerance_frames=60)

    assert result == [[0, 9000, LONG_PAUSE_SPEED_INDEX]]


def test_apply_long_pauses_trimmed_stretch_below_threshold_is_unchanged():
    chunks = [[0, 100, 0], [100, 110, 1], [110, 115, 0], [115, 200, 1]]

    assert apply_long_pauses(chunks, min_frames=110, tolerance_frames=60) == chunks


def test_apply_long_pauses_stops_at_speech_made_of_short_phrases():
    """Regression: speech after a long pause starts as short phrases.

    Chunks from a real 30 fps recording: six minutes of silence, then speech
    whose phrases are each under 2 s with short gaps between them. Every phrase
    used to count as a stray sound, so ~17 s of speech played at the long-pause
    speed. The pause must end where the speech starts (frame 11235).
    """

    chunks = [
        [0, 406, 1],
        [406, 11235, 0],
        [11235, 11241, 1],
        [11241, 11254, 0],
        [11254, 11304, 1],
        [11304, 11313, 0],
        [11313, 11341, 1],
        [11341, 11369, 0],
        [11369, 11407, 1],
        [11407, 11410, 0],
        [11410, 11434, 1],
        [11434, 11437, 0],
        [11437, 11467, 1],
        [11467, 11523, 0],
        [11523, 11572, 1],
        [11572, 11577, 0],
        [11577, 11582, 1],
        [11582, 11642, 0],
        [11642, 11664, 1],
        [11664, 11740, 0],
        [11740, 12351, 1],
    ]

    result = apply_long_pauses(chunks, min_frames=1800, tolerance_frames=60)

    assert result[1] == [406, 11235, LONG_PAUSE_SPEED_INDEX]
    assert result[2:] == chunks[2:]


def test_apply_long_pauses_absorbs_isolated_sound_separated_by_two_seconds():
    # A lone notification 2 s away from silence on both sides is still absorbed.
    chunks = [[0, 3000, 0], [3000, 3030, 1], [3030, 6000, 0], [6000, 6100, 1]]

    result = apply_long_pauses(chunks, min_frames=1800, tolerance_frames=60)

    assert result == [[0, 6000, LONG_PAUSE_SPEED_INDEX], [6000, 6100, 1]]


SPEEDS = [4.0, 2.0, math.inf, 4.0]


def test_map_chunks_to_output_frames_halves_sounded_chunk() -> None:
    assert map_chunks_to_output_frames([[0, 300, 1]], SPEEDS) == [[0, 300, 0, 150]]


def test_map_chunks_to_output_frames_collapses_removed_piece() -> None:
    result = map_chunks_to_output_frames(
        [[0, 100, 1], [100, 200, REMOVED_SPEED_INDEX], [200, 300, 1]], SPEEDS
    )
    assert result == [[0, 100, 0, 50], [100, 200, 50, 50], [200, 300, 50, 100]]


def test_map_chunks_to_output_frames_rounds_up_fractional_frames() -> None:
    assert map_chunks_to_output_frames([[0, 5, 1]], [1.0, 2.0])[0][3] == 3
