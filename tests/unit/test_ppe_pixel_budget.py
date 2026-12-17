"""The person-size arithmetic, pinned to the numbers the runbook quotes.

These are the numbers an operator will stand at in front of a client, so they are checked
against the reviewer's own arithmetic for a 2.8 mm lens on a 1/2.8" sensor: 213 px at 8 m,
170 px at 10 m, 142 px at 12 m, which puts 150 px at 11.3 m in the recorded frame and at
3.8 m at the model input the detector actually reads.
"""

from __future__ import annotations

import pytest

from scripts.ppe_pixel_budget import (
    MODEL_INPUT_WIDTH,
    distance_for_model_pixels,
    distance_for_pixels,
    frame_fraction,
    horizontal_fov_degrees,
    letterbox_scale,
    model_input_pixels,
    pixels_at_distance,
    table,
)


def test_the_recorded_frame_arithmetic():
    assert pixels_at_distance(2.8, 8) == pytest.approx(213, abs=1)
    assert pixels_at_distance(2.8, 10) == pytest.approx(170, abs=1)
    assert pixels_at_distance(2.8, 12) == pytest.approx(142, abs=1)


def test_150_pixels_in_the_frame_is_11_3_metres():
    assert distance_for_pixels(2.8, 150) == pytest.approx(11.3, abs=0.1)


def test_150_pixels_at_the_model_input_is_3_8_metres():
    """The model reads 640 px across, so 150 px there is 450 px in a 1080p frame."""
    assert letterbox_scale(1920, 1080) == pytest.approx(1 / 3)
    assert distance_for_model_pixels(2.8, 150) == pytest.approx(3.8, abs=0.1)
    assert model_input_pixels(2.8, 8) == pytest.approx(71, abs=1)


def test_the_target_size_is_a_share_of_the_picture_an_operator_can_see():
    source_px = 150 / letterbox_scale(1920, 1080)
    assert frame_fraction(source_px, 1080) == pytest.approx(0.42, abs=0.01)


def test_a_longer_lens_reaches_further():
    distances = [distance_for_model_pixels(lens, 150) for lens in (2.8, 4.0, 6.0, 8.0, 12.0)]
    assert distances == sorted(distances)
    assert distances[0] == pytest.approx(3.8, abs=0.1)
    assert distances[-1] == pytest.approx(16.2, abs=0.2)


def test_resolution_does_not_move_the_distance_but_the_lens_does():
    """Both paths feed the model 640 px, so the recorded resolution is not the variable."""
    assert distance_for_model_pixels(4.0, 150, frame_width_px=1920, frame_height_px=1080) == (
        pytest.approx(distance_for_model_pixels(4.0, 150, frame_width_px=1280, frame_height_px=720))
    )
    assert distance_for_model_pixels(4.0, 150) > distance_for_model_pixels(2.8, 150)


def test_the_field_of_view_matches_the_lens():
    assert horizontal_fov_degrees(2.8) == pytest.approx(87.6, abs=0.5)
    assert horizontal_fov_degrees(12.0) == pytest.approx(25.2, abs=0.5)


def test_the_table_the_runbook_quotes():
    rows = table()
    assert [row["lens_mm"] for row in rows] == [2.8, 4.0, 6.0, 8.0, 12.0]
    for row in rows:
        assert row["distance_target_m"] < row["distance_weak_m"]
        assert row["input_px_at_10m"] == pytest.approx(
            row["source_px_at_10m"] * letterbox_scale(1920, 1080), rel=1e-6
        )


def test_the_model_input_width_is_the_one_the_backend_declares():
    from app.core.onnx_backend import INPUT_SIZE

    assert INPUT_SIZE == MODEL_INPUT_WIDTH


def test_a_nonsense_input_is_refused():
    with pytest.raises(ValueError):
        pixels_at_distance(2.8, 0)
    with pytest.raises(ValueError):
        distance_for_pixels(2.8, 0)
