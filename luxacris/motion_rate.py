# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Motion's pictures per second (docs/plugins/motion.md, "Pictures per second").

Partial and Smooth show a new picture every `k` refreshes of the display: the steps are the
display's rate divided by a whole number, at least MIN_RATIO times the video's rate (on 120 Hz:
24p and 25p get 40, 60 and 120 fps; 30p 60 and 120; 50p and 60p 120 only). The viewer's choice is
saved as a cap ("up to N fps"): each video takes the highest step at or below it, and a cap below
a video's lowest step turns Motion off for that video. No cap is the display's own rate."""
from dataclasses import dataclass

__all__ = ['MIN_RATIO', 'Step', 'steps', 'resolve', 'rate_text', 'label', 'cap_text', 'read_cap']

MIN_RATIO = 1.5          # a step below 1.5x the video's rate adds little over Off (measured)
TOLERANCE = 0.005        # a cap saved on a 119.88 Hz display (59.94) still takes 60 on 120 Hz, and back
MAX_STEP = 16


@dataclass(frozen=True)
class Step:
    rate: float          # pictures a second
    every: int           # refreshes a picture is shown for (the shader's step)
    ratio: float         # pictures a second per video frame a second


def steps(display_hz, fps, speed=1.0):
    """The steps (highest rate first) for a display at `display_hz` and a video at `fps` played at
    `speed`; empty while a rate is not known or no step reaches MIN_RATIO."""
    if not display_hz or not fps or display_hz <= 0 or fps <= 0:
        return []
    frames = fps * max(speed, 1e-6)
    found = []
    for every in range(1, MAX_STEP + 1):
        rate = display_hz / every
        if rate < MIN_RATIO * frames * (1 - 1e-6):
            break
        found.append(Step(rate, every, rate / frames))
    return found


def resolve(offered, cap):
    """The step a saved cap gives among `offered` (steps()): the highest at or below it; the
    highest of all without a cap (None or 0); None when the cap is below every step."""
    if not offered:
        return None
    if not cap:
        return offered[0]
    return next((step for step in offered if step.rate <= cap * (1 + TOLERANCE)), None)


def rate_text(rate):
    """'60', '59.94', '39.96'."""
    return f'{rate:.3f}'.rstrip('0').rstrip('.')


def label(step):
    """'60 fps · 2.5×' (the ratio to one decimal: 40 fps for 23.976 fps video is 1.7×)."""
    ratio = f'{step.ratio:.1f}'.rstrip('0').rstrip('.')
    return f'{rate_text(step.rate)} fps · {ratio}×'


def cap_text(cap):
    """The saved cap as the page says it: 'Up to 60 fps', or the display's own rate."""
    return f'Up to {rate_text(cap)} fps' if cap else "Up to the display's rate"


def read_cap(value):
    """A saved cap: a positive number of pictures a second, else None (no cap)."""
    try:
        cap = float(value)
    except (TypeError, ValueError):
        return None
    return cap if 1.0 <= cap <= 1000.0 else None
