# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The test pack for other PCs (luxacris/test_pack.py): its plan, its comparison, the zip, and (in the
integration tier) a quick real run."""
import json
from pathlib import Path
import sys
import zipfile

import pytest

from luxacris import diagnostics, test_pack


def png(path, colour, size=(64, 36)):
    from PySide6.QtGui import QColor, QImage
    image = QImage(*size, QImage.Format.Format_RGB888)
    image.fill(QColor(*colour))
    assert image.save(str(path))
    return path


def test_the_mean_difference_of_two_frames(tmp_path):
    a = test_pack.picture(png(tmp_path / 'a.png', (100, 100, 100)), (16, 9))
    b = test_pack.picture(png(tmp_path / 'b.png', (100, 130, 100)), (16, 9))
    assert len(a) == 16 * 9 * 3
    assert test_pack.mean_difference(a, a) == 0
    assert test_pack.mean_difference(a, b) == pytest.approx(10)
    assert test_pack.mean_difference(a, None) is None
    assert test_pack.picture(tmp_path / 'missing.png') is None


@pytest.fixture
def fake_mpv(tmp_path, monkeypatch):
    """mpv replaced: clips are empty files, every run 'plays' and its shot is grey, except Vulkan
    Video's AV1, which comes out green (a known failure of Vulkan Video)."""
    calls = []
    monkeypatch.setattr(test_pack, 'executable', lambda name: 'mpv.exe')
    monkeypatch.setattr(diagnostics, 'report', lambda check=True: {'luxacris': '0.11.0', 'displays': []})
    monkeypatch.setenv('USERPROFILE', r'C:\Users\Somebody')

    def make_clip(mpv, name, folder):
        if name == 'vp9':
            return None, 'libvpx-vp9 missing'
        path = Path(folder) / f'{name}.mkv'
        path.write_bytes(b'x')
        return path, ''

    def run(mpv, source, args, size=None, passes=(), shot=None, paused=True, play=2.0, timeout=60, log_file=None,
            **_):
        calls.append(args)
        options = dict(a[2:].split('=', 1) for a in args if a.startswith('--') and '=' in a)
        green = options.get('hwdec') == 'vulkan' and Path(source).stem == 'av1'
        if shot:
            png(shot, (0, 200, 0) if green else (120, 120, 120))
        if log_file:
            Path(log_file).write_text(rf'[vo] cannot open C:\Users\Somebody\AppData\Local\Temp\{Path(source).name}'
                                      '\n[   0.160][d][vo/gpu-next/libplacebo] [  5] //!DESC a shader line\n'
                                      '[   0.161][d][vo/gpu-next/libplacebo] Registering hook pass\n',
                                      encoding='utf-8')
        passes = {'fresh': [{'desc': d, 'last': 1e6, 'avg': 2e6, 'peak': 3e6} for d in
                            ('RCA Y conv1', 'PMP Y pass', 'DBL conv', 'luxacris sharpen (medium)', 'output scaling')],
                  # the held last frame's output hooks run in a redraw from the frame cache
                  'redraw': [{'desc': 'luxacris dither (x)', 'last': 1e6, 'avg': 4e6, 'peak': 5e6}]}
        return {'reason': 'end', 'exit': 0, 'hwdec-current': {'no': 'no'}.get(options.get('hwdec'), 'hw'),
                'current-gpu-context': 'winvk' if options.get('gpu-api') == 'vulkan' else options.get('gpu-api'),
                'frame-drop-count': 0, 'decoder-frame-drop-count': 1, 'time-pos': 1.96, 'vo-passes': passes,
                'first-frame': 0.42}
    monkeypatch.setattr(test_pack, 'make_clip', make_clip)
    monkeypatch.setattr(test_pack.mpv_probe, 'run', run)
    monkeypatch.setattr(test_pack, 'shaders', lambda names, folder, api='': [Path(folder) / f'{n}.glsl' for n in names])
    return calls


def test_the_pack_tries_every_api_decoder_and_clip_and_zips_the_results(fake_mpv, tmp_path):
    out = tmp_path / 'pack.zip'
    messages = []
    results = test_pack.run(out, progress=messages.append)
    made = [n for n in test_pack.CLIPS if n != 'vp9']
    expected = sum(len(d) for d in test_pack.DECODERS.values()) * len(made)
    assert len(results['decoding']) == expected
    assert results['clip_errors'] == {'vp9': 'libvpx-vp9 missing'}
    green = [r for r in results['decoding'] if r['match'] is False]
    assert [(r['api'], r['clip'], r['decoder_asked']) for r in green] == [('vulkan', 'av1', 'vulkan')]
    assert all(r['match'] for r in results['decoding'] if r['decoder_asked'] != 'no' and r not in green)
    assert [(r['api'], r['run']) for r in results['processing']] == [
        (api, label) for api in ('vulkan', 'd3d11') for label, _, _ in test_pack.PROCESSING]
    upscale = results['processing'][0]['plugins']
    assert upscale['Double'] == {'ran': True, 'avg_ms': 2.0, 'peak_ms': 3.0, 'passes': 1}
    assert upscale['Dither'] == {'ran': True, 'avg_ms': 4.0, 'peak_ms': 5.0, 'passes': 1}
    assert set(upscale) == {'Restore', 'Deband', 'Double', 'Sharpen', 'Dither'}
    # Playback is muted, never shown and decodes with exactly the decoder asked for.
    assert all('--ytdl=no' in args for args in fake_mpv)
    with zipfile.ZipFile(out) as pack:
        names = pack.namelist()
        assert {'summary.txt', 'diagnostics.txt', 'results.json'} <= set(names)
        assert 'frames/vulkan-av1-vulkan.png' in names and len([n for n in names if n.startswith('frames/')]) == 1
        logs = [n for n in names if n.startswith('logs/')]
        assert len(logs) == expected + len(results['processing'])
        text = ''.join(pack.read(n).decode('utf-8') for n in names if not n.endswith('.png'))
        summary = pack.read('summary.txt').decode('utf-8')
        loaded = json.loads(pack.read('results.json'))
    # No user name and no file name: a path in mpv's log keeps only the file's type.
    assert 'Somebody' not in text and 'Temp' not in text and '[vo] cannot open <file .mkv>' in text
    # libplacebo's shader listings are left out of the logs; its other lines stay.
    assert '//!DESC' not in text and 'Registering hook pass' in text
    assert 'vulkan av1    asked vulkan       got hw' in summary and 'DIFFERS (mean difference' in summary
    assert 'vp9: could not be made: libvpx-vp9 missing' in summary
    assert '      Double     2.0 ms avg · 3.0 ms peak · 1 passes' in summary
    assert '1.96 s played · first frame after 0.4 s\n' in summary and 'stopped' not in summary
    assert loaded['decoding'][0]['frames']['dropped by the decoder'] == 1 and 'shot' not in loaded['decoding'][0]
    assert messages[0] == 'Diagnostics…' and messages[-1] == f'Saved {out}'


def test_quick_is_one_api_one_clip_one_processing_run(fake_mpv, tmp_path):
    results = test_pack.run(tmp_path / 'quick.zip', quick=True, progress=lambda text: None)
    assert [(r['api'], r['decoder_asked']) for r in results['decoding']] == [('d3d11', 'd3d11va'), ('d3d11', 'no')]
    assert [r['run'] for r in results['processing']] == ['downscale to 720p']


def test_a_frame_software_decoding_did_not_show_is_said_as_the_references(fake_mpv, tmp_path, monkeypatch):
    fake = test_pack.mpv_probe.run

    def run(mpv, source, args, shot=None, **kw):
        software = '--hwdec=no' in args
        return fake(mpv, source, args, shot=None if software else shot, **kw)
    monkeypatch.setattr(test_pack.mpv_probe, 'run', run)
    out = tmp_path / 'quick.zip'
    results = test_pack.run(out, quick=True, progress=lambda text: None)
    hw, software = results['decoding']
    assert hw['no_reference'] and hw['match'] is None
    with zipfile.ZipFile(out) as pack:
        summary = pack.read('summary.txt').decode('utf-8')
    assert 'no reference frame (software decoding showed none)' in summary


def test_the_installed_core_runs_the_pack_and_the_diagnostics(monkeypatch):
    import runpy
    import luxacris.app
    seen = {}

    def fake(name):
        return lambda: seen.update({name: sys.argv[1:]}) or 7
    monkeypatch.setattr(test_pack, 'main', fake('pack'))
    monkeypatch.setattr(diagnostics, 'main', fake('diagnostics'))
    monkeypatch.setattr(luxacris.app, 'main', fake('youtube'))
    entry = str(Path(__file__).parents[1] / 'scripts/frozen_entry.py')
    for argv, expected in ((['luxacris-core.exe', '--test-pack', 'C:/out/p.zip'], {'pack': ['C:/out/p.zip']}),
                           (['luxacris-core.exe', '--diagnostics', '--text'], {'diagnostics': ['--text']})):
        seen.clear()
        monkeypatch.setattr(sys, 'argv', argv)
        with pytest.raises(SystemExit) as code:
            runpy.run_path(entry, run_name='__main__')
        assert (seen, code.value.code) == (expected, 7)


@pytest.mark.integration
@pytest.mark.release
def test_the_full_pack_runs_every_api_decoder_and_plugin(tmp_path):
    """Real mpv, the whole pack (about 4 minutes): every run has a result and every plugin ran. A
    decoder that DIFFERS is a finding about the PC it runs on (e.g. Vulkan Video's tiled AV1), not a failure."""
    out = tmp_path / 'pack.zip'
    results = test_pack.run(out, progress=lambda text: None)
    assert not results['clip_errors'], results['clip_errors']
    assert len(results['decoding']) == sum(len(d) for d in test_pack.DECODERS.values()) * len(test_pack.CLIPS)
    assert all(r['reason'] == 'end' and r['decoder'] for r in results['decoding']), results['decoding']
    assert all(r['match'] is not None for r in results['decoding'] if r['decoder_asked'] != 'no')
    for run in results['processing']:
        missing = [name for name, p in run['plugins'].items() if not p['ran']]
        assert run['reason'] == 'end' and not missing, (
            f"{run['api']} {run['run']}: {run['reason']} ({run['error']}), did not run: {missing}; {run['plugins']}")
    assert zipfile.ZipFile(out).testzip() is None


@pytest.mark.integration
def test_a_quick_pack_decodes_and_processes_on_this_gpu(tmp_path):
    """Real mpv: H.264 with D3D11VA and in software on Direct3D 11, and the downscaling chain on
    Vulkan."""
    out = tmp_path / 'pack.zip'
    results = test_pack.run(out, quick=True, progress=lambda text: None)
    hardware, software = results['decoding']
    assert software['decoder'] == 'no' and hardware['decoder'].startswith('d3d11va'), results['decoding']
    assert hardware['match'], hardware
    assert hardware['played_seconds'] > 1.5 and hardware['frames']['dropped by the renderer'] is not None
    run = results['processing'][0]
    assert run['api'] == 'vulkan' and all(p['ran'] for p in run['plugins'].values()), run['plugins']
    with zipfile.ZipFile(out) as pack:
        assert 'Processing on' not in pack.read('summary.txt').decode('utf-8')
        assert 'Decoding (two seconds' in pack.read('summary.txt').decode('utf-8')
