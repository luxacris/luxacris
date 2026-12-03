# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Diagnostics (luxacris/diagnostics.py): the report's text, its privacy, and the local player's
right-click "Save diagnostics…". The real playback check runs in the integration tier."""
import json
import os
from pathlib import Path
import re
import subprocess

import pytest

from luxacris import diagnostics, player_log

PASSES = {'fresh': [{'desc': 'luxacris sharpen (medium)', 'last': 410000, 'avg': 400000, 'peak': 520000, 'count': 5},
                    {'desc': 'output scaling', 'last': 90000, 'avg': 100000, 'peak': 110000, 'count': 5}],
          'redraw': [{'desc': 'output scaling', 'last': 80000, 'avg': 80000, 'peak': 80000, 'count': 1}]}

SYSTEM = {'luxacris': '0.11.0', 'windows': 'Windows-11-10.0.22000-SP0', 'architecture': 'AMD64',
          'display_adapters': [{'name': 'Example GPU', 'driver': '1.0.0.1', 'date': '2026-09-01'}],
          'mpv_version': {'ok': True, 'output': 'mpv v0.41.0-1087\n FFmpeg version: N-126918\n libplacebo version: 7.372'},
          'vulkan': {'ok': True, 'output': 'Example GPU · Vulkan 1.4'},
          'gpu_api': 'Vulkan (default; Direct3D 11 only if Vulkan cannot start)',
          'displays': [{'device': 'DISPLAY1', 'name': 'TV', 'primary': True, 'hdr': True, 'hdr_supported': True,
                        'peak_nits': 1200.0, 'full_frame_nits': 500.0, 'min_nits': 0.005, 'sdr_white_nits': 240.0,
                        'bits_per_color': 10, 'calibrated': False, 'calibrated_peak_nits': None,
                        'width': 3840, 'height': 2160, 'hz': 119.88, 'interlaced': False}]}


def test_a_display_line_names_mode_hdr_and_brightness():
    line = diagnostics.display_line(SYSTEM['displays'][0])
    assert line == ('DISPLAY1 · TV · 3840×2160 · 119.88 Hz · HDR on · peak 1200 nits · full frame 500 nits · '
                    'SDR white 240 nits · black 0.005 nits · 10-bit · primary')
    off = diagnostics.display_line({'device': 'DISPLAY2', 'name': '', 'hdr': False, 'hdr_supported': True})
    assert off == 'DISPLAY2 · unnamed · HDR off (supported)'


def test_the_display_row_carries_the_signals_colour_format(monkeypatch):
    """diagnostics.display() keeps the format display_probe read, for the Displays section."""
    import platform
    from luxacris import display_mode, display_probe
    monkeypatch.setattr(platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: display_probe.DisplayInfo(
        name='TV', device=r'\\.\DISPLAY1', bits_per_color=10, link_encoding='YCbCr 4:2:0'))

    class NoModes:
        def current(self, device):
            raise OSError('no mode')

    monkeypatch.setattr(display_mode, 'ModeApi', NoModes)
    row = diagnostics.display(None, True)
    assert row['link_encoding'] == 'YCbCr 4:2:0' and row['bits_per_color'] == 10
    assert diagnostics.display_line(row) == 'DISPLAY1 · TV · HDR unknown · 10-bit YCbCr 4:2:0 · primary'


def test_a_display_line_names_the_signals_colour_format():
    row = {'device': 'DISPLAY1', 'name': 'TV', 'hdr': True}
    assert diagnostics.display_line({**row, 'bits_per_color': 10, 'link_encoding': 'YCbCr 4:2:2'}) == \
        'DISPLAY1 · TV · HDR on · 10-bit YCbCr 4:2:2'
    assert diagnostics.display_line({**row, 'link_encoding': 'RGB'}) == 'DISPLAY1 · TV · HDR on · RGB'
    assert diagnostics.display_line({**row, 'bits_per_color': 8, 'link_encoding': None}) == 'DISPLAY1 · TV · HDR on · 8-bit'


def test_pass_times_are_listed_with_their_sum():
    lines = diagnostics.pass_lines(PASSES)
    assert lines[0] == 'fresh    0.400 ms avg · 0.410 last · 0.520 peak · luxacris sharpen (medium)'
    assert 'fresh    0.500 ms avg in all' in lines and 'redraw   0.080 ms avg in all' in lines
    assert diagnostics.pass_lines(None) == []


def test_the_file_has_no_file_names_addresses_or_user_name(monkeypatch):
    monkeypatch.setenv('USERPROFILE', r'C:\Users\Somebody')
    secret = r'D:\Films\Holiday 2025\Holiday.mkv'

    class Player(list):
        private = diagnostics.private_names(secret)        # as PlayerDiagnostics.sections() builds it
    player = Player([('Recent mpv warnings', [
        r'[ffmpeg] D:/Films/Holiday 2025/Holiday.mkv: invalid data',
        r'Cannot load C:\Users\Somebody\AppData\Local\Temp\x.glsl',
        'Opening https://www.youtube.com/watch?v=Xy0_aB1-cD2&list=secret']),
        ('Renderer', [json.dumps({'path': secret})])])
    text = diagnostics.text(SYSTEM, player)
    assert text.startswith('Player diagnostics\nSaved ')
    assert diagnostics.INCLUDED in text
    for hidden in ('Holiday', 'Films', 'Somebody', 'list=secret'):
        assert hidden not in text, hidden
    assert '[ffmpeg] <file>: invalid data' in text
    assert 'Cannot load <file .glsl>' in text and 'Opening <url>' in text and 'Xy0_aB1-cD2' not in text
    assert 'Adapter: Example GPU · driver 1.0.0.1 (2026-09-01)' in text
    assert 'mpv: mpv v0.41.0-1087\n    FFmpeg version: N-126918\n    libplacebo version: 7.372' in text
    assert 'Displays\n  DISPLAY1 · TV · 3840×2160' in text
    assert text.count('Lux Acris') == 1          # the version line; the brand once (docs/dev/names.md)


def test_the_private_names_are_the_path_its_folder_and_its_name():
    assert diagnostics.private_names(r'D:\Films\HDR.mkv') == (r'D:\Films\HDR.mkv', r'D:\Films', 'HDR.mkv')
    assert diagnostics.private_names('https://www.youtube.com/watch?v=x') == ()
    assert diagnostics.private_names('') == ()
    text = diagnostics.scrub('HDR on · D:/Films/HDR.mkv', diagnostics.private_names(r'D:\Films\HDR.mkv'))
    assert text == 'HDR on · <file>'          # the stem alone is a common word: kept


def test_home_and_temp_are_scrubbed_in_their_long_and_short_forms(monkeypatch):
    import tempfile
    long_home, short_home = r'C:\Users\John Smith', r'C:\Users\JOHNSM~1'
    forms = {long_home: (long_home, short_home),
             short_home + r'\AppData\Local\Temp': (long_home + r'\AppData\Local\Temp', short_home + r'\AppData\Local\Temp')}
    monkeypatch.setattr(player_log, 'path_forms', lambda path: forms[str(path)])
    monkeypatch.setenv('USERPROFILE', long_home)
    monkeypatch.setattr(tempfile, 'gettempdir', lambda: short_home + r'\AppData\Local\Temp')
    text = diagnostics.scrub('\n'.join([
        r'--log-file=C:\Users\JOHNSM~1\AppData\Local\Temp\luxacris-x\a.log',
        r'--script=C:/Users/John Smith/AppData/Local/Temp/luxacris-probe/p.lua',
        r'{"path": "C:\\Users\\JOHNSM~1\\Videos\\a.mkv"}',
        r'C:\Users\John Smith\Documents\x.txt',
        r'TEMP is C:\Users\JOHNSM~1\AppData\Local\Temp, the profile C:\Users\John Smith']))
    assert 'JOHNSM' not in text and 'John' not in text, text
    # The folders alone keep their names; under them, a file keeps only its type (hide_paths).
    assert text.splitlines() == ['--log-file=<file .log>', '--script=<file .lua>', '{"path": "<file .mkv>"}',
                                 '<file .txt>', 'TEMP is <temp>, the profile %USERPROFILE%']


# Realistic mpv and player lines that name other files than the one playing: each keeps its
# message and the file's type, and nothing of the name or its folders.
OTHER_FILES = [
    (r"[file] Cannot open file 'D:\Films\Anna's Garden (2001)\Anna's Garden.mkv': No such file or directory",
     "[file] Cannot open file '<file .mkv>': No such file or directory"),
    (r'[playlist] Opening \\NAS\share\Lists\Weekend Marathon.m3u8', '[playlist] Opening <file .m3u8>'),
    (r'[cplayer] Playing: Episode 02 - Our Trip.mkv', '[cplayer] Playing: <file .mkv>'),
    (r'[sub] Can not open external file E:\Subs\Family Name.en.srt.', '[sub] Can not open external file <file .srt>.'),
    (r'[cplayer] Can not open external file E:/Subs/Family Name.en.srt: Invalid data',
     '[cplayer] Can not open external file <file .srt>: Invalid data'),
    (r'[sub] Loading subtitles: Family Name.en.ass', '[sub] Loading subtitles: <file .ass>'),
    (r"[audio] Loading external audio track 'F:/Audio/Director Commentary.flac'",
     "[audio] Loading external audio track '<file .flac>'"),
    (r'[file] Cannot open file \\?\G:\Private\Long Name\Commentary.ac3: error',
     '[file] Cannot open file <file .ac3>: error'),
    (r"[vo/gpu-next/libplacebo] Failed to load shader "
     r"'C:/Users/Somebody/AppData/Roaming/mpv/shaders/My Secret Shader.glsl'",
     "[vo/gpu-next/libplacebo] Failed to load shader '<file .glsl>'"),
    (r'[vo/gpu-next] Cannot load ~~/shaders/Secret_x2.glsl', '[vo/gpu-next] Cannot load <file .glsl>'),
    (r'[user_shader] shaders/Secret Name.hook failed', '[user_shader] <file .hook> failed'),
    (r'Player: Your shaders: My Secret Shader.glsl not added: it does not compile',
     'Player: Your shaders: <file .glsl> not added: it does not compile'),
    (r'[ffmpeg] D:/Films/a.mkv: invalid data at 1234, see D:\Logs\b c\x.log',
     '[ffmpeg] <file .mkv>: invalid data at 1234, see <file .log>'),
    (r'[file] Cannot open directory D:\Private Films\Season 1: Access denied',
     '[file] Cannot open directory <path>: Access denied'),
    # An apostrophe inside a name is no closing quote; a dot in a folder's name is no type.
    (r"[file] Cannot open D:\Jane's Videos\Wedding", '[file] Cannot open <path>'),
    (r'[file] Cannot open D:\Videos\Jane.Doe Family\clip', '[file] Cannot open <path>'),
    (r'[file] Cannot open D:\Videos\St. Ives Trip\clip.mkv', '[file] Cannot open <file .mkv>'),
    (r"[file] Cannot open D:\Videos\Jane's Wedding.mkv", '[file] Cannot open <file .mkv>'),
    # A typeless path ends before a tail that holds no more path.
    (r'[file] Cannot open D:\Videos\Wedding (error 5)', '[file] Cannot open <path> (error 5)'),
    (r'[file] Cannot open D:\Video\Jane+Bob 2019.mp4 (code 2)', '[file] Cannot open <file .mp4> (code 2)'),
    (r'Error: D:\Videos\Wedding.mkv, D:\Videos\Party', 'Error: <file .mkv>, <path>'),
    # file:// addresses, shares, long-path prefixes, mpv's and Windows' folder names.
    (r'Opening file:///D:/Videos/Holiday Pics/Grandma clip', 'Opening <path>'),
    (r'Opening file:///D:/Videos/Grandma%27s%20Birthday/clip', 'Opening <path>'),
    (r'Opening file://NAS/share/Holiday/clip.mkv', 'Opening <file .mkv>'),
    (r'Cannot open //NAS/Media/Family/Wedding 2019.mkv', 'Cannot open <file .mkv>'),
    (r'Cannot open \\?\UNC\NAS\Media\Family\Wedding 2019.mkv', 'Cannot open <file .mkv>'),
    (r'Cannot open %APPDATA%\mpv\scripts\private_thing.lua', 'Cannot open <file .lua>'),
    (r'Cannot open ~/Videos/Wedding.mkv', 'Cannot open <file .mkv>'),
    (r'Cannot open "D:\Фильмы\Свадьба Иры"', 'Cannot open "<path>"'),
    (r'"path": "C:\\Users\\Somebody\\Videos\\Family Trip 2023.mkv",', '"path": "<file .mkv>",'),
    # Relative paths and quoted or bare names of every kind of type.
    (r"Cannot open 'Home Videos/Grandma'", "Cannot open '<path>'"),
    (r'Cannot open Home\Grandma', 'Cannot open <path>'),
    (r"[file] Cannot open file 'Jane Doe.wma'", "[file] Cannot open file '<file .wma>'"),
    (r"Font 'Jane Handwriting.ttf' not found", "Font '<file .ttf>' not found"),
    (r'[ffmpeg/demuxer] Attachment Jane Doe Signature.otf', '[ffmpeg/demuxer] <file .otf>'),
    (r'[ffmpeg] Opening Trip.to.Paris.2019.mkv failed', '[ffmpeg] <file .mkv> failed'),
    (r'[ao/wasapi] Could not open Jane_Doe_Podcast.opus', '[ao/wasapi] <file .opus>'),
    (r'[ad] Jane_Doe_Podcast.OPUS decode error', '[ad] <file .opus> decode error'),
    # An apostrophe inside a bare name is part of it.
    (r"[sub] Loading subtitles: Lucy's Party.en.srt", '[sub] Loading subtitles: <file .srt>'),
    (r"Playing: Tom's Holiday 2019.mp4", 'Playing: <file .mp4>'),
    (r"Your shaders: Jane's tint.glsl checked on this GPU: on", 'Your shaders: <file .glsl> checked on this GPU: on'),
    # A folder's own words after it are the folder's; only an error's note is not.
    (r"[file] Cannot open D:\Videos\Jane (Lucy's 80th)", '[file] Cannot open <path>'),
    (r'[file] Cannot open D:\Photos\Smith, Jane', '[file] Cannot open <path>'),
    (r'[file] Cannot open D:\Videos\Some Film (1999)', '[file] Cannot open <path>'),
    (r'[file] Cannot open D:\Фото\Ирина (бабушка)', '[file] Cannot open <path>'),
    (r'[file] Cannot open D:\Videos\Wedding (Error 0x80070005)', '[file] Cannot open <path> (Error 0x80070005)'),
    (r'[file] Cannot open D:\Videos\Wedding (code 2)', '[file] Cannot open <path> (code 2)'),
    (r'[file] Skipped (see D:\Videos\Extras).', '[file] Skipped (see <path>).'),
    (r'(see D:\Videos\Jane (2019)) and more', '(see <path>) and more'),
    (r'[see D:\Videos\Jane [2019]]', '[see <path>]'),
    (r'[file] Cannot open D:\Videos\Jane (error 5)\Wedding', '[file] Cannot open <path>'),
    (r'[file] Cannot open D:\Videos\Jane (ERROR in title)', '[file] Cannot open <path>'),
    # Brackets that balance are part of a bare name; mpv's [module] at the line's start is not.
    (r'Cannot open Our Wedding (2019) [1080p].mkv', '<file .mkv>'),
    (r'[sub] Loading subtitles: Our Wedding (2019).srt', '[sub] Loading subtitles: <file .srt>'),
    (r'[sub] Loading subtitles: Our Wedding (2019) [1080p].en.srt', '[sub] Loading subtitles: <file .srt>'),
    (r'Your shaders: Jane tint (v2).glsl (source)', 'Your shaders: <file .glsl> (source)'),
    (r"Rescale: On · Jane's doubler [fast].glsl (your doubler)", 'Rescale: On · <file .glsl> (your doubler)'),
    (r'Loading [Group] Our Wedding - 01 [ABCD1234].mkv', '<file .mkv>'),
    (r'Subtitles: Our Wedding {Lucy}.ass', 'Subtitles: <file .ass>'),
    (r'[sub] Cannot load Jane Doe Interview.sup', '[sub] <file .sup>'),
    (r"Loading 1990's Party.mkv", '<file .mkv>'),
    # No video's ID: an address goes whole, and a yt-dlp line keeps its extractor and message.
    (r'[cplayer] Opening https://www.youtube.com/watch?v=aqz-KE-bpKQ&t=30', '[cplayer] Opening <url>'),
    (r'[ytdl_hook] ERROR: [youtube] aqz-KE-bpKQ: Sign in to confirm your age',
     '[ytdl_hook] ERROR: [youtube] <id>: Sign in to confirm your age'),
    (r'[ytdl_hook] [youtube] aqz-KE-bpKQ: Downloading webpage', '[ytdl_hook] [youtube] <id>: Downloading webpage'),
    (r'[youtube] aqz-KE-bpKQ: Downloading webpage', '[youtube] <id>: Downloading webpage'),
    (r'WARNING: [youtube:tab] PLx1234: Incomplete data', 'WARNING: [youtube:tab] <id>: Incomplete data'),
    (r'[Instagram] CxYz12AbC_d: Downloading webpage', '[Instagram] <id>: Downloading webpage'),
    (r'[youtube:tab] @JaneDoe/videos: Downloading page 1', '[youtube:tab] <id>: Downloading page 1'),
    (r'[generic] Our%20Wedding: Extracting information', '[generic] <id>: Extracting information'),
    (r'[ytdl_hook] [generic] Our Wedding: Downloading webpage', '[ytdl_hook] [generic] <id>: Downloading webpage'),
    (r'[ytdl_hook] ERROR: [vimeo] 123456789: Unable to download', '[ytdl_hook] ERROR: [vimeo] <id>: Unable to download'),
    (r'ERROR:[youtube] aqz-KE-bpKQ: Video unavailable', 'ERROR:[youtube] <id>: Video unavailable'),
    (r'[youtube] Extracting URL: https://www.youtube.com/watch?v=aqz-KE-bpKQ', '[youtube] Extracting URL: <url>'),
    # A search's query names what was looked for: to the line's end, or to its closing quote.
    (r'[cplayer] Playing: ytdl://ytsearch:our wedding', '[cplayer] Playing: <search>'),
    (r'[ytdl_hook] ERROR: [youtube:search] our wedding: no results',
     '[ytdl_hook] ERROR: [youtube:search] <id>: no results'),
    (r'[soundcloud:search] Jane Doe mix: Downloading', '[soundcloud:search] <id>: Downloading'),
    (r'ERROR: [youtube] aqz-KE-bpKQ: [youtube:tab] PLx1234: gone', 'ERROR: [youtube] <id>: [youtube:tab] <id>: gone'),
    (r'[niconico] sm123456789: Downloading webpage', '[niconico] <id>: Downloading webpage'),
    (r'ERROR: [youtube] [ytdl_hook] [x] y: z', 'ERROR: [youtube] <id>: z'),
    # An ID's own colon (a time, a:b) without a space after it is part of the ID.
    (r'[generic] Our Wedding 10:30: Downloading webpage', '[generic] <id>: Downloading webpage'),
    (r'[youtube:search] our wedding 10:30: no results', '[youtube:search] <id>: no results'),
    (r'ERROR: [youtube:search] a:b: x', 'ERROR: [youtube:search] <id>: x'),
    (r'[sub] Our Wedding.dfxp failed', '[sub] <file .dfxp> failed'),
    (r'[sub] Our Wedding.en.pgs', '[sub] <file .pgs>'),
    (r'[ytdl_hook] ytdl://ytsearch5:our wedding 2019', '[ytdl_hook] <search>'),
    (r'''Opening "ytdl://ytsearchall:Lucy's party" failed''', 'Opening "<search>" failed'),
    (r"[file] Cannot open 'ytsearchdate:our wedding': no such file", "[file] Cannot open '<search>': no such file"),
    (r'[ytdl_hook] scsearch:jane doe mix', '[ytdl_hook] <search>'),
    (r'[ytdl_hook] gvsearch3:our trip', '[ytdl_hook] <search>'),
    (r'[ytdl_hook] [youtube:search] our wedding: Downloading page 1', '[ytdl_hook] [youtube:search] <id>: Downloading page 1'),
    (r'[cplayer] Opening https://example.com/y failed', '[cplayer] Opening <url> failed'),
    # A leading tag of the name's own is no mpv [module].
    (r'[Jane] Our Wedding.mkv', '<file .mkv>'),
    (r'[Group] Our Wedding - 01 [ABCD1234].mkv', '<file .mkv>'),
    (r'[2019] Our Wedding.en.srt failed', '<file .srt> failed'),
    (r'  [ffmpeg/demuxer] Opening Our Wedding (2019).mkv failed', '  [ffmpeg/demuxer] <file .mkv> failed'),
]
KEPT = ['Output: yuv420p · bt.709 · pq · 1000 nits · 23.976/1.001 fps',
        '[cplayer] Warning: frame dropped',
        '[ffmpeg] [tls] error: handshake failed',
        '[youtube:search] a line without its colon',
        '[cplayer] search: no results',
        '[vo/gpu-next] [libplacebo] spirv: compile failed',
        '[vo/gpu-next/libplacebo] d3d11: Using vulkan-1.dll version 1.4',
        'Adapter: Example GPU · driver 1.0.0.1 (2026-09-01)',
        '[ffmpeg/demuxer] matroska,webm: Unknown entry 0x1234',
        'Shaders: sharpen-medium, user shader 1 (.glsl), user shader 2 (.hook)',
        'fresh    0.400 ms avg · 0.410 last · 0.520 peak · luxacris sharpen (medium)',
        '[vo/gpu-next/libplacebo] Shader compilation failed: error X3004: undeclared identifier main.hook',
        '[stats] Lua error: @stats.lua:123: attempt to index a nil value',
        "[osc] Cannot load 'osc.lua'",
        'Vulkan 1.3.296 driver 2.0.331; loaded vulkan-1.dll',
        '{"event": "log", "text": "a\\nb", "level": "warn"}']


@pytest.mark.parametrize('line, expected', OTHER_FILES)
def test_a_line_naming_another_file_keeps_only_its_type(monkeypatch, line, expected):
    monkeypatch.setenv('USERPROFILE', r'C:\Users\Somebody')
    assert diagnostics.scrub(line) == expected


def test_the_mpv_warnings_name_no_file_and_the_rest_stays(monkeypatch):
    """The whole file: the recent mpv warnings name a playlist, a subtitle, an external audio file and
    a user shader; none of their names, folders or the user's name is left, and lines without a path
    are as they were."""
    monkeypatch.setenv('USERPROFILE', r'C:\Users\Somebody')

    class Player(list):
        private = diagnostics.private_names(r'D:\Films\Holiday.mkv')
    text = diagnostics.text(SYSTEM, Player([('Recent mpv warnings', [line for line, _ in OTHER_FILES] + KEPT)]))
    for word in ('Anna', 'Garden', 'NAS', 'Weekend', 'Marathon', 'Episode', 'Trip', 'Family', 'Subs', 'Audio',
                 'Director', 'Private', 'Secret', 'Somebody', 'Roaming', 'Season', 'Logs', 'Films', 'Jane', 'Doe',
                 'Wedding', 'Grandma', 'Holiday', 'Birthday', 'Handwriting', 'Signature', 'Paris', 'Party', 'Bob',
                 'Smith', 'Свадьба', 'private_thing'):
        assert word not in text, word
    for _, expected in OTHER_FILES:
        assert expected in text, expected
    for line in KEPT:
        assert line in text, line


def test_the_shaders_line_names_the_players_own_and_numbers_the_users(monkeypatch, tmp_path):
    from luxacris import config
    monkeypatch.setattr(config, 'SHADER_CACHE', tmp_path / 'Shaders')
    paths = [tmp_path / 'Shaders' / 'sharpen-medium-ab12.glsl', tmp_path / 'Shaders' / 'yours' / 'yours-0123abcd.glsl',
             r'C:\Users\Somebody\shaders\My Secret.hook', tmp_path / 'Shaders' / 'dither-x.glsl',
             tmp_path / 'Shaders' / 'yours' / 'yours-0123abcd-from-1.5.glsl', 'noext']
    assert diagnostics.shader_names([str(p) for p in paths]) == [
        'sharpen-medium-ab12', 'user shader 1 (.glsl)', 'user shader 2 (.hook)', 'dither-x', 'user shader 3 (.glsl)',
        'user shader 4 (no type)']
    assert diagnostics.shader_names(None) == []


def test_this_pcs_folders_have_their_forms(tmp_path):
    """A folder named in its long or its 8.3 short form has both forms (one, where the volume makes no short
    names)."""
    folder = tmp_path / 'a long folder name'
    folder.mkdir()
    long = short = os.path.realpath(folder)
    if os.name == 'nt':     # cmd's %~s gives the short form without the code under test
        short = subprocess.run(f'cmd /d /c for %I in ("{long}") do @echo %~sI', capture_output=True, encoding='oem',
                               creationflags=subprocess.CREATE_NO_WINDOW, check=True).stdout.strip()
    for given in (long, short, str(folder)):
        assert {long, short} <= set(player_log.path_forms(given)) <= {long, short, given}, given


def test_a_part_that_fails_or_hangs_is_named_and_the_others_stay(monkeypatch):
    import threading
    release = threading.Event()
    monkeypatch.setitem(diagnostics.PART_TIMEOUTS, 'displays', 0.3)
    monkeypatch.setattr(diagnostics, 'displays', lambda: release.wait(5) or [])
    monkeypatch.setattr(diagnostics, 'adapters', lambda: 1 / 0)
    monkeypatch.setattr(diagnostics.gpu_api, 'probe_vulkan', lambda: ('', 'Vulkan 1.4 · GPU'))
    monkeypatch.setattr(diagnostics, 'executable', lambda name: None)
    try:
        info = diagnostics.report(check=False)
    finally:
        release.set()
    assert info['errors'] == {'displays': 'timed out after 0.3 s', 'display_adapters': 'failed: ZeroDivisionError(\'division by zero\')'}
    assert info['vulkan'] == {'ok': True, 'output': 'Vulkan 1.4 · GPU'}
    text = diagnostics.text(info)
    assert 'Adapters: unknown (failed: ZeroDivisionError' in text
    assert 'Displays\n  unknown (timed out after 0.3 s)' in text
    assert 'Vulkan: available · Vulkan 1.4 · GPU' in text and 'mpv: mpv not found' in text


def test_a_failed_collection_says_so_instead_of_reading_as_absent():
    text = diagnostics.text({'error': 'the system part ended with exit code 3221225477'})
    assert 'Not collected: the system part ended with exit code 3221225477' in text
    assert 'mpv: unknown (the system part ended' in text and 'Vulkan: unknown (the system part ended' in text
    assert 'Displays\n  unknown (the system part ended' in text
    assert 'not found' not in text and 'not usable' not in text and 'none found' not in text


def test_the_system_part_runs_in_a_child_process(monkeypatch):
    import subprocess
    seen = {}

    def run(command, cwd=None, timeout=None, **_):
        seen.update(command=command, cwd=cwd, timeout=timeout)
        return subprocess.CompletedProcess(command, 0, json.dumps(SYSTEM), '')
    monkeypatch.setattr(diagnostics.subprocess, 'run', run)
    assert diagnostics.system_report(14) == SYSTEM
    assert seen['command'][1:] == ['-m', 'luxacris.diagnostics', '--no-check', '--report-json', '--limit', '12']
    assert seen['timeout'] == 14 and (Path(seen['cwd']) / 'luxacris' / 'diagnostics.py').is_file()
    monkeypatch.setattr(diagnostics.subprocess, 'run',
                        lambda command, **_: subprocess.CompletedProcess(command, 3221225477, '', 'vulkan-1.dll crashed'))
    assert diagnostics.system_report(14) == {
        'error': 'the system part ended with exit code 3221225477: vulkan-1.dll crashed'}
    monkeypatch.setattr(diagnostics.sys, 'frozen', True, raising=False)
    assert diagnostics.child_command()[0][1:] == ['--diagnostics', '--no-check', '--report-json']


def test_the_child_writes_the_report_as_json(monkeypatch, capsys):
    monkeypatch.setattr(diagnostics, 'report', lambda check=True, limit=None: dict(SYSTEM, check=check, limit=limit))
    assert diagnostics.main(['--no-check', '--report-json', '--limit', '9']) == 0
    assert json.loads(capsys.readouterr().out) == dict(SYSTEM, check=False, limit=9.0)


def test_the_playback_check_reads_as_text():
    check = {'ok': True, 'context': 'd3d11', 'api': 'Direct3D 11', 'fallback': 'Vulkan found no GPU',
             'decoder': 'd3d11va', 'decoders_asked': 'vulkan,auto-safe', 'video': 'h264 1920×1080 24 fps → 1280×720',
             'played_seconds': 2.0, 'frames': diagnostics.frames({'frame-drop-count': 0, 'decoder-frame-drop-count': 1}),
             'passes': diagnostics.pass_lines(PASSES), 'warnings': []}
    lines = diagnostics.check_lines(check)
    assert lines[0] == 'GPU interface: Direct3D 11 (d3d11) · Direct3D 11 stood in for Vulkan: Vulkan found no GPU'
    assert lines[1] == 'Decoder: d3d11va (asked for vulkan,auto-safe)'
    assert lines[3] == 'Frames: dropped by the renderer 0 · dropped by the decoder 1 · delayed n/a · mistimed n/a'
    assert diagnostics.check_lines({'ok': False, 'output': 'mpv not found'}) == ['failed: mpv not found']


# ------------------------------------------------------------------ the local player's menu entry

def wait_for(condition, ms):
    import time
    from PySide6.QtTest import QTest
    deadline = time.monotonic() + ms / 1000
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    return condition()


@pytest.fixture
def player(tmp_path, monkeypatch):
    from test_local_player import make_window
    from luxacris.local_app import LocalPlayerWindow
    monkeypatch.setattr(LocalPlayerWindow, 'feature_classes', ())
    monkeypatch.setattr(diagnostics, 'system_report', lambda limit=12.0: dict(SYSTEM))
    window, fake = make_window(tmp_path, monkeypatch)
    yield window, fake
    window.close()


def test_save_diagnostics_is_on_both_right_click_menus(player):
    from PySide6.QtWidgets import QMenu
    window, _ = player
    menu = QMenu(window)
    window.context_actions(menu)
    names = [a.text() for a in menu.actions()]
    assert names[names.index('Playback log') + 1] == 'Save diagnostics…'
    home = window.home.context_menu()
    window.home_menu(home)
    names = [a.text() for a in home.actions()]
    assert names[-5:] == ['Save diagnostics…', 'Keyboard shortcuts…', '', 'User guide\tF1', 'About…']


def test_save_diagnostics_writes_the_open_videos_state(player, tmp_path, monkeypatch):
    from test_local_player import load
    from luxacris import config
    window, fake = player
    folder = tmp_path / 'Private Films'
    folder.mkdir()
    video = folder / 'Family Holiday.mkv'
    video.write_bytes(b'')
    load(window, fake, str(video))
    window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
    # A title (a stream's) too long for one line of the overlay, which continues it on the next, and a
    # chapter's title.
    monkeypatch.setattr(window, 'info_title', lambda: 'Grandmother Lucy Rides Again ' * 12)
    # the Playback log's drop record (InfoMixin.drops_latest; not in last_log) has a section of its own
    window.backend.last_log += '\n[ffmpeg/audio] truehd: quant_step_size larger than huff_lsbs'
    window.drops_latest = ['Player: 2 frames dropped at 1:06:12; this video so far: 2 dropped']
    window.chapter_items, window.chapter_index = [{'index': 0, 'title': 'Cake and Candles'}], 0
    assert len(window.info_lines()) > len(window.info_rows())
    target = tmp_path / 'out' / 'diagnostics.txt'
    target.parent.mkdir()
    monkeypatch.setattr(window, 'diagnostics_path', lambda: str(target))
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, *a: shown.append(text))
    window.save_diagnostics()
    assert shown == ['Saving diagnostics…']
    window.save_diagnostics()                     # one at a time, and it says so
    assert shown == ['Saving diagnostics…', 'Already saving diagnostics…']
    replies = {'hwdec-current': 'd3d11va', 'hwdec': ['vulkan', 'auto-safe'], 'current-gpu-context': 'winvk',
               'frame-drop-count': 3, 'decoder-frame-drop-count': 0, 'vo-passes': PASSES,
               'mpv-version': 'mpv v0.41.0', 'ffmpeg-version': 'N-126918', 'video-codec': 'H.264',
               'glsl-shaders': [str(config.SHADER_CACHE / 'sharpen-a.glsl'), str(folder / 'Secret Look.glsl')]}
    for prop in diagnostics.PLAYER_PROPERTIES:
        if prop in replies:
            fake.reply(window, prop, replies[prop])
        else:
            fake.reply(window, prop, None, error='property unavailable')
    assert wait_for(lambda: target.is_file(), 5000)
    text = target.read_text(encoding='utf-8')
    assert shown[-1] == 'Diagnostics saved · diagnostics.txt' and len(shown) == 3
    assert len([c for c in fake.calls if c == ('get_property', 'vo-passes')]) == 1
    for expected in ('Playback (the I overlay)\n  Input: MKV', 'Decoder: d3d11va (asked for vulkan,auto-safe)',
                     'GPU interface: Vulkan (winvk)', 'Frames: dropped by the renderer 3 · dropped by the decoder 0',
                     'fresh    0.400 ms avg · 0.410 last · 0.520 peak · luxacris sharpen (medium)',
                     'Shaders: sharpen-a, user shader 1 (.glsl)', "This window's display", 'Settings\n  Audio:',
                     'Rescale:', 'Displays\n  DISPLAY1 · TV',
                     'Recent mpv warnings\n', '  [ffmpeg/audio] truehd: quant_step_size larger than huff_lsbs\n',
                     'Dropped frames (the latest)\n  Player: 2 frames dropped at 1:06:12; this video so far: 2 dropped'):
        assert expected in text, expected
    assert 'Family Holiday' not in text and 'Private Films' not in text and 'Secret' not in text
    for word in ('Grandmother', 'Lucy', 'Rides', 'Cake', 'Candles'):
        assert word not in text, word
    assert '  Chapter 1/1\n' in text


def test_the_adapter_query_runs_windows_powershell_by_its_full_path(monkeypatch):
    """Never by a bare name, which Windows would also look for in the current and the app's folder."""
    import platform
    monkeypatch.setenv('SystemRoot', r'X:\Win')
    monkeypatch.setattr(platform, 'system', lambda: 'Windows')
    commands = []
    monkeypatch.setattr(diagnostics, 'capture', lambda command, timeout=15: commands.append(command) or
                        {'ok': True, 'output': '{"Name": "GPU", "DriverVersion": "1", "DriverDate": "2026-01-01"}'})
    diagnostics.adapters()
    assert commands[0][0] == r'X:\Win\System32\WindowsPowerShell\v1.0\powershell.exe'


def test_the_overlays_rows_keep_a_chapters_number_and_no_sign_in_site():
    assert diagnostics.personal_rows([
        'Chapter 3/12 · Cake and Candles', 'Audio: AC-3 5.1 · 448 kb/s',
        'Browser sign-in: Firefox for example.com · cookies from the profile', 'Browser sign-in: off',
        'Player: Browser sign-in: Microsoft Edge for news.example.org, quality Best']) == [
        'Chapter 3/12', 'Audio: AC-3 5.1 · 448 kb/s', 'Browser sign-in: Firefox for <site> · cookies from the profile',
        'Browser sign-in: off', 'Player: Browser sign-in: Microsoft Edge for <site>, quality Best']


def test_a_file_that_cannot_be_written_says_so(player, tmp_path, monkeypatch):
    window, fake = player
    monkeypatch.setattr(diagnostics.PlayerDiagnostics, 'TIMEOUT_S', 0.2)    # no replies: written after the timeout
    monkeypatch.setattr(window, 'diagnostics_path', lambda: str(tmp_path / 'missing' / 'folder' / 'd.txt'))
    shown = []
    monkeypatch.setattr(window, 'show_text', lambda text, *a: shown.append(text))
    window.save_diagnostics()
    assert wait_for(lambda: len(shown) == 2, 5000)
    assert shown[-1].startswith('Diagnostics not saved: ')
    assert window._diagnostics is None
    monkeypatch.setattr(window, 'diagnostics_path', lambda: '')       # cancelled: nothing happens
    window.save_diagnostics()
    assert len(shown) == 2


# ------------------------------------------------------------------ real mpv and GPU

@pytest.mark.integration
def test_the_report_plays_a_clip_and_names_decoder_frames_and_passes():
    """python -m luxacris.diagnostics on the machine running the tests: a real playback check in a hidden window."""
    info = diagnostics.report()
    check = info['playback_check']
    assert check['ok'], check
    assert check['api'] in ('Vulkan', 'Direct3D 11') and check['decoder'], check
    counts = check['frames']       # mpv counts mistimed frames only with display-synced video
    assert all(isinstance(counts[k], int) for k in ('dropped by the renderer', 'dropped by the decoder')), counts
    assert all(v is None or isinstance(v, int) for v in counts.values()), counts
    assert check['played_seconds'] > 1 and any('ms avg in all' in p for p in check['passes']), check
    assert info['displays'] and all('error' not in d for d in info['displays']), info['displays']
    assert info['display_adapters'] and info['display_adapters'][0]['driver'], info['display_adapters']
    text = diagnostics.text(info)
    assert 'Playback check' in text and 'Decoder: ' in text and 'GPU passes:' in text
    name = os.environ.get('USERNAME')       # as a folder in a path: a short user name can be part of other words
    assert not name or not re.search(rf'[\\/]{re.escape(name)}(?:[\\/]|$)', text.replace('%USERPROFILE%', ''),
                                     re.I | re.M)


def test_scrubbing_a_long_log_takes_linear_time():
    """The test pack scrubs whole mpv logs: long words, slashes and dots must not make a regex try
    every position again (a 3000-letter word took 30 ms a line before)."""
    import time
    text = '\n'.join(['x' * 3000, 'a/b/c/' * 500, 'C:/' + 'y' * 3000, 'a.' * 1500, 'word ' * 600 + 'name.mkv'] * 40)
    start = time.perf_counter()
    diagnostics.scrub(text)
    assert time.perf_counter() - start < 3.0
    # Many paths on one line, quoted (a list in a traceback) or typeless: each end is a lookup.
    for line in ('[' + ', '.join(f"'D:\\\\Videos\\\\Film {i} (2019).mkv'" for i in range(7000)) + ']',
                 ' '.join(f"'%APPDATA%\\Folder {i}'" for i in range(7000)), ' '.join(f'~/Folder {i}' for i in range(7000))):
        start = time.perf_counter()
        diagnostics.scrub(line)
        assert time.perf_counter() - start < 3.0
    # Many extractors on one line without a colon: each ID's colon is looked up once (seconds before).
    for line in ('[ytdl_hook] [youtube] ' * 10000, '[youtube:search] ' * 10000, '[search] ' * 25000,
                 '[ytdl_hook] [youtube] a:' * 10000, '[youtube:search] ' + 'a:' * 100000):
        start = time.perf_counter()
        diagnostics.scrub(line)
        assert time.perf_counter() - start < 3.0
