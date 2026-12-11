# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Processed copy in the local player (luxacris.local_copy): the Video page's row, its page and choices, when a
copy cannot be started and why, the job it hands the copy's own process, and what it says of that process's
messages, end and cancelling. The process here is a script that speaks its messages; the real one:
tests/test_file_copy_mpv.py."""
import dataclasses
import json
import os
from pathlib import Path
import sys
import time

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from luxacris import config, file_copy as F, file_copy_job, local_copy as L, local_film, local_view, mpv_build
from luxacris import preset_player
from luxacris.local_library import Library
from test_local_player import load, make_window

SPEAKER = '''
import json, sys, time
from pathlib import Path
job = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
part = Path(job['target'] + '.part')
def say(**m):
    print(json.dumps(m), flush=True)
say(stage='preparing')
part.write_bytes(b'half')
say(stage='writing', position=30.0, duration=120.0, size=[3840, 2160], motion='')
how = Path(sys.argv[1]).with_name('how.txt').read_text()
if how == 'wait':               # until the player's word, as the copy's process: its part removed, then its end
    for line in sys.stdin:
        if line.strip() == 'stop':
            part.unlink()
            Path(__file__).with_name('asked.txt').write_text('stop')
            say(stage='failed', why='it was cancelled')
            sys.exit(1)
    time.sleep(60)              # its input closed without the word: it goes on
if how == 'deaf':
    time.sleep(60)
if how == 'late':               # the word comes when the file already has its name: said as it is
    sys.stdin.readline()
if how == 'fail':
    part.unlink()
    say(stage='failed', why='the video renderer ended with 3: no reason given')
    sys.exit(1)
if how == 'die':
    sys.exit(7)
part.replace(job['target'])
say(stage='done')
'''


def copy_window(tmp_path, monkeypatch, how='done', kind='sdr', **settings):
    window, fake = make_window(tmp_path, monkeypatch, settings=settings)
    feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
    monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix == F.PATCH)
    monkeypatch.setattr(type(window), 'render_api', lambda self: 'vulkan')
    monkeypatch.setattr(type(window.display), 'kind', lambda self: kind)
    monkeypatch.setattr(feature, 'gpu_encoder', lambda: 'amf')
    monkeypatch.setattr(feature, 'ask_path', lambda: pytest.fail('the Save dialog would open'))
    script = tmp_path / 'speaker.py'
    script.write_text(SPEAKER, encoding='utf-8')
    prepare = file_copy_job.prepare

    def prepared(folder, *rest):
        Path(folder, 'how.txt').write_text(how)
        return prepare(folder, *rest)
    monkeypatch.setattr(file_copy_job, 'prepare', prepared)
    monkeypatch.setattr(L, 'job_command', lambda job: (sys.executable, [str(script), str(job)], str(tmp_path)))
    return window, fake, feature


def film(tmp_path, name='Film.mkv'):
    path = tmp_path / name
    path.write_bytes(b'0')
    return str(path)


def rows(menu):
    return [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]


def button(menu, start):
    return next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith(start))


def until(condition, seconds=20):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert condition()


def texts(fake):
    return [a[1] for a in fake.named('show-text')]


def test_the_row_and_the_page_say_what_a_copy_is_and_why_none_can_start(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        assert feature.unavailable().short == 'No video open'
        assert feature.main_rows() == [('video', ('Processed copy', 'No video open', L.GLYPH, 'copy'))]
        menu.options('copy')
        assert rows(menu)[-1] == 'Save a copy… No video open' and not button(menu, 'Save a copy…').isEnabled()
        load(window, fake, film(tmp_path))
        assert feature.unavailable() is None and feature.main_rows()[0][1][1] == ''
        # each thing a copy cannot be made of or with says so
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: False)
        assert feature.unavailable() is L.NOT_IN_BUILD
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: True)
        monkeypatch.setattr(type(window), 'render_api', lambda self: 'd3d11')
        assert feature.unavailable() is L.NO_VULKAN and feature.main_rows()[0][1][1] == 'Needs Vulkan'
        monkeypatch.setattr(type(window), 'render_api', lambda self: 'vulkan')
        monkeypatch.setattr(type(window.display), 'kind', lambda self: None)
        assert feature.unavailable().short == 'Not ready yet'
        monkeypatch.setattr(type(window.display), 'kind', lambda self: 'sdr')
        length, window.duration = window.duration, 0.0              # a raw stream: mpv reports no length
        assert feature.unavailable().short == 'Length not known'
        window.duration = length
        monkeypatch.setattr(type(window), 'current_audio_track', lambda self: {'id': 2, 'external': True})
        assert feature.unavailable().short == 'Not with sound from another file'
        monkeypatch.setattr(type(window), 'current_audio_track', lambda self: {'id': 2})
        assert feature.unavailable() is None
        media = window.media
        window.media = dataclasses.replace(media, kind='bluray')
        assert feature.unavailable().short == 'Not for a disc'
        window.media = media
        assert feature.unavailable() is None
        window.stream_url = 'https://example.org/v'
        assert feature.unavailable().short == 'Not for a web video'
        feature.save()                                              # refused: nothing starts
        assert not feature.writing()
    finally:
        window.close()


def test_the_choices_are_kept_and_the_encoder_follows_the_gpu_until_chosen(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        load(window, fake, film(tmp_path))
        assert (feature.size, feature.rate, feature.peak, feature.encoder) == ('4k', None, 1000, None)
        assert feature.chosen_encoder() == 'amf'
        menu.options('copy')
        assert rows(menu)[1:5] == ['Size 4K · fits 3840 × 2160', "Frame rate The video's",
                                  'HDR peak Not used · SDR video', 'Encoder AMD GPU']
        menu.options('copy_size')
        button(menu, '1080p').click()
        menu.options('copy_rate')
        button(menu, '59.94 fps').click()
        menu.options('copy_peak')
        button(menu, '1500 nits').click()
        menu.options('copy_encoder')
        button(menu, 'x265').click()
        assert (feature.size, feature.rate, feature.peak, feature.encoder) == ('1080p', 59.94, 1500, 'x265')
        stored = window.settings
        assert stored.value('copy/size') == '1080p' and float(stored.value('copy/rate')) == 59.94
        again = L.CopyFeature(window)
        again.restore(stored)
        assert (again.size, again.rate, again.peak, again.encoder) == ('1080p', 59.94, 1500, 'x265')
        feature.choose('rate', None)                                # back to the video's own
        again.restore(stored)
        assert again.rate is None
        for key, value in (('copy/size', '8k'), ('copy/rate', 'fast'), ('copy/peak', 123), ('copy/encoder', 'x')):
            stored.setValue(key, value)                             # a value this version does not offer
        again.restore(stored)
        assert (again.size, again.rate, again.peak, again.encoder) == ('4k', None, 1000, None)
    finally:
        window.close()


def test_a_copy_is_started_with_the_open_video_and_says_how_it_goes(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch, how='wait', kind='hdr')
    menu = window.settings_menu
    source, target = film(tmp_path), str(tmp_path / 'out' / 'Film (copy).mkv')
    os.mkdir(tmp_path / 'out')
    jobs = []
    prepare = file_copy_job.prepare
    monkeypatch.setattr(file_copy_job, 'prepare', lambda folder, settings, shared, job, record: (
        jobs.append((folder, sorted(shared), job, record)), prepare(folder, settings, shared, job, record))[1])
    try:
        load(window, fake, source, aid=2)
        window.select_audio(2)
        local_view.feature_of(window).set_aspect('16:9')
        feature.choose('rate', 60.0)
        monkeypatch.setattr(feature, 'ask_path', lambda: target[:-4])       # typed without the extension
        menu.options('copy')
        button(menu, 'Save a copy…').click()
        assert feature.writing() and feature.target == target
        folder, shared, job, record = jobs[0]
        assert shared == ['presets.ini', 'your-shaders.ini']
        assert job == {'source': source, 'target': target, 'kind': 'hdr', 'peak': 1000, 'rate': 60.0, 'size': '4k',
                       'encoder': 'amf'}
        # the open video's own state goes with the job, as the player would save it now: the planning player's
        # library holds it for the video at its start, with the view a file's
        (args, kept), (saved, own) = record, window._record_args()
        assert args == saved and {**kept, 'extras': None} == {**own, 'extras': None}
        # and every picture choice in effect now as the video's own, not only what differs from its preset
        whole = local_film.feature_of(window).whole()
        assert kept['extras'] == {**own['extras'], **whole} and 'picture' not in own['extras']
        assert whole['picture']['post'] == config.stored_post(preset_player.picture_values(window))
        assert set(whole['picture']) == {'post', 'pipeline', 'fine', 'hdr'}
        entry = Library(Path(folder) / file_copy_job.LIBRARY).entry(source)
        assert entry.aid == 2 and entry.position == 0 and entry.extras['view'] == {'mode': 'fit', 'aspect': '16:9'}
        assert entry.extras['picture'] == json.loads(json.dumps(whole['picture']))
        assert window.settings.value('copy/folder') == str(tmp_path / 'out')
        until(lambda: (feature.message or {}).get('stage') == 'writing')
        assert feature.row_value() == 'Writing · 25 %'
        assert feature.status_line() == 'Writing Film (copy).mkv · 25 % · 0:30 of 2:00 · 3840 × 2160'
        assert feature.main_rows()[0][1][1] == 'Writing · 25 %'
        menu.options('copy')
        assert rows(menu)[-1] == 'Cancel' and not button(menu, 'Size').isEnabled()
        assert 'HDR peak 1000 nits' in rows(menu)                   # an HDR video: the peak is used
        feature.save()                                              # a second copy does not start beside it
        assert len(jobs) == 1
        part = Path(target + '.part')
        assert part.is_file()
        button(menu, 'Cancel').click()         # the copy's process is asked, and removes its own part
        assert not feature.writing() and feature.ended == 'Cancelled: nothing was saved.'
        assert texts(fake)[-1] == 'Copy cancelled' and (tmp_path / 'asked.txt').is_file()
        assert not part.exists() and not os.path.exists(target) and not os.path.isdir(folder)
    finally:
        window.close()


def test_a_copy_that_does_not_answer_is_ended_and_its_part_removed_where_it_can_be(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch, how='deaf')
    monkeypatch.setattr(L, 'STOP_MS', 300)
    target = str(tmp_path / 'Film (copy).mkv')
    try:
        load(window, fake, film(tmp_path))
        monkeypatch.setattr(feature, 'ask_path', lambda: target)
        feature.save()
        until(lambda: os.path.isfile(target + '.part'))
        process = feature.process
        feature.cancel()
        assert process.state() == process.ProcessState.NotRunning
        assert feature.ended == 'Cancelled: nothing was saved.' and not os.path.exists(target + '.part')
        # a part that cannot be removed (still held) is named, not passed over
        feature.save()
        until(lambda: os.path.isfile(target + '.part'))
        monkeypatch.setattr(file_copy_job, 'remove', lambda path: None)
        feature.cancel()
        assert feature.ended == ('Cancelled: nothing was saved. Its unfinished file is still there: '
                                 'Film (copy).mkv.part')
    finally:
        window.close()


@pytest.mark.parametrize('how, ended, osd', [
    ('done', 'Saved · Film (copy).mkv', 'Copy saved · Film (copy).mkv'),
    ('fail', 'Not saved: the video renderer ended with 3: no reason given.',
     'Copy not saved · the video renderer ended with 3: no reason given'),
    # a process that ended without a word left its part: the player removes it
    ('die', 'Not saved: the copy stopped before it was whole.', 'Copy not saved · the copy stopped before it was whole'),
])
def test_the_end_of_a_copy_is_said_on_the_page_and_on_the_video(tmp_path, monkeypatch, how, ended, osd):
    window, fake, feature = copy_window(tmp_path, monkeypatch, how=how)
    target = str(tmp_path / 'Film (copy).mkv')
    try:
        load(window, fake, film(tmp_path))
        monkeypatch.setattr(feature, 'ask_path', lambda: target)
        feature.save()
        until(lambda: not feature.writing())
        assert feature.ended == ended and feature.status_line() == ended and texts(fake)[-1] == osd
        assert os.path.isfile(target) == (how == 'done') and feature.folder is None
        assert not os.path.exists(target + '.part')
        assert feature.main_rows()[0][1][1] == ''
        # a process that cannot start at all is an end too, not a copy that prepares for ever
        monkeypatch.setattr(L, 'job_command', lambda job: (str(tmp_path / 'no-such.exe'), [str(job)], str(tmp_path)))
        feature.save()
        until(lambda: not feature.writing())
        assert feature.ended == 'Not saved: the copy stopped before it was whole.' and feature.folder is None
    finally:
        window.close()


def test_a_copy_never_replaces_its_video_and_a_cancelled_dialog_starts_nothing(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch)
    source = film(tmp_path)
    try:
        load(window, fake, source)
        monkeypatch.setattr(feature, 'ask_path', lambda: '')
        feature.save()
        assert not feature.writing() and feature.ended == ''
        monkeypatch.setattr(feature, 'ask_path', lambda: source.upper())
        feature.save()
        assert not feature.writing() and feature.ended == 'Not saved: a copy cannot replace the video it is made of.'
        assert Path(source).read_bytes() == b'0'
        # the same file by another path to it (a hard link here; a junction, a mapped drive and its share)
        other = tmp_path / 'other' / 'Same.mkv'
        other.parent.mkdir()
        os.link(source, other)
        feature.ended = ''
        monkeypatch.setattr(feature, 'ask_path', lambda: str(other))
        feature.save()
        assert not feature.writing() and feature.ended == 'Not saved: a copy cannot replace the video it is made of.'
        # a video the player has nothing to save of yet (its length not read) has no state for a copy to take
        monkeypatch.setattr(feature, 'ask_path', lambda: str(tmp_path / 'New.mkv'))
        monkeypatch.setattr(window, '_record_args', lambda: None)
        feature.save()
        assert not feature.writing() and feature.ended == 'Not saved: the video is not ready yet.'
    finally:
        window.close()


def test_a_copy_whole_when_cancel_came_is_saved_and_said_so(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch, how='late')
    target = str(tmp_path / 'Film (copy).mkv')
    try:
        load(window, fake, film(tmp_path))
        monkeypatch.setattr(feature, 'ask_path', lambda: target)
        feature.save()
        until(lambda: os.path.isfile(target + '.part'))
        feature.cancel()                # its process gave the file its name and said done before it read the word
        assert not feature.writing() and os.path.isfile(target) and not os.path.exists(target + '.part')
        assert feature.ended == 'Saved · Film (copy).mkv' and texts(fake)[-1] == 'Copy saved · Film (copy).mkv'
    finally:
        window.close()


def test_the_copys_player_shows_the_viewers_picture_whatever_preset_its_rules_choose(tmp_path, monkeypatch):
    """A preset chosen by hand holds for the playing video only (it is in no video's saved state), and the copy's
    player lets its selection rules choose again: the picture it plans is still the viewer's, every choice of it."""
    from luxacris import presets as ps
    from luxacris.picture_status import Scaling
    monkeypatch.setattr(preset_player, 'RECHECK_S', 0.0)
    viewer = tmp_path / 'viewer'
    viewer.mkdir()
    window, fake, feature = copy_window(viewer, monkeypatch)
    source = film(tmp_path)
    presets = window.presets
    window.set_picture({'sharpen': False, 'brightness': 20})
    presets.command({'op': 'new'})
    by_rule = presets.effect
    window.set_picture({'deband': False, 'brightness': -10})
    presets.command({'op': 'new'})
    by_hand = presets.effect
    presets.command({'op': 'choose', 'id': ps.DEFAULTS})
    presets.command({'op': 'rule', 'condition': 'sdr', 'preset': by_rule})

    def known(player):
        player.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
        player.scale_state = Scaling((1920, 1080), (1920, 1080))
        player.presets.video_known()

    load(window, fake, source)
    known(window)
    assert presets.effect == by_rule                    # the rule chose for this video
    presets.command({'op': 'choose', 'id': by_hand})    # then another preset by hand, for this video
    # and choices of the video's own on top, one in each part of the picture's choices
    window.set_picture({'contrast': 110, 'chroma': 'spline36'})
    window.set_display_setup(tone_curve='spline')
    window.strength.setValue(77)
    window.grain.setValue(9)
    assert presets.effect == by_hand and presets.manual
    shown = local_film.snapshot(window)
    assert (shown['post']['brightness'], shown['post']['deband'], shown['post']['contrast']) == (-10, False, 110)
    assert (shown['pipeline']['chroma'], shown['fine'], shown['hdr']['tone_curve']) == (
        'spline36', {'strength': 77, 'grain': 9}, 'spline')
    window.settings.sync()
    job = tmp_path / 'job'
    job.mkdir()
    file_copy_job.prepare(job, window.settings, feature.shared_stores(),
                          {**feature.job('x.mkv'), 'source': source}, feature.record())
    window.close()
    planning, planned = make_window(job, monkeypatch, library=Library(job / file_copy_job.LIBRARY))
    try:
        load(planning, planned, source)
        known(planning)
        assert planning.presets.effect == by_rule and not planning.presets.manual   # its rules chose again
        assert local_film.snapshot(planning) == shown
    finally:
        planning.close()


def test_the_copy_is_of_the_video_that_played_when_save_a_copy_was_chosen(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch, how='wait')
    first, second = film(tmp_path), film(tmp_path, 'Next.mkv')
    jobs = []
    prepare = file_copy_job.prepare
    monkeypatch.setattr(file_copy_job, 'prepare', lambda folder, settings, shared, job, record: (
        jobs.append((job, record)), prepare(folder, settings, shared, job, record))[1])
    try:
        load(window, fake, first)
        window.set_picture({'brightness': 5})

        def dialog():               # open long enough for the playlist's next video to start
            load(window, fake, second)
            return str(tmp_path / 'Film (copy).mkv')
        monkeypatch.setattr(feature, 'ask_path', dialog)
        feature.save()
        assert feature.writing() and window.local_path == second
        job, ((path, _position, _length), kept) = jobs[0]
        assert job['source'] == path == first and kept['extras']['picture']['post']['brightness'] == 5

        def over():                 # nor can the next video be the one a copy would replace
            load(window, fake, first)
            return second
        feature.cancel()
        load(window, fake, second)
        monkeypatch.setattr(feature, 'ask_path', over)
        feature.save()
        assert not feature.writing() and feature.ended == 'Not saved: a copy cannot replace the video it is made of.'
    finally:
        window.close()


def test_closing_the_player_ends_the_copy_and_removes_its_part(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch, how='wait')
    target = str(tmp_path / 'Film (copy).mkv')
    load(window, fake, film(tmp_path))
    monkeypatch.setattr(feature, 'ask_path', lambda: target)
    feature.save()
    until(lambda: os.path.isfile(target + '.part'))
    process = feature.process
    window.close()
    assert feature.process is None and process.state() == process.ProcessState.NotRunning
    assert not os.path.exists(target + '.part') and not os.path.exists(target)


def test_the_encoder_is_the_rendering_gpus_makers_where_it_has_one(tmp_path, monkeypatch):
    from luxacris import matrix_cores
    window, fake = make_window(tmp_path, monkeypatch)
    feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
    api = ['vulkan']
    monkeypatch.setattr(type(window), 'render_api', lambda self: api[0])
    monkeypatch.setattr(matrix_cores, 'device', lambda: pytest.fail('the page never starts or waits for the probe'))
    try:
        for vendor, encoder in ((matrix_cores.AMD, 'amf'), (matrix_cores.NVIDIA, 'nvenc'), (matrix_cores.INTEL, 'qsv'),
                                (0x5143, 'x265')):
            device = matrix_cores.Device('GPU', vendor, 1, True, None, (), 'vulkan')
            monkeypatch.setattr(matrix_cores, 'answered', lambda device=device: device)
            assert feature.chosen_encoder() == encoder
        for none in (None, matrix_cores.PENDING):                   # not asked yet, or still being asked
            monkeypatch.setattr(matrix_cores, 'answered', lambda none=none: none)
            assert feature.chosen_encoder() == 'x265'
        monkeypatch.setattr(matrix_cores, 'answered',
                            lambda: matrix_cores.Device('GPU', matrix_cores.AMD, 1, True, None, (), 'dxgi'))
        api[0] = 'd3d11'                                            # the picture is not rendered on Vulkan
        assert feature.chosen_encoder() == 'x265'
        feature.choose('encoder', 'nvenc')                          # the viewer's choice stands
        assert feature.chosen_encoder() == 'nvenc'
    finally:
        window.close()


def test_the_copys_process_is_this_package_under_the_running_python(monkeypatch, tmp_path):
    program, arguments, folder = L.job_command(tmp_path / 'job.json')
    assert Path(program).name.lower() == 'python.exe' and Path(folder, 'luxacris', 'local_copy.py').is_file()
    assert arguments == ['-m', 'luxacris', '--local', '--copy', str(tmp_path / 'job.json')]
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', 'C:\\Lux Acris\\LuxAcris.exe')
    assert L.job_command('j') == ('C:\\Lux Acris\\LuxAcris.exe', ['--local', '--copy', 'j'], 'C:\\Lux Acris')


def test_the_page_is_on_the_video_block_after_screenshots():
    from luxacris import local_app, local_ui
    assert L.CopyFeature in [cls for module in local_app.FEATURE_MODULES for cls in module.FEATURES]
    order = list(local_ui.VIDEO_ORDER)
    assert order.index('copy') == order.index('screenshots') + 1 and 'copy' in local_ui.LIVE_PAGES
    assert json.dumps(sorted(L.CopyFeature.PAGES)) and L.CopyFeature.PARENTS['copy'] == 'video'
