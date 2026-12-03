# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Windows media controls (SystemMediaTransportControls) for one window, over ctypes.

The media flyout, lock screen and keyboard/headset media keys reach the player
through ISystemMediaTransportControlsInterop.GetForWindow on our own HWND (the
process AUMID names the session). Interface ids and vtable slots of the WinRT
interfaces come from the system's own metadata
(C:\\Windows\\System32\\WinMetadata\\Windows.Media.winmd: IInspectable's six
slots, then the methods in metadata order); no Windows SDK is needed:
the interop interface (a classic COM interface, not in the metadata) follows
systemmediatransportcontrolsinterop.h's documented layout and is checked by
RoGetActivationFactory accepting its IID. Tests pin every value.
"""
import ctypes
from ctypes import wintypes
import logging

from PySide6.QtCore import QObject, Signal

from .win_com import (GUID, HRESULT, INSPECTABLE_METHODS, ComObject, ComPtr, HString, activation_factory,
                      co_initialize, pinterface_iid)

log = logging.getLogger(__name__)

CLASS = 'Windows.Media.SystemMediaTransportControls'
IID_INTEROP = 'ddb0472d-c911-4a1f-86d9-dc3d71a95f5a'          # ISystemMediaTransportControlsInterop
IID_CONTROLS = '99fa3ff4-1742-42a6-902e-087d41f965ec'         # ISystemMediaTransportControls
IID_DISPLAY_UPDATER = '8abbc53e-fa55-4ecf-ad8e-c984e5dd1550'  # ISystemMediaTransportControlsDisplayUpdater
IID_VIDEO_PROPERTIES = '5609fdb1-5d2d-4872-8170-45dee5bc2f5c'  # IVideoDisplayProperties
IID_BUTTON_ARGS = 'b7f47116-a56f-4dc8-9e11-92031f4a87c2'      # ...ButtonPressedEventArgs
TYPED_EVENT_HANDLER = '9de1c534-6ae1-11e0-84e1-18a905bcc53f'  # Windows.Foundation.TypedEventHandler`2
# TypedEventHandler<SystemMediaTransportControls, SystemMediaTransportControlsButtonPressedEventArgs>;
# runtime classes appear as rc(name;{default interface}).
BUTTON_HANDLER_SIGNATURE = (f'pinterface({{{TYPED_EVENT_HANDLER}}};'
                            f'rc({CLASS};{{{IID_CONTROLS}}});'
                            f'rc(Windows.Media.SystemMediaTransportControlsButtonPressedEventArgs;{{{IID_BUTTON_ARGS}}}))')
IID_BUTTON_HANDLER = pinterface_iid(BUTTON_HANDLER_SIGNATURE)  # 0557e996-7b23-5bae-aa81-ea0d671143a4

INTEROP = {'GetForWindow': INSPECTABLE_METHODS}
CONTROLS = {'get_PlaybackStatus': 6, 'put_PlaybackStatus': 7, 'get_DisplayUpdater': 8, 'get_SoundLevel': 9,
            'get_IsEnabled': 10, 'put_IsEnabled': 11, 'get_IsPlayEnabled': 12, 'put_IsPlayEnabled': 13,
            'get_IsStopEnabled': 14, 'put_IsStopEnabled': 15, 'get_IsPauseEnabled': 16, 'put_IsPauseEnabled': 17,
            'get_IsRecordEnabled': 18, 'put_IsRecordEnabled': 19, 'get_IsFastForwardEnabled': 20,
            'put_IsFastForwardEnabled': 21, 'get_IsRewindEnabled': 22, 'put_IsRewindEnabled': 23,
            'get_IsPreviousEnabled': 24, 'put_IsPreviousEnabled': 25, 'get_IsNextEnabled': 26,
            'put_IsNextEnabled': 27, 'get_IsChannelUpEnabled': 28, 'put_IsChannelUpEnabled': 29,
            'get_IsChannelDownEnabled': 30, 'put_IsChannelDownEnabled': 31, 'add_ButtonPressed': 32,
            'remove_ButtonPressed': 33, 'add_PropertyChanged': 34, 'remove_PropertyChanged': 35}
DISPLAY_UPDATER = {'get_Type': 6, 'put_Type': 7, 'get_AppMediaId': 8, 'put_AppMediaId': 9, 'get_Thumbnail': 10,
                   'put_Thumbnail': 11, 'get_MusicProperties': 12, 'get_VideoProperties': 13,
                   'get_ImageProperties': 14, 'CopyFromFileAsync': 15, 'ClearAll': 16, 'Update': 17}
VIDEO_PROPERTIES = {'get_Title': 6, 'put_Title': 7, 'get_Subtitle': 8, 'put_Subtitle': 9}
BUTTON_ARGS = {'get_Button': 6}
HANDLER_INVOKE = 3  # delegates derive from IUnknown

# Windows.Media enums.
BUTTONS = {0: 'play', 1: 'pause', 2: 'stop', 3: 'record', 4: 'fast-forward', 5: 'rewind', 6: 'next',
           7: 'previous', 8: 'channel-up', 9: 'channel-down'}
STATUS = {'closed': 0, 'changing': 1, 'stopped': 2, 'playing': 3, 'paused': 4}
MEDIA_TYPE_VIDEO = 2

BOOL = ctypes.c_bool  # WinRT boolean: one byte


def button_name(args_pointer):
    """The pressed button of a ButtonPressedEventArgs (borrowed pointer)."""
    args = ComPtr(args_pointer)
    value = ctypes.c_int()
    args.call(BUTTON_ARGS['get_Button'], (ctypes.POINTER(ctypes.c_int),), ctypes.byref(value), what='get_Button')
    return BUTTONS.get(value.value, str(value.value))


class MediaControls(QObject):
    """The window's media session. ``buttonPressed(name)`` arrives on the GUI
    thread ('play', 'pause', 'next', 'previous'); Windows calls the delegate on
    a worker thread and the queued signal carries it over."""
    buttonPressed = Signal(str)

    def __init__(self, hwnd, parent=None):
        super().__init__(parent)
        self.controls = ComPtr(None)
        self.handler = None
        self.token = None
        co_initialize()
        out = ctypes.c_void_p()
        with activation_factory(CLASS, IID_INTEROP) as interop:
            interop.call(INTEROP['GetForWindow'], (wintypes.HWND, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)),
                         hwnd, ctypes.byref(GUID.of(IID_CONTROLS)), ctypes.byref(out), what='GetForWindow')
        self.controls = ComPtr(out)
        try:
            self.handler = ComObject([IID_BUTTON_HANDLER],
                                     [(HRESULT, (ctypes.c_void_p, ctypes.c_void_p), self._invoke)])
            token = ctypes.c_int64()
            self.controls.call(CONTROLS['add_ButtonPressed'], (ctypes.c_void_p, ctypes.POINTER(ctypes.c_int64)),
                               self.handler.pointer, ctypes.byref(token), what='add_ButtonPressed')
            self.token = token.value
            for name in ('put_IsPlayEnabled', 'put_IsPauseEnabled'):
                self._flag(name, True)
            self._flag('put_IsStopEnabled', False)
        except Exception:
            self.close()
            raise

    def _invoke(self, sender, args):
        self.buttonPressed.emit(button_name(args))

    def _flag(self, name, value):
        self.controls.call(CONTROLS[name], (BOOL,), bool(value), what=name)

    def set_enabled(self, enabled):
        """Off removes the session from the media flyout (nothing open)."""
        self._flag('put_IsEnabled', enabled)

    def set_buttons(self, previous, next_):
        self._flag('put_IsPreviousEnabled', previous)
        self._flag('put_IsNextEnabled', next_)

    def set_status(self, status):
        self.controls.call(CONTROLS['put_PlaybackStatus'], (ctypes.c_int,), STATUS[status], what='put_PlaybackStatus')

    def set_title(self, title, subtitle=''):
        out = ctypes.c_void_p()
        self.controls.call(CONTROLS['get_DisplayUpdater'], (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(out),
                           what='get_DisplayUpdater')
        with ComPtr(out) as updater:
            updater.call(DISPLAY_UPDATER['put_Type'], (ctypes.c_int,), MEDIA_TYPE_VIDEO, what='put_Type')
            video = ctypes.c_void_p()
            updater.call(DISPLAY_UPDATER['get_VideoProperties'], (ctypes.POINTER(ctypes.c_void_p),),
                         ctypes.byref(video), what='get_VideoProperties')
            with ComPtr(video) as properties, HString(title) as text, HString(subtitle) as sub:
                properties.call(VIDEO_PROPERTIES['put_Title'], (ctypes.c_void_p,), text.handle, what='put_Title')
                properties.call(VIDEO_PROPERTIES['put_Subtitle'], (ctypes.c_void_p,), sub.handle,
                                what='put_Subtitle')
            updater.call(DISPLAY_UPDATER['Update'], (), what='Update')

    def close(self):
        """Leave the media flyout and release everything (idempotent)."""
        if self.controls:
            for step in (lambda: self.set_enabled(False),
                         lambda: self.token is not None and self.controls.call(
                             CONTROLS['remove_ButtonPressed'], (ctypes.c_int64,), self.token,
                             what='remove_ButtonPressed')):
                try:
                    step()
                except OSError as exc:
                    log.warning('media controls: %s', exc)
            self.token = None
            self.controls.release()
        if self.handler is not None:
            self.handler.release()
            self.handler = None
