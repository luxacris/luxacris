# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""HDR output on Vulkan, on screen: the HDR tests with the default GPU API on a
hidden Win32 desktop. Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows, with mpv).

Vulkan offers HDR colour spaces only to a window on an HDR monitor, so in the
routine off-screen run the tests that force an HDR output render with Direct3D
11 (conftest.hdr_swapchain). Here their windows are on the hidden desktop's
screen, which shares the real monitors (Windows HDR included), and they run on
Vulkan, the default. Nothing reaches the user's desktop: its foreground window
never changes (docs/dev/testing.md).
"""
import os
import sys
from pathlib import Path

import pytest

HIDDEN_DESKTOP = os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') == '1'
TESTS = (
    'tests/test_gpu_api_mpv.py::test_the_default_renders_with_vulkan_or_says_why_not[vulkan]',
    'tests/test_display_output_mpv.py::test_output_modes_apply_at_runtime',
    'tests/test_tone_mapping_mpv.py::test_display_tone_mapping_with_a_manual_peak_still_uses_the_curve',
    'tests/test_picture_status_mpv.py::test_tone_map_pass_names_curve_and_peaks',
    'tests/test_sdr_to_hdr_mpv.py::test_sdr_choices_reach_libplacebo_live',
    'tests/test_local_integration.py::test_display_output_mode_switches_at_runtime',
    'tests/test_local_integration.py::test_rca_warm_up_renders_for_the_local_players_output',
    'tests/test_hlg_mpv.py::test_hlg_video_is_named_and_output_as_mpv_reports_it',
    'tests/test_sharpen_pq_mpv.py::test_the_player_chooses_the_hdr_amount_for_a_pq_file_on_an_hdr10_output',
)


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_hdr_output_on_vulkan_on_hidden_desktop():
    from luxacris.config import executable
    if not executable('mpv'):
        pytest.skip('mpv is not installed (run setup.ps1)')
    # These tests need Windows HDR on the screen the hidden desktop shares (the primary monitor):
    # without it they cannot pass, so the run is skipped with what the display probe read; with
    # it, every one of them must pass, none skipped.
    # (asked in a process of its own: routine tests replace the probe, conftest.no_display_probe_by_default)
    import json
    import subprocess
    root = Path(__file__).resolve().parents[1]
    probe = subprocess.run([sys.executable, '-c', 'import json; from luxacris.display_probe import display_info; '
                            'i = display_info(); print(json.dumps(i and [i.name, i.hdr_enabled, i.hdr_supported]))'],
                           cwd=root, capture_output=True, text=True, timeout=60,
                           env={k: v for k, v in os.environ.items() if k != 'LUXACRIS_DISPLAY_PROBE'})
    assert probe.returncode == 0 and probe.stdout.strip(), probe.stderr[-3000:]     # a probe that crashes is a failure
    info = json.loads(probe.stdout.strip().splitlines()[-1])
    if info is None or not info[1]:
        name = (info[0] if info else '') or 'the primary display'
        why = ('the display probe could not read it' if info is None else
               'its HDR state is unknown' if info[1] is None else
               "Windows HDR ('Use HDR') is off" + (', though it supports HDR' if info[2] else ''))
        pytest.skip(f'HDR output needs Windows HDR on {name}: {why}')
    sys.path.insert(0, str(Path(__file__).parent))
    from hidden_desktop import run
    env = dict(os.environ, LUXACRIS_INTEGRATION='1', LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_ON_HIDDEN_DESKTOP='1',
               PYTHONIOENCODING='utf-8')
    env.pop('LUXACRIS_GPU_API', None)       # the default: Vulkan
    env.pop('LUXACRIS_HWDEC', None)
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs', *TESTS],
                         env=env, cwd=root, timeout=900)
    assert status == 0, output[-6000:]
    assert f'{len(TESTS)} passed' in output and 'skipped' not in output, output[-3000:]
