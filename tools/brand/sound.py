"""Synthesizes the agent's HOME Menu banner sound: a low surf riff on a reverb-drenched
string, its last note with tremolo. 32 kHz mono, 16-bit, 2.9 s.

    uv run --with numpy python tools/brand/sound.py

The output is committed, so building the CIA needs neither numpy nor this script.
"""

import wave
from pathlib import Path

import numpy as np

OUTPUT = Path(__file__).resolve().parents[2] / "device/agent/ctr/banner.wav"

RATE = 32000
rng = np.random.default_rng(7)


def seconds(t):
    return int(t * RATE)


def note(name):
    names = {
        "C": -9,
        "C#": -8,
        "D": -7,
        "D#": -6,
        "E": -5,
        "F": -4,
        "F#": -3,
        "G": -2,
        "G#": -1,
        "A": 0,
        "A#": 1,
        "B": 2,
    }
    pitch, octave = name[:-1], int(name[-1])
    return 440.0 * 2 ** ((names[pitch] + 12 * (octave - 4)) / 12)


def pluck(freq, length, brightness=0.5, decay=0.996):
    """Karplus-Strong string."""
    n = seconds(length)
    period = int(RATE / freq)
    buf = rng.uniform(-1, 1, period)
    buf = np.convolve(buf, np.ones(3) / 3, mode="same") * (1 - brightness) + buf * brightness
    out = np.empty(n)
    for i in range(n):
        j = i % period
        out[i] = buf[j]
        buf[j] = decay * 0.5 * (buf[j] + buf[(j + 1) % period])
    return out


def reverb(signal, length=1.2, mix=0.3, brightness=4000):
    n = seconds(length)
    t = np.arange(n) / RATE
    ir = rng.normal(0, 1, n) * np.exp(-t * 6 / length)
    ir = np.convolve(ir, np.ones(int(RATE / brightness)), mode="same")
    ir /= np.sqrt(np.sum(ir**2))
    wet = np.fft.irfft(np.fft.rfft(signal, len(signal) + n) * np.fft.rfft(ir, len(signal) + n))[
        : len(signal) + n
    ]
    dry = np.concatenate([signal, np.zeros(n)])
    return dry * (1 - mix) + wet * mix


def place(track, sound, at):
    start = seconds(at)
    end = min(len(track), start + len(sound))
    track[start:end] += sound[: end - start]


def tremolo(signal, rate=6.0, depth=0.4):
    t = np.arange(len(signal)) / RATE
    return signal * (1 - depth + depth * (0.5 + 0.5 * np.sin(2 * np.pi * rate * t)))


def envelope(n, attack=0.005, release=0.3):
    env = np.ones(n)
    a, r = seconds(attack), seconds(release)
    env[:a] = np.linspace(0, 1, a)
    env[-r:] *= np.linspace(1, 0, r)
    return env


def finish(track, name):
    track = track[: seconds(2.9)]
    track *= envelope(len(track), 0.002, 0.25)
    track /= np.max(np.abs(track)) / 0.89
    data = (track * 32767).astype("<i2").tobytes()
    with wave.open(str(name), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(data)


def main() -> None:
    track = np.zeros(seconds(3.2))
    for at, n_, length in [
        (0.0, "E2", 0.25),
        (0.16, "G2", 0.25),
        (0.32, "A2", 0.25),
        (0.48, "A#2", 0.2),
        (0.62, "B2", 0.3),
    ]:
        place(track, pluck(note(n_), length, 0.7, 0.995), at)
    place(track, tremolo(pluck(note("E2"), 2.0, 0.6, 0.9985), 7.0, 0.5), 0.85)
    finish(reverb(track, 1.6, 0.35), OUTPUT)
    print(f"wrote {OUTPUT}")


if __name__ == "__main__":
    main()
