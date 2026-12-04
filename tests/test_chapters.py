# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import json

from luxacris.chapters import chapters


def test_chapters_sorted_deduplicated_and_bounded_by_duration():
    assert chapters({'duration': 100, 'chapters': [
        {'start_time': 40, 'title': ' Main\n topic '},
        {'start_time': 0, 'title': 'Intro'},
        {'start_time': 40, 'title': 'Duplicate'},
        {'start_time': 100, 'title': 'Past the end'},
    ]}) == [
        {'start': 0.0, 'end': 40.0, 'title': 'Intro'},
        {'start': 40.0, 'end': 100, 'title': 'Main topic'},
    ]


def test_chapters_ignore_invalid_or_missing_metadata():
    assert chapters({}) == []
    assert chapters({'duration': float('inf'), 'chapters': []}) == []
    assert chapters({'duration': 100, 'chapters': [None, {},
        {'start_time': -1, 'title': 'Bad'}, {'start_time': True, 'title': 'Bad'},
        {'start_time': float('nan'), 'title': 'Bad'}, {'start_time': 2, 'title': None},
        {'start_time': 3, 'title': '  '}]}) == []


def test_large_unicode_chapter_lists_fit_bridge_budget_without_extending_truncated_last_chapter():
    result = chapters({'duration': 5000, 'chapters': [
        {'start_time': i, 'title': '😀' * 200} for i in range(2000)]})
    assert 0 < len(result) <= 128
    assert len(json.dumps(result).encode()) <= 16000
    assert result[-1]['end'] == len(result)


def test_backend_reuses_extraction_chapters_and_handles_missing_metadata():
    from PySide6.QtWidgets import QApplication
    from luxacris.backend import MpvBackend

    app = QApplication.instance() or QApplication([])
    backend = MpvBackend()
    events = []
    backend.event.connect(events.append)
    for index, info in enumerate([
        {'id': 'aqz-KE-bpKQ', 'duration': 100, 'live_status': 'not_live', 'chapters': [{'start_time': 0, 'title': 'Intro'}]},
        {'id': 'Ab3_dE5-gH7', 'duration': 100, 'live_status': 'is_live'},
        {'id': 'old', 'is_live': False}, {'id': 'current', 'is_live': True}, {'id': 'unknown'},
        {'id': 'upcoming', 'live_status': 'is_upcoming', 'is_live': False},
    ]):
        backend.pending[index] = ('get_property', 'user-data/mpv/ytdl/json-subprocess-result')
        backend.lines.append(json.dumps({'request_id': index, 'data': {'stdout': json.dumps(info)}}).encode())
        backend._dispatch()
    metadata = [event['data'] for event in events if event.get('name') == 'storyboard']
    assert metadata[0]['chapters'] == [{'start': 0.0, 'end': 100, 'title': 'Intro'}]
    assert metadata[1]['video'] == 'Ab3_dE5-gH7'
    assert metadata[1]['chapters'] == []
    assert [item['recorded'] for item in metadata] == [True, False, True, False, False, False]
