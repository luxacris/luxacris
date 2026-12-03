# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The GPU API: Vulkan by default, Direct3D 11 only when Vulkan cannot start, and
then said with its reason (off means off: no silent substitution)."""
import pytest

from test_local_player import media  # noqa: F401  (fixture)

from luxacris import gpu_api
from luxacris.gpu_api import Request


@pytest.fixture(autouse=True)
def windows(monkeypatch):
    monkeypatch.setattr('os.name', 'nt')


def test_default_is_vulkan_with_a_visible_direct3d_fallback():
    wanted = gpu_api.request({})
    assert wanted == Request('vulkan', False) and wanted.fallback
    assert gpu_api.arguments({}) == ['--vo=gpu-next', '--gpu-context=winvk,d3d11', *GUARD,
                                     '--hwdec=vulkan,auto-safe']
    assert gpu_api.request({'LUXACRIS_GPU_API': ''}) == wanted


GUARD = [f'--script={gpu_api.GUARD_SCRIPT}', '--script-opts-append=luxacris_hwdec-off=av1']


@pytest.mark.parametrize('api, expected', [
    ('vulkan', ['--vo=gpu-next', '--gpu-api=vulkan', *GUARD, '--hwdec=vulkan,auto-safe']),
    ('d3d11', ['--vo=gpu-next', '--gpu-api=d3d11', '--hwdec=auto-safe']),
    ('opengl', ['--vo=gpu-next', '--gpu-api=opengl', '--hwdec=auto-safe']),
    ('auto', ['--vo=gpu-next', '--gpu-api=auto', '--hwdec=auto-safe']),
    (' D3D11 ', ['--vo=gpu-next', '--gpu-api=d3d11', '--hwdec=auto-safe']),
])
def test_an_explicit_api_never_falls_back(api, expected):
    assert gpu_api.arguments({'LUXACRIS_GPU_API': api}) == expected
    assert not gpu_api.request({'LUXACRIS_GPU_API': api}).fallback


def test_hwdec_override_and_validation():
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'no'})[-1] == '--hwdec=no'
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'd3d11va-copy'})[-1] == '--hwdec=d3d11va-copy'
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'vulkan-copy,auto-safe'})[-1] == '--hwdec=vulkan-copy,auto-safe'
    for bad in ({'LUXACRIS_GPU_API': 'cuda'}, {'LUXACRIS_HWDEC': '--script=x.lua'}, {'LUXACRIS_HWDEC': 'vulkan,bogus'}):
        with pytest.raises(ValueError):
            gpu_api.arguments(bad)


def test_a_decoder_of_the_other_api_is_asked_for_as_its_copy_and_says_so():
    # Under Vulkan, mpv decodes in software when told d3d11va (670-695% of a core, measured).
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'd3d11va'})[-1] == '--hwdec=d3d11va-copy'
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'd3d11va,auto-safe', 'LUXACRIS_GPU_API': 'vulkan'})[-1] == (
        '--hwdec=d3d11va-copy,auto-safe')
    assert gpu_api.decoder_note({'LUXACRIS_HWDEC': 'd3d11va'}) == 'LUXACRIS_HWDEC d3d11va needs Direct3D 11: d3d11va-copy instead'
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'vulkan', 'LUXACRIS_GPU_API': 'd3d11'})[-1] == '--hwdec=vulkan-copy'
    assert gpu_api.decoder_note({'LUXACRIS_HWDEC': 'vulkan', 'LUXACRIS_GPU_API': 'd3d11'}) == (
        'LUXACRIS_HWDEC vulkan needs Vulkan: vulkan-copy instead')
    # Each API's own decoder, the defaults and an invalid setting: nothing swapped, nothing said
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'd3d11va', 'LUXACRIS_GPU_API': 'd3d11'})[-1] == '--hwdec=d3d11va'
    for environ in ({}, {'LUXACRIS_GPU_API': 'd3d11'}, {'LUXACRIS_HWDEC': 'd3d11va', 'LUXACRIS_GPU_API': 'd3d11'},
                    {'LUXACRIS_HWDEC': 'bogus'}, {'LUXACRIS_HWDEC': 'd3d11va', 'LUXACRIS_GPU_API': 'auto'}):
        assert gpu_api.decoder_note(environ) == ''
    assert gpu_api.renderer_line('winvk', 'd3d11va-copy', note=gpu_api.decoder_note({'LUXACRIS_HWDEC': 'd3d11va'})) == (
        'Renderer: Vulkan · decoder d3d11va-copy (copy-back) · LUXACRIS_HWDEC d3d11va needs Direct3D 11: '
        'd3d11va-copy instead')


def test_contexts_map_to_apis():
    assert gpu_api.context_api('winvk') == 'vulkan' and gpu_api.label('winvk') == 'Vulkan'
    assert gpu_api.context_api('d3d11') == 'd3d11' and gpu_api.label('d3d11') == 'Direct3D 11'
    assert gpu_api.context_api('angle') == 'opengl' and gpu_api.label('win') == 'OpenGL'
    assert gpu_api.context_api(None) is None and gpu_api.label('') == ''


def test_a_fallback_says_why(monkeypatch):
    monkeypatch.setattr(gpu_api, 'probe_vulkan', lambda: ('no Vulkan driver for this GPU', ''))
    default = Request('vulkan', False)
    assert gpu_api.fallback_reason('winvk', default) == ''
    reason = gpu_api.fallback_reason('d3d11', default)
    assert reason == 'Vulkan could not start: no Vulkan driver for this GPU'
    assert gpu_api.renderer_line('d3d11', 'd3d11va', reason) == (
        'Renderer: Direct3D 11 · Vulkan could not start: no Vulkan driver for this GPU · decoder d3d11va (zero-copy)')
    # Explicit choices are what runs; mpv's own pick (auto) is never a fallback.
    assert gpu_api.fallback_reason('d3d11', Request('d3d11', True)) == ''
    assert gpu_api.fallback_reason('d3d11', Request('auto', True)) == ''


def test_a_working_vulkan_still_names_mpvs_failure(monkeypatch):
    monkeypatch.setattr(gpu_api, 'probe_vulkan', lambda: ('', 'Vulkan 1.4.349 · Example GPU'))
    assert gpu_api.vulkan_problem() == ('mpv could not create a Vulkan window context '
                                        '(Vulkan 1.4.349 · Example GPU)')


def test_renderer_line():
    assert gpu_api.renderer_line('', 'vulkan') == ''
    assert gpu_api.renderer_line('winvk', 'vulkan') == 'Renderer: Vulkan · decoder vulkan (zero-copy)'
    assert gpu_api.renderer_line('winvk', 'd3d11va-copy') == 'Renderer: Vulkan · decoder d3d11va-copy (copy-back)'
    assert gpu_api.renderer_line('d3d11', 'no') == 'Renderer: Direct3D 11 · decoder software'
    assert gpu_api.renderer_line('winvk') == 'Renderer: Vulkan'


def test_the_probe_never_raises(monkeypatch):
    monkeypatch.setattr(gpu_api, '_probed', None)

    def broken():
        raise OSError('driver crashed')
    monkeypatch.setattr(gpu_api, '_probe_vulkan', broken)
    assert gpu_api.probe_vulkan() == ('the Vulkan driver failed (OSError)', '')


FALLBACK = 'Renderer: Direct3D 11 · Vulkan could not start: no Vulkan driver for this GPU · decoder d3d11va (zero-copy)'


def gpu_event(window, name, data):
    window._event({'event': 'property-change', 'name': name, 'data': data})


def test_the_local_player_shows_the_api_and_says_when_direct3d_stands_in(tmp_path, monkeypatch, media):
    from test_local_player import load, make_window
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    monkeypatch.setattr(gpu_api, 'probe_vulkan', lambda: ('no Vulkan driver for this GPU', ''))
    _, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    notes = []
    monkeypatch.setattr(window.backend, 'note', notes.append)
    try:
        load(window, fake, files['Ep 1.mkv'])
        assert not any(line.startswith('Renderer:') for line in window.info_lines())   # mpv has no GPU yet
        gpu_event(window, 'current-gpu-context', 'winvk')
        gpu_event(window, 'hwdec-current', 'vulkan')
        assert 'Renderer: Vulkan · decoder vulkan (zero-copy)' in window.info_lines()
        assert window.render_api() == 'vulkan' and window.gpu_fallback == '' and notes == []
        # Vulkan could not start: Direct3D 11 stands in, and every view says so.
        gpu_event(window, 'current-gpu-context', 'd3d11')
        gpu_event(window, 'hwdec-current', 'd3d11va')
        assert window.renderer_line() == FALLBACK and window.stats.toolTip() == FALLBACK
        assert any(line.startswith('Renderer: Direct3D 11 · Vulkan could not start') for line in window.info_lines())
        assert notes == ['Player: rendering with Direct3D 11 · Vulkan could not start: no Vulkan driver for this GPU']
    finally:
        window.close()


def test_an_explicit_direct3d_is_not_called_a_fallback(tmp_path, monkeypatch, media):
    from test_local_player import load, make_window
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    _, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        gpu_event(window, 'current-gpu-context', 'd3d11')
        gpu_event(window, 'hwdec-current', 'd3d11va')
        assert window.gpu_fallback == '' and window.renderer_line() == 'Renderer: Direct3D 11 · decoder d3d11va (zero-copy)'
    finally:
        window.close()


def test_the_browser_players_stats_name_the_api(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    monkeypatch.setattr(gpu_api, 'probe_vulkan', lambda: ('no Vulkan driver for this GPU', ''))
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    monkeypatch.setattr(window.backend, 'note', lambda message: None)
    try:
        window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'vulkan', 'gamma': 'bt.1886'}
        gpu_event(window, 'current-gpu-context', 'winvk')
        assert window.stats.text().startswith('Vulkan · 1920 × 1080')
        gpu_event(window, 'current-gpu-context', 'd3d11')
        assert window.stats.text().startswith('Direct3D 11 · Vulkan could not start: no Vulkan driver for this GPU · 1920')
    finally:
        window.settings_menu.hide()
        window.close()


def test_a_video_vulkan_video_cannot_decode_names_its_codec():
    # mpv's auto-safe never picks Vulkan Video; what comes after it in the list says why.
    missing = gpu_api.vulkan_video_missing
    assert missing('winvk', 'd3d11va-copy', 'vp9', environ={}) == 'Vulkan Video cannot decode vp9 on this GPU'
    assert missing('winvk', 'no', 'hevc', 'yuv422p10', environ={}) == (
        'Vulkan Video cannot decode hevc yuv422p10 on this GPU')
    for args, environ in ((('winvk', 'vulkan', 'h264'), {}), (('winvk', 'vulkan-copy', 'h264'), {}),
                          (('d3d11', 'd3d11va', 'h264'), {}), (('winvk', '', 'h264'), {}),
                          (('winvk', 'no', 'rawvideo'), {}), (('winvk', 'no', 'vp9'), {'LUXACRIS_HWDEC': 'auto-safe'}),
                          (('d3d11', 'd3d11va', 'h264'), {'LUXACRIS_GPU_API': 'd3d11'})):
        assert missing(*args, environ=environ) == '', args
    assert gpu_api.hwdec_option({}) == 'vulkan,auto-safe' and gpu_api.hwdec_option({'LUXACRIS_GPU_API': 'd3d11'}) == 'auto-safe'
    # Codecs Vulkan Video has no decoder for are not blamed on the GPU; cover art says nothing
    assert missing('winvk', 'no', 'mpeg2video', 'yuv420p', environ={}) == 'Vulkan Video has no mpeg2video decoder'
    assert missing('winvk', 'd3d11va-copy', 'vc1', environ={}) == 'Vulkan Video has no vc1 decoder'
    assert missing('winvk', 'no', 'mjpeg', environ={}, image=True) == ''
    assert missing('winvk', 'no', '', environ={}) == ''


def test_vulkan_video_stays_off_for_av1_and_says_why():
    """Tiled AV1 (all of YouTube's) decodes wrong on Vulkan Video, a green
    picture: the guard script takes Vulkan Video out of the list for
    AV1 whenever the list names it, and the renderer line gives the reason."""
    assert gpu_api.GUARD_SCRIPT.is_file()
    text = gpu_api.GUARD_SCRIPT.read_text(encoding='utf-8')
    assert "read_options(options, 'luxacris_hwdec')" in text and "mp.add_hook('on_preloaded'" in text
    assert "'file-local-options/hwdec'" in text
    assert set(gpu_api.VULKAN_VIDEO_OFF) == {'av1'}
    for hwdec in ('vulkan,auto-safe', 'vulkan', 'vulkan-copy', 'd3d11va-copy,vulkan-copy'):
        assert gpu_api.guard_arguments(hwdec) == GUARD, hwdec
    for hwdec in ('auto-safe', 'd3d11va', 'no', '', None):
        assert gpu_api.guard_arguments(hwdec) == [], hwdec
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'vulkan'})[2:] == [*GUARD, '--hwdec=vulkan']
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'auto-safe'})[2:] == ['--hwdec=auto-safe']
    assert gpu_api.arguments({'LUXACRIS_HWDEC': 'vulkan', 'LUXACRIS_GPU_API': 'd3d11'})[2:] == [*GUARD, '--hwdec=vulkan-copy']
    off = gpu_api.VULKAN_VIDEO_OFF['av1']
    missing = gpu_api.vulkan_video_missing
    assert off == 'Vulkan Video is off for AV1: it decodes tiled AV1 wrong (a green picture)'
    assert missing('winvk', 'd3d11va-copy', 'av1', environ={}) == off
    assert missing('winvk', 'no', 'av1', 'yuv420p', environ={'LUXACRIS_HWDEC': 'vulkan'}) == off
    assert missing('winvk', 'd3d11va-copy', 'av1', environ={'LUXACRIS_HWDEC': 'vulkan-copy,auto-safe'}) == off
    # Not asked for Vulkan Video, or not rendering with Vulkan: nothing to say
    assert missing('winvk', 'd3d11va-copy', 'av1', environ={'LUXACRIS_HWDEC': 'auto-safe'}) == ''
    assert missing('d3d11', 'd3d11va', 'av1', environ={}) == ''
    assert gpu_api.renderer_line('winvk', 'd3d11va-copy', note=off) == (
        'Renderer: Vulkan · decoder d3d11va-copy (copy-back) · ' + off)


def test_the_shader_compiler_is_read_as_libplacebo_reads_it(tmp_path):
    """gpu_api.shader_compiler: the file version of Windows' own d3dcompiler_47.dll, which mpv's Direct3D 11
    renderer compiles with (mpv's log: 'D3DCompiler version: <the same four numbers>'): Windows 8.1's 6.3 or
    Windows 10's and 11's 10.0. '' for a file that is missing or carries no version."""
    import os
    import re
    version = gpu_api.shader_compiler()
    if os.name == 'nt':
        assert re.fullmatch(r'\d+\.\d+\.\d+\.\d+', version), version
        major, minor, build, revision = (int(part) for part in version.split('.'))
        assert (major, minor) in ((6, 3), (10, 0)) and build >= 9600 and revision < 65536, version
    assert gpu_api.shader_compiler(tmp_path / 'missing.dll') == ''
    (tmp_path / 'plain.dll').write_bytes(b'MZ' + bytes(62))
    assert gpu_api.shader_compiler(tmp_path / 'plain.dll') == ''


def test_the_shader_compiler_is_windows_own(tmp_path, monkeypatch):
    """gpu_api.compiler_path is the d3dcompiler_47.dll Windows loads from System32, where libplacebo looks first,
    and shader_compiler() reads that file."""
    import ctypes
    import os
    if os.name != 'nt':
        pytest.skip('Windows only')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LoadLibraryExW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32]
    kernel.LoadLibraryExW.restype = ctypes.c_void_p
    kernel.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    kernel.GetModuleFileNameW.restype = ctypes.c_uint32
    kernel.FreeLibrary.argtypes, kernel.FreeLibrary.restype = [ctypes.c_void_p], ctypes.c_int
    module = kernel.LoadLibraryExW(gpu_api.SHADER_COMPILER, None, 0x800)     # LOAD_LIBRARY_SEARCH_SYSTEM32
    assert module, ctypes.get_last_error()
    try:
        name = ctypes.create_unicode_buffer(32768)
        assert kernel.GetModuleFileNameW(module, name, len(name))
    finally:
        kernel.FreeLibrary(module)
    assert os.path.normcase(str(gpu_api.compiler_path())) == os.path.normcase(name.value)
    assert gpu_api.shader_compiler() == gpu_api.shader_compiler(name.value) != ''
    (tmp_path / 'plain.dll').write_bytes(b'MZ' + bytes(62))
    monkeypatch.setattr(gpu_api, 'compiler_path', lambda: tmp_path / 'plain.dll')
    assert gpu_api.shader_compiler() == ''


def test_the_file_version_is_read_not_the_product_version():
    """gpu_api.file_version: libplacebo keys programs by a DLL's file version (dwFileVersionMS and LS), which its
    product version (the next two words) need not equal; no signature or a short structure, no version."""
    words = [0xFEEF04BD, 0x10000, 10 << 16, 26100 << 16 | 9974, 10 << 16, 26100 << 16 | 1, 0x3F, 0, 0x40004, 2, 0,
             0, 0]
    assert gpu_api.file_version(words) == '10.0.26100.9974'
    assert gpu_api.file_version([0] + words[1:]) == ''
    assert gpu_api.file_version(words[:12]) == ''


def test_decoder_swaps_follow_the_api_that_started():
    # Direct3D 11 standing in for Vulkan: an LUXACRIS_HWDEC list is re-sent for it, with a matching note
    assert gpu_api.hwdec_for_context('d3d11', {'LUXACRIS_HWDEC': 'd3d11va'}) == 'd3d11va'
    assert gpu_api.decoder_note({'LUXACRIS_HWDEC': 'd3d11va'}, api='d3d11') == ''
    assert gpu_api.hwdec_for_context('d3d11', {'LUXACRIS_HWDEC': 'vulkan'}) == 'vulkan-copy'
    assert gpu_api.decoder_note({'LUXACRIS_HWDEC': 'vulkan'}, api='d3d11') == 'LUXACRIS_HWDEC vulkan needs Vulkan: vulkan-copy instead'
    # Vulkan as asked, the default list (Vulkan Video fails on Direct3D 11 and auto-safe follows), unknown
    for context, environ in (('winvk', {'LUXACRIS_HWDEC': 'd3d11va'}), ('d3d11', {}), ('', {'LUXACRIS_HWDEC': 'vulkan'}),
                             ('d3d11', {'LUXACRIS_HWDEC': 'bogus'}), ('d3d11', {'LUXACRIS_HWDEC': 'auto-safe'})):
        assert gpu_api.hwdec_for_context(context, environ) == '', (context, environ)


@pytest.mark.parametrize('hwdec,sent,note', [
    ('vulkan', 'vulkan-copy', 'Player: LUXACRIS_HWDEC vulkan needs Vulkan: vulkan-copy instead'),
    ('d3d11va', 'd3d11va', None),
])
def test_on_the_direct3d_fallback_an_hwdec_list_is_resent_for_direct3d(tmp_path, monkeypatch, hwdec, sent, note):
    """LUXACRIS_HWDEC=d3d11va went to mpv as d3d11va-copy for Vulkan; once Direct3D 11 stands
    in it is d3d11va again, with no note. LUXACRIS_HWDEC=vulkan would decode in software
    there: vulkan-copy, said so."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    monkeypatch.setenv('LUXACRIS_HWDEC', hwdec)
    monkeypatch.setattr(gpu_api, 'probe_vulkan', lambda: ('no Vulkan driver for this GPU', ''))
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    sets, notes = [], []
    monkeypatch.setattr(window.backend, 'set', lambda key, value: sets.append((key, value)))
    monkeypatch.setattr(window.backend, 'note', notes.append)
    try:
        gpu_event(window, 'current-gpu-context', 'd3d11')
        assert ('hwdec', sent) in sets
        assert [n for n in notes if 'LUXACRIS_HWDEC' in n] == ([note] if note else [])
        gpu_event(window, 'hwdec-current', sent)
        expected = f'decoder {gpu_api.decoder_text(sent)}' + (f' · {note.removeprefix("Player: ")}' if note else '')
        assert window.renderer_line().endswith(expected)
    finally:
        window.settings_menu.hide()
        window.close()
