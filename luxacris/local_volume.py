# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Maximum volume and ReplayGain (the Audio page).

- **Maximum volume** (`audio/volume_max`): the top of the volume slider and of
  mpv's `volume-max`. 100 % is unity gain (the default); above it mpv amplifies the decoded sound, which can clip.
- **ReplayGain** (`audio/replaygain`): mpv's `replaygain` (Off, Track, Album)
  from the file's tags. mpv applies it to decoded audio only, so it does nothing
  while the sound is bitstreamed; Album uses the track gain where a file has no
  album gain (mpv's demuxer copies it).

Both are sent at start and set live; the rows read mpv's own `volume-max` and
`replaygain` back (observed), and the ReplayGain row names the playing track's
gain from track-list.
"""
from .backend import START_VOLUME
from .local_features import Feature
from .local_tone import not_used

VOLUME_MAX = (100, 130, 150, 200)            # %; 100 = unity gain (the default)
DEFAULT_VOLUME_MAX = 100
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


class VolumeFeature(Feature):
    PAGES = {'replaygain': 'ReplayGain'}
    PARENTS = {'replaygain': 'audio'}
    OBSERVE = ('volume-max', 'replaygain')

    def __init__(self, window):
        super().__init__(window)
        self.volume_max = DEFAULT_VOLUME_MAX
        self.replaygain = 'no'
        self.readback = {}        # mpv's volume-max and replaygain as it reports them

    # -- settings
    def arguments(self):
        return [f'--volume-max={self.volume_max}', f'--replaygain={self.replaygain}']

    def restore(self, settings):
        try:
            value = int(float(settings.value('audio/volume_max', DEFAULT_VOLUME_MAX)))
        except (TypeError, ValueError):
            value = DEFAULT_VOLUME_MAX
        self.volume_max = value if value in VOLUME_MAX else DEFAULT_VOLUME_MAX
        mode = settings.value('audio/replaygain', 'no')
        self.replaygain = mode if mode in REPLAYGAIN else 'no'
        # The window restored the volume before this ran, capped at the slider's
        # old top: widen the slider first, then restore the saved volume again.
        self._slider_range(self.volume_max)
        slider = getattr(self.window, 'volume', None)
        if slider is not None:
            try:
                slider.setValue(int(settings.value('volume', START_VOLUME)))
            except (TypeError, ValueError):
                pass

    def set_volume_max(self, value):
        if value not in VOLUME_MAX or value == self.volume_max:
            return
        self.volume_max = value
        self.settings.setValue('audio/volume_max', value)
        # Lowering it caps the slider, which sends the lower volume to mpv itself.
        self._slider_range(value)
        if self.backend.connected:
            self.backend.set('volume-max', value)

    def set_replaygain(self, mode):
        if mode not in REPLAYGAIN or mode == self.replaygain:
            return
        self.replaygain = mode
        self.settings.setValue('audio/replaygain', mode)
        if self.backend.connected:
            self.backend.set('replaygain', mode)

    def _slider_range(self, top):
        slider = getattr(self.window, 'volume', None)
        if slider is not None and slider.maximum() != top:
            slider.setRange(0, int(top))

    # -- mpv
    def property(self, name, data):
        if name in self.OBSERVE:
            self.readback[name] = data
            if name == 'volume-max' and isinstance(data, (int, float)) and not isinstance(data, bool) \
                    and int(data) == self.volume_max:
                self._slider_range(int(data))      # the slider ends where mpv does (a stale value is ignored)

    # -- values
    def volume_max_value(self):
        """'100 %' (mpv's own volume-max once it has reported it)."""
        value = self.readback.get('volume-max')
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            value = self.volume_max
        return f'{value:g} %'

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
        return self.volume_max_value(), self.replaygain_value()

    # -- UI: rows on the Audio page (LocalSettingsMenu.fill_audio), pages here
    def audio_rows(self, menu):
        # A slider over the steps; a pick stays on the Audio page
        menu.step_slider({'title': 'Maximum volume', 'value': self.volume_max_value(), 'glyph': 'volume-high',
                          'tip': 'The top of the volume slider. 100 % plays the sound as it is; above it the player '
                                 'amplifies it, which can distort loud passages.',
                          'steps': [{'label': str(value), 'title': f'{value} %', 'checked': self.volume_max == value,
                                     'enabled': True, 'tip': 'Default' if value == DEFAULT_VOLUME_MAX else '',
                                     'change': value} for value in VOLUME_MAX]},
                         lambda step: (self.set_volume_max(step['change']), menu.options('audio', 'Maximum volume')))
        menu.row('ReplayGain', self.replaygain_value(), 'equalizer-outline',
                 lambda: menu.options('replaygain'), arrow=True)

    def fill(self, menu, page):
        if page not in self.PAGES:
            return False
        if page == 'replaygain':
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


FEATURES = (VolumeFeature,)
