# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Receiver keep-awake, release on pause, per-file delay, night mode (design 9.2 WP-B).

- Keep receiver awake: ``--audio-stream-silence`` plus "Wait for receiver"
  (``--audio-wait-open``); changed live by setting both, then ``ao-reload``.
- Release on pause: after the chosen pause, ``file-local-options/aid=no``
  closes the exclusive device (``current-ao`` becomes unavailable) so other
  apps can play. A plain ``set aid no`` would leak into the next file: aid is
  an option, and the next file would open without sound; mpv resets
  file-local options when the file ends. Every unpause first restores the
  track and waits up to 1.5 s for ``audio-params``, so the first words are
  not lost while the device and the receiver come back.
- Per-file delay: ``extras.audio_offset`` on top of the device's delay; it
  reaches mpv as the loadfile option ``audio-delay`` (never inherited by the
  next file) and live through ``LocalPlayerWindow.audio_delay()``.
- Night mode: a labelled ``af`` entry while audio is decoded to PCM, removed
  while bitstreaming (a bitstream cannot be filtered; mpv would fail and
  disable the filter), plus the decoder's AC3 DRC and a clip-free downmix.
"""
from collections.abc import Mapping
from dataclasses import replace
import logging
import sys

from PySide6.QtCore import QTimer

from .audio_menu import BITSTREAM_ROW, NIGHT_KEY, NIGHT_NOT_RUN, NIGHT_NOT_TAKEN, stored
from .local_audio import (NIGHT_LABEL, NIGHT_MODES, PASSTHROUGH_FOR, RELEASE_AFTER, WAIT_OPEN, ReceiverSetup,
                          clamp_delay,
                          dump_receiver, is_bitstreaming, load_receiver, night_filter, night_properties,
                          receiver_arguments, receiver_decodes, receiver_properties)
from .local_features import Feature
from .local_tone import not_used

log = logging.getLogger(__name__)
# Core Audio: the endpoint mpv's 'auto' device opens (ao_wasapi asks for the
# default render endpoint of the multimedia role and drops the
# "{0.0.0.00000000}." prefix of its id, so its devices are 'wasapi/{guid}').
CLSID_MMDEVICE_ENUMERATOR = 'bcde0395-e52f-467c-8e3d-c4579291692e'
IID_IMMDEVICE_ENUMERATOR = 'a95664d2-9614-4f35-a746-de8db63617e6'
E_RENDER, E_MULTIMEDIA = 0, 1
GET_DEFAULT_AUDIO_ENDPOINT = 4      # IMMDeviceEnumerator: IUnknown 0-2, EnumAudioEndpoints 3
GET_ID = 5                          # IMMDevice: IUnknown 0-2, Activate 3, OpenPropertyStore 4
ENDPOINT_PREFIX = '{0.0.0.00000000}.'


def default_output_device():
    """The Windows default output as mpv names it ('wasapi/{guid}'), or None.
    Read-only; never raises (no device, no COM, not Windows)."""
    if sys.platform != 'win32':
        return None
    import ctypes
    from . import win_com
    try:
        with win_com.apartment(), win_com.co_create(CLSID_MMDEVICE_ENUMERATOR, IID_IMMDEVICE_ENUMERATOR) as enumerator:
            out = ctypes.c_void_p()
            enumerator.call(GET_DEFAULT_AUDIO_ENDPOINT, (ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
                            E_RENDER, E_MULTIMEDIA, ctypes.byref(out), what='GetDefaultAudioEndpoint')
            with win_com.ComPtr(out) as device:
                text = ctypes.c_void_p()
                device.call(GET_ID, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(text), what='GetId')
                try:
                    endpoint = ctypes.wstring_at(text.value)
                finally:
                    ctypes.windll.ole32.CoTaskMemFree(text)
    except Exception as exc:     # no output device at all is a normal state
        log.debug('default audio endpoint unavailable: %s', exc)
        return None
    endpoint = endpoint.removeprefix(ENDPOINT_PREFIX)
    return f'wasapi/{endpoint}' if endpoint else None


def _int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _seconds(value):
    return format(round(float(value), 3), 'g')


class AudioExtrasFeature(Feature):
    # Night mode's page is the menus' own, one definition with the YouTube player's (audio_menu)
    PAGES = {'receiver': 'Keep receiver awake', 'release': 'Release when paused'}
    PARENTS = {'receiver': 'audio', 'release': 'audio'}
    RESTORE_MS = 1500        # longest wait for the device before playing anyway
    RELEASE_UNIT_MS = 1000   # RELEASE_AFTER is in seconds (tests shorten this)
    SETTINGS = ('silence', 'wait_open', 'release_paused', 'night')

    def __init__(self, window):
        super().__init__(window)
        self.setup = ReceiverSetup()
        self.offset = 0.0         # this file's delay on top of the device's (seconds)
        self.offset_path = ''     # the file the offset belongs to
        self.loaded_delay = None  # the delay loadfile sent (mpv text)
        self.released = False     # the device was released while paused
        self.restoring = False    # an unpause waits for the device to come back
        # mpv's clock as Fit, the wait for the screen and Sync to the display read it (window.clock_said_off)
        # before the release: kept while released and until the restored track's output reports or
        # RESTORE_MS passes (clock_deadline); None: nothing kept.
        self.kept_said_off = None
        self.clock_deadline = QTimer(window)
        self.clock_deadline.setSingleShot(True)
        self.clock_deadline.timeout.connect(self._restore_deadline)
        self.night_on = ''        # the af entry in mpv's chain ('' = none)
        self.night_refused = False  # mpv refused this mode's filter (filter_refused); a pick tries again
        # The night filter's own state of this file's output: True bitstream, False PCM, None not
        # known yet (it may bitstream: passthrough is set). The filter only goes in on False. The
        # rows read the output open now instead (receiver_decodes).
        self.bitstreaming = False
        self.output_fresh = True  # audio-out-params events belong to this file
        self.release_timer = QTimer(window)
        self.release_timer.setSingleShot(True)
        self.release_timer.timeout.connect(self._release)
        self.restore_timer = QTimer(window)
        self.restore_timer.setSingleShot(True)
        self.restore_timer.timeout.connect(self._finish_restore)

    # ------------------------------------------------------------ settings
    def arguments(self):
        arguments = receiver_arguments(self.setup)
        self.bitstreaming = None if self.window.audio_setup().passthrough else False
        if self.bitstreaming is False:
            # Nothing can bitstream: the first file starts filtered (no reinit).
            self.night_on = night_filter(self.setup.night, self.night_refused)
            if self.night_on:
                # Prepended: the Dolby Digital encoder (--af-append) stays after it.
                arguments.append(f'--af-pre={self.night_on}')
        return arguments

    def restore(self, settings):
        self.setup = load_receiver({key: settings.value(f'audio/{key}') for key in self.SETTINGS})

    def set_receiver(self, osd=True, **changes):
        """Change keep-awake, wait, release or night mode and apply it live; `osd`: say Night mode's change."""
        old = self.setup
        wanted = replace(old, **changes)
        valid = load_receiver(dump_receiver(wanted))  # a value that is not offered keeps the old one
        new = replace(old, **{key: getattr(valid, key) for key in changes if getattr(valid, key) == getattr(wanted, key)})
        if new == old:
            return
        self.setup = new
        before = dump_receiver(old)
        for key, value in dump_receiver(new).items():
            if before[key] != value:        # only what changed: the YouTube player may have changed Night mode
                self.settings.setValue(f'audio/{key}', value)
        window = self.window
        before, after = receiver_properties(old), receiver_properties(new)
        if before != after:
            for key, value in after.items():
                if before[key] != value:
                    self.backend.set(key, value)
            window._reload_output()
        if old.night != new.night:
            self.night_refused = False
            for key, value in night_properties(new.night).items():
                self.backend.set(key, value)
            self._apply_night()
            text = f'Night mode: {NIGHT_MODES[new.night]}'
            if osd:
                window.show_text(text + (' · by your receiver (bitstreaming)'
                                         if self.receiver_decodes() and new.night != 'off' else ''))
        if old.release_after != new.release_after:
            if not new.release_after and self.released:
                self._restore_track()  # "Keep": take the device back, still paused
            elif window.loaded and window.paused:
                self._arm_release()
        window._update_audio_status()

    # ------------------------------------------------------------ per-file delay
    def load_options(self, entry):
        window = self.window
        path = window.local_path
        if entry is not None:
            self.offset = clamp_delay((entry.extras or {}).get('audio_offset', 0))
        elif path != self.offset_path:
            self.offset = 0.0     # a new file; a reload of this one keeps its offset
        self.offset_path = path
        # A new load ends the old file (mpv resets its file-local aid itself).
        self._reset_release()
        # With passthrough this file may bitstream: no filter until its output
        # is known to be PCM (a filtered bitstream fails and drops the receiver).
        # Output events still in flight belong to the old file (until start-file).
        self.bitstreaming = None if window.audio_setup().passthrough else False
        self.output_fresh = False
        self._apply_night()
        self.loaded_delay = _seconds(window.audio_delay())   # the window re-sends a later change on file-loaded
        return {'audio-delay': self.loaded_delay}

    def entry_state(self):
        return {'audio_offset': self.offset} if round(self.offset * 1000) else {}

    def set_offset(self, seconds):
        self.offset = clamp_delay(seconds) if self.window.local_path else 0.0
        return self.offset

    # ------------------------------------------------------------ release on pause
    def property(self, name, data):
        if name == 'pause':
            if data:
                self._arm_release()
            else:
                self.release_timer.stop()
                if self.restoring:  # unpaused meanwhile: nothing left to finish
                    self.restoring = False
                    self.restore_timer.stop()
                if self.released:
                    # Unpaused by a path that does not ask (window.unpause() from
                    # another feature): bring the sound back at once.
                    self._restore_track()
                    self.window._update_audio_status()
        elif name == 'audio-params':
            if self.restoring and isinstance(data, Mapping) and data:
                self._finish_restore()
        elif name == 'audio-out-params':
            # While the output opens mpv can still report the one before it: the filter follows the output once
            # the window counts it as this track's (follow_output).
            if self.output_fresh and not self.window.audio_output_opening():
                self._output(data)
        elif name == 'aid' and self.released and _int(data):
            # A track was picked meanwhile: the device is back, and it is
            # released again after the pause time.
            self.released = False
            self._await_restored_output()
            self.window._update_audio_status()
            if self.window.paused:
                self._arm_release()

    def event(self, message):
        if message.get('event') == 'start-file':
            self.output_fresh = True
            self._reset_release()
            # Night mode as stored, one setting for both players: the YouTube player's change since
            self.set_receiver(osd=False, night=stored(self.settings).get(NIGHT_KEY, self.setup.night))

    def before_track(self, track):
        """The window is about to switch to (or reselect) ``track``: the night filter leaves where it may bitstream
        (_leave_before_passthrough)."""
        self._leave_before_passthrough(track)
        # The output may keep its format (no event): ask.
        for ms in self.window.AUDIO_QUERY_MS:
            QTimer.singleShot(ms, self.window, self._query_output)

    def _leave_before_passthrough(self, track):
        """A new decoder for ``track`` (a switch, a reselect, a restore at Play): when passthrough covers its codec
        it may bitstream, also where the device refused it last time (a receiver switched on meanwhile, another
        device), so the night filter leaves first (lavfi on a bitstream fails and drops the receiver)."""
        codec = str(track.get('codec') or '').lower()
        if PASSTHROUGH_FOR.get(codec, set()) & set(self.window.audio_setup().passthrough):
            self.bitstreaming = None
            self._remove_night()

    def ensure_release_timer(self):
        """The audio setup or state changed: while paused with nothing pending,
        an exclusive device starts its release countdown (exclusive mode or
        passthrough turned on during the pause)."""
        window = self.window
        if (window.loaded and window.paused and self.setup.release_after and not self.released
                and not self.restoring and not self.release_timer.isActive()
                and window.audio_setup().exclusive_mode):
            self._arm_release()

    def file_loaded(self):
        if self.window.paused:
            self._arm_release()
        # mpv does not re-send audio-out-params when the output keeps its format
        # (same as the previous file): ask, as the window does for its status.
        for ms in self.window.AUDIO_QUERY_MS:
            QTimer.singleShot(ms, self.window, self._query_output)

    def _query_output(self):
        window = self.window
        if (window.local_path and window.backend.connected and not window._local_closed
                and not window.audio_output_opening()):    # mpv answers with the output before it (follow_output)
            window.query('audio-out-params', self._taken(self._output))

    def _taken(self, take):
        """A reply asked before a switch or a restore (window._audio_switches) describes the output before it."""
        asked = self.window._audio_switches
        return lambda value: take(value) if asked == self.window._audio_switches else None

    def follow_output(self):
        """The window took mpv's output state (_update_audio_status): the filter follows the output open now once
        the window counts it as this track's (_clock_has_output: after its decoder reported, so the encoder's AC3
        and an AC3 passthrough are told apart, and never the output a file before it kept), also where what mpv
        reported while it opened was not taken (a switch's replies and reports, a restore's)."""
        window = self.window
        if window.local_path and window._clock_has_output():
            path = window.current_output_path()
            if path and self.bitstreaming is not receiver_decodes(path):
                self.bitstreaming = receiver_decodes(path)
                self._apply_night()

    def _output(self, params):
        """The output format is known: bitstream or PCM decides the night filter."""
        if self.window.track_has_no_sound():
            return
        if isinstance(params, Mapping) and params.get('format') and self.window.local_path:
            if params.get('format') == 'spdif-ac3' and self.window.audio_setup().encode_ac3:
                # Our Dolby Digital encoder's output (PCM before it: night mode
                # applies) or an AC3 passthrough: the decoder's output tells.
                # The filter stays as it is until the answer.
                self.window.query('audio-params', self._taken(self._decoded))
                return
            self.bitstreaming = is_bitstreaming(params)
            self._apply_night()

    def _decoded(self, params):
        if self.window.track_has_no_sound():
            return
        if isinstance(params, Mapping) and params.get('format') and self.window.local_path:
            self.bitstreaming = is_bitstreaming(params)
            self._apply_night()

    def file_closed(self):
        self._reset_release()
        self.offset, self.offset_path = 0.0, ''

    def close(self):
        self._reset_release()

    def before_unpause(self):
        if self.restoring:
            return True  # still waiting for the device (the window does not ask twice)
        if not self.released:
            return False
        self._restore_track()
        self.restoring = True
        self.restore_timer.start(self.RESTORE_MS)
        self.window._update_audio_status()      # the rows read it as opening from Play, before mpv answers
        return True

    def before_pause(self):
        """Any pause (window.request_pause) while an unpause waits for the device:
        stay paused, and release the device again after the pause time."""
        if self.restoring:
            self.restoring = False
            self.restore_timer.stop()
            self._arm_release()

    def _arm_release(self):
        self.release_timer.stop()
        if self.setup.release_after and not self.released and not self.restoring:
            self.release_timer.start(self.setup.release_after * self.RELEASE_UNIT_MS)

    def can_release(self):
        """Only an exclusive device blocks other apps; without a real video track
        `aid no` would end the file (cover art is a picture, not a video)."""
        window = self.window
        video = window.selected_video()
        return bool(window.loaded and window.paused and window.local_path and self.setup.release_after
                    and window.audio_setup().exclusive_mode and _int(window.intended_aid)
                    and _int(window.audio_state.get('aid')) and video is not None
                    and not video.get('albumart') and not video.get('image'))

    def _release(self):
        if self.released or self.restoring or not self.can_release():
            return
        self.kept_said_off = self.window.clock_said_off()
        self.released = True
        self.backend.set('file-local-options/aid', 'no')
        self.window._update_audio_status()

    def _restore_track(self):
        aid = self.window.intended_aid
        track = self.window._track('audio', aid) if _int(aid) else None
        if track is not None:
            self._leave_before_passthrough(track)
        self.released = False
        self._await_restored_output()
        self.backend.set('file-local-options/aid', aid if _int(aid) else 'auto')

    def _await_restored_output(self):
        """The track comes back: the rows read its output as opening (restoring_output), and the clock kept since
        the release holds (unless a track or setup chosen meanwhile ended it), until its decoder and output report
        (window._clock_output_reported), at most RESTORE_MS (then what mpv has applies)."""
        self.window.forget_output_reports()
        self.clock_deadline.start(self.RESTORE_MS)

    def restoring_output(self):
        """The released track was restored and its output has not reported yet."""
        return self.clock_deadline.isActive()

    def _restore_deadline(self):
        """RESTORE_MS passed before the restored output reported: the clock and the rows follow what mpv has."""
        self.end_release_clock()
        self.window._update_audio_status()

    def output_restored(self):
        """The restored track's decoder and output reported: its opening ends, and the clock kept with it."""
        self.clock_deadline.stop()
        self.end_release_clock()

    def end_release_clock(self):
        """The clock kept since the release ends: the restored output reported, the restore deadline passed, or
        another track or audio setup was chosen. Fit and the wait for the screen follow the current clock."""
        if self.kept_said_off is None:
            return
        self.kept_said_off = None
        self.window._tier_rate_changed()
        self.window._follow_screen()

    def _finish_restore(self):
        if not self.restoring:
            return
        self.restoring = False
        self.restore_timer.stop()
        self.window.unpause()

    def _reset_release(self):
        self.release_timer.stop()
        self.restore_timer.stop()
        self.released = self.restoring = False
        self.kept_said_off = None
        self.clock_deadline.stop()

    # ------------------------------------------------------------ night mode
    def _apply_night(self):
        # Only on known PCM: bitstreaming or not known yet (None) keeps it out; so does mpv's refusal of it.
        wanted = night_filter(self.setup.night, self.bitstreaming is not False or self.night_refused)
        if wanted and wanted != self.night_on:
            # A labelled `af pre` replaces our previous entry in place; a new one
            # goes first, before the Dolby Digital encoder (it must see PCM).
            self.backend.command('af', 'pre', wanted)
            self.night_on = wanted
        elif not wanted:
            self._remove_night()

    def _remove_night(self):
        if self.night_on:
            self.backend.command('af', 'remove', NIGHT_LABEL)
            self.night_on = ''

    def filter_refused(self, label):
        """mpv refused the night filter (PlayerWindow._error): it is not in mpv's chain; Night mode says why, on its
        row and on the picture, and the sound plays as it is."""
        if label != NIGHT_LABEL:
            return False
        self.night_on = ''
        if self.setup.night != 'off':
            self.night_refused = True
            self.window.show_text(NIGHT_NOT_TAKEN)
            self.window.settings_menu.refresh_status()
        return True

    def receiver_decodes(self):
        """The output open now is a bitstream the receiver decodes (Night mode's and ReplayGain's rows): not
        with no output, while it opens, or for a track with no sound (window.current_output_path)."""
        return receiver_decodes(self.window.current_output_path())

    def night_reason(self):
        """Why Night mode does nothing on PCM, or None: mpv refused its filter."""
        return NIGHT_NOT_RUN if self.night_refused and self.setup.night != 'off' else None

    def night_value(self):
        if self.window.track_has_no_sound() and self.setup.night != 'off':
            return not_used('no sound')
        if self.receiver_decodes():
            return BITSTREAM_ROW
        reason = self.night_reason()
        return reason.short if reason else NIGHT_MODES[self.setup.night]

    def live_value(self):
        """What the menu re-renders on (LocalSettingsMenu.live_values)."""
        return self.night_value(), self.receiver_value()

    def receiver_value(self):
        wait = WAIT_OPEN.get(self.setup.wait_open, '')
        if self.setup.silence:
            return 'On' + (f' · wait {wait}' if self.setup.wait_open else '')
        return f'Wait {wait}' if self.setup.wait_open else 'Off'

    # ------------------------------------------------------------ UI
    # No row of its own: the Audio page lists Night mode, Receiver and Release (fill_audio).
    def fill(self, menu, page):
        if page not in self.PAGES:
            return False
        setup = self.setup

        def pick(focus, **change):
            return menu._stay(page, lambda: self.set_receiver(**change), focus)
        if page == 'receiver':
            menu.note('Some receivers and TVs drop the signal when the sound stops and then miss the '
                      'first second when it returns. This keeps a silent signal flowing, also while paused.')
            menu.toggle_row('Keep receiver awake', '', setup.silence,
                            pick('Keep receiver awake', silence=not setup.silence))
            wait_title = 'Wait for the receiver'        # a slider over the steps
            menu.step_slider({'title': wait_title, 'value': WAIT_OPEN.get(setup.wait_open, ''),
                              'tip': 'After opening the device the player waits this long before the sound starts '
                                     '(with Keep receiver awake on, silence plays meanwhile), so the '
                                     'receiver does not miss the start of the sound.',
                              'steps': [{'label': label.removesuffix(' s'), 'title': label,
                                         'checked': setup.wait_open == seconds, 'enabled': True, 'tip': '',
                                         'change': seconds} for seconds, label in WAIT_OPEN.items()]},
                             lambda step: pick(wait_title, wait_open=step['change'])())
        else:
            menu.note('Exclusive mode (passthrough) holds the output device, so other apps are silent while '
                      'the player is paused. Releasing it lets them play; Play brings the sound back.')
            for seconds, label in RELEASE_AFTER.items():
                menu.row(label, checked=setup.release_after == seconds, callback=pick(label, release_after=seconds))
            if not self.window.audio_setup().exclusive_mode:
                menu.note('The device is shared now (exclusive mode is off), so nothing needs releasing.')
        menu.status_note = menu.note(menu.status_text())
        return True


FEATURES = (AudioExtrasFeature,)
