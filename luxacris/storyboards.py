# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Compact, bounded YouTube seek-preview metadata from mpv's existing extraction."""
import json
import math
from urllib.parse import urlsplit


def sheet_url(url):
    """The image addresses accepted by the page (shared.js, storyboardUrl)."""
    if not isinstance(url, str) or len(url) > 2048:
        return False
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == 'https'
                and not parsed.username and not parsed.password and parsed.port in (None, 443)
                and '\\' not in parsed.netloc and bool(parsed.hostname)
                and (parsed.hostname == 'ytimg.com' or parsed.hostname.endswith('.ytimg.com')))
    except ValueError:
        return False


def storyboard(info):
    candidates = []
    for item in info.get('formats', []):
        if item.get('protocol') != 'mhtml':
            continue
        try:
            width, height, columns, rows = (int(item[k]) for k in ('width', 'height', 'columns', 'rows'))
            fps = float(item['fps'])
            if not (1 <= width <= 640 and 1 <= height <= 360 and 1 <= columns <= 20
                    and 1 <= rows <= 20 and math.isfinite(fps) and 0 < fps <= 10):
                continue
            fragments = item['fragments']
            if not 1 <= len(fragments) <= 128:
                continue
            urls = []
            for fragment in fragments:
                url = fragment['url']
                if not sheet_url(url):
                    raise ValueError('Unexpected storyboard image host')
                urls.append(url)
            result = dict(width=width, height=height, columns=columns, rows=rows, fps=fps, sheets=urls)
            if len(json.dumps(result).encode()) <= 24000:
                candidates.append(result)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    # Prefer a useful thumbnail resolution without fetching huge sprite sheets.
    return min(candidates, key=lambda x: abs(x['width'] - 192)) if candidates else None
