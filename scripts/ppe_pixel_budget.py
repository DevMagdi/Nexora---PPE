"""How far a person can stand from a camera and still be big enough to be seen.

This is the arithmetic behind the demo runbook, kept in the repository so the numbers in the
runbook can be regenerated instead of remembered. A wrong distance in a runbook is worse than
no runbook: somebody will stand at it in front of a client.

Two facts decide the answer, and the first one is easy to get wrong:

1. **The model does not read the camera's frame.** Both inference paths feed it 640 pixels
   across: ``app/core/onnx_backend.py`` letterboxes to 640x640, and the torch path calls the
   model without an image size, which is the model's own 640. So a person's size has to be
   stated at the model input. In a 1080p frame that is three times the number, because the
   frame is scaled by 1/3 before the model sees it.

2. **Resolution does not move the distance; the lens does.** A 640-wide input with the same
   field of view holds the same number of pixels per metre whatever the camera records. What
   the resolution changes is the detail behind those pixels, which is why the product warns
   below 960x540 instead of staying quiet (``STREAM_MIN_WIDTH``/``STREAM_MIN_HEIGHT``).

The projection is the pinhole one::

    f_px      = lens_mm * input_width_px / sensor_width_mm
    person_px = f_px * person_height_m / distance_m

and rearranged, the distance at which a person reaches a target size::

    distance_m = lens_mm * person_height_m * input_width_px / (target_px * sensor_width_mm)

Run it with no arguments for the table the runbook quotes::

    python -m scripts.ppe_pixel_budget

or ask one question::

    python -m scripts.ppe_pixel_budget --lens 4 --target-px 150
"""

from __future__ import annotations

import argparse
import math
import sys

# A 1/2.8" class sensor, 1920 pixels across: the sensor in the dome and bullet cameras an
# Egyptian factory actually buys, and the one the product's own DVR guidance is written for.
SENSOR_WIDTH_MM = 5.37
PERSON_HEIGHT_M = 1.70

# Both inference paths resize to this width before the model sees the frame.
MODEL_INPUT_WIDTH = 640

# The size the runbook is written against. It is the operating floor the DVR and substream
# guidance is written against, not an approved accuracy figure: this build ships none.
TARGET_PX = 150
WEAK_PX = 80

# The frame a camera of this class delivers by default.
SOURCE_FRAME = (1920, 1080)

LENSES = (2.8, 4.0, 6.0, 8.0, 12.0)


def pixels_at_distance(
    lens_mm: float,
    distance_m: float,
    *,
    frame_width_px: int = SOURCE_FRAME[0],
    sensor_width_mm: float = SENSOR_WIDTH_MM,
    person_height_m: float = PERSON_HEIGHT_M,
) -> float:
    """A person's height in pixels in the frame the camera records."""
    if distance_m <= 0:
        raise ValueError("distance must be positive")
    focal_px = lens_mm * frame_width_px / sensor_width_mm
    return focal_px * person_height_m / distance_m


def distance_for_pixels(
    lens_mm: float,
    target_px: float,
    *,
    frame_width_px: int = SOURCE_FRAME[0],
    sensor_width_mm: float = SENSOR_WIDTH_MM,
    person_height_m: float = PERSON_HEIGHT_M,
) -> float:
    """How far away a person can stand and still be ``target_px`` tall."""
    if target_px <= 0:
        raise ValueError("target size must be positive")
    return lens_mm * person_height_m * frame_width_px / (target_px * sensor_width_mm)


def letterbox_scale(
    frame_width_px: int = SOURCE_FRAME[0],
    frame_height_px: int = SOURCE_FRAME[1],
    input_size: int = MODEL_INPUT_WIDTH,
) -> float:
    """The factor a recorded frame is scaled by on its way into the model."""
    return min(input_size / frame_width_px, input_size / frame_height_px)


def model_input_pixels(
    lens_mm: float,
    distance_m: float,
    *,
    frame_width_px: int = SOURCE_FRAME[0],
    frame_height_px: int = SOURCE_FRAME[1],
    sensor_width_mm: float = SENSOR_WIDTH_MM,
    person_height_m: float = PERSON_HEIGHT_M,
) -> float:
    """A person's height in the 640-wide frame the model actually reads."""
    return pixels_at_distance(
        lens_mm,
        distance_m,
        frame_width_px=frame_width_px,
        sensor_width_mm=sensor_width_mm,
        person_height_m=person_height_m,
    ) * letterbox_scale(frame_width_px, frame_height_px)


def distance_for_model_pixels(
    lens_mm: float,
    target_px: float,
    *,
    frame_width_px: int = SOURCE_FRAME[0],
    frame_height_px: int = SOURCE_FRAME[1],
    sensor_width_mm: float = SENSOR_WIDTH_MM,
    person_height_m: float = PERSON_HEIGHT_M,
) -> float:
    """The distance at which a person is ``target_px`` tall at the model input."""
    scale = letterbox_scale(frame_width_px, frame_height_px)
    return distance_for_pixels(
        lens_mm,
        target_px / scale,
        frame_width_px=frame_width_px,
        sensor_width_mm=sensor_width_mm,
        person_height_m=person_height_m,
    )


def horizontal_fov_degrees(lens_mm: float, *, sensor_width_mm: float = SENSOR_WIDTH_MM) -> float:
    return 2 * math.degrees(math.atan(sensor_width_mm / (2 * lens_mm)))


def frame_fraction(person_px: float, frame_height_px: int = SOURCE_FRAME[1]) -> float:
    """How much of the picture's height the person fills, which is what an operator can see."""
    return person_px / frame_height_px


def table(
    lenses: tuple[float, ...] = LENSES,
    *,
    frame: tuple[int, int] = SOURCE_FRAME,
    target_px: int = TARGET_PX,
    sensor_width_mm: float = SENSOR_WIDTH_MM,
    person_height_m: float = PERSON_HEIGHT_M,
) -> list[dict[str, float]]:
    rows = []
    for lens in lenses:
        rows.append(
            {
                "lens_mm": lens,
                "hfov_deg": horizontal_fov_degrees(lens, sensor_width_mm=sensor_width_mm),
                "distance_target_m": distance_for_model_pixels(
                    lens,
                    target_px,
                    frame_width_px=frame[0],
                    frame_height_px=frame[1],
                    sensor_width_mm=sensor_width_mm,
                    person_height_m=person_height_m,
                ),
                "distance_weak_m": distance_for_model_pixels(
                    lens,
                    WEAK_PX,
                    frame_width_px=frame[0],
                    frame_height_px=frame[1],
                    sensor_width_mm=sensor_width_mm,
                    person_height_m=person_height_m,
                ),
                "source_px_at_10m": pixels_at_distance(
                    lens,
                    10.0,
                    frame_width_px=frame[0],
                    sensor_width_mm=sensor_width_mm,
                    person_height_m=person_height_m,
                ),
                "input_px_at_10m": model_input_pixels(
                    lens,
                    10.0,
                    frame_width_px=frame[0],
                    frame_height_px=frame[1],
                    sensor_width_mm=sensor_width_mm,
                    person_height_m=person_height_m,
                ),
            }
        )
    return rows


def _frame(value: str) -> tuple[int, int]:
    try:
        width, height = (int(part) for part in value.lower().split("x", 1))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("frame must look like 1920x1080") from exc
    return width, height


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lens", type=float, default=None, help="lens focal length in mm")
    parser.add_argument("--target-px", type=float, default=TARGET_PX)
    parser.add_argument("--distance", type=float, default=None, help="distance in metres")
    parser.add_argument("--frame", type=_frame, default=SOURCE_FRAME)
    parser.add_argument("--sensor-width-mm", type=float, default=SENSOR_WIDTH_MM)
    parser.add_argument("--person-height-m", type=float, default=PERSON_HEIGHT_M)
    args = parser.parse_args(argv)

    if args.lens is not None:
        lens = args.lens
        print(
            f"lens {lens:g} mm, sensor {args.sensor_width_mm:g} mm wide, {args.frame[0]}x{args.frame[1]}"
        )
        print(
            f"  horizontal field of view: {horizontal_fov_degrees(lens, sensor_width_mm=args.sensor_width_mm):.1f} deg"
        )
        print(
            "  a {:.2f} m person is {:.0f} px tall at the model input when standing at {:.1f} m".format(
                args.person_height_m,
                args.target_px,
                distance_for_model_pixels(
                    lens,
                    args.target_px,
                    frame_width_px=args.frame[0],
                    frame_height_px=args.frame[1],
                    sensor_width_mm=args.sensor_width_mm,
                    person_height_m=args.person_height_m,
                ),
            )
        )
        if args.distance is not None:
            source = pixels_at_distance(
                lens,
                args.distance,
                frame_width_px=args.frame[0],
                sensor_width_mm=args.sensor_width_mm,
                person_height_m=args.person_height_m,
            )
            at_input = model_input_pixels(
                lens,
                args.distance,
                frame_width_px=args.frame[0],
                frame_height_px=args.frame[1],
                sensor_width_mm=args.sensor_width_mm,
                person_height_m=args.person_height_m,
            )
            print(
                f"  at {args.distance:g} m: {source:.0f} px in the frame, {at_input:.0f} px at the "
                f"model input, {frame_fraction(source, args.frame[1]) * 100:.0f}% of the picture height"
            )
        return 0

    header = (
        f"{'lens':>6} {'hfov':>6} {'<=' + str(int(args.target_px)) + 'px':>10} "
        f"{'<=' + str(WEAK_PX) + 'px':>8} {'px@10m':>7} {'input@10m':>10}"
    )
    print(
        f"person {args.person_height_m:g} m, sensor {args.sensor_width_mm:g} mm wide, "
        f"frame {args.frame[0]}x{args.frame[1]}, model input {MODEL_INPUT_WIDTH} px wide"
    )
    print("distance is metres at which the person is that many pixels tall at the MODEL INPUT")
    print(header)
    for row in table(
        frame=args.frame,
        target_px=int(args.target_px),
        sensor_width_mm=args.sensor_width_mm,
        person_height_m=args.person_height_m,
    ):
        print(
            f"{row['lens_mm']:6.1f} {row['hfov_deg']:5.0f}° "
            f"{row['distance_target_m']:9.1f}m {row['distance_weak_m']:7.1f}m "
            f"{row['source_px_at_10m']:6.0f} {row['input_px_at_10m']:9.0f}"
        )
    fraction = frame_fraction(
        args.target_px / letterbox_scale(args.frame[0], args.frame[1]), args.frame[1]
    )
    print(
        f"\nat the target size a person fills about {fraction * 100:.0f}% of the picture height, "
        "which is what an operator can check by eye."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
