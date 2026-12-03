# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The shaders libplacebo disabled, as the player's own mpv build lists them (glsl-shaders-disabled,
installer/mpv-patches/0003-vo_gpu_next-add-glsl-shaders-disabled.patch), and the passes vo-passes lists
(128 a frame in that build, 64 in a stock mpv: 0002-vo-list-up-to-128-passes-per-frame.patch).

With the property, a failure goes to exactly the shaders it names, not to the one the log text suggests
(tests/test_shader_fallbacks.py: the guess a stock mpv keeps), and a shader that never ran because
libplacebo had disabled it is said to have failed, not to have been idle. Fakes only: no mpv."""
from pathlib import Path

import pytest

from conftest import use_your_shaders
from luxacris import picture_status as ps
from test_shader_fallbacks import UNNAMED, failed, player, show  # noqa: F401 (the fixture)


@pytest.fixture
def listing(player):   # noqa: F811
    """The player on the player's own build: the property is there, and its answer is `answer[0]`."""
    answer = [[]]
    asked = []
    player.disabled_listed = True
    real = player.query

    def query(prop, callback):
        if prop != 'glsl-shaders-disabled':
            return real(prop, callback)
        asked.append(prop)
        callback(answer[0])
        return len(asked)
    player.query = query
    player.asked = asked
    return player, answer


def paths(window):
    return {Path(p).name.split('-')[0]: p for p in window.backend_props['glsl-shaders']}


@pytest.fixture
def props(player, monkeypatch):   # noqa: F811
    seen = {}
    monkeypatch.setattr(player.backend, 'set', lambda key, value: seen.__setitem__(key, value))
    player.backend_props = seen
    player.shaders = lambda: [Path(s).name.split('-')[0] for s in seen['glsl-shaders']]
    player.apply_picture()
    return seen


def test_a_new_mpv_is_asked_whether_it_lists_disabled_shaders(player):   # noqa: F811
    player.read_disabled_shaders()
    player._property_list(['vo-passes', 'glsl-shaders-disabled'])
    assert player.disabled_listed
    player._property_list(['vo-passes'])          # a stock mpv
    assert not player.disabled_listed
    player._property_list(None)                   # no answer
    assert not player.disabled_listed


def test_a_failure_goes_to_the_shader_the_build_names(listing, props):
    player, answer = listing
    assert player.shaders() == ['rca', 'pmp', 'double', 'upscale', 'downscale']
    answer[0] = [paths(player)['pmp']]
    player._diagnostic(UNNAMED)       # the log names none: the guess would be Restore, the largest
    assert player.asked and failed(player) == {'deband'}
    assert player.shaders() == ['rca', 'double', 'upscale', 'downscale']
    player._diagnostic(UNNAMED)       # an echo: Deband is no longer in the chain, nothing else goes
    assert failed(player) == {'deband'}


def test_a_failure_the_build_names_no_shader_for_turns_nothing_off(listing, props):
    player, answer = listing
    answer[0] = []                     # libplacebo's own pass failed, no hook was disabled
    player._diagnostic(UNNAMED)
    assert failed(player) == set() and player.shaders() == ['rca', 'pmp', 'double', 'upscale', 'downscale']
    answer[0] = [str(Path(paths(player)['rca']).with_name('rca-gone.glsl'))]    # a file no longer applied
    player._diagnostic("[vo/gpu-next/libplacebo] Failed executing hook RCA Y L0")
    assert failed(player) == set()


def test_without_an_answer_the_log_text_decides(listing, props):
    player, answer = listing
    answer[0] = None                   # the property did not answer (no VO): as on a stock mpv
    player._diagnostic(UNNAMED)
    assert failed(player) == {'rca'}


def test_a_stock_mpv_keeps_the_guess(player, props):   # noqa: F811
    assert not player.disabled_listed
    player._diagnostic(UNNAMED)
    assert failed(player) == {'rca'}


def test_a_parse_failure_is_not_asked_about(listing, props):
    player, answer = listing
    player._diagnostic("[vo/gpu-next/libplacebo] Failed parsing user shader")
    player._parse_timer.timeout.emit()
    assert not player.asked           # a shader that never loaded is not disabled: its source lines decide


def test_your_shader_named_by_its_copy_is_turned_off(listing, props, tmp_path):
    player, answer = listing
    custom = tmp_path / 'mine.glsl'
    custom.write_text('//!HOOK MAIN\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n')
    use_your_shaders(player, custom)
    copy = next(p for p in props['glsl-shaders'] if Path(p).name.startswith('yours-'))
    assert player.your_shaders.culprit_of(copy) == f'yours:{custom}'
    answer[0] = [copy]
    player._diagnostic(UNNAMED)
    assert failed(player) == set() and player.your_shaders.running() == []
    assert 'yours' not in player.shaders()


def test_a_shader_disabled_before_counts_as_failed_not_idle(listing, props):
    """libplacebo keeps a failed shader off for the rest of the mpv: the same text applied for the next
    file never runs and logs nothing. The pass check finds it idle; the build's list says it failed."""
    player, answer = listing
    show(player, 1920, 1080)
    answer[0] = [paths(player)['rca']]
    player._idle_or_failed(['rca', 'pmp'], answer[0], player._hook_generation)
    assert player.rca_failed and 'rca' not in player.hook_idle
    assert 'pmp' in player.hook_idle and not player.deband_failed
    # a reply to a check asked before the chain changed decides nothing
    player._idle_or_failed(['double'], [], player._hook_generation - 1)
    assert 'double' not in player.hook_idle


def test_a_list_as_long_as_an_mpv_lists_may_be_cut_off():
    assert ps.VO_PASSES_MAX == 128 and ps.STOCK_PASSES_MAX == 64
    assert ps.passes_cut_off(64) and ps.passes_cut_off(128)        # a stock mpv's full list; the build's
    assert not any(ps.passes_cut_off(n) for n in (1, 63, 65, 100, 127))
    others = [f'user shader pass {i}' for i in range(90)]           # only the build lists so many: complete
    assert ps.tone_pass_unknown(others) == 'passes not recognised'
    assert ps.tone_pass_unknown(others[:64]) == 'pass list cut off'
    assert ps.tone_pass_unknown([f'user shader pass {i}' for i in range(128)]) == 'pass list cut off'
