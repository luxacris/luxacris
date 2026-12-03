# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Bound chapter metadata before sending it over the browser bridge."""
import json
import math


def chapters(info):
    raw = info.get('chapters')
    if not isinstance(raw, list):
        return []
    duration = info.get('duration')
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        return []
    duration = min(duration, 604800)
    starts = {}
    for item in raw[:2000]:
        if not isinstance(item, dict):
            continue
        start = item.get('start_time')
        title = item.get('title')
        if (isinstance(start, bool) or not isinstance(start, (int, float))
                or not math.isfinite(start) or not 0 <= start < duration
                or not isinstance(title, str)):
            continue
        title = ' '.join(title.split())[:160]
        if title:
            starts.setdefault(float(start), title)
    ordered = sorted(starts)
    result = []
    for index, start in enumerate(ordered):
        item = {'start': start, 'end': ordered[index + 1] if index + 1 < len(ordered) else duration,
                'title': starts[start]}
        if len(result) >= 128 or len(json.dumps(result + [item], ensure_ascii=True).encode()) > 16000:
            break
        result.append(item)
    return result
