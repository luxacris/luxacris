# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""The test program's window: shown, so Direct3D presentation runs, but off-screen and never activated."""
import ctypes as C
from ctypes import wintypes as W


class OffscreenWindow:
    """Shown (so D3D presentation runs) but placed at -10000,-10000 without
    activation: WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, SW_SHOWNOACTIVATE."""
    def __init__(self,width=3840,height=2160):
        self.user=C.windll.user32
        try:self.user.SetProcessDpiAwarenessContext(C.c_void_p(-4))
        except AttributeError:pass
        self.user.CreateWindowExW.restype=W.HWND
        self.user.CreateWindowExW.argtypes=[W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p]
        self.user.DestroyWindow.argtypes=[W.HWND]
        self.user.ShowWindow.argtypes=[W.HWND,C.c_int]
        self.hwnd=self.user.CreateWindowExW(0x08000080,'Static','LuxAcris offscreen GPU fixture',0x80000000,-10000,-10000,width,height,None,None,None,None)
        if not self.hwnd:raise C.WinError()
        self.user.ShowWindow(self.hwnd,4)
    def pump(self):
        msg=W.MSG()
        while self.user.PeekMessageW(C.byref(msg),None,0,0,1):
            self.user.TranslateMessage(C.byref(msg));self.user.DispatchMessageW(C.byref(msg))
    def close(self):
        if self.hwnd:self.user.DestroyWindow(self.hwnd);self.hwnd=None
    def __enter__(self):return self
    def __exit__(self,*exc):self.close()
