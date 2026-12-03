# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Deband's ReShade add-on (games/reshade): the generated shaders, the C# core's geometry and
format table against luxacris.game_deband, the version resource and the package's text.

Routine: no GPU (d3dcompiler_47, csc and ilasm are part of Windows)."""
import ctypes
import hashlib
import re
import struct
import subprocess
import sys
from ctypes import wintypes as W
from pathlib import Path

import pytest


from luxacris import game_deband as G
from luxacris.shader_write import SPDX_TAG

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'games' / 'reshade'
sys.path.insert(0, str(ROOT / 'scripts'))
import build_reshade_addon as B  # noqa: E402

LICENCE = 'GPL-3.0-only'
# addon.cs holds structures written out from ReShade's add-on headers (Copyright (C) 2021 Patrick Mours;
# reshade_overlay.hpp also Copyright (C) 2014-2026 Omar Cornut).
CORE_LICENCE = 'GPL-3.0-only AND (BSD-3-Clause OR MIT)'
NO_WIN = 0x08000000


@pytest.fixture(scope='module')
def variants():
    return G.variants()


def test_every_shipped_variant_is_there(variants):
    keys = set(variants)
    assert 'pre' in keys
    for signal in G.SIGNALS:
        for preset in G.PRESETS:
            assert {f'{signal}-{preset}-{k}' for k in range(4)} <= keys
            assert f'{signal}-{preset}-unorm' in keys
    assert {k for k in keys if k.endswith('-scrgb')} == {f'pq-{p}-scrgb' for p in G.PRESETS}
    assert len(keys) == 1 + len(G.SIGNALS) * len(G.PRESETS) * 5 + len(G.PRESETS)


def test_shader_text_has_no_comments_and_only_neutral_names(variants):
    keep = G._KEEP
    for key, p in variants.items():
        assert '//' not in p.hlsl and '/*' not in p.hlsl, key
        for tok in re.findall(r'(?<![\w.])[A-Za-z_]\w*', p.hlsl):
            assert tok in keep or re.fullmatch(r'k\d+', tok) or tok in G.CONSTANTS or re.fullmatch(r'[TU]\d', tok) \
                or tok in ('B0', 'IMG'), (key, tok)


def test_the_passes_read_every_size_from_the_constant_buffer():
    """One set of shaders serves every swapchain size: the passes hold no picture's size. Every size the core
    writes to the constant buffer for them is read by a pass, at its place in the buffer (its members are
    neutral tokens, in CONSTANTS' order); one, HP, is the core's alone, for its dispatch counts."""
    sizes = {name for name in G.CONSTANTS if re.fullmatch(r'I[WH]|[WH]P|NC|(?:GW|GH|OF)\d', name)}
    assert len(sizes) == 5 + 3 * len(G.LEVELS)
    for store in ('unorm', 'scrgb'):
        read = set()
        for p in G.passes('pq', 'quality', store):
            members = re.match(r'cbuffer \w+ : register\(b0\) \{ int ([^;]+); \};', p.hlsl)
            tokens, body = members[1].split(', '), p.hlsl[members.end():]
            assert len(tokens) == len(G.CONSTANTS)
            read |= {name for name, token in zip(G.CONSTANTS, tokens) if re.search(rf'\b{token}\b', body)}
        assert sizes - read == {'HP'}, (store, sorted(sizes - read))


def test_the_passes_are_pinned():
    """Every variant's HLSL (signal, preset, store, 16-bit float input) in one digest: a change of the passes'
    text shows here, before a GPU compiles it. They hold no size, so the digest stands for every swapchain."""
    digest, count = hashlib.sha256(), 0
    for signal in sorted(G.SIGNALS):
        for preset in sorted(G.PRESETS):
            for store in sorted(G.STORES):
                for f16in in (False, True):
                    for p in G.passes(signal, preset, store, f16in):
                        digest.update(p.hlsl.encode())
                        count += 1
    assert (count, digest.hexdigest()[:16]) == (160, '5aea2f99be78c3bb')


def test_compiled_bytecode_is_stripped(variants):
    for key in ('pre', 'sdr-quality-unorm', 'pq-compressed-scrgb'):
        code = G.compile_cs(variants[key].hlsl)
        assert code[:4] == b'DXBC'
        chunks = struct.unpack_from('<I', code, 28)[0]
        names = {code[o:o + 4] for o in struct.unpack_from(f'<{chunks}I', code, 32)}
        assert not names & {b'RDEF', b'STAT', b'SDBG', b'SPDB', b'ILDB', b'PRIV'}, (key, names)
        assert b'SHEX' in names


TEST_MAIN = r'''
using System;
using LuxAcris.GameDeband;
static class T {
  static void Main(string[] a) {
    int[] c = new int[32], gx = new int[5], gy = new int[5];
    foreach (string s in a[0].Split(';')) {
      string[] v = s.Split(',');
      int w = int.Parse(v[0]), h = int.Parse(v[1]), lv = int.Parse(v[2]), di = int.Parse(v[3]), fr = int.Parse(v[4]);
      Geometry.Layout(w, h, lv, di, fr, c, gx, gy);
      int s1, s2; Geometry.Buffers(w, h, out s1, out s2);
      Console.WriteLine("L " + string.Join(",", c) + " " + string.Join(",", gx) + " " + string.Join(",", gy) + " " + s1 + "," + s2);
    }
    foreach (string s in a[1].Split(';')) {
      string[] v = s.Split(',');
      Mode m = Mode.For(uint.Parse(v[0]), uint.Parse(v[1]), uint.Parse(v[2]));
      Console.WriteLine("M " + (m.Signal ?? "-") + " " + (m.Store ?? "-") + " " + m.Levels + " " + (m.Off ?? "on")
                        + " | " + (m.NoDither ?? "-"));
    }
    foreach (string s in a[2].Split(';'))
      Console.WriteLine("A " + s + " " + Addon.ApiName(Convert.ToUInt32(s, 16)));

    // An internal error, then the window's swapchain goes and comes back (a resize), a window the
    // overlay asks about first, and a new load of the add-on.
    IntPtr w1 = (IntPtr)1, w2 = (IntPtr)2, sc1 = (IntPtr)11, sc2 = (IntPtr)12;
    int[] frames = { 0 };
    Addon.FrameFn ok = (q, sc) => { frames[0]++; }, bad = (q, sc) => { throw new InvalidOperationException("test"); };
    Addon.Init(IntPtr.Zero, IntPtr.Zero);
    Addon.Present(IntPtr.Zero, sc1, w1, ok);
    Console.WriteLine("F first " + Addon.ShownFor(w1, false).Status);
    Addon.Present(IntPtr.Zero, sc1, w1, bad);
    Console.WriteLine("F error " + Addon.ShownFor(w1, false).Status);
    Addon.Present(IntPtr.Zero, sc1, w1, ok);
    Addon.Forget(sc1, w1);
    Addon.Present(IntPtr.Zero, sc2, w1, ok);
    Console.WriteLine("F resized " + Addon.ShownFor(w1, false).Status);
    Console.WriteLine("C after the error " + frames[0]);
    Console.WriteLine("F other " + Addon.ShownFor(w2, false).Status);
    IntPtr fake = Fakes.Reshade.Load(a[4]);
    Addon.ImGuiTable = Fakes.Reshade.Table(fake);
    Console.WriteLine("O failed");
    Addon.Overlay(Addon.ShownFor(w2, false));
    Addon.Init(IntPtr.Zero, IntPtr.Zero);
    Addon.Present(IntPtr.Zero, sc2, w1, ok);
    Console.WriteLine("F reloaded " + Addon.ShownFor(w1, false).Status);
    Console.WriteLine("C after a new load " + frames[0]);

    // The overlay on an scRGB output and on an 8-bit one.
    Addon.Shown o = new Addon.Shown();
    o.Status = "On: 2560 x 1440, scRGB HDR, Detail-preserving.";
    o.NoDither = Mode.For(10, 2, 1).NoDither;
    Console.WriteLine("O scrgb");
    Addon.Overlay(o);
    o = new Addon.Shown();
    o.Status = "On: 2560 x 1440, 8-bit SDR, Detail-preserving.";
    o.NoDither = Mode.For(28, 1, 1).NoDither;
    Console.WriteLine("O sdr");
    Addon.Overlay(o);
    Console.WriteLine("O end");
    BindingsCheck.Run(a[3], a[5]);
  }
}
'''
FAKES = ROOT / 'tests' / 'reshade_fakes'
APIS = {0x9000: 'Direct3D 9', 0xa000: 'Direct3D 10', 0x10000: 'OpenGL', 0x20000: 'Vulkan', 0x1000: 'another graphics API'}
# A compute shader for the Direct3D 11 bindings check (BindingsCheck in tests/reshade_fakes).
PLAIN_CS = 'RWTexture2D<float4> U0 : register(u0);\n[numthreads(8, 8, 1)]\n' \
    'void main(uint3 i : SV_DispatchThreadID) { U0[i.xy] = 0; }\n'
# One with an interface, for a class instance (D3D11 dynamic linkage).
LINKED_CS = 'interface I { float4 F(); };\nclass A : I { float4 v; float4 F() { return v; } };\n' \
    'class B : I { float4 v; float4 F() { return v * 2; } };\nI g;\ncbuffer C : register(b0) { A a; B b; };\n' \
    'RWTexture2D<float4> U0 : register(u0);\n[numthreads(8, 8, 1)]\n' \
    'void main(uint3 i : SV_DispatchThreadID) { U0[i.xy] = g.F(); }\n'


def compile_unstripped(hlsl):
    """HLSL -> DXBC with its reflection kept (a class linkage needs the class names)."""
    vp = ctypes.c_void_p
    dll = ctypes.WinDLL('d3dcompiler_47.dll')
    dll.D3DCompile.restype = ctypes.c_long
    dll.D3DCompile.argtypes = [vp, ctypes.c_size_t, ctypes.c_char_p, vp, vp, ctypes.c_char_p, ctypes.c_char_p,
                               ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(vp), ctypes.POINTER(vp)]
    data, code, err = hlsl.encode(), vp(), vp()
    hr = dll.D3DCompile(data, len(data), b'k', None, None, b'main', b'cs_5_0', 0, 0, ctypes.byref(code),
                        ctypes.byref(err))
    assert hr >= 0 and code.value, hex(hr & 0xFFFFFFFF)
    vt = ctypes.cast(ctypes.cast(code, ctypes.POINTER(vp)).contents, ctypes.POINTER(vp))
    pointer = ctypes.WINFUNCTYPE(vp, vp)(vt[3])(code)
    size = ctypes.WINFUNCTYPE(ctypes.c_size_t, vp)(vt[4])(code)
    out = ctypes.string_at(pointer, size)
    ctypes.WINFUNCTYPE(ctypes.c_ulong, vp)(vt[2])(code)
    return out
SIZES = [(64, 64, 255, 1, 0), (1920, 1080, 255, 1, 5), (2560, 1440, 1023, 0, 300), (3840, 2160, 1023, 1, 129),
         (1366, 768, 255, 0, 7), (3440, 1440, 255, 1, 1), (7680, 4320, 1023, 1, 2)]
GAMMA = 'Off: the game presents BT.2020 with a 2.2 gamma (or HLG), which is not supported.'
SPACE = 'Off: the game presents a colour space that is not supported (ReShade colour space {}).'
MODES = {  # (DXGI format, ReShade colour space, samples): (signal, store, levels, 'on' or the off reason)
    (28, 1, 1): ('sdr', 'unorm', 255, 'on'), (87, 1, 1): ('sdr', 'unorm', 255, 'on'),
    (87, 0, 1): (None, None, 0, SPACE.format(0)), (28, 2, 1): (None, None, 0, SPACE.format(2)),
    (28, 4, 1): (None, None, 0, GAMMA),
    (24, 1, 1): ('sdr', 'unorm', 1023, 'on'), (24, 3, 1): ('pq', 'unorm', 1023, 'on'),
    (24, 4, 1): (None, None, 0, GAMMA), (24, 0, 1): (None, None, 0, SPACE.format(0)),
    (10, 2, 1): ('pq', 'scrgb', 0, 'on'), (10, 1, 1): ('pq', 'scrgb', 0, 'on'),
    (10, 0, 1): (None, None, 0, SPACE.format(0)), (10, 4, 1): (None, None, 0, GAMMA),
    (29, 1, 1): (None, None, 0, 'Off: the game presents an sRGB-typed picture, which is not supported yet.'),
    (26, 2, 1): (None, None, 0, 'Off: the game presents an R11G11B10 float picture, which is not supported.'),
    (28, 1, 4): (None, None, 0, 'Off: the game presents a multisampled picture.'),
    (2, 2, 1): (None, None, 0, 'Off: the game presents a picture format that is not supported (DXGI format 2).')}


def fake_reshade(folder, without=None):
    """tests/reshade_fakes/fake_reshade.il built: ReShade's exports and Dear ImGui entries, printing;
    without: an export to leave out (renamed, so that the others keep their places)."""
    out = folder / 'fake-reshade.dll'
    source = FAKES / 'fake_reshade.il'
    if without:
        text = source.read_text(encoding='utf-8')
        assert text.count(f' as {without}\n') == 1, without
        source = folder / 'fake_reshade.il'
        source.write_text(text.replace(f' as {without}\n', ' as NotThere\n'), encoding='utf-8')
    B.run([B.tool('ilasm.exe'), '/nologo', '/quiet', '/dll', '/x64', '/pe64', f'/output={out}', str(source)],
          folder)
    return out


@pytest.fixture(scope='module')
def selftest(tmp_path_factory):
    d = tmp_path_factory.mktemp('addon_selftest')
    (d / 't.cs').write_text(TEST_MAIN, encoding='utf-8')
    exe = d / 't.exe'
    fake = fake_reshade(d)
    r = subprocess.run([B.tool('csc.exe'), '/nologo', '/unsafe', '/platform:x64', f'/out:{exe}',
                        str(SRC / 'addon.cs'), str(d / 't.cs'), str(FAKES / 'fakes.cs'), str(FAKES / 'bindings_check.cs')],
                       capture_output=True, text=True, creationflags=NO_WIN)
    assert r.returncode == 0, r.stdout + r.stderr
    (d / 'plain.dxbc').write_bytes(G.compile_cs(PLAIN_CS))
    (d / 'linked.dxbc').write_bytes(compile_unstripped(LINKED_CS))
    sizes = ';'.join(','.join(map(str, s)) for s in SIZES)
    modes = ';'.join(','.join(map(str, m)) for m in MODES)
    apis = ';'.join(f'{a:x}' for a in APIS)
    r = subprocess.run([str(exe), sizes, modes, apis, str(d / 'plain.dxbc'), str(fake),
                        str(d / 'linked.dxbc')], capture_output=True, text=True,
                       creationflags=NO_WIN)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


def test_core_geometry_matches_the_generator(selftest):
    lines = [x for x in selftest if x.startswith('L ')]
    assert len(lines) == len(SIZES)
    for (w, h, lv, di, fr), line in zip(SIZES, lines):
        consts, dispatch = G.layout(w, h, lv, di, fr)
        s1, s2 = G.buffer_sizes(w, h)
        want = 'L ' + ','.join(map(str, consts)) + ' ' + ','.join(str(x) for x, _ in dispatch) + ' ' + \
            ','.join(str(y) for _, y in dispatch) + f' {s1},{s2}'
        assert line == want, (w, h)


def test_core_format_table(selftest):
    lines = [x for x in selftest if x.startswith('M ')]
    assert len(lines) == len(MODES)
    for (key, (signal, store, levels, on)), line in zip(MODES.items(), lines):
        # "Dither the output" has no effect on scRGB output, and says so
        no_dither = NO_DITHER if store == 'scrgb' else '-'
        assert line == f'M {signal or "-"} {store or "-"} {levels} {on} | {no_dither}', key


NO_DITHER = 'Dithering does not apply to scRGB output.'
FAILURE = "Off: an internal error stopped Deband (see ReShade's log)."
WAITING = 'Waiting for the first frame.'


def test_core_names_every_graphics_api_it_is_off_for(selftest):
    got = dict(x.split(' ', 2)[1:] for x in selftest if x.startswith('A '))
    assert got == {f'{a:x}': name for a, name in APIS.items()}


def test_core_keeps_an_internal_error_visible_until_it_loads_again(selftest):
    """After an internal error the overlay says so for the rest of the session: after a resize
    (the swapchain goes and a new one presents) and for a window it had not seen; a new load of
    the add-on starts afresh."""
    got = dict(x.split(' ', 2)[1:] for x in selftest if x.startswith('F '))
    assert got == {'first': WAITING, 'error': FAILURE, 'resized': FAILURE, 'other': FAILURE, 'reloaded': WAITING}
    # no frame runs after the error (two presents), and frames run again after a new load
    assert [x for x in selftest if x.startswith('C ')] == ['C after the error 1', 'C after a new load 2']


def overlay(selftest, name):
    start = selftest.index(f'O {name}') + 1
    end = next(i for i in range(start, len(selftest)) if selftest[i].startswith('O '))
    return [x.strip() for x in selftest[start:end]]


def test_overlay_after_an_internal_error_shows_it(selftest):
    assert f'text {FAILURE}' in overlay(selftest, 'failed')


def test_overlay_shows_dither_off_and_disabled_where_it_has_no_effect(selftest):
    head = ['checkbox Deband 1', 'begin disabled 0', 'radio Detail-preserving 1', 'radio Compressed video 0']
    assert overlay(selftest, 'scrgb')[:9] == head + [
        'begin disabled 1', 'checkbox Dither the output 0', 'end disabled', f'dim {NO_DITHER}', 'end disabled']
    assert overlay(selftest, 'sdr')[:6] == head + ['checkbox Dither the output 1', 'end disabled']


def test_core_restores_the_direct3d11_bindings_its_work_changes(selftest):
    """On a WARP device: the game's compute views and UAVs in Deband's slots 0-2 (bound or empty),
    its compute constant buffer 0 and compute shader are back after Deband's commands, and the
    slots above are untouched; a compute shader's class instance comes back with it. (That ReShade 6.8.0 unbinds nothing else: test_reshade_addon_gpu.py.)"""
    lines = [x for x in selftest if x.startswith('B ')]
    assert len(lines) == 4 + 4 + 2 + 2, lines
    assert all(x.endswith(' kept') for x in lines), [x for x in lines if x.endswith(' lost')]


def test_core_sources_carry_the_licence_and_reshade_notice():
    for f in (SRC / 'addon.cs', SRC / 'entry.il', ROOT / 'scripts' / 'build_reshade_addon.py',
              ROOT / 'scripts' / 'reshade_harness' / 'hooked.py'):
        head = f.read_text(encoding='utf-8').splitlines()[:3]
        want = CORE_LICENCE if f.name == 'addon.cs' else LICENCE
        assert head[0].endswith(f'{SPDX_TAG} {want}') and head[1].endswith('Copyright 2026 The Lux Acris authors'), f
    tag = '// SPDX-' + 'FileCopyrightText: '
    assert (SRC / 'addon.cs').read_text(encoding='utf-8').splitlines()[2:4] == [
        tag + '2021 Patrick Mours', tag + '2014-2026 Omar Cornut']
    notice = (SRC / 'ReShade-LICENSE.txt').read_text(encoding='utf-8')
    assert notice.startswith('Copyright 2014 Patrick Mours.') and 'Redistributions in binary form' in notice


def test_user_visible_text_follows_the_name_rules():
    cs = (SRC / 'addon.cs').read_text(encoding='utf-8')
    # every status (any literal that starts "On" or "Off", wherever it is built), the overlay's text
    shown = re.findall(r'(?:SetStatus|Text|Wrapped\(\w+,)\s*\(?\s*"([^"]*)"', cs) + \
        re.findall(r'"((?:On|Off)\b[^"]*)"', cs) + re.findall(r'PresetLabels = \{([^}]*)\}', cs)
    assert any('could not create its shader pipelines' in t for t in shown)
    assert any('2.2 gamma' in t for t in shown)
    assert shown
    for text in shown:
        assert 'Lux Acris' not in text, text          # bare plugin name in statuses and labels
    assert B.NAME == 'Deband' and B.AUTHOR == 'Lux Acris'


def _version_strings(path):
    v = ctypes.WinDLL('version')
    n = v.GetFileVersionInfoSizeW(str(path), None)
    assert n
    buf = ctypes.create_string_buffer(n)
    assert v.GetFileVersionInfoW(str(path), 0, n, buf)
    out = {}
    for key in ('ProductName', 'CompanyName', 'FileDescription', 'FileVersion'):
        p, ln = ctypes.c_void_p(), W.UINT()
        if v.VerQueryValueW(buf, '\\StringFileInfo\\040904B0\\' + key, ctypes.byref(p), ctypes.byref(ln)):
            out[key] = ctypes.wstring_at(p, ln.value - 1)
    return out


def test_entry_module_has_its_exports_and_version(tmp_path):
    res = tmp_path / 'v.res'
    res.write_bytes(B.version_resource(G.VERSION, {'CompanyName': B.AUTHOR, 'FileDescription': B.DESCRIPTION,
                                                    'FileVersion': G.VERSION, 'ProductName': B.NAME}))
    out = tmp_path / B.ADDON
    B.run([B.tool('ilasm.exe'), '/nologo', '/quiet', '/dll', '/x64', '/pe64', f'/output={out}', f'/resource={res}',
           str(SRC / 'entry.il')], tmp_path)
    assert _version_strings(out) == {'ProductName': 'Deband', 'CompanyName': 'Lux Acris',
                                     'FileDescription': B.DESCRIPTION, 'FileVersion': G.VERSION}
    data = out.read_bytes()
    assert b'AddonInit' in data and b'AddonUninit' in data and B.CORE.encode('utf-16le') in data


# What ReShade does with an add-on, in a process of its own without .NET loaded first (as a game):
# load the fake ReShade and the add-on module, AddonInit, draw the overlay once, AddonUninit.
HOST = r'''
import ctypes, sys
from ctypes import c_void_p as vp
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.LoadLibraryW.restype = vp
fake, addon = (k.LoadLibraryW(p) for p in sys.argv[1:3])
assert fake and addon, ctypes.get_last_error()
F, A = ctypes.CDLL(sys.argv[1]), ctypes.CDLL(sys.argv[2])
A.AddonInit.argtypes = A.AddonUninit.argtypes = [vp, vp]
print('init', A.AddonInit(addon, fake), flush=True)
F.FakeOverlay.restype = F.FakeHwnd.restype = vp
overlay = F.FakeOverlay()
if overlay:
    hwnd = ctypes.cast(F.FakeHwnd, vp).value
    vt = (vp * 8)(*[hwnd] * 8)
    runtime = vp(ctypes.addressof(vt))
    print('draw', flush=True)
    ctypes.CFUNCTYPE(None, vp)(overlay)(ctypes.addressof(runtime))
A.AddonUninit(addon, fake)
print('done', flush=True)
'''
LOAD_OFF = ("Off: Deband could not load luxacris-deband.dll, which goes in the same folder as "
            "luxacris-deband.addon64 (see ReShade's log).")


@pytest.fixture(scope='module')
def addon_build(tmp_path_factory):
    d = tmp_path_factory.mktemp('addon_entry')
    dist, _ = B.build(d / 'build', ROOT / '.cache' / 'reshade_addon', package=False, keys=('pre',))
    return d, dist, fake_reshade(d)


def run_host(folder, fake):
    r = subprocess.run([sys.executable, '-c', HOST, str(fake), str(folder / B.ADDON)], capture_output=True,
                       text=True, timeout=60, creationflags=NO_WIN)
    assert r.returncode == 0, r.stdout + r.stderr
    return [x.strip() for x in r.stdout.splitlines()]


def test_addon_loads_from_a_downloaded_package(addon_build):
    """Both files carry the Internet-zone mark Explorer copies from a downloaded zip: the core still
    loads (.NET Framework 4 refuses LoadFrom on such a file), registers, draws its overlay and unloads."""
    import shutil
    d, dist, fake = addon_build
    folder = d / 'downloaded'
    folder.mkdir()
    for name in (B.ADDON, B.CORE):
        shutil.copy2(dist / name, folder / name)
        Path(f'{folder / name}:Zone.Identifier').write_text('[ZoneTransfer]\r\nZoneId=3\r\n', encoding='ascii')
    assert 'ZoneId=3' in Path(f'{folder / B.CORE}:Zone.Identifier').read_text(encoding='ascii')
    out = run_host(folder, fake)
    assert out[0] == 'register 20' and 'init 1' in out, out
    assert f'log 3 Deband {G.VERSION} loaded: 1 shaders.' in out, out
    assert [x for x in out if x.startswith('event ')] == ['event 74', 'event 8', 'event 1',
                                                          'event off 1', 'event off 8', 'event off 74'], out
    drawn = out[out.index('draw') + 1:]
    assert 'checkbox Deband 1' in drawn and f'text {WAITING}' in drawn, out
    assert 'overlay off, the one registered: True' in out and out[-2:] == ['unregister', 'done'], out


def test_addon_without_its_core_is_listed_off_with_the_reason(addon_build):
    """Only the module ReShade loads, without luxacris-deband.dll: Deband is still registered, the
    error goes to ReShade's log, and its overlay says it is off and why."""
    import shutil
    d, dist, fake = addon_build
    folder = d / 'alone'
    folder.mkdir()
    shutil.copy2(dist / B.ADDON, folder / B.ADDON)
    out = run_host(folder, fake)
    assert out[0] == 'register 20', out
    assert out[1].startswith('log 1 Could not load luxacris-deband.dll, which goes in the same folder as '
                             'luxacris-deband.addon64: FileNotFoundException: Could not load file or assembly'), out
    assert 'init 1' in out and 'overlay' in out, out
    assert out[out.index('draw') + 1] == f'text {LOAD_OFF}', out
    assert out[-3:] == ['overlay off, the one registered: True', 'unregister', 'done'], out


def test_addon_whose_start_fails_is_off_with_the_internal_error(addon_build):
    """A ReShade without one of the exports the core needs: the start's own error is caught, logged,
    and the overlay shows the internal-error text once."""
    d, dist, _ = addon_build
    folder = d / 'no-events'
    folder.mkdir()
    fake = fake_reshade(folder, without='ReShadeRegisterEventForAddon')
    import shutil
    for name in (B.ADDON, B.CORE):
        shutil.copy2(dist / name, folder / name)
    out = run_host(folder, fake)
    assert 'init 1' in out, out
    assert ('log 1 System.InvalidOperationException: ReShade does not export ReShadeRegisterEventForAddon.'
            in out), out
    drawn = out[out.index('draw') + 1:]
    assert [x for x in drawn if x.startswith('text ')] == [f'text {FAILURE}'], out


def assert_stripped(code, key):
    """DXBC with only the chunks a driver needs: no reflection, statistics, debug or private data."""
    assert code[:4] == b'DXBC', key
    chunks = struct.unpack_from('<I', code, 28)[0]
    names = {code[o:o + 4] for o in struct.unpack_from(f'<{chunks}I', code, 32)}
    assert not names & {b'RDEF', b'STAT', b'SDBG', b'SPDB', b'ILDB', b'PRIV'}, (key, names)
    assert b'SHEX' in names, key


def test_package_build_has_its_manifest_and_stripped_bytecode(tmp_path):
    """A CPU build (csc, ilasm, d3dcompiler_47) of the package with two shaders: manifest.json in the
    folder and the zip, naming every other file's sha256; the bytecode embedded in the core stripped."""
    import json
    import zipfile
    keys = ('pre', 'sdr-quality-unorm')
    dist, manifest = B.build(tmp_path / 'build', ROOT / '.cache' / 'reshade_addon', package=True, keys=keys)
    assert manifest['shaders'] == len(keys) and manifest['zip'] == f'{dist.name}.zip'
    on_disk = json.loads((dist / 'manifest.json').read_text(encoding='utf-8'))
    assert on_disk == manifest
    names = {p.name for p in dist.iterdir()}
    assert names == {B.ADDON, B.CORE, 'INSTALL.txt', 'LICENSE-GPL-3.0.txt', 'LICENSE-Apache-2.0.txt', 'NOTICE.txt',
                     'ReShade-LICENSE.txt', 'manifest.json'}
    # the core embeds Dither's blue-noise texture (Apache-2.0): its licence text and NOTICE ship unchanged
    assert (dist / 'LICENSE-Apache-2.0.txt').read_bytes() == (ROOT / 'LICENSES' / 'Apache-2.0.txt').read_bytes()
    assert (dist / 'NOTICE.txt').read_bytes() == (ROOT / 'NOTICE').read_bytes()
    assert (dist / 'LICENSE-GPL-3.0.txt').read_bytes() == (ROOT / 'LICENSE').read_bytes()
    assert manifest['licence'] == 'GPL-3.0-only AND Apache-2.0 AND (BSD-3-Clause OR MIT)'
    import hashlib
    assert manifest['files'] == {n: hashlib.sha256((dist / n).read_bytes()).hexdigest()
                                 for n in sorted(names - {'manifest.json'})}
    with zipfile.ZipFile(tmp_path / 'build' / manifest['zip']) as z:
        assert {n.split('/', 1)[1] for n in z.namelist()} == names
        assert json.loads(z.read(f'{dist.name}/manifest.json')) == manifest
    embedded = sorted((tmp_path / 'build' / 'work' / 's').glob('*.bin'))
    assert {p.stem for p in embedded} == set(keys) | {'noise'}
    for p in embedded:
        if p.stem != 'noise':
            assert_stripped(p.read_bytes(), p.stem)
        assert p.read_bytes() in (dist / B.CORE).read_bytes(), p.stem


def test_install_notes_template():
    text = B.install_notes(G.VERSION, 'abc123')
    assert f'Deband for ReShade {G.VERSION} (build abc123)' in text
    assert '{' not in text
    for must in ('luxacris-deband.addon64', 'luxacris-deband.dll', 'full add-on support', 'Single-player',
                 'Detail-preserving', 'Compressed video', '[DEBAND]', 'ReShade-LICENSE.txt',
                 'Apache-2.0 (LICENSE-Apache-2.0.txt, NOTICE.txt)', *B.PACKAGE_TEXTS):
        assert must in text, must
