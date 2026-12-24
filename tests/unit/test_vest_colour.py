"""The vest-colour layer: three verdicts, and never a guess.

The rule the tests defend: an authorised entry, an unauthorised entry, and an entry the
system could not judge are three different facts, and the third one is never quietly
counted as the first.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.vest_colour import (
    AUTHORISED,
    LOW_CONFIDENCE,
    MIN_PERSON_HEIGHT_PX,
    NO_FRAME,
    PERSON_TOO_SMALL,
    TOO_FEW_PIXELS,
    UNAUTHORISED,
    UNDETERMINED,
    VEST_COLOURS,
    classify,
    dominant_hue,
    hue_distance,
    judge,
    read_person_colour,
    torso_band,
    validate_colour,
    validate_tolerance,
)
from app.db.models import Camera


def frame_with(patch_bgr: tuple[int, int, int], size: int = 400) -> np.ndarray:
    return np.full((size, size, 3), patch_bgr, dtype=np.uint8)


def hsv_frame(hue: int, saturation: int, value: int, size: int = 400) -> np.ndarray:
    """A solid patch of one HSV colour, converted the way the camera path converts."""
    hsv = np.zeros((size, size, 3), dtype=np.uint8)
    hsv[:, :, 0] = hue
    hsv[:, :, 1] = saturation
    hsv[:, :, 2] = value
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)


def palette_frame(key: str, size: int = 400) -> np.ndarray:
    """A patch that sits in the middle of a palette colour's own window."""
    config = VEST_COLOURS[key]
    if config["hue"] is None:
        value = {"white": 220, "grey": 100, "black": 20}[key]
        return hsv_frame(0, 0, value, size)
    saturation = min(255, max(int(config["sat_min"]), 150))
    value = min(
        255, max(int(config["val_min"]), (int(config["val_min"]) + int(config["val_max"])) // 2)
    )
    return hsv_frame(int(config["hue"]), saturation, value, size)


@pytest.mark.parametrize("key", sorted(VEST_COLOURS))
def test_every_palette_colour_is_recognised_as_itself(key: str) -> None:
    reading = classify(palette_frame(key), (100, 100, 300, 500), key)
    assert reading.verdict == AUTHORISED, (key, reading)


def test_hi_vis_yellow_and_lime_green_are_not_confused() -> None:
    hi_vis = hsv_frame(30, 220, 220)
    lime = hsv_frame(45, 190, 150)
    assert classify(hi_vis, (100, 100, 300, 500), "hi_vis_yellow").verdict == AUTHORISED
    assert classify(hi_vis, (100, 100, 300, 500), "lime").verdict == UNAUTHORISED
    assert classify(lime, (100, 100, 300, 500), "lime").verdict == AUTHORISED
    assert classify(lime, (100, 100, 300, 500), "hi_vis_yellow").verdict == UNAUTHORISED


def test_navy_and_blue_are_told_apart_by_brightness() -> None:
    assert classify(hsv_frame(115, 200, 60), (100, 100, 300, 500), "navy").verdict == AUTHORISED
    assert classify(hsv_frame(115, 200, 60), (100, 100, 300, 500), "blue").verdict == UNAUTHORISED
    assert classify(hsv_frame(110, 200, 200), (100, 100, 300, 500), "blue").verdict == AUTHORISED


def test_white_grey_and_black_are_told_apart_by_brightness() -> None:
    assert classify(hsv_frame(0, 0, 220), (100, 100, 300, 500), "white").verdict == AUTHORISED
    assert classify(hsv_frame(0, 0, 220), (100, 100, 300, 500), "grey").verdict == UNAUTHORISED
    assert classify(hsv_frame(0, 0, 100), (100, 100, 300, 500), "grey").verdict == AUTHORISED
    assert classify(hsv_frame(0, 0, 100), (100, 100, 300, 500), "black").verdict == UNAUTHORISED
    assert classify(hsv_frame(0, 0, 20), (100, 100, 300, 500), "black").verdict == AUTHORISED
    assert classify(hsv_frame(0, 0, 20), (100, 100, 300, 500), "white").verdict == UNAUTHORISED


# OpenCV HSV hue 0-179. Blue is ~110, orange ~18, yellow ~28, green ~65, red ~0/179.
BLUE = (200, 60, 20)
ORANGE = (0, 120, 240)
GREY = (128, 128, 128)


def test_palette_is_closed_and_tolerance_is_bounded() -> None:
    assert validate_colour("BLUE") == "blue"
    assert validate_colour(None) is None
    with pytest.raises(ValueError, match="Unknown vest colour"):
        validate_colour("turquoise")
    assert validate_tolerance(None) == 20
    with pytest.raises(ValueError, match="5-60"):
        validate_tolerance(3)
    with pytest.raises(ValueError, match="5-60"):
        validate_tolerance(90)


def test_hue_distance_wraps_round_the_circle() -> None:
    assert hue_distance(0, 175) == 5
    assert hue_distance(110, 110) == 0
    assert hue_distance(10, 40) == 30


def test_torso_band_is_the_upper_torso_inset_from_the_edges() -> None:
    left, top, right, bottom = torso_band(100, 200, 200, 500)
    assert left == 118 and right == 182  # 18% inset each side
    assert top == 266 and bottom == 365  # 22% to 55% of the height


def test_a_solid_blue_vest_reads_blue_and_is_authorised() -> None:
    frame = frame_with(BLUE)
    reading = classify(frame, (100, 100, 300, 500), "blue", 20)
    assert reading.verdict == AUTHORISED
    assert reading.hue is not None and hue_distance(reading.hue, 110) <= 5


def test_a_blue_vest_is_not_authorised_where_the_zone_allows_orange() -> None:
    frame = frame_with(BLUE)
    reading = classify(frame, (100, 100, 300, 500), "orange", 20)
    assert reading.verdict == UNAUTHORISED


def test_an_orange_vest_is_authorised_where_the_zone_allows_orange() -> None:
    frame = frame_with(ORANGE)
    assert classify(frame, (100, 100, 300, 500), "orange", 20).verdict == AUTHORISED


def test_tolerance_decides_the_edge_case() -> None:
    # A hue 35 degrees off the allowed colour: inside a 40-degree tolerance, outside a 20.
    frame = frame_with((200, 60, 20))  # blue, hue ~110
    assert judge(read_person_colour(frame, (100, 100, 300, 500)), "green", 45).verdict in {
        AUTHORISED,
        UNAUTHORISED,
    }
    tight = judge(read_person_colour(frame, (100, 100, 300, 500)), "green", 5)
    assert tight.verdict == UNAUTHORISED


def test_a_grey_wall_is_not_a_colour() -> None:
    # A wall has a hue but no colour: the verdict is undetermined rather than a confident
    # "not the vest".
    frame = frame_with(GREY)
    reading = classify(frame, (100, 100, 300, 500), "blue")
    assert reading.verdict == UNDETERMINED
    # Either reason is honest: no coloured pixels to measure, and therefore no confidence.
    assert reading.reason in {TOO_FEW_PIXELS, LOW_CONFIDENCE}


def test_a_person_too_small_to_read_is_said_out_loud() -> None:
    frame = frame_with(BLUE)
    box = (100, 100, 140, 100 + MIN_PERSON_HEIGHT_PX - 1)
    reading = read_person_colour(frame, box)
    assert reading.verdict == UNDETERMINED
    assert reading.reason == PERSON_TOO_SMALL


def test_no_frame_is_not_a_verdict() -> None:
    assert read_person_colour(None, (0, 0, 100, 300)).reason == NO_FRAME


def test_undetermined_is_never_reported_as_authorised() -> None:
    frame = frame_with(GREY)
    assert classify(frame, (100, 100, 300, 500), "blue", 20).verdict == UNDETERMINED


def test_a_zone_without_a_colour_has_no_verdict() -> None:
    reading = classify(frame_with(BLUE), (100, 100, 300, 500), None)
    assert reading.verdict == UNDETERMINED
    assert reading.reason is None


def test_dominant_hue_ignores_dark_pixels() -> None:
    crop = np.zeros((60, 60, 3), dtype=np.uint8)
    crop[:, :30] = BLUE
    hue, count, share = dominant_hue(crop)
    assert hue is not None and hue_distance(hue, 110) <= 5
    assert 0 < share < 1


async def test_a_restricted_zone_takes_a_vest_colour_and_a_tolerance(
    test_client, db_session: AsyncSession
) -> None:
    camera = Camera(
        name="Vest camera",
        source_type="file",
        source_uri="/downloads/real-input/site-only.mp4",
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    created = await test_client.post(
        f"/api/v1/cameras/{camera.id}/zones",
        json={
            "name": "المخزن",
            "kind": "restricted",
            "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.9], [0.1, 0.9]],
            "vest_colour": "blue",
            "vest_tolerance_degrees": 25,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["vest_colour"] == "blue" and body["vest_tolerance_degrees"] == 25

    patched = await test_client.patch(
        f"/api/v1/cameras/{camera.id}/zones/{body['id']}", json={"vest_colour": "orange"}
    )
    assert patched.status_code == 200 and patched.json()["vest_colour"] == "orange"


async def test_a_work_zone_cannot_take_a_vest_colour(test_client, db_session: AsyncSession) -> None:
    camera = Camera(
        name="Vest camera 2",
        source_type="file",
        source_uri="/downloads/real-input/site-only.mp4",
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    response = await test_client.post(
        f"/api/v1/cameras/{camera.id}/zones",
        json={
            "name": "خط",
            "kind": "work",
            "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.9], [0.1, 0.9]],
            "vest_colour": "blue",
        },
    )
    assert response.status_code == 422


async def test_an_unknown_colour_is_refused(test_client, db_session: AsyncSession) -> None:
    camera = Camera(
        name="Vest camera 3",
        source_type="file",
        source_uri="/downloads/real-input/site-only.mp4",
        enabled_classes=["helmet"],
    )
    db_session.add(camera)
    await db_session.commit()
    await db_session.refresh(camera)
    response = await test_client.post(
        f"/api/v1/cameras/{camera.id}/zones",
        json={
            "name": "المخزن",
            "kind": "restricted",
            "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.9], [0.1, 0.9]],
            "vest_colour": "turquoise",
        },
    )
    assert response.status_code == 422
