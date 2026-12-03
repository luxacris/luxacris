# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""WP-C (design 9.2) against the real mpv: editions of a generated Matroska file, a synthetic
Blu-ray (folder and UDF image, tests/disc_fixtures.py), disc errors, and (opt-in)
a real Blu-ray. Run with LUXACRIS_INTEGRATION=1; a real disc folder or image for
the last test is given by LUXACRIS_BD_SAMPLE=<folder or .iso> (HEVC, multi-clip
playlists, real chapters). Windows stay off-screen and unfocused, mpv is muted
(conftest).
"""
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from luxacris import local_disc, local_library
from luxacris.local_disc import titles_for
from luxacris.local_library import Library
from luxacris.local_media import media_target
from test_local_integration import Player, app  # noqa: F401

pytestmark = pytest.mark.integration
K, M = Qt.Key, Qt.KeyboardModifier


@pytest.fixture(scope='module')
def editions(tmp_path_factory):
    from disc_fixtures import editions_mkv
    return editions_mkv(tmp_path_factory.mktemp('editions'))


def osd(player):
    return [args[1] for args in player.sent if args and args[0] == 'show-text']


def test_editions_switch_by_reload_and_are_remembered(app, editions, tmp_path, monkeypatch):
    # A short clip: never "finished" (a watched file keeps only PERSISTENT_EXTRAS).
    monkeypatch.setattr(local_library, 'END_SECONDS', 0)
    monkeypatch.setattr(local_library, 'END_FRACTION', 1.0)
    player = Player(app, tmp_path, editions)
    window = player.window
    feature = next(f for f in window.features if type(f).__name__ == 'DiscsFeature')
    try:
        player.loaded(editions)
        player.wait(lambda: len(feature.editions) == 3 and feature.current == 0)
        assert [e['name'] for e in feature.edition_menu()] == ['Theatrical', "Director's Cut", 'Extended']
        assert player.query('duration') == pytest.approx(8.0, abs=0.1)
        menu = window.settings_menu
        names = [row[0] for row in menu.video_rows()]   # the Video page (design 11.1)
        assert names.index('Edition') == names.index('Chapters') + 1
        # E: the next edition, reopened from its start with the loadfile option.
        window.key_action(K.Key_E, M.NoModifier)()
        player.wait(lambda: feature.current == 1 and window.loaded)
        assert player.query('duration') == pytest.approx(3.0, abs=0.1)
        assert player.query('time-pos') < 1.5 and "Edition: Director's Cut" in osd(player)
        # VERIFY (design 9.4 C): a live `set edition` restarts the file with its
        # loadfile options, so after a load with edition=1 it is undone; switching
        # must reload with the option (local_disc does).
        # The restart can finish between two polls: wait for its file-loaded event.
        restarted = []
        window.backend.event.connect(lambda m: restarted.append(m) if m.get('event') == 'file-loaded' else None)
        window.backend.set('edition', 0)
        player.wait(lambda: restarted and window.loaded and feature.current is not None, timeout=5)
        assert feature.current == 1 and player.query('current-edition') == 1
        window.backend.command('seek', 1.5, 'absolute+exact')
        player.wait(lambda: window.position >= 1.4)
    finally:
        player.close()
    assert player.library.entry(editions).extras.get('edition') == 1
    # A new window resumes the remembered edition.
    again = Player(app, tmp_path, library=Library(tmp_path / 'library.json'))
    feature = next(f for f in again.window.features if type(f).__name__ == 'DiscsFeature')
    try:
        again.window.open_path(editions, start=0)
        again.loaded(editions)
        again.wait(lambda: feature.current == 1)
        assert again.query('duration') == pytest.approx(3.0, abs=0.1)
    finally:
        again.close()


def test_missing_linked_files_warn(app, editions, tmp_path):
    player = Player(app, tmp_path, editions)
    window = player.window
    feature = next(f for f in window.features if type(f).__name__ == 'DiscsFeature')
    try:
        player.loaded(editions)
        player.wait(lambda: len(feature.editions) == 3)
        feature.select_edition(2)
        player.wait(lambda: feature.current == 2 and window.loaded)
        player.wait(lambda: any(text.startswith('Linked files of this edition are missing') for text in osd(player)))
        assert player.query('duration') == pytest.approx(2.0, abs=0.1)
    finally:
        player.close()


@pytest.fixture(scope='module')
def bluray(tmp_path_factory):
    from disc_fixtures import synthetic_bluray
    return synthetic_bluray(tmp_path_factory.mktemp('bluray'))


@pytest.fixture
def short_titles(monkeypatch):
    # The synthetic titles last seconds, not minutes.
    monkeypatch.setattr(local_disc, 'MIN_TITLE_SECONDS', 1)
    monkeypatch.setattr(local_library, 'END_SECONDS', 0)
    monkeypatch.setattr(local_library, 'END_FRACTION', 1.0)


def feature_of(window):
    return next(f for f in window.features if type(f).__name__ == 'DiscsFeature')


def test_blu_ray_folder_plays_titles_by_playlist(app, bluray, tmp_path, short_titles, monkeypatch):
    monkeypatch.setattr(local_library, 'RESUME_SECONDS', 1)
    player = Player(app, tmp_path)
    window = player.window
    feature = feature_of(window)
    try:
        window.open_path(bluray / 'BDMV' / 'index.bdmv')
        assert window.url.text() == 'bd://mpls/800'
        player.loaded()
        assert player.query('duration') == pytest.approx(6.0, abs=0.2)
        assert player.query('bluray-device') == str(bluray)   # VERIFY: a per-file loadfile option
        assert player.query('media-title') == 'Synthetic' and window.windowTitle().startswith('Synthetic · ')
        # VERIFY: mpv lists a Blu-ray's titles as editions; the disc shows Title, not Edition.
        player.wait(lambda: feature.editions and feature.current is not None)
        assert any('00800.mpls' in e.get('title', '') for e in feature.editions)
        assert [t.number for t in feature.titles()] == [800, 1]   # 00801 duplicates 00800
        names = [row[0] for row in window.settings_menu.video_rows()]   # the Video page (design 11.1)
        assert 'Title' in names and 'Edition' not in names
        # An A-B loop belongs to this title's timeline.
        view = next(f for f in window.features if type(f).__name__ == 'ViewFeature')
        window.backend.command('seek', 2.0, 'absolute+exact')
        player.wait(lambda: window.position >= 1.9)
        view.ab_loop()
        window.backend.command('seek', 3.5, 'absolute+exact')
        player.wait(lambda: window.position >= 3.4)
        view.ab_loop()
        player.wait(lambda: player.query('ab-loop-b') == pytest.approx(3.5, abs=0.2))
        window.key_action(K.Key_E, M.NoModifier)()                # E: the next title
        player.wait(lambda: window.url.text() == 'bd://mpls/1' and window.loaded and feature.editions)
        assert player.query('duration') == pytest.approx(3.0, abs=0.2)
        assert feature.current_title() == 1 and player.query('ab-loop-a') == 'no'
        window.backend.command('seek', 1.5, 'absolute+exact')
        player.wait(lambda: window.position >= 1.4)
        window.key_action(K.Key_E, M.NoModifier)()                # back to 800: where it was left
        player.wait(lambda: window.url.text() == 'bd://mpls/800' and window.loaded and feature.editions)
        assert player.query('time-pos') >= 1.8 and player.query('ab-loop-a') == 'no'
        window.key_action(K.Key_E, M.NoModifier)()
        player.wait(lambda: window.url.text() == 'bd://mpls/1' and window.loaded and feature.editions)
        assert player.query('time-pos') >= 1.3
        player.wait(lambda: window.position >= 1.4)
    finally:
        player.close()
    entry = player.library.entry(bluray)
    assert entry.extras['kind'] == 'bluray' and entry.extras['title'] == 1 and entry.position >= 1.4
    assert set(entry.extras['positions']) == {'800', '1'}


def test_blu_ray_image_plays_through_libbluray(app, bluray, tmp_path, short_titles):
    from disc_fixtures import bluray_iso
    image = bluray_iso(bluray, tmp_path / 'synthetic.iso')
    player = Player(app, tmp_path)
    window = player.window
    feature = feature_of(window)
    try:
        window.open_path(image)
        assert window.url.text() == 'bd://'   # an image's playlists are not read by us: mpv's longest
        player.loaded()
        assert player.query('duration') == pytest.approx(6.0, abs=0.2)
        # Its titles come from mpv's editions.
        player.wait(lambda: len(feature.titles()) == 2)
        assert feature.current_title() == 800
        feature.select_title(1)
        player.wait(lambda: window.url.text() == 'bd://mpls/1' and window.loaded and feature.editions)
        assert player.query('duration') == pytest.approx(3.0, abs=0.2)
        assert player.query('bluray-device') == str(image)
    finally:
        player.close()
    extras = player.library.entry(image).extras
    assert extras['kind'] == 'bluray' and extras['title'] == 1 and '800' in extras['positions']


def test_encrypted_and_unreadable_discs_explain(app, bluray, tmp_path):
    import shutil
    encrypted = tmp_path / 'Encrypted'
    shutil.copytree(bluray, encrypted)
    (encrypted / 'AACS').mkdir()
    (encrypted / 'AACS' / 'Unit_Key_RO.inf').write_bytes(bytes(64))   # what libbluray detects AACS by
    (encrypted / 'AACS' / 'MKB_RO.inf').write_bytes(bytes(64))
    empty = tmp_path / 'Empty'
    (empty / 'BDMV').mkdir(parents=True)
    (empty / 'BDMV' / 'index.bdmv').write_bytes(b'INDX0200' + bytes(32))
    player = Player(app, tmp_path)
    window = player.window
    try:
        for disc, text in ((encrypted, 'This Blu-ray is encrypted'), (empty, 'Could not read this Blu-ray')):
            window.open_path(disc)
            player.wait(lambda: text in window.error_banner.text())
            assert window.home_visible() and window.error_banner.isVisibleTo(window)
    finally:
        player.errors.clear()
        player.close()


@pytest.mark.skipif(not os.environ.get('LUXACRIS_BD_SAMPLE'), reason='Set LUXACRIS_BD_SAMPLE to a Blu-ray folder or .iso')
def test_real_blu_ray_sample(app, tmp_path):
    sample = Path(os.environ['LUXACRIS_BD_SAMPLE'])
    target = media_target(sample)
    assert target is not None and target.kind == 'bluray', target
    player = Player(app, tmp_path)
    window = player.window
    try:
        window.open_path(sample)
        player.loaded()
        titles = titles_for(window.media)
        if titles:   # a folder: our parser's main title plays as bd://mpls/<n>
            assert window.url.text() == f'bd://mpls/{titles[0].number}'
            assert player.query('duration') == pytest.approx(titles[0].duration, rel=0.02)
        print('edition-list on bd://:', player.query('edition-list'))
        print('chapters:', player.query('chapters'), 'media-title:', player.query('media-title'))
        assert player.query('bluray-device') == target.path
    finally:
        player.close()
