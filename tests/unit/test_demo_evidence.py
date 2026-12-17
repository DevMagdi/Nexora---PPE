"""The evidence card, checked as an image rather than as bytes.

The point of the card is that nobody can look at it and think a camera recorded it, so the
test asks the image: how many distinct colours does it use, and does it decode to the size the
card is drawn at. A photograph of a factory floor fails both.
"""

from __future__ import annotations

import io
import re
from datetime import datetime

from PIL import Image

from app.demo.evidence import CARD_SIZE, HEADLINE, SUBLINE, card_path, render_evidence_card

# The route that serves evidence accepts exactly this shape and nothing else.
FRAME_PATH_RE = re.compile(r"^camera_(\d+)/[A-Za-z0-9_.-]+\.jpg$")


def _card(**overrides) -> bytes:
    arguments = {
        "camera_label": "camera 2",
        "rule": "NO-Safety Vest",
        "occurred_at": datetime(2026, 12, 17, 19, 42),
        "seed_version": 1,
    }
    arguments.update(overrides)
    return render_evidence_card(**arguments)


def test_the_card_is_a_jpeg_of_the_declared_size():
    payload = _card()
    assert payload.startswith(b"\xff\xd8")
    assert payload.endswith(b"\xff\xd9")
    with Image.open(io.BytesIO(payload)) as image:
        assert image.format == "JPEG"
        assert image.size == CARD_SIZE


def test_the_card_is_drawn_not_photographed():
    """Most of a drawn card is one flat colour; most of a frame of a factory is not.

    JPEG ringing and antialiased type put thousands of distinct values in the file, so the
    count of colours proves nothing. What separates a card from a photograph is that a single
    flat fill covers most of the picture.
    """
    with Image.open(io.BytesIO(_card())) as image:
        colours = image.convert("RGB").getcolors(maxcolors=1_000_000) or []
    total = CARD_SIZE[0] * CARD_SIZE[1]
    dominant = max(count for count, _colour in colours) / total
    assert dominant > 0.40, f"the largest flat area covers only {dominant:.0%} of the card"


def test_the_same_violation_draws_the_same_bytes():
    assert _card() == _card()


def test_the_card_says_what_it_is():
    assert HEADLINE == "DEMO DATA"
    assert SUBLINE == "NOT CAMERA FOOTAGE"


def test_a_different_event_draws_a_different_card():
    assert _card() != _card(rule="NO-Hardhat")
    assert _card() != _card(camera_label="camera 3")
    assert _card() != _card(occurred_at=datetime(2026, 12, 17, 20, 42))


def test_the_stored_path_is_one_the_evidence_route_will_serve():
    path = card_path(7, 12)
    match = FRAME_PATH_RE.fullmatch(path)
    assert match is not None
    assert match.group(1) == "7"
    assert path.startswith("camera_7/demo_")
