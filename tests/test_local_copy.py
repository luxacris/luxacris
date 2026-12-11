# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Processed copy in the local player (luxacris.local_copy): its block, its pages and choices (the tracks'
among them), when a copy cannot be started and why, the job it hands the copy's own process, and what it says of
that process's messages, end and cancelling. The process here is a script that speaks its messages; the real one:
tests/test_file_copy_mpv.py."""
import dataclasses
import json
import os
from pathlib import Path
import sys
import time

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton

from luxacris import config, file_copy as F, file_copy_job, file_tracks as T, local_copy as L, local_film
from luxacris import local_view, mpv_build
from luxacris import preset_player
from luxacris.local_library import Library
from test_local_player import AUDIO, load, make_window

SPEAKER = '''
import json, sys, time
from pathlib import Path
job = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
part = Path(job['target'] + '.part')
def say(**m):
    print(json.dumps(m), flush=True)
say(stage='preparing')
part.write_bytes(b'half')                   # made, and said so in the job's folder, as the copy's process does
Path(sys.argv[1]).with_name('made.json').write_text(json.dumps([str(part)]))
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
if how == 'named':              # the file has its name, and the process ends before its last word
    part.replace(job['target'])
    sys.exit(9)
if how == 'foreign':            # a file of that name written meanwhile by another than the copy, which made none
    part.unlink()
    Path(sys.argv[1]).with_name('made.json').unlink()
    Path(job['target']).write_bytes(b'not the copy')
    sys.exit(9)
part.replace(job['target'])
say(stage='done')
'''


# The speakers mpv names of the fake film's sound tracks once it plays them (test_local_player.AUDIO names none)
HEARD = {1: '7.1', 2: '5.1(side)', 3: 'stereo'}


def copy_window(tmp_path, monkeypatch, how='done', kind='sdr', speakers=HEARD, **settings):
    """The player with a copy's stand-ins; the speakers of its sound tracks read at once (`speakers`; None: by
    CopyFeature.hear's own helper)."""
    window, fake = make_window(tmp_path, monkeypatch, settings=settings)
    feature = next(f for f in window.features if isinstance(f, L.CopyFeature))
    if speakers is not None:
        monkeypatch.setattr(feature, 'hear', lambda: feature.heard.update(speakers))
    monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix == F.PATCH)
    monkeypatch.setattr(T, 'ffmpeg_path', lambda mpv: Path(__file__))     # the build's ffmpeg program is there
    monkeypatch.setattr(type(window), 'render_api', lambda self: 'vulkan')
    monkeypatch.setattr(type(window.display), 'kind', lambda self: kind)
    monkeypatch.setattr(feature, 'gpu_encoder', lambda: 'amf')
    from luxacris import matrix_cores
    monkeypatch.setattr(matrix_cores, 'makers', lambda: frozenset({matrix_cores.AMD}))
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
        assert feature.main_rows() == [('after:post', ('Processed copy', 'No video open', L.GLYPH, 'copy'))]
        menu.options('copy')
        assert rows(menu)[-1] == 'Save a copy… No video open' and not button(menu, 'Save a copy…').isEnabled()
        load(window, fake, film(tmp_path))
        assert feature.unavailable() is None and feature.main_rows()[0][1][1] == ''
        # each thing a copy cannot be made of or with says so
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: False)
        assert feature.unavailable() is L.NOT_IN_BUILD
        monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: True)
        monkeypatch.setattr(T, 'ffmpeg_path', lambda mpv: tmp_path / 'no-ffmpeg.exe')   # a build without it
        assert feature.unavailable() is L.NO_FFMPEG
        monkeypatch.setattr(T, 'ffmpeg_path', lambda mpv: Path(__file__))
        monkeypatch.setattr(type(window), 'render_api', lambda self: 'd3d11')
        assert feature.unavailable() is L.NO_VULKAN and feature.main_rows()[0][1][1] == 'Needs Vulkan'
        monkeypatch.setattr(type(window), 'render_api', lambda self: 'vulkan')
        monkeypatch.setattr(type(window.display), 'kind', lambda self: None)
        assert feature.unavailable().short == 'Not ready yet'
        monkeypatch.setattr(type(window.display), 'kind', lambda self: 'sdr')
        length, window.duration = window.duration, 0.0              # a raw stream: mpv reports no length
        assert feature.unavailable() is None                        # the copy says the time written instead
        # its state for the copy's player all the same: the player saves no such video, the copy takes it
        assert window._record_args() is None and feature.record()[0] == (window.local_path, 0.0, 0.0)
        window.duration = length
        # a sound file added to the video blocks nothing: it is left out, its own row says why it cannot go in
        tracks = window.media_tracks
        window.media_tracks = [*tracks, {'id': 9, 'type': 'audio', 'codec': 'aac', 'external': True}]
        assert feature.unavailable() is None and feature.how(window.media_tracks[-1]) == 'out'
        assert [t['id'] for t in feature.job('x.mkv')['sound']] == [1, 2, 3]
        window.media_tracks = tracks
        # an encoder chosen whose GPU the PC does not have: Save a copy… says so, nothing else writes
        feature.choose('encoder', 'nvenc')
        assert feature.unavailable().short == 'No NVIDIA GPU here' and feature.chosen_encoder() == 'nvenc'
        feature.choose('encoder', None)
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
        window.set_subtitle_delay(0.3, osd=False)
        local_view.feature_of(window).set_aspect('16:9')
        feature.choose('rate', 60.0)
        monkeypatch.setattr(feature, 'ask_path', lambda: target[:-4])       # typed without the extension
        menu.options('copy')
        button(menu, 'Save a copy…').click()
        assert feature.writing() and feature.target == target
        assert window._tier_held() == 'a processed copy being written'      # Fit takes no reading meanwhile
        folder, shared, job, record = jobs[0]
        assert shared == ['presets.ini', 'your-shaders.ini']
        # every track kept as it is, the picture subtitles too; none drawn; the player's subtitle delay
        assert job == {'source': source, 'target': target, 'kind': 'hdr', 'peak': 1000, 'rate': 60.0, 'size': '4k',
                       'encoder': 'amf',
                       'sound': [{'id': n, 'how': 'keep', 'codec': codec, 'file': '', 'src': None}
                                 for n, codec in ((1, 'truehd'), (2, 'ac3'), (3, 'ac3'))],
                       'subtitles': [{'id': 1, 'how': 'keep', 'codec': 'hdmv_pgs_subtitle', 'file': '', 'src': None},
                                     {'id': 2, 'how': 'keep', 'codec': 'subrip', 'file': '', 'src': None}],
                       'drawn': None, 'sub_delay': 0.3}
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
        assert feature.status_line() == 'Writing Film (copy).mkv · the picture · 25 % · 0:30 of 2:00 · 3840 × 2160'
        assert feature.main_rows()[0][1][1] == 'Writing · 25 %'
        # each step says itself on the row and the status line, a video of no known length its time written
        for message, row, line in (
                ({'step': 'sound', 'track': 2, 'of': 3, 'position': 45.0, 'duration': 120.0}, 'Sound 2 of 3 · 37 %',
                 'Writing Film (copy).mkv · sound track 2 of 3 · 37 % · 0:45 of 2:00'),
                ({'step': 'join', 'position': 90.0, 'duration': 120.0}, 'Putting together · 75 %',
                 'Writing Film (copy).mkv · putting the file together · 75 %'),
                ({'step': 'picture', 'position': 42.0, 'duration': None, 'size': [3840, 2160], 'motion': ''},
                 'Writing · 0:42', 'Writing Film (copy).mkv · the picture · 0:42 written · 3840 × 2160')):
            feature.message = {'stage': 'writing', **message}
            assert (feature.row_value(), feature.status_line()) == (row, line), message
        menu.options('copy')
        # while it writes, each choice is greyed and says why on its row (the HDR peak too: an HDR video's)
        assert rows(menu)[1:7] == [f'{name} While a copy writes' for name in (
            'Size', 'Frame rate', 'HDR peak', 'Encoder', 'Sound', 'Subtitles')]
        assert rows(menu)[-1] == 'Cancel' and not button(menu, 'Size').isEnabled()
        menu.options(L.SOUND_PAGE)
        button(menu, rows(menu)[1]).click()                         # a track's page: every choice greyed, why
        assert menu.page.startswith(L.TRACK_PAGE)
        assert {name.endswith(' While a copy writes') for name in rows(menu)[1:]} == {True}
        assert not any(b.isEnabled() for b in menu.body.findChildren(QPushButton) if not b.property('back'))
        feature.save()                                              # a second copy does not start beside it
        assert len(jobs) == 1
        part = Path(target + '.part')
        assert part.is_file()
        again = []
        monkeypatch.setattr(window, '_tier_rendering_again', lambda: again.append(feature.writing()))
        menu.options('copy')
        button(menu, 'Cancel').click()         # the copy's process is asked, and removes its own part
        assert not feature.writing() and feature.ended == 'Cancelled: nothing was saved.'
        assert again == [False] and window._tier_held() != 'a processed copy being written'   # counted from now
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
    makers = {matrix_cores.AMD, matrix_cores.NVIDIA, matrix_cores.INTEL}
    monkeypatch.setattr(matrix_cores, 'makers', lambda: frozenset(makers))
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
        # x265 is offered on every PC; a GPU maker's encoder wherever the PC has a GPU of that maker, whichever GPU
        # the picture is rendered on (the encoder is handed the picture in the system's memory)
        api[0] = 'vulkan'
        assert [feature.encoder_reason(key) for key in ('amf', 'nvenc', 'qsv', 'x265')] == [None] * 4
        makers.discard(matrix_cores.NVIDIA)                 # a PC with AMD's and Intel's GPUs
        assert str(feature.encoder_reason('nvenc')) == 'This PC has no NVIDIA GPU, which this encoder runs on.'
        assert feature.encoder_reason('nvenc').short == 'No NVIDIA GPU here' and feature.encoder_reason('qsv') is None
        menu = window.settings_menu
        menu.options('copy_encoder')
        assert [(b.accessibleName(), b.isEnabled()) for b in menu.body.findChildren(QPushButton)
                if b.accessibleName() and not b.property('back')] == [
            ('AMD GPU', True), ('NVIDIA GPU No NVIDIA GPU here', False), ('Intel GPU', True),
            ('x265 · CPU, slower', True)]
        # the viewer's choice stays the one that writes, also where it cannot here (Save a copy… then says why)
        feature.choose('encoder', 'nvenc')
        assert feature.chosen_encoder() == 'nvenc'
        feature.choose('encoder', 'qsv')
        assert feature.chosen_encoder() == 'qsv'
    finally:
        window.close()


def test_the_copys_process_is_this_package_under_the_running_python(monkeypatch, tmp_path):
    program, arguments, folder = L.job_command(tmp_path / 'job.json')
    assert Path(program).name.lower() == 'python.exe' and Path(folder, 'luxacris', 'local_copy.py').is_file()
    assert arguments == ['-m', 'luxacris', '--local', '--copy', str(tmp_path / 'job.json')]
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', 'C:\\Lux Acris\\LuxAcris.exe')
    assert L.job_command('j') == ('C:\\Lux Acris\\LuxAcris.exe', ['--local', '--copy', 'j'], 'C:\\Lux Acris')


def test_processed_copy_is_a_block_of_its_own_after_post_processing(tmp_path, monkeypatch):
    from luxacris import local_app, local_ui
    assert L.CopyFeature in [cls for module in local_app.FEATURE_MODULES for cls in module.FEATURES]
    assert local_ui.BLOCKS[-1] == ('copy', 'Processed copy', L.GLYPH) and 'copy' not in local_ui.VIDEO_ORDER
    assert 'copy' not in L.CopyFeature.PARENTS and local_ui.icon_rule('copy') == 'all'
    assert {'copy', L.SOUND_PAGE, L.SUBTITLES_PAGE, L.DRAWN_PAGE} <= local_ui.LIVE_PAGES
    window, fake, feature = copy_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        load(window, fake, film(tmp_path))
        assert [row[0] for row in menu.main_rows()][-2:] == ['Post-processing', 'Processed copy']
        assert 'Processed copy' not in [row[0] for row in menu.video_rows()]
        menu.options('copy')
        assert rows(menu)[1:7] == ['Size 4K · fits 3840 × 2160', "Frame rate The video's",
                                  'HDR peak Not used · SDR video', 'Encoder AMD GPU', 'Sound All kept',
                                  'Subtitles All kept']
        assert rows(menu)[-1] == 'Save a copy…'
    finally:
        window.close()


def page_rows(menu):
    return [(b.accessibleName(), b.isEnabled(), bool(b.property('marked'))) for b in menu.body.findChildren(QPushButton)
            if b.accessibleName() and not b.property('back')]


def test_each_track_says_what_the_copy_makes_of_it_and_why_a_choice_cannot_be_taken(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        load(window, fake, film(tmp_path))
        menu.options(L.SOUND_PAGE)
        names = [window.track_label(t) for t in window.media_tracks if t['type'] == 'audio']
        assert [row[0] for row in page_rows(menu)] == [f'{name} Kept as it is' for name in names]
        # a 7.1 track: each format with its bit rate, and those that hold 5.1 at most say so
        button(menu, names[0]).click()
        assert menu.page == f'copy_track:{feature.video}:audio:1' and menu.TITLES[menu.page] == names[0]
        shown = page_rows(menu)
        assert [name for name, _, _ in shown] == [
            'Keep as it is TrueHD Atmos 7.1', 'FLAC No loss', 'Dolby Digital 5.1 from 7.1 · 640 kbit/s',
            'Dolby Digital Plus 5.1 from 7.1 · 768 kbit/s', 'AAC 640 kbit/s', 'Opus 512 kbit/s', 'Leave out',
            '7.1 surround Kept as it is']           # kept as it is: its own speakers, greyed with why
        assert [(enabled, marked) for _, enabled, marked in shown] == [(True, True)] + [(True, False)] * 6 + [
            (False, True)]
        button(menu, 'Dolby Digital Plus').click()              # back on its list, on its row
        assert menu.page == L.SOUND_PAGE
        assert rows(menu)[1] == f'{names[0]} Dolby Digital Plus · 5.1 from 7.1'
        button(menu, names[2]).click()                          # two channels: the lower rates
        assert [row[0] for row in page_rows(menu)][2:6] == ['Dolby Digital 256 kbit/s', 'Dolby Digital Plus 256 kbit/s',
                                                            'AAC 256 kbit/s', 'Opus 192 kbit/s']
        button(menu, 'Leave out').click()
        button(menu, names[2]).click()                          # left out: no layout to choose
        assert [row[0] for row in page_rows(menu)][-1] == 'Leave out'
        menu.options(L.SOUND_PAGE)
        menu.options('copy')
        assert 'Sound 2 of 3 tracks' in rows(menu)
        # subtitles: picture subtitles are not made SRT, text ones can be
        menu.options(L.SUBTITLES_PAGE)
        subs = [window.track_label(t) for t in window.media_tracks if t['type'] == 'sub']
        assert [row[0] for row in page_rows(menu)] == [f'{subs[0]} Kept as it is', f'{subs[1]} Kept as it is',
                                                      'In the picture Off']
        button(menu, subs[0]).click()
        assert page_rows(menu) == [('Keep as it is PGS', True, True), ('SRT Picture subtitles', False, False),
                                   ('Leave out', True, False)]
        menu.options(L.SUBTITLES_PAGE)
        button(menu, subs[1]).click()
        button(menu, 'SRT').click()
        button(menu, 'In the picture').click()
        assert [row[0] for row in page_rows(menu)] == ['Off', *subs]
        button(menu, subs[1]).click()                           # drawn, and kept as SRT as well
        assert menu.page == L.SUBTITLES_PAGE and rows(menu)[-1] == 'In the picture German · SRT'
        assert feature.job('x.mkv')['subtitles'][1]['how'] == 'srt'
        assert feature.job('x.mkv')['drawn'] == {'id': 2, 'file': '', 'src': None, 'codec': 'subrip'}
        menu.options('copy')
        assert 'Subtitles All kept · in the picture' not in rows(menu)
        assert 'Subtitles 2 of 2 tracks · in the picture' in rows(menu)
        # a video played as parts joined together (mpv's timeline): nothing of it is kept as it is, and what
        # cannot be kept becomes FLAC; subtitles of the video are left out
        window._event({'event': 'property-change', 'name': 'current-demuxer', 'data': 'timeline'})
        menu.options(f'copy_track:{feature.video}:audio:2')
        assert page_rows(menu)[0] == ('Keep as it is Not for joined parts', False, False) and page_rows(menu)[1][2]
        assert feature.how(window.media_tracks[2]) == 'flac'
        assert [feature.how(t) for t in window.media_tracks if t['type'] == 'sub'] == ['out', 'out']
        # the choices are this video's: the next one starts with every track kept as it is
        window._event({'event': 'property-change', 'name': 'current-demuxer', 'data': 'mkv'})
        load(window, fake, film(tmp_path, 'Next.mkv'))
        assert [feature.how(t) for t in window.media_tracks if t['type'] != 'video'] == ['keep'] * 5
        assert feature.drawn_track() is None
        # a track's page of the video before is no page of this one's track of the same id
        stale = f'copy_track:{feature.video - 1}:audio:2'
        menu.options(stale)
        assert rows(menu)[1:] == [] and feature.track_of(stale) is None
        feature.choose_track(stale, 'out')
        assert feature.how(window.media_tracks[2]) == 'keep'
    finally:
        window.close()


def test_a_sound_track_written_in_a_format_is_written_in_the_speaker_layout_chosen_beside_it(tmp_path, monkeypatch):
    """Under its formats, a sound track's page offers its own layout and 7.1, 5.1, stereo and mono with fewer
    speakers, named as Speaker layout names them, the LFE's loss said; a pick is this video's, kept by each format
    that writes it (the format's own pick, said, by another), and goes with the copy."""
    window, fake, feature = copy_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        load(window, fake, film(tmp_path))
        menu.options(L.SOUND_PAGE)
        names = [window.track_label(t) for t in window.media_tracks if t['type'] == 'audio']
        page = f'copy_track:{feature.video}:audio:1'
        menu.options(page)
        button(menu, 'AAC').click()
        menu.options(page)
        assert page_rows(menu)[7:] == [('7.1 surround Its own', True, True), ('5.1 surround', True, False),
                                       ('Stereo Without the LFE', True, False), ('Mono Without the LFE', True, False)]
        assert {L.LAYOUT, L.LAYOUT_NOTE} <= {label.text() for label in menu.body.findChildren(QLabel)}
        button(menu, 'Stereo').click()                          # back on its list, on its row
        assert menu.page == L.SOUND_PAGE and rows(menu)[1] == f'{names[0]} AAC · Stereo from 7.1'
        menu.options(page)
        # every format says what it would write with it: stereo, at the bit rate of two channels
        assert [row[0] for row in page_rows(menu)][1:6] == [
            'FLAC Stereo from 7.1 · No loss', 'Dolby Digital Stereo from 7.1 · 256 kbit/s',
            'Dolby Digital Plus Stereo from 7.1 · 256 kbit/s', 'AAC Stereo from 7.1 · 256 kbit/s',
            'Opus Stereo from 7.1 · 192 kbit/s']
        assert [marked for _, _, marked in page_rows(menu)[7:]] == [False, False, True, False]
        # while a copy is written, each layout says why it waits
        with monkeypatch.context() as writing:
            writing.setattr(feature, 'writing', lambda: True)
            menu.options(page)
            assert {name for name, _, _ in page_rows(menu)[7:]} == {
                f'{layout} While a copy writes' for layout in ('7.1 surround', '5.1 surround', 'Stereo', 'Mono')}
        menu.options(page)
        # the job carries the viewer's choice, which the copy resolves on the track as it reads it
        assert feature.job('x.mkv')['sound'][0] == {'id': 1, 'how': 'aac', 'codec': 'truehd', 'file': '', 'src': None,
                                                    'layout': 'stereo'}
        # its own 7.1, which Dolby Digital does not write: there the format's own pick, 5.1, said on its rows
        button(menu, '7.1 surround').click()
        menu.options(page)
        button(menu, 'Dolby Digital').click()
        assert rows(menu)[1] == f'{names[0]} Dolby Digital · 5.1 from 7.1'
        menu.options(page)
        assert page_rows(menu)[7:9] == [('7.1 surround Not in Dolby Digital', False, False),
                                        ('5.1 surround', True, True)]
        assert 'layout' not in feature.job('x.mkv')['sound'][0]        # its own: no choice
        button(menu, 'FLAC').click()                            # a format that writes it takes it again
        assert rows(menu)[1] == f'{names[0]} FLAC'
        menu.options(page)
        button(menu, '5.1 surround').click()
        # a stereo track: mono below it; a track kept as it is goes with no layout
        menu.options(f'copy_track:{feature.video}:audio:3')
        button(menu, T.SOUND['opus'].label).click()  # the audio codec
        menu.options(f'copy_track:{feature.video}:audio:3')
        assert page_rows(menu)[7:] == [('Stereo Its own', True, True), ('Mono', True, False)]
        button(menu, 'Mono').click()
        assert rows(menu)[3] == f'{names[2]} Opus · Mono from stereo'
        # two tracks, each with a pick of its own
        assert rows(menu)[1] == f'{names[0]} FLAC · 5.1 from 7.1'
        assert [t.get('layout') for t in feature.job('x.mkv')['sound']] == ['5.1', None, 'mono']
        # the choices are this video's: the next one's tracks are written in the format's own pick
        load(window, fake, film(tmp_path, 'Next.mkv'))
        assert feature.layouts == {} and feature.chosen == {}
        menu.options(L.SOUND_PAGE)
        feature.choose_track(f'copy_track:{feature.video}:audio:1', 'aac')
        assert 'layout' not in feature.job('x.mkv')['sound'][0]
    finally:
        window.close()


HEARER = """
import json, sys, time
track = int(sys.argv[1])
time.sleep(0.3)
names = {1: '7.1', 2: '5.1(side)', 3: 'unknown2'}
listed = [{'id': n, 'type': 'audio', 'demux-channels': names[n] if n == track else f'unknown{n}'} for n in names]
print('COPYTRACKS ' + json.dumps(listed), flush=True)
"""


def test_a_tracks_speakers_are_read_in_the_background_and_its_rows_wait_for_them(tmp_path, monkeypatch):
    """mpv names a sound track it has not played by its channels alone: a helper mpv plays each such track in the
    background, one at a time (CopyFeature.hear); until its speakers are read the track's rows say none, then they
    are drawn again with them. A track mpv names no speakers of, played, is written as mpv plays it."""
    window, fake, feature = copy_window(tmp_path, monkeypatch, speakers=None)
    script = tmp_path / 'hearer.py'
    script.write_text(HEARER, encoding='utf-8')
    asked = []

    def hear_command(mpv, source, track, edition=None):
        asked.append((mpv, source, track, edition))
        return [sys.executable, str(script), str(track)]
    monkeypatch.setattr(T, 'hear_command', hear_command)
    monkeypatch.setattr(window.backend, 'mpv_path', 'mpv.exe', raising=False)
    menu = window.settings_menu
    # the first track mpv named as the video loaded: known at once, never read
    tracks = [AUDIO[0], {**AUDIO[1], 'demux-channels': '7.1'}, *AUDIO[2:]]
    try:
        source = film(tmp_path)
        load(window, fake, source, tracks=tracks)
        feature.own()[('audio', 2)] = 'aac'
        menu.open_page(L.SOUND_PAGE)                # the track pages' titles
        page = f'copy_track:{feature.video}:audio:2'
        menu.open_page(page)
        # being read: no layout, no bit rate of it, said on the row and on its list's
        assert feature.hearing is not None and asked == [('mpv.exe', source, 2, None)]
        assert page_rows(menu)[1:6] == [('FLAC No loss', True, False), ('Dolby Digital …', True, False),
                                        ('Dolby Digital Plus …', True, False), ('AAC …', True, True),
                                        ('Opus …', True, False)]  # audio codec
        assert page_rows(menu)[7:] == [('Its own Reading…', False, True)]
        assert feature.how_name(window.media_tracks[2]) == 'AAC · …'
        assert feature.how_name(window.media_tracks[1], 'aac') == 'AAC'             # the named one: its own
        # read: the page is drawn again with them, and the next track is read
        until(lambda: 2 in feature.heard)
        assert page_rows(menu)[7] == ('5.1 surround Its own', True, True)
        assert page_rows(menu)[4] == ('AAC 512 kbit/s', True, True)
        until(lambda: feature.hearing is None and set(feature.heard) == {2, 3})
        assert feature.heard == {2: '5.1(side)', 3: ''}
        assert [track for _, _, track, _ in asked] == [2, 3]
        # its speakers not named: the format's channels for its own count, no layout to choose
        feature.own()[('audio', 3)] = 'aac'
        menu.open_page(f'copy_track:{feature.video}:audio:3')
        assert page_rows(menu)[7:] == [('Its own Not known', False, True)]
        assert page_rows(menu)[4] == ('AAC 256 kbit/s', True, True)
        # another video loads while a track is read: that reading's end is not this video's
        load(window, fake, film(tmp_path, 'Next.mkv'), tracks=tracks)
        menu.open_page(L.SOUND_PAGE)
        reading = feature.hearing
        assert reading is not None and asked[-1][2] == 2
        menu.hide()                                 # no page asks for the next video's
        load(window, fake, film(tmp_path, 'Third.mkv'), tracks=tracks)
        assert feature.hearing is None and feature.heard == {}
        reading.waitForFinished(5000)
        QTest.qWait(50)
        assert feature.heard == {}
        # the edition playing, of a video with several (each may hold other tracks)
        for name, data in (('edition-list', [{'id': 0}, {'id': 1}]), ('current-edition', 1)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        menu.open_page(L.SOUND_PAGE)
        assert asked[-1] == ('mpv.exe', window.local_path, 2, 1)
        # the player closing ends the reading under way, and starts no next one
        reading = feature.hearing
        feature.close()
        reading.waitForFinished(5000)
        QTest.qWait(50)
        assert feature.hearing is None and feature.heard == {} and asked[-1][2] == 2
        # a helper that does not start: the speakers are not known
        monkeypatch.setattr(T, 'hear_command', lambda *args: [str(tmp_path / 'no-such-program.exe')])
        menu.open_page(L.SOUND_PAGE)
        until(lambda: feature.hearing is None and set(feature.heard) == {2, 3})
        assert feature.heard == {2: '', 3: ''}
    finally:
        window.close()


def test_the_speakers_are_read_only_of_a_video_a_copy_can_be_made_of(tmp_path, monkeypatch):
    """A disc (a folder, a drive or an image) or a web video: no copy is made of it, so no helper reads its tracks'
    speakers (mpv would play a disc's folder as a list of its files); the rows say none, a row that needs a reason
    the copy's own. The encoder chosen is the viewer's to change: its want stops no reading."""
    window, fake, feature = copy_window(tmp_path, monkeypatch, speakers=None)
    asked = []
    monkeypatch.setattr(T, 'hear_command', lambda mpv, source, track, edition=None: asked.append(track) or [
        sys.executable, '-c', 'print()'])
    monkeypatch.setattr(window.backend, 'mpv_path', 'mpv.exe', raising=False)
    menu = window.settings_menu
    formats = [(fmt.label if fmt.rates else f'{fmt.label} No loss', True, how == 'aac') for how, fmt in T.SOUND.items()]
    try:
        load(window, fake, film(tmp_path))
        feature.own()[('audio', 2)] = 'aac'
        media = window.media
        for attribute, value, why in (('media', dataclasses.replace(media, kind='bluray'), 'Not for a disc'),
                                      ('media', dataclasses.replace(media, kind='dvd'), 'Not for a disc'),
                                      ('stream_url', 'https://example.com/a.m3u8', 'Not for a web video')):
            with monkeypatch.context() as source:
                source.setattr(window, attribute, value)
                menu.open_page(L.SOUND_PAGE)
                menu.open_page(f'copy_track:{feature.video}:audio:2')
                assert asked == [] and feature.hearing is None, why
                assert page_rows(menu)[1:6] == formats and page_rows(menu)[7:] == [(f'Its own {why}', False, True)]
                assert feature.how_name(window.media_tracks[2]) == 'AAC', why
        feature.choose('encoder', 'nvenc')                          # a GPU the PC does not have
        assert feature.unavailable().short == 'No NVIDIA GPU here'
        menu.open_page(L.SOUND_PAGE)
        assert asked == [1]                                         # a copy can be made of it: read
    finally:
        window.close()


def test_a_track_whose_speakers_mpv_does_not_name_is_kept_or_left_out_where_no_format_holds_its_channels(
        tmp_path, monkeypatch):
    """Twelve channels of PCM in Matroska: mpv names no speakers of them even played. Every format holds fewer, so
    each is greyed with why; a format chosen before they were read gives way to the track kept as it is."""
    window, fake, feature = copy_window(tmp_path, monkeypatch, speakers={1: ''})
    pcm = {'type': 'audio', 'id': 1, 'codec': 'pcm_s24le', 'demux-channel-count': 12, 'demux-channels': 'unknown12',
           'selected': True}
    menu = window.settings_menu
    try:
        load(window, fake, film(tmp_path), tracks=[AUDIO[0], pcm])
        feature.own()[('audio', 1)] = 'flac'
        menu.open_page(L.SOUND_PAGE)
        menu.open_page(f'copy_track:{feature.video}:audio:1')
        shown = page_rows(menu)
        assert [enabled for _, enabled, _ in shown[1:6]] == [False] * 5
        assert all(name.endswith('12 channels, not named') for name, _, _ in shown[1:6]), shown
        assert feature.how(pcm) == T.KEEP and shown[0][2] and shown[7:] == [('Its own Kept as it is', False, True)]
        assert 'layout' not in feature.job('x.mkv')['sound'][0] and feature.job('x.mkv')['sound'][0]['how'] == T.KEEP
    finally:
        window.close()


def test_the_choices_go_with_their_video_when_another_one_loads(tmp_path, monkeypatch):
    """The tracks' choices and layouts are forgotten as another video loads, not when next asked: the first one
    opened again starts with every track kept; a track's page of the video before is drawn again, its rows gone."""
    window, fake, feature = copy_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        first = film(tmp_path)
        load(window, fake, first)
        menu.open_page(L.SOUND_PAGE)
        page = f'copy_track:{feature.video}:audio:1'
        feature.choose_track(page, 'flac')
        feature.choose_layout(page, 'stereo')
        menu.open_page(page)
        load(window, fake, film(tmp_path, 'Next.mkv'))
        assert (feature.chosen, feature.layouts, feature.heard) == ({}, {}, {})
        assert menu.page == page and page_rows(menu) == []      # its rows gone with the video
        menu.hide()
        load(window, fake, first)
        assert feature.how(window.media_tracks[1]) == T.KEEP and feature.layouts == {}
        # closed and opened again: alike
        feature.choose_track(f'copy_track:{feature.video}:audio:1', 'flac')
        window.close_file()
        load(window, fake, first)
        assert feature.how(window.media_tracks[1]) == T.KEEP
        # tracks mpv names as they load, none read: the page of the video before is drawn again all the same
        named = [AUDIO[0], *({**track, 'demux-channels': HEARD[track['id']]} for track in AUDIO[1:4]), *AUDIO[4:]]
        monkeypatch.setattr(feature, 'hear', lambda: None)      # none to read
        load(window, fake, film(tmp_path, 'Named.mkv'), tracks=named)
        menu.open_page(L.SOUND_PAGE)
        page = f'copy_track:{feature.video}:audio:1'
        menu.open_page(page)
        assert page_rows(menu) and feature.heard == {}
        load(window, fake, film(tmp_path, 'Named again.mkv'), tracks=named)
        assert menu.page == page and page_rows(menu) == []
    finally:
        window.close()


def test_a_window_sweeps_the_records_of_its_own_local_data_folder(tmp_path, monkeypatch):
    """The records are read where the player keeps its local data as it starts (a test's: the fixture's private
    folder, never the user's)."""
    from luxacris import display_mode, local_features
    folder = L.records()
    assert folder == local_features.LOCAL_DATA / 'copies'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'dead.json').write_text(json.dumps({'pid': 4, 'started': 1, 'target': str(tmp_path / 'x.mkv'),
                                                  'folder': ''}))
    monkeypatch.setattr(display_mode, 'process_started', lambda pid: None)
    window, _fake = make_window(tmp_path, monkeypatch)
    try:
        assert not (folder / 'dead.json').exists()          # swept as the window started
    finally:
        window.close()


def dead_copy(tmp_path, name, pid, started, made=True):
    """A copy's record, its job's folder in the temporary folder and, where it `made` them, its part file and
    pieces beside its file (said in the job's folder as the copy's process says them)."""
    import tempfile
    own = Path(tempfile.gettempdir()) / f'{L.JOB_PREFIX}{name}'
    own.mkdir()
    aim = tmp_path / f'{name}.mkv'
    file_copy_job.part_file(aim).write_bytes(b'half')
    file_copy_job.pieces_folder(aim).mkdir()
    (file_copy_job.pieces_folder(aim) / 'picture.mkv').write_bytes(b'half')
    if made:
        (own / file_copy_job.MADE).write_text(json.dumps([str(file_copy_job.pieces_folder(aim)),
                                                          str(file_copy_job.part_file(aim))]))
    L.records().mkdir(parents=True, exist_ok=True)
    (L.records() / f'{name}.json').write_text(json.dumps({'pid': pid, 'started': started, 'target': str(aim),
                                                          'folder': str(own)}))
    return own, aim


def test_a_copy_whose_process_died_leaves_nothing_once_the_player_looks_again(tmp_path, monkeypatch):
    """What a dead copy made is removed, by what its job says it made; nothing of a copy whose process runs
    (another player's too); nothing a copy did not make (a part of that name another copy wrote), nor a folder a
    record names that is no job's folder of the player's."""
    import tempfile
    from luxacris import display_mode
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path / 'temp'))
    (tmp_path / 'temp').mkdir()
    monkeypatch.setattr(display_mode, 'process_started', {1234: 99}.get)
    living = dead_copy(tmp_path, 'living', 1234, 99)        # the process with that pid is the copy's
    dead = [dead_copy(tmp_path, name, pid, 98) for name, pid in (('gone', 4321), ('reused', 1234))]
    others = dead_copy(tmp_path, 'others', 4321, 98, made=False)    # died before it made anything
    (L.records() / 'broken.json').write_text('not json')
    elsewhere = tmp_path / 'notes'
    elsewhere.mkdir()
    (L.records() / 'odd.json').write_text(json.dumps({'pid': 4321, 'started': 1, 'target': str(tmp_path / 'x.mkv'),
                                                      'folder': str(elsewhere)}))
    L.sweep()
    assert sorted(p.name for p in L.records().iterdir()) == ['living.json']
    own, aim = living
    assert own.is_dir() and file_copy_job.part_file(aim).exists() and file_copy_job.pieces_folder(aim).exists()
    for own, aim in dead:
        assert not own.exists() and not file_copy_job.part_file(aim).exists()
        assert not file_copy_job.pieces_folder(aim).exists()
    own, aim = others
    assert not own.exists() and file_copy_job.part_file(aim).exists() and file_copy_job.pieces_folder(aim).exists()
    assert elsewhere.is_dir()


def test_a_dead_copys_leftovers_go_at_the_next_copy_and_a_second_copy_to_a_file_being_written_is_refused(
        tmp_path, monkeypatch):
    import tempfile
    from luxacris import display_mode
    window, fake, feature = copy_window(tmp_path, monkeypatch, how='wait')
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path / 'temp'))
    (tmp_path / 'temp').mkdir()
    alive = {}
    monkeypatch.setattr(display_mode, 'process_started', lambda pid: alive.get(pid))
    try:
        load(window, fake, film(tmp_path))
        own, aim = dead_copy(tmp_path, 'gone', 4321, 98)   # left by a copy whose player was ended
        target = str(tmp_path / 'Film (copy).mkv')
        monkeypatch.setattr(feature, 'ask_path', lambda: target)
        feature.save()
        assert not own.exists() and not file_copy_job.part_file(aim).exists()
        assert not (L.records() / 'gone.json').exists() and feature.writing()
        record = json.loads(next(L.records().glob('*.json')).read_text())
        alive[record['pid']] = record['started']
        # another player saving to the file this one's copy writes: refused before it starts, said why
        other = L.CopyFeature(window)
        monkeypatch.setattr(other, 'ask_path', lambda: target)
        monkeypatch.setattr(other, 'unavailable', lambda: None)
        other.save()
        assert not other.writing()
        assert other.ended == 'Not saved: another copy is being written to Film (copy).mkv now.'
        feature.cancel()
    finally:
        window.close()


def test_a_copy_kept_on_record_while_it_is_made_and_one_named_before_its_last_word_is_saved(tmp_path, monkeypatch):
    window, fake, feature = copy_window(tmp_path, monkeypatch, how='named')
    target = str(tmp_path / 'Film (copy).mkv')
    Path(target).write_bytes(b'an older file')
    try:
        load(window, fake, film(tmp_path))
        monkeypatch.setattr(feature, 'ask_path', lambda: target)
        feature.save()
        records = list(L.records().glob('*.json'))
        assert len(records) == 1
        record = json.loads(records[0].read_text())
        assert record['target'] == target and record['folder'] == feature.folder.name and record['pid']
        until(lambda: not feature.writing())
        # its process gave the file its name and ended before it said so: the file there is the copy
        assert feature.ended == 'Saved · Film (copy).mkv' and Path(target).read_bytes() == b'half'
        assert not list(L.records().glob('*.json'))
        # but a file there that the copy did not make (it made no part) is no copy of it
        Path(target).unlink()
        prepare = file_copy_job.prepare
        monkeypatch.setattr(file_copy_job, 'prepare', lambda folder, *rest: (
            prepare(folder, *rest), Path(folder, 'how.txt').write_text('foreign'))[0])
        feature.save()
        until(lambda: not feature.writing())
        assert feature.ended == 'Not saved: the copy stopped before it was whole.'
    finally:
        window.close()
