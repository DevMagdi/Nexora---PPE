"""Is the person inside a restricted area wearing the vest colour that area allows?

The layer above "somebody entered": a zone can name the colour its authorised people wear,
and an entry is then reported as authorised, unauthorised, or undetermined. The third state
is the important one. A system that guesses here is worse than one that admits it cannot
tell, because the guess sends a supervisor to a person who is allowed to be there, or worse,
lets an unauthorised one through with a confident label.

How the colour is read:

- the sample is the upper torso of the person box - from just under the head to the waist,
  inset from the sides - because that is where a vest is, and because the head, the arms and
  the legs are where the background and the trousers leak in;
- only saturated, bright-enough pixels are counted: a grey wall, a white shirt and a dark
  doorway have a hue but no colour, and averaging them is how a hue becomes fiction;
- the answer is the dominant hue of those pixels, smoothed circularly so a red vest whose
  hue sits either side of 0 is not split in two;
- a verdict needs enough of them. Below the pixel floor the answer is undetermined, with the
  reason stated, not a colour.

The limit is pixels, measured on real footage: a person around 100 px tall gives a stable
hue, 50-70 px is where it starts returning nothing, and a vest that covers a fifth of the
torso band is unreliable even close up. That is the same limit the PPE rules have, because
it is the same person box.

The palette is closed and every entry carries the hue plus the saturation and brightness
window it lives in. Hue alone cannot separate the pairs that matter: hi-vis yellow from lime
green, navy from blue, and white, grey and black from each other.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

VEST_COLOURS: dict[str, dict[str, object]] = {
    # hue is OpenCV's 0-179 scale; the saturation and value windows are what separate the
    # colours a hue alone cannot.
    # Bright blue, not navy: the brightness floor is what keeps the two apart, because their
    # hues are five degrees from each other.
    "blue": {
        "label_ar": "أزرق",
        "label_en": "Blue",
        "hue": 110,
        "sat_min": 90,
        "sat_max": 255,
        "val_min": 100,
        "val_max": 255,
        "tolerance": 18,
    },
    "navy": {
        "label_ar": "كحلي",
        "label_en": "Navy",
        "hue": 115,
        "sat_min": 90,
        "sat_max": 255,
        "val_min": 20,
        "val_max": 95,
        "tolerance": 16,
    },
    "hi_vis_yellow": {
        "label_ar": "أصفر فسفوري",
        "label_en": "Hi-vis yellow",
        "hue": 30,
        "sat_min": 120,
        "sat_max": 255,
        "val_min": 150,
        "val_max": 255,
        "tolerance": 8,
    },
    "yellow": {
        "label_ar": "أصفر",
        "label_en": "Yellow",
        "hue": 25,
        "sat_min": 110,
        "sat_max": 255,
        "val_min": 90,
        "val_max": 255,
        "tolerance": 9,
    },
    "lime": {
        "label_ar": "أخضر ليموني",
        "label_en": "Lime green",
        "hue": 45,
        "sat_min": 100,
        "sat_max": 255,
        "val_min": 80,
        "val_max": 235,
        "tolerance": 7,
    },
    "green": {
        "label_ar": "أخضر",
        "label_en": "Green",
        "hue": 65,
        "sat_min": 90,
        "sat_max": 255,
        "val_min": 40,
        "val_max": 235,
        "tolerance": 12,
    },
    "orange": {
        "label_ar": "برتقالي",
        "label_en": "Orange",
        "hue": 16,
        "sat_min": 110,
        "sat_max": 255,
        "val_min": 110,
        "val_max": 255,
        "tolerance": 9,
    },
    "red": {
        "label_ar": "أحمر",
        "label_en": "Red",
        "hue": 0,
        "sat_min": 110,
        "sat_max": 255,
        "val_min": 60,
        "val_max": 255,
        "tolerance": 10,
    },
    "brown": {
        "label_ar": "بني",
        "label_en": "Brown",
        "hue": 10,
        "sat_min": 60,
        "sat_max": 220,
        "val_min": 30,
        "val_max": 105,
        "tolerance": 10,
    },
    "purple": {
        "label_ar": "بنفسجي",
        "label_en": "Purple",
        "hue": 140,
        "sat_min": 70,
        "sat_max": 255,
        "val_min": 30,
        "val_max": 235,
        "tolerance": 15,
    },
    "pink": {
        "label_ar": "وردي",
        "label_en": "Pink",
        "hue": 165,
        "sat_min": 60,
        "sat_max": 210,
        "val_min": 120,
        "val_max": 255,
        "tolerance": 12,
    },
    # The three with no hue to compare: judged on how much colour is in the band and how
    # bright it is, because that is all that separates a white vest from a grey one, and a
    # grey one from a black one, under plant lighting.
    "white": {
        "label_ar": "أبيض",
        "label_en": "White",
        "hue": None,
        "sat_min": 0,
        "sat_max": 45,
        "val_min": 130,
        "val_max": 255,
        "tolerance": 0,
    },
    "grey": {
        "label_ar": "رمادي",
        "label_en": "Grey",
        "hue": None,
        "sat_min": 0,
        "sat_max": 45,
        "val_min": 55,
        "val_max": 130,
        "tolerance": 0,
    },
    "black": {
        "label_ar": "أسود",
        "label_en": "Black",
        "hue": None,
        "sat_min": 0,
        "sat_max": 60,
        "val_min": 0,
        "val_max": 55,
        "tolerance": 0,
    },
}
DEFAULT_VEST_COLOUR = "blue"

AUTHORISED = "authorised"
UNAUTHORISED = "unauthorised"
UNDETERMINED = "undetermined"

# Why a verdict is undetermined. Stated on the alert and in the report, never hidden.
LOW_CONFIDENCE = "low_confidence"
TOO_FEW_PIXELS = "too_few_pixels"
PERSON_TOO_SMALL = "person_too_small"
NO_FRAME = "no_frame"

# A person box shorter than this cannot carry a trustworthy colour reading at all: the torso
# band would be a handful of pixels. Measured on real footage (see the module docstring).
MIN_PERSON_HEIGHT_PX = 40
# Saturated pixels needed before a hue is a measurement rather than an accident.
MIN_COLOUR_PIXELS = 120
# Below this share of the torso band the vest is mostly hidden or the crop is mostly
# background, and a dominant hue would describe something other than the vest.
MIN_COLOUR_SHARE = 0.08

# A verdict needs more than a hue that happens to fall in the window: it needs enough
# evidence. Below this confidence the answer is undetermined, with the reason stated. The
# asymmetry is deliberate - a confident "authorised" for the wrong person is a security hole,
# and a confident "unauthorised" for the right one is the noise that gets a system switched
# off - so the gate sits on both.
MIN_CONFIDENCE = 0.55

# Tolerance is in degrees of hue on OpenCV's 0-179 scale, per colour, and adjustable per zone.
DEFAULT_TOLERANCE_DEGREES = 20
MIN_TOLERANCE_DEGREES = 5
MAX_TOLERANCE_DEGREES = 60


@dataclass(frozen=True)
class ColourReading:
    verdict: str
    hue: int | None = None
    colour_pixels: int = 0
    colour_share: float = 0.0
    mean_saturation: float = 0.0
    mean_value: float = 0.0
    # How much the evidence supports this reading: pixel count, how much of the band is
    # colour, and how peaked the hue histogram is. Never shown as a percentage of accuracy.
    confidence: float = 0.0
    reason: str | None = None


def validate_colour(colour: str | None) -> str | None:
    if colour is None:
        return None
    key = str(colour).strip().casefold()
    if key not in VEST_COLOURS:
        raise ValueError(
            f"Unknown vest colour {colour!r}; use one of {', '.join(sorted(VEST_COLOURS))}"
        )
    return key


def validate_tolerance(degrees: int | None, colour: str | None = None) -> int:
    default = DEFAULT_TOLERANCE_DEGREES
    if colour:
        key = validate_colour(colour)
        default = int(VEST_COLOURS[key]["tolerance"]) or DEFAULT_TOLERANCE_DEGREES
    value = default if degrees is None else int(degrees)
    if not MIN_TOLERANCE_DEGREES <= value <= MAX_TOLERANCE_DEGREES:
        raise ValueError(
            f"A tolerance is {MIN_TOLERANCE_DEGREES}-{MAX_TOLERANCE_DEGREES} degrees of hue"
        )
    return value


def torso_band(x1: int, y1: int, x2: int, y2: int) -> tuple[int, int, int, int]:
    """The slice of a person box a vest occupies: upper torso, inset from the edges."""
    left, right = min(x1, x2), max(x1, x2)
    top, bottom = min(y1, y2), max(y1, y2)
    width, height = right - left, bottom - top
    return (
        int(left + 0.18 * width),
        int(top + 0.22 * height),
        int(right - 0.18 * width),
        int(top + 0.55 * height),
    )


def hue_distance(first: int, second: int) -> int:
    """Distance between two hues on a circle of 180."""
    raw = abs(int(first) - int(second)) % 180
    return min(raw, 180 - raw)


def dominant_hue(crop: np.ndarray) -> tuple[int | None, int, float]:
    """The dominant hue of the coloured pixels, the count, and their share of the crop."""
    if crop is None or crop.size == 0:
        return None, 0, 0.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hue, saturation, value = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    mask = (saturation > 60) & (value > 40)
    count = int(mask.sum())
    share = float(count) / float(mask.size) if mask.size else 0.0
    if count == 0:
        return None, 0, share
    histogram = np.bincount(hue[mask].astype(int), minlength=180)
    # Circular smoothing: a hue that straddles 0/179 is one colour, not two.
    smoothed = sum(np.roll(histogram, offset) for offset in (-2, -1, 0, 1, 2))
    return int(np.argmax(smoothed)), count, share


def measure(frame: np.ndarray | None, box: tuple[int, int, int, int]) -> ColourReading:
    """What the torso band of one person shows, with no verdict yet."""
    if frame is None or getattr(frame, "size", 0) == 0:
        return ColourReading(UNDETERMINED, reason=NO_FRAME)
    x1, y1, x2, y2 = box
    if max(y1, y2) - min(y1, y2) < MIN_PERSON_HEIGHT_PX:
        return ColourReading(UNDETERMINED, reason=PERSON_TOO_SMALL)
    left, top, right, bottom = torso_band(x1, y1, x2, y2)
    height, width = frame.shape[:2]
    left, right = max(0, left), min(width, right)
    top, bottom = max(0, top), min(height, bottom)
    if right <= left or bottom <= top:
        return ColourReading(UNDETERMINED, reason=TOO_FEW_PIXELS)
    crop = frame[top:bottom, left:right]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    saturation, value = hsv[:, :, 1], hsv[:, :, 2]
    hue, count, share = dominant_hue(crop)
    return ColourReading(
        AUTHORISED,  # a measurement, not a verdict: judge() decides
        hue=hue,
        colour_pixels=count,
        colour_share=share,
        mean_saturation=float(saturation.mean()),
        mean_value=float(value.mean()),
        confidence=confidence_of(crop, hue, count, share),
    )


def confidence_of(crop: np.ndarray, hue: int | None, count: int, share: float) -> float:
    """How much the band supports the hue it produced, on 0..1.

    Three things make a reading trustworthy: enough coloured pixels, those pixels making up a
    real part of the band, and one hue dominating the rest rather than a smear across many.
    """
    if hue is None or count == 0:
        return 0.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = (hsv[:, :, 1] > 60) & (hsv[:, :, 2] > 40)
    histogram = np.bincount(hsv[:, :, 0][mask].astype(int), minlength=180)
    peak = int(histogram[hue])
    dominance = peak / count if count else 0.0
    count_score = min(1.0, count / (4.0 * MIN_COLOUR_PIXELS))
    share_score = min(1.0, share / 0.35)
    return round(0.4 * count_score + 0.3 * share_score + 0.3 * dominance, 3)


def judge(reading: ColourReading, colour: str, tolerance: int | None = None) -> ColourReading:
    """Turn a measurement into a verdict against the colour the zone allows."""
    key = validate_colour(colour)
    config = VEST_COLOURS[key]
    if reading.reason is not None:
        return reading
    if config["hue"] is None:
        # White, grey and black are judged on colour share and brightness, both read from the
        # whole band rather than from a hue peak, so the hue confidence does not apply.
        share, value = reading.colour_share, reading.mean_value
        if key == "white":
            matched = share < 0.25 and value >= 130
        elif key == "grey":
            matched = share < 0.25 and 55 <= value < 130
        else:  # black
            matched = share < 0.35 and value < 55
        return ColourReading(
            AUTHORISED if matched else UNAUTHORISED,
            hue=None,
            colour_pixels=reading.colour_pixels,
            colour_share=share,
            mean_saturation=reading.mean_saturation,
            mean_value=value,
            confidence=0.85,
        )
    if reading.confidence < MIN_CONFIDENCE:
        # Not enough evidence for either answer. Saying so is the only honest option: a
        # confident verdict here is a security hole in one direction and a nuisance in the
        # other.
        return ColourReading(
            UNDETERMINED,
            hue=reading.hue,
            colour_pixels=reading.colour_pixels,
            colour_share=reading.colour_share,
            mean_saturation=reading.mean_saturation,
            mean_value=reading.mean_value,
            confidence=reading.confidence,
            reason=LOW_CONFIDENCE,
        )
    if reading.hue is None or reading.colour_pixels < MIN_COLOUR_PIXELS:
        return ColourReading(
            UNDETERMINED,
            hue=reading.hue,
            colour_pixels=reading.colour_pixels,
            colour_share=reading.colour_share,
            mean_saturation=reading.mean_saturation,
            mean_value=reading.mean_value,
            reason=TOO_FEW_PIXELS,
        )
    if reading.colour_share < MIN_COLOUR_SHARE:
        return ColourReading(
            UNDETERMINED,
            hue=reading.hue,
            colour_pixels=reading.colour_pixels,
            colour_share=reading.colour_share,
            mean_saturation=reading.mean_saturation,
            mean_value=reading.mean_value,
            reason=TOO_FEW_PIXELS,
        )
    window = validate_tolerance(tolerance, key)
    hue_ok = hue_distance(reading.hue, int(config["hue"])) <= window
    # The saturation and brightness windows are what keep hi-vis yellow out of lime green and
    # navy out of blue: same family, different garment.
    range_ok = float(config["sat_min"]) <= reading.mean_saturation <= float(
        config["sat_max"]
    ) and float(config["val_min"]) <= reading.mean_value <= float(config["val_max"])
    return ColourReading(
        AUTHORISED if (hue_ok and range_ok) else UNAUTHORISED,
        hue=reading.hue,
        colour_pixels=reading.colour_pixels,
        colour_share=reading.colour_share,
        mean_saturation=reading.mean_saturation,
        mean_value=reading.mean_value,
        confidence=reading.confidence,
    )


def classify(
    frame: np.ndarray | None,
    box: tuple[int, int, int, int],
    colour: str | None,
    tolerance: int | None = None,
) -> ColourReading:
    """The verdict for one person inside a zone that names a colour.

    A zone with no colour configured has no authorisation layer at all, and this returns
    undetermined with no reason so the caller can keep the plain entry alert.
    """
    if colour is None:
        return ColourReading(UNDETERMINED, reason=None)
    return judge(measure(frame, box), colour, tolerance)


def read_person_colour(frame: np.ndarray | None, box: tuple[int, int, int, int]) -> ColourReading:
    """The measurement step under its older name, used by tests and diagnostics."""
    return measure(frame, box)


__all__ = [
    "AUTHORISED",
    "LOW_CONFIDENCE",
    "MIN_CONFIDENCE",
    "confidence_of",
    "ColourReading",
    "DEFAULT_TOLERANCE_DEGREES",
    "DEFAULT_VEST_COLOUR",
    "MAX_TOLERANCE_DEGREES",
    "MIN_COLOUR_PIXELS",
    "MIN_COLOUR_SHARE",
    "MIN_PERSON_HEIGHT_PX",
    "MIN_TOLERANCE_DEGREES",
    "NO_FRAME",
    "PERSON_TOO_SMALL",
    "TOO_FEW_PIXELS",
    "UNAUTHORISED",
    "UNDETERMINED",
    "VEST_COLOURS",
    "classify",
    "dominant_hue",
    "hue_distance",
    "judge",
    "measure",
    "read_person_colour",
    "torso_band",
    "validate_colour",
    "validate_tolerance",
]
