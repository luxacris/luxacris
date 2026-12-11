# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The extension's popup on other sites says what the players say (edge-extension/processing/logic.js): Playback
info's lines and a screenshot's file name, from the page's functions run in Node.js against the players' own
(picture_status, quality_tiers, local_media.stream_name, view_math.screenshot_path)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')
pytestmark = pytest.mark.skipif(not NODE, reason='Node.js is not installed')


def page(calls):
    """The page's answer to each [name, *args] call of LuxAcrisLogic, in Node.js."""
    script = (f'require({json.dumps(str(ROOT / "edge-extension" / "processing" / "logic.js"))});'
              f'const L = globalThis.LuxAcrisLogic;'
              f'process.stdout.write(JSON.stringify({json.dumps(calls)}.map(([name, ...args]) => L[name](...args))));')
    run = subprocess.run([NODE, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=60,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert run.returncode == 0, run.stderr[-2000:]
    return json.loads(run.stdout)


# (title, address, seconds, kind): titles with what a file name cannot hold, white space of every kind Python and the
# browser read differently, long ones, none (the address instead), addresses with odd paths, and halfway milliseconds.
SHOTS = [
    ('A film: part 1/2', 'https://video.example/watch?v=1', 83.4567, ''),
    ('A film', 'https://video.example/', 3723.5, ' original'),
    ('A film', 'https://video.example/', 3723.5, ' processed'),
    ('', 'https://Video.Example/films/caf%C3%A9.mp4/', 0, ''),
    ('https://a.example/x', 'https://a.example/x', 1.0, ''),
    ('   ', 'http://[::1]:8080/a.b.mp4', 0, ''),
    ('', 'https://a.example/', 0, ''),
    ('', 'https://a.example/.hidden', 0, ''),
    ('', 'https://a.example/name.', 0, ''),
    ('', 'https://a.example/bad%ZZname.mp4', 0, ''),
    ('', 'https://a.example/cut%E2%82', 0, ''),
    ('', 'https://a.example/a%5Cb.mp4', 0, ''),
    ('x' * 69 + '\U0001F600tail', 'https://a.example/', 1, ''),
    ('a' * 200, 'https://a.example/', 1, ''),
    ('.. a ..', 'https://a.example/', 1, ''),
    ('trailing dots...', 'https://a.example/', 1, ''),
    ('?*', 'https://a.example/', 1, ''),
    ('a\\b|c', 'https://a.example/', 1, ''),
    ('x' * 69 + ' tail', 'https://a.example/', 1, ''),
    ('tab\tand\nnew line', 'https://a.example/', 1, ''),
    ('no\u00a0break and\u3000wide', 'https://a.example/', 1, ''),
    ('\x85next line\x1c', 'https://a.example/', 1, ''),
    ('\ufeffmark\ufeff', 'https://a.example/', 1, ''),
    ('\x1c', 'https://a.example/v.mp4', 1, ''),
    ('a', 'https://a.example/', 0.0625, ''),
    ('a', 'https://a.example/', 0.1875, ''),
    ('a', 'https://a.example/', 0.0005, ''),
    ('a', 'https://a.example/', -3, ''),
    ('a', 'https://a.example/', 36000.001, ''),
]


# The players cut a name to keep its folder's path within MAX_PATH (view_math.screenshot_path); the page names a file
# for the browser's downloads, whose folder it does not know: its names are the players' in a folder of one letter.
FOLDER = Path('f')


def test_a_shots_proposed_file_name_is_the_players_for_a_web_video():
    from luxacris.local_media import stream_name
    from luxacris.view_math import screenshot_pair_paths, screenshot_path
    named = page([['shotName', title, url, seconds, kind] for title, url, seconds, kind in SHOTS])
    for (title, url, seconds, kind), name in zip(SHOTS, named):
        stem = stream_name(url, title)
        players = (screenshot_path(FOLDER, None, seconds, 'png', name=stem) if not kind else
                   screenshot_pair_paths(FOLDER, None, seconds, 'png', name=stem)[kind == ' processed'])
        assert name == players.name, (title, url, seconds, kind)


def test_the_players_folder_rule_cuts_only_their_own_names():
    """In a deep folder the players cut a long name to fit MAX_PATH; the page's name for the same video stays whole."""
    from luxacris.local_media import stream_name
    from luxacris.view_math import screenshot_path
    title, url = 'x' * 69 + ' tail', 'https://a.example/'
    deep = Path('f' * 186)
    name, = page([['shotName', title, url, 1, '']])
    assert screenshot_path(deep, None, 1, 'png', name=stream_name(url, title)).name != name
    assert screenshot_path(FOLDER, None, 1, 'png', name=stream_name(url, title)).name == name


def test_playback_info_reads_as_the_players_input_output_and_timing():
    from luxacris import picture_status, player_passes, quality_tiers
    # The frame's pixel formats (WebCodecs) and the players' names for the same layouts (FFmpeg's).
    formats = {'I420': 'yuv420p', 'I420P10': 'yuv420p10', 'I420P12': 'yuv420p12', 'I420A': 'yuva420p',
               'I420AP10': 'yuva420p10', 'I422': 'yuv422p', 'I422P10': 'yuv422p10', 'I422A': 'yuva422p',
               'I444': 'yuv444p', 'I444P12': 'yuv444p12', 'NV12': 'nv12', 'RGBA': 'rgba', 'RGBX': 'rgb0',
               'BGRA': 'bgra', 'BGRX': 'bgr0'}
    # Source rates as the page measures them, and the sizes a frame is shown at.
    rates = [24000 / 1001, 30000 / 1001, 60000 / 1001, 25, 23.9, 59.9, 120, 12.5]
    shown = [(1920, 1080), (1440, 1080), (2560, 1080), (1920, 1440)]
    canvases = {'rgba16float': 'rgba16hf', 'bgra8unorm': 'bgra8', 'rgba8unorm': 'rgba8'}
    # (frame ms, budget ms, playback rate)
    timings = [(4.21, 33.367, 30000 / 1001), (0.0, 40.0, 25), (41.25, 16.683, 60000 / 1001), (12.05, 41.708, 24),
               (0.25, 8.75, 120), (16.75, 16.65, 60), (4.2, 20.854, 2 * 24000 / 1001)]
    calls = [['infoLines', {}, {'width': 1920, 'height': 1080, 'display': [1920, 1080], 'rate': rate, 'format': fmt}]
             for fmt in formats for rate in rates]
    calls += [['infoLines', {}, {'width': 1920, 'height': 1080, 'display': list(size)}] for size in shown]
    calls += [['infoLines', {'canvas': canvas}, {'shown': 'processed'}] for canvas in canvases]
    calls += [['timingText', *t] for t in timings]
    calls += [['infoLines', {}, {'compare': True}]]
    answers = iter(page(calls))
    for fmt, players in formats.items():
        for rate in rates:
            line = picture_status.input_line({'w': 1920, 'h': 1080, 'pixelformat': players}, {'demux-fps': rate})
            assert next(answers) == [line], (fmt, rate)
    for dw, dh in shown:
        assert next(answers) == [picture_status.input_line({'w': 1920, 'h': 1080, 'dw': dw, 'dh': dh}, {})], (dw, dh)
    for canvas, swapchain in canvases.items():
        assert next(answers)[0] == picture_status.output_line('SDR', None, swapchain), canvas
    for frame, budget, rate in timings:
        # The players' rate in the Fit line: the playback's frames a second, to three decimals (PlayerWindow.frame_rate).
        assert next(answers) == quality_tiers.timing(frame, budget, round(rate, 3)), (frame, budget, rate)
    compare, = next(answers)
    assert f'"{compare}"' in Path(player_passes.__file__).read_text(encoding='utf-8')
