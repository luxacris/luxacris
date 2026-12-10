# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Maximum volume, a row of the Audio page in both players' windows (`audio/volume_max`, one setting for both
players: audio_menu.SHARED): the top of the volume slider and of mpv's `volume-max`. 100 % is unity gain (the
default); above it mpv amplifies the decoded sound, which can clip. Sent at start and set live; the row reads mpv's
own `volume-max` back (observed). In the YouTube page YouTube's own slider sets the volume, up to 100 %: there the
row says it does nothing (IN_PAGE).
"""
from .audio_menu import DEFAULT_VOLUME_MAX, VOLUME_KEY, VOLUME_MAX, VOLUME_TIP, read_volume_max, volume_slider
from .backend import START_VOLUME
from .local_features import Feature
from .local_tone import not_used
from .picture_status import Reason

# Why Maximum volume does nothing while the YouTube player's picture is in the page (attached_overlay)
IN_PAGE = Reason("In the page YouTube's volume slider sets the volume, up to 100 %. Maximum volume is the top of "
                 "the desktop player's own volume slider: Playback location → Detached window.",
                 not_used('in the page'))


def feature_of(window):
    """The window's Maximum volume (both players' windows have one)."""
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, VolumeFeature)), None)


class VolumeFeature(Feature):
    """Maximum volume, in both players' windows. The choice is the store's (a pick writes it, the row reads it); this
    holds the ceiling mpv was told (`told`), which the slider follows, applying the store's at a pick and at each
    video's start (the other player's change since)."""
    OBSERVE = ('volume-max',)

    def __init__(self, window):
        super().__init__(window)
        self.told = None          # the ceiling mpv was told (arguments, _apply)
        self.readback = {}        # mpv's volume-max as it reports it

    def chosen(self):
        """The ceiling chosen; one not offered (another version's) plays as the default, and stays stored."""
        return read_volume_max(self.settings.value(VOLUME_KEY, DEFAULT_VOLUME_MAX))

    # -- settings
    def arguments(self):
        self.told = self.chosen()
        return [f'--volume-max={self.told}']

    def restore(self, settings):
        # The window restored the volume before this ran, capped at the slider's
        # old top: widen the slider first, then restore the saved volume again.
        self._slider_range(self.chosen())
        slider = getattr(self.window, 'volume', None)
        if slider is not None:
            try:
                slider.setValue(int(settings.value('volume', START_VOLUME)))
            except (TypeError, ValueError):
                pass

    def event(self, message):
        if message.get('event') == 'start-file':      # the other player's change since (one setting for both)
            self._apply()

    def set_volume_max(self, value):
        """A pick: stored, then applied."""
        if value not in VOLUME_MAX:
            return
        self.settings.setValue(VOLUME_KEY, value)
        self._apply()

    def _apply(self):
        value = self.chosen()
        # Lowering it caps the slider, which sends the lower volume to mpv itself.
        self._slider_range(value)
        if value != self.told and self.backend.connected:
            self.backend.set('volume-max', value)
            self.told = value

    def _slider_range(self, top):
        slider = getattr(self.window, 'volume', None)
        if slider is not None and slider.maximum() != top:
            slider.setRange(0, int(top))

    # -- mpv
    def property(self, name, data):
        if name in self.OBSERVE:
            self.readback[name] = data
            if isinstance(data, (int, float)) and not isinstance(data, bool) and int(data) == self.told:
                self._slider_range(int(data))      # the slider ends where mpv does (a stale report is ignored)

    # -- values
    def in_page(self):
        """The YouTube player's picture is in the page, where YouTube's slider sets the volume."""
        overlay = getattr(self.window, 'attached_overlay', None)
        return overlay is not None and overlay.mode == 'attached'

    def volume_max_value(self):
        """'100 %' (mpv's own volume-max once it has reported it); in the page, why it does nothing there."""
        if self.in_page():
            return IN_PAGE.short
        value = self.readback.get('volume-max')
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            value = self.told or self.chosen()
        return f'{value:g} %'

    def live_value(self):
        return self.volume_max_value()

    def slider(self):
        """The Audio page's Maximum volume row (audio_menu.volume_slider)."""
        return volume_slider(self.chosen(), self.volume_max_value(), IN_PAGE if self.in_page() else VOLUME_TIP)

    def change(self, change):
        """A pick of the slider (its step's change)."""
        self.set_volume_max(change['volumeMax'])

    def into_page(self):
        """The picture moved into the page (browser_bridge, once the attach succeeded), where YouTube's slider sets
        the volume, up to 100 %: the volume set louder in the window comes down to it; the mute stays (the extension
        shows both on YouTube's controls)."""
        slider = self.window.volume
        slider.setValue(min(slider.value(), DEFAULT_VOLUME_MAX))

    # -- UI: its row on the Audio page (LocalSettingsMenu.fill_audio)
    def audio_rows(self, menu):
        menu.fill_rows('audio', [self.slider()], self.change)


FEATURES = (VolumeFeature,)
