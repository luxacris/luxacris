# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The mpv security update's smoke test on the real mpv and GPU (luxacris/mpv_updates.py): the
installed build passes it, and a shader that does not compile fails it. mpv renders in a window
that is never shown (luxacris.mpv_probe), without sound."""
import subprocess

import pytest

from luxacris import mpv_updates
from luxacris.config import executable

pytestmark = pytest.mark.integration


@pytest.fixture(scope='module')
def mpv():
    path = executable('mpv')
    if not path:
        pytest.skip('mpv not found (set LUXACRIS_MPV)')
    first = subprocess.run([path, '--no-config', '--version'], capture_output=True, text=True, encoding='utf-8',
                           errors='replace', creationflags=subprocess.CREATE_NO_WINDOW).stdout.split()
    return path, first[1]


def test_the_installed_build_passes_the_smoke_test(mpv):
    result = mpv_updates.smoke_test(*mpv)
    assert result['exit'] == 0 and result['reason'] in ('played', 'end')


def test_a_shader_that_does_not_compile_fails_the_update(mpv, monkeypatch, tmp_path):
    broken = tmp_path / 'broken.glsl'
    broken.write_text('//!HOOK MAIN\n//!BIND HOOKED\n//!DESC luxacris smoke broken\n'
                      'vec4 hook() { return this_is_not_glsl(HOOKED_tex(HOOKED_pos)); }\n')
    arguments = mpv_updates.smoke_arguments

    def with_broken(folder):
        args = arguments(folder)
        return args[:-1] + [args[-1] + ';' + str(broken)]
    monkeypatch.setattr(mpv_updates, 'smoke_arguments', with_broken)
    with pytest.raises(ValueError, match='reported an error'):
        mpv_updates.smoke_test(*mpv)


def test_a_build_that_reports_another_version_fails_before_playing(mpv):
    with pytest.raises(ValueError, match='does not report the signed version'):
        mpv_updates.smoke_test(mpv[0], 'v0.0.0-other')
