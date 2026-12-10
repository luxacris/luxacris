# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""ReplayGain (the Audio page): mpv's `replaygain` (Off, Track, Album) from the file's tags, the Local Player's
(`audio/replaygain`). mpv applies it to decoded audio only, so it does nothing while the sound is bitstreamed; Album
uses the track gain where a file has no album gain (mpv's demuxer copies it). Sent at start and set live; the row
reads mpv's own `replaygain` back (observed) and names the playing track's gain from track-list.
"""
from .local_features import Feature
from .local_tone import not_used

REPLAYGAIN = {'no': 'Off', 'track': 'Track', 'album': 'Album'}


def gain_text(db):
    """'−6.5 dB', '+1.2 dB' (a real minus sign, as the delay rows)."""
    return f'{db:+.1f} dB'.replace('-', '−')


def track_gain(track, mode):
    """The gain mpv applies to `track` (a track-list entry) in ReplayGain `mode`,
    as (dB, from) with from 'track' / 'album', or None without tags."""
    def number(key):
        value = (track or {}).get(key)
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if mode == 'album' and number('replaygain-album-gain') is not None:
        return number('replaygain-album-gain'), 'album'
    if mode in ('track', 'album') and number('replaygain-track-gain') is not None:
        return number('replaygain-track-gain'), 'track'
    return None


class ReplayGainFeature(Feature):
    """ReplayGain: a row on the Audio page (after Maximum volume) and its page."""
    PAGES = {'replaygain': 'ReplayGain'}
    PARENTS = {'replaygain': 'audio'}
    OBSERVE = ('replaygain',)

    def __init__(self, window):
        super().__init__(window)
        self.replaygain = 'no'
        self.readback = {}        # mpv's replaygain as it reports it

    def arguments(self):
        return [f'--replaygain={self.replaygain}']

    def restore(self, settings):
        mode = settings.value('audio/replaygain', 'no')
        self.replaygain = mode if mode in REPLAYGAIN else 'no'

    def set_replaygain(self, mode):
        if mode not in REPLAYGAIN or mode == self.replaygain:
            return
        self.replaygain = mode
        self.settings.setValue('audio/replaygain', mode)
        if self.backend.connected:
            self.backend.set('replaygain', mode)

    def property(self, name, data):
        if name in self.OBSERVE:
            self.readback[name] = data

    def replaygain_value(self):
        """'Off', 'Track · −6.5 dB', 'Album · −7.0 dB (track)', 'Track · no tags in
        this file', 'Not used · bitstreaming'. The mode is mpv's (read back)."""
        mode = self.readback.get('replaygain')
        mode = mode if mode in REPLAYGAIN else self.replaygain
        name = REPLAYGAIN[mode]
        window = self.window
        if mode == 'no' or not window.loaded:
            return name
        extras = getattr(window, 'audio_extras', None)
        if extras is not None and extras.receiver_decodes():
            return not_used('bitstreaming')
        track = window.current_audio_track()
        if track is None:
            return name
        gain = track_gain(track, mode)
        if gain is None:
            return f'{name} · no tags in this file'
        db, source = gain
        return f'{name} · {gain_text(db)}' + (' (track)' if source != mode else '')

    def live_value(self):
        return self.replaygain_value()

    def audio_rows(self, menu):
        menu.row('ReplayGain', self.replaygain_value(), 'equalizer-outline',
                 lambda: menu.options('replaygain'), arrow=True)

    def fill(self, menu, page):
        if page not in self.PAGES:
            return False
        menu.note('Evens out loudness between files from their ReplayGain tags (common in music files). '
                  'Track uses each file\'s own gain; Album keeps the levels within an album. Files '
                  'without tags play unchanged.')
        for mode, label in REPLAYGAIN.items():
            menu.row(label, checked=self.replaygain == mode,
                     callback=lambda _=False, m=mode: (self.set_replaygain(m), menu.options('audio')))
        extras = getattr(self.window, 'audio_extras', None)
        if extras is not None and extras.receiver_decodes():
            menu.note('The sound is bitstreamed to your receiver now, so the player cannot change its level.',
                      'muted')
        return True


FEATURES = (ReplayGainFeature,)
