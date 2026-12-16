"""Generate the built-in alert sounds as plain WAV files.

Every alert sound in Mantik PPE is synthesised here, in code, with the Python
standard library. Nothing is downloaded and nothing is licensed: the files are
deterministic products of this script, so the repository carries no third-party
audio asset and a reviewer can regenerate the exact bytes.

Run from the repository root:

    python scripts/generate_alert_sounds.py

The output lands in ``frontend/public/sounds`` so Vite copies it into the built
bundle, where the API serves it beside the SPA. ``app/core/alert_sounds.py`` is
the catalogue that names these files, and a test asserts the two never drift.
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

SAMPLE_RATE = 22_050
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "frontend" / "public" / "sounds"


def _envelope(
    position: float, length: float, attack: float = 0.012, release: float = 0.05
) -> float:
    """Short attack and a longer release so a tone never clicks at its edges."""
    if position < attack:
        return position / attack
    remaining = length - position
    if remaining < release:
        return max(0.0, remaining / release)
    return 1.0


def _waveform(kind: str, phase: float) -> float:
    if kind == "square":
        return 1.0 if math.sin(phase) >= 0 else -1.0
    if kind == "saw":
        # A band-limited-ish ramp: two harmonics, softer than a raw sawtooth.
        return 0.62 * (2.0 * ((phase / (2 * math.pi)) % 1.0) - 1.0) + 0.38 * math.sin(phase)
    return math.sin(phase)


def _render(segments: list[dict], tail: float = 0.06) -> list[float]:
    """Render a segment list into a mono float buffer in [-1, 1]."""
    total = sum(segment["duration"] for segment in segments) + tail
    samples = [0.0] * int(total * SAMPLE_RATE)
    cursor = 0
    for segment in segments:
        length = segment["duration"]
        count = int(length * SAMPLE_RATE)
        amplitude = segment.get("amplitude", 0.55)
        kind = segment.get("waveform", "sine")
        start_hz = segment["from_hz"]
        end_hz = segment.get("to_hz", start_hz)
        phase = 0.0
        for index in range(count):
            position = index / SAMPLE_RATE
            progress = index / max(1, count - 1)
            frequency = start_hz + (end_hz - start_hz) * progress
            phase += 2 * math.pi * frequency / SAMPLE_RATE
            value = _waveform(kind, phase) * _envelope(position, length)
            samples[cursor + index] += value * amplitude
        cursor += count
    peak = max((abs(value) for value in samples), default=0.0)
    if peak > 0:
        samples = [value * (0.89 / peak) for value in samples]
    return samples


# Each entry is deliberately different in pitch and rhythm: a supervisor should
# be able to tell a helmet alert from a vest alert with the screen out of sight.
SOUNDS: dict[str, list[dict]] = {
    "chime": [
        {"from_hz": 784, "duration": 0.16, "waveform": "sine", "amplitude": 0.5},
        {"from_hz": 1046, "duration": 0.26, "waveform": "sine", "amplitude": 0.5},
    ],
    "beep": [
        {"from_hz": 1050, "duration": 0.09, "waveform": "square", "amplitude": 0.38},
        {"from_hz": 0.0, "duration": 0.07, "waveform": "sine", "amplitude": 0.0},
        {"from_hz": 1050, "duration": 0.09, "waveform": "square", "amplitude": 0.38},
        {"from_hz": 0.0, "duration": 0.07, "waveform": "sine", "amplitude": 0.0},
        {"from_hz": 1050, "duration": 0.09, "waveform": "square", "amplitude": 0.38},
    ],
    "siren": [
        {"from_hz": 520, "to_hz": 1180, "duration": 0.9, "waveform": "saw", "amplitude": 0.42},
    ],
    "pulse": [
        {"from_hz": 320, "duration": 0.14, "waveform": "sine", "amplitude": 0.62},
        {"from_hz": 0.0, "duration": 0.10, "waveform": "sine", "amplitude": 0.0},
        {"from_hz": 320, "duration": 0.14, "waveform": "sine", "amplitude": 0.62},
        {"from_hz": 0.0, "duration": 0.10, "waveform": "sine", "amplitude": 0.0},
        {"from_hz": 320, "duration": 0.14, "waveform": "sine", "amplitude": 0.62},
    ],
    "alarm": [
        {"from_hz": 900, "duration": 0.12, "waveform": "square", "amplitude": 0.34},
        {"from_hz": 640, "duration": 0.12, "waveform": "square", "amplitude": 0.34},
        {"from_hz": 900, "duration": 0.12, "waveform": "square", "amplitude": 0.34},
        {"from_hz": 640, "duration": 0.12, "waveform": "square", "amplitude": 0.34},
        {"from_hz": 900, "duration": 0.12, "waveform": "square", "amplitude": 0.34},
    ],
}


def write_wav(path: Path, samples: list[float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = b"".join(
        struct.pack("<h", max(-32768, min(32767, int(round(value * 32767))))) for value in samples
    )
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(frames)


def main() -> None:
    for key, segments in SOUNDS.items():
        samples = _render(segments)
        target = OUTPUT_DIR / f"{key}.wav"
        write_wav(target, samples)
        seconds = len(samples) / SAMPLE_RATE
        print(f"{key:8s} {target.relative_to(OUTPUT_DIR.parents[3])}  {seconds:.2f}s")


if __name__ == "__main__":
    main()
