# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Presets (design 11.20 "Presets"): the model (luxacris.presets), Fit to this GPU's plan from a
preset's locks and the step-down ladder (quality_tiers.decide), and both desktop players (preset_player): the
migration of saved choices to the Defaults preset, a change kept apart from the preset (· changed, Save to preset,
Back to preset), selection rules, the shared library merged across two players, the menus and the browser's
actions. State goes to tmp_path only (each window's own ini file; presets.ini beside it, or the test's own
SHARED_FILE, conftest)."""
import json
from pathlib import Path

import pytest


from luxacris import presets as ps
from luxacris import quality_tiers as qt
from luxacris.picture_status import Scaling

from test_local_player import media, no_display_probe  # noqa: F401 (fixtures)
from test_quality_tiers import play, player  # noqa: F401 (a fixture)

UP2 = Scaling((1920, 1080), (3840, 2160))


# ---------------------------------------------------------------- the model
def test_a_change_is_kept_apart_from_the_preset():
    preset = {'post': {'deband': True, 'motion': 'Off'}, 'pipeline': {'chroma': 'chroma'}}
    now = {'post': {'deband': False, 'motion': 'Off'}, 'pipeline': {'chroma': 'chroma'}}
    changes = ps.difference(now, preset)
    assert changes == {'post': {'deband': False}}
    assert ps.over(preset, changes) == now and ps.over(preset, {}) == preset
    assert ps.values_of({'deband': True, 'unknown': 1}, {'chroma': 'x'}) == {'post': {'deband': True},
                                                                               'pipeline': {'chroma': 'x'}}


def test_selection_rules_choose_the_first_that_holds_and_an_unknown_value_never_matches():
    sd = ps.Rule(ps.CONDITIONS['sd'][1], 'p1')
    hdr = ps.Rule(ps.CONDITIONS['hdr'][1], 'p2')
    off = ps.Rule(ps.CONDITIONS['sdr'][1], 'p3', on=False)
    rules = (off, sd, hdr)
    ids = {'defaults', 'p1', 'p2', 'p3'}
    assert ps.choose(rules, ids, {'srcH': 480, 'hdr': 'yes'}) is sd
    assert ps.choose(rules, ids, {'srcH': 1080, 'hdr': 'yes'}) is hdr
    assert ps.choose(rules, ids, {'srcH': 1080, 'hdr': 'no'}) is None          # the rule that holds is off
    assert ps.choose(rules, ids, {}) is None                                   # nothing known: none holds
    assert ps.choose(rules, {'defaults'}, {'srcH': 480}) is None               # its preset is gone
    assert ps.condition_text(sd.when) == 'Source 576p or less' and ps.condition_text(()) == ps.ALWAYS
    made = (('srcH', '>=', 720), ('api', 'is', 'd3d11'))
    assert ps.condition_id(made) is None
    assert ps.condition_text(made) == 'Source height ≥ 720 and Renderer is Direct3D 11'
    assert not ps.clause_valid(('srcH', 'is', 720)) and not ps.clause_valid(('bogus', '>=', 1))
    assert not ps.clause_valid(('fps', '>', True)) and not ps.clause_valid(('fps', '>', float('nan')))


def test_the_menus_rules_keep_imported_ones_first_and_their_own_in_catalogue_order():
    imported = ps.Rule((('srcH', '>=', 720),), 'p9')
    rules = ps.set_rule((imported,), 'hdr', 'p1')
    rules = ps.set_rule(rules, 'sd', 'p2')
    assert [ps.condition_id(r.when) for r in rules] == [None, 'sd', 'hdr']
    rules = ps.set_rule(rules, 'sd', 'p3')                    # the same condition: replaced, not added
    assert [(ps.condition_id(r.when), r.preset) for r in rules] == [(None, 'p9'), ('sd', 'p3'), ('hdr', 'p1')]
    rules = ps.set_rule(rules, 'hdr', None)
    assert ps.rule_for(rules, 'hdr') is None and ps.rule_for(rules, 'sd').preset == 'p3'


def library(*presets, rules=(), ladder=None):
    return ps.Library(tuple(presets), tuple(rules), ladder or ps.default_ladder(qt.LADDER, qt.SHIPPED))


def test_the_library_round_trips_and_what_cannot_be_read_is_said():
    lib = library(ps.Preset('p1001', 'Anime', {'post': {'deband': True}}, frozenset({'double'})),
                  rules=(ps.Rule(ps.CONDITIONS['sd'][1], 'p1001'),))
    lib = ps.replace(lib, ladder=ps.replace(lib.ladder, mode='prune', nothing='most'))
    again, problems = ps.read_library(ps.dump_library(lib), qt.LADDER, qt.SHIPPED)
    assert again == lib and problems == []
    assert ps.read_library('', qt.LADDER, qt.SHIPPED) == (library(), [])
    bad, problems = ps.read_library('{not json', qt.LADDER, qt.SHIPPED)
    assert bad == library() and problems == ['the saved presets could not be read']
    data = {'presets': [{'id': 'p1', 'name': 'A', 'locks': ['double', 'nope']}, {'name': 'no id'},
                        {'id': 'defaults', 'name': 'not here'}],
            'rules': [{'when': [['srcH', '<=', 576]], 'preset': 'p1'}, {'when': [['bogus', 'is', 1]], 'preset': 'p1'}],
            'ladder': {'order': ['sharpen', 'gone'], 'steps': {'sharpen': {'on': True, 'when': [['outH', '>=', 2160]]}},
                       'mode': 'nope'}}
    read, problems = ps.read_library(json.dumps(data), qt.LADDER, qt.SHIPPED)
    assert [p.id for p in read.presets] == ['p1'] and read.presets[0].locks == {'double'}
    assert len(read.rules) == 1 and problems == ['a preset could not be read', 'a selection rule could not be read']
    # every other step is newer than this order: each at its shipped place
    assert read.ladder.order == qt.LADDER
    assert read.ladder.steps['sharpen'] == ps.StepSetting(True, (('outH', '>=', 2160),))
    assert read.ladder.mode == 'ranked'


@pytest.mark.parametrize('version', [None, 1, 2, 3])
def test_a_saved_ladder_with_bilinear_on_never_puts_it_in_chromas_place(version):
    """A ladder saved with Spline36 in place of Chroma off and Bilinear in place of Spline36 on (ladder versions 1-3,
    and one without a version) reads with Bilinear on: at 120 Hz, an 8.7 ms frame with 0.8 ms of Spline36 takes it,
    the same frame with 0.8 ms of Chroma takes nothing."""
    saved = {'version': version, 'order': ['chroma', 'downscale', 'bilinear'],
             'steps': {'chroma': {'on': False}, 'downscale': {'on': False}, 'bilinear': {'on': True}}}
    ladder = ps.read_ladder(saved, qt.LADDER, qt.ON_AS_SHIPPED)
    plan = qt.Plan(ladder.order, frozenset(s for s, setting in ladder.steps.items() if setting.on), ladder.mode,
                   ladder.nothing)
    assert qt.decide(qt.Costs(8.7, spline36=0.8), 1000 / 120, plan=plan).steps == ('bilinear',)
    assert qt.decide(qt.Costs(8.7, chroma=0.8), 1000 / 120, plan=plan).steps == ()


def test_an_export_of_the_page_from_before_two_steps_went_imports_without_a_word():
    """The planning page's export as it was before Spline36 in place of Chroma and Mitchell in place of Downscale
    went (every step of its ladder, in its order): they are left out without a problem said (presets.RETIRED), as
    from a saved ladder; a step the players never knew is still said."""
    before = ['dither_bn10', 'chroma_plugin', 'denoise_temporal_off', 'restore_luma', 'restore_off', 'double_max_movie',
              'double_stream', 'double_upscale', 'downscale_mitchell', 'chroma_bilinear', 'dither_bn', 'denoise_off',
              'sharpen_off', 'deband_builtin']
    on = {'chroma_bilinear': False, 'dither_bn': False, 'denoise_off': False}
    flow = [{'id': i, 'enabled': on.get(i, True), 'when': []} for i in before]

    def imported(ladder):
        return ps.import_flow({'kind': 'luxacris-fit-flow', 'version': 1, 'ladderVersion': 3, 'ladder': ladder},
                              {'post': {}, 'pipeline': {}}, qt.LADDER, qt.ON_AS_SHIPPED, lambda *a: {})
    _, _, ladder, problems = imported(flow)
    assert ladder.order == qt.LADDER and problems == []
    assert imported(flow + [{'id': 'luma_magic', 'enabled': True, 'when': []}])[3] == [
        'a step the players do not know: left out']


def test_a_ladder_stored_before_a_step_existed_gets_it_at_its_shipped_place():
    """Presets.save writes the ladder at every close, so most installs hold the order of the build before
    Dither's step at 10 bits. That step goes in first, where it ships (no user can have moved a step that did not
    exist), and Fit takes it first: an 8.7 ms frame at 120 fps with Denoise's Temporal 2.0 ms and the 10-bit error
    diffusion 1.5 ms gives up the error diffusion, not Temporal. A step the user moved keeps its place."""
    old_order = [s for s in qt.LADDER if s != 'dither10']
    stored = json.loads(json.dumps(ps.default_ladder(old_order, qt.SHIPPED - {'dither10'}).to_json()))
    ladder = ps.read_ladder(stored, qt.LADDER, qt.SHIPPED)
    assert ladder.order == qt.LADDER and ladder.steps['dither10'].on
    plan = qt.Plan(ladder.order, frozenset(s for s in ladder.order if ladder.steps[s].on))
    assert qt.combinations(plan)[:2] == ((), ('dither10',))
    cost = qt.Costs(8.7, temporal=2.0, dither10=1.5)
    assert qt.decide(cost, 1000 / 120, plan=plan).steps == ('dither10',)
    # a moved step keeps its place; the new one still goes first
    moved = dict(stored, order=['restore'] + [s for s in old_order if s != 'restore'])
    assert ps.read_ladder(moved, qt.LADDER, qt.SHIPPED).order[:3] == ('dither10', 'restore', 'denoise_temporal')
    # a planning page export from before the step: the same
    flow = [{'id': page, 'enabled': True, 'when': []} for page, step in ps.FLOW_STEPS.items()
            if step in qt.SHIPPED and step != 'dither10']
    *_, imported, _ = ps.import_flow({'kind': 'luxacris-fit-flow', 'version': 1, 'ladder': flow},
                                     {'post': {}, 'pipeline': {}}, qt.LADDER, qt.SHIPPED, lambda *a: {})
    assert imported.order[0] == 'dither10' and imported.steps['dither10'].on
    assert ps.with_new_steps(['b', 'gone'], ('a', 'b', 'c')) == ('a', 'b', 'c')


def test_a_version_2_ladder_takes_sharpen_off_then_debands_step_last_and_on():
    """Until the ladder's version 3 Sharpen off and mpv built-in in place of Deband were candidates, off at the
    candidates' places (Deband's first of them, Sharpen's last): a stored ladder or a planning page export from
    then puts them last, Sharpen's then Deband's, on as shipped; one the viewer had turned on keeps their place."""
    old = [s for s in qt.LADDER if s not in ('sharpen', 'deband')]
    old.insert(old.index('bilinear'), 'deband')
    old.append('sharpen')
    stored = json.loads(json.dumps(ps.default_ladder(old, qt.SHIPPED).to_json()))
    stored['version'] = 2
    ladder = ps.read_ladder(stored, qt.LADDER, qt.ON_AS_SHIPPED)
    assert ladder.order == qt.LADDER and ladder.order[-2:] == ('sharpen', 'deband')
    assert ladder.steps['sharpen'].on and ladder.steps['deband'].on
    stored['steps']['deband']['on'] = True
    kept = ps.read_ladder(stored, qt.LADDER, qt.ON_AS_SHIPPED)
    assert kept.order.index('deband') == old.index('deband') and kept.order[-1] == 'sharpen'
    flow = [{'id': page, 'enabled': step in qt.SHIPPED, 'when': []}
            for page, step in ps.FLOW_STEPS.items() if step in qt.LADDER]
    imported = ps.import_flow({'kind': 'luxacris-fit-flow', 'version': 1, 'ladder': flow, 'ladderVersion': 2},
                              {'post': {}, 'pipeline': {}}, qt.LADDER, qt.ON_AS_SHIPPED, lambda *a: {})[2]
    assert imported.order[-2:] == ('sharpen', 'deband') and imported.steps['sharpen'].on
    assert imported.steps['deband'].on


def test_least_total_loss_ranks_sharpen_off_by_its_figure():
    """Least total loss counts Sharpen off as 0.28 dB (below Denoise without Temporal's 0.48): where either
    fits, it gives up Sharpen; the players' order takes Denoise without Temporal first (Sharpen off comes
    last)."""
    cost = qt.Costs(9.0, temporal=3.0, sharpen=1.0)
    assert qt.decide(cost, 1000 / 120).steps == ('denoise_temporal',)
    least = qt.Plan(qt.LADDER, qt.ON_AS_SHIPPED, mode='least')
    assert qt.decide(cost, 1000 / 120, plan=least).steps == ('sharpen',)


def test_a_ladder_stored_while_denoise_without_temporal_was_a_candidate_ships_it():
    """Denoise without Temporal was a candidate step, off at the candidates' place, until the ladder's version 2: a
    ladder stored or exported before holds it so, as its default then. It takes its shipped place, on (after
    Dither's error diffusion at 10 bits); one the viewer had turned on keeps their place. A ladder written now keeps
    it as written."""
    old = [s for s in qt.LADDER if s != 'denoise_temporal']
    old.insert(old.index('denoise'), 'denoise_temporal')
    stored = json.loads(json.dumps(ps.default_ladder(old, qt.SHIPPED - {'denoise_temporal'}).to_json()))
    del stored['version']
    ladder = ps.read_ladder(stored, qt.LADDER, qt.SHIPPED)
    assert ladder.order == qt.LADDER and ladder.steps['denoise_temporal'].on
    stored['steps']['denoise_temporal']['on'] = True
    kept = ps.read_ladder(stored, qt.LADDER, qt.SHIPPED)
    assert kept.order.index('denoise_temporal') == old.index('denoise_temporal') and kept.steps['denoise_temporal'].on
    now = ps.default_ladder(qt.LADDER, qt.SHIPPED).to_json()
    assert now['version'] == ps.LADDER_VERSION == 3
    now['steps']['denoise_temporal']['on'] = False
    assert not ps.read_ladder(json.loads(json.dumps(now)), qt.LADDER, qt.SHIPPED).steps['denoise_temporal'].on
    # the planning page's export from before (its ladder in the order of then): the same; one with the page's
    # ladderVersion keeps it as exported
    page = {step: page for page, step in ps.FLOW_STEPS.items()}
    flow = [{'id': page[step], 'enabled': step in qt.SHIPPED and step != 'denoise_temporal', 'when': []}
            for step in old if step in page]

    def imported(**extra):
        return ps.import_flow({'kind': 'luxacris-fit-flow', 'version': 1, 'ladder': flow, **extra},
                              {'post': {}, 'pipeline': {}}, qt.LADDER, qt.SHIPPED, lambda *a: {})[2]
    order = imported().order
    assert imported().steps['denoise_temporal'].on and order[order.index('dither10') + 1] == 'denoise_temporal'
    assert not imported(ladderVersion=2).steps['denoise_temporal'].on
    # one exported with it turned on keeps its place there
    for entry in flow:
        entry['enabled'] = entry['enabled'] or ps.FLOW_STEPS[entry['id']] == 'denoise_temporal'
    kept = imported()
    assert kept.steps['denoise_temporal'].on and kept.order != order
    assert kept.order.index('denoise_temporal') > kept.order.index('double')


def test_two_players_edits_are_merged_never_undone():
    """Each player's changes since it last read or wrote the library, applied to the library as saved now."""
    a = ps.Preset('p1001', 'A', {'post': {'deband': True}})
    b = ps.Preset('p1002', 'B', {'post': {'sharpen': True}})
    base = library(a, b)
    # this player renames A and adds C; the other changed B's values, locked A's Double and removed nothing
    c = ps.Preset('p1003', 'C')
    mine = library(ps.replace(a, name='A2'), b, c)
    theirs = library(ps.replace(a, locks=frozenset({'double'})), ps.replace(b, values={'post': {'sharpen': False}}))
    merged = ps.merge(base, mine, theirs)
    assert [(p.id, p.name) for p in merged.presets] == [('p1001', 'A2'), ('p1002', 'B'), ('p1003', 'C')]
    assert merged.presets[0].locks == {'double'} and merged.presets[1].values == {'post': {'sharpen': False}}
    # a preset the other player deleted stays deleted, with the rules that chose it
    gone = ps.merge(base, library(a, b, rules=(ps.Rule(ps.CONDITIONS['sd'][1], 'p1002'),)), library(a))
    assert [p.id for p in gone.presets] == ['p1001'] and gone.rules == ()
    # the ladder: field by field
    lb = base.ladder
    ml = ps.replace(lb, mode='least')
    tl = ps.replace(lb, steps={**lb.steps, 'sharpen': ps.StepSetting(True)})
    both = ps.merge(base, ps.replace(base, ladder=ml), ps.replace(base, ladder=tl)).ladder
    assert both.mode == 'least' and both.steps['sharpen'].on
    # new ids are picked at random from p1000-p9999, so two players adding one almost never collide
    picks = iter([1001, 1001, 1500])
    assert ps.new_id(library(a), lambda lo, hi: next(picks)) == 'p1500'


def test_the_flow_pages_export_imports_as_presets_rules_and_a_ladder():
    from luxacris import config

    def pipeline_of(gate, model, above, below, chroma):
        return {'gate': gate, 'model': model, 'chroma': chroma}
    data = {'kind': 'luxacris-fit-flow', 'version': 1,
            'presets': [{'id': 'defaults', 'name': 'Player defaults', 'denoise': 'off', 'restore': 'auto',
                         'deband': 'auto', 'motion': 'off', 'locks': {}},
                        {'id': 'motion', 'name': 'Motion on fast displays', 'motion': 'smooth', 'denoise': 'medium',
                         'restore': 'luma', 'locks': {'double': True, 'bogus': True}}],
            'rules': [{'enabled': True, 'when': [{'field': 'rf', 'op': '>=', 'value': '2'}], 'preset': 'motion'},
                      {'enabled': True, 'when': [{'field': 'quality', 'op': 'is', 'value': 'remux'}],
                       'preset': 'motion'},
                      {'enabled': True, 'when': [], 'preset': 'defaults'}],
            'ladder': [{'id': 'sharpen_off', 'enabled': True, 'when': [{'field': 'outH', 'op': '>=', 'value': '2160'}]},
                       {'id': 'denoise_temporal_off', 'enabled': True, 'when': []},
                       {'id': 'motion_off', 'enabled': False, 'when': []}],
            'settings': {'mode': 'prune', 'noneFits': 'keep', 'margin': 5}}
    presets, rules, ladder, problems = ps.import_flow(data, {'post': {'deband': True}, 'pipeline': {}},
                                                      qt.LADDER, qt.SHIPPED, pipeline_of, shown=config.shown_post)
    assert [p.name for p in presets] == ['Player defaults', 'Motion on fast displays']
    motion = presets[1]
    assert motion.values['post']['motion'] == 'Smooth' and motion.values['post']['denoiser'] == 'Denoise · keeps grain'
    assert motion.values['post']['restorer'] == 'Auto' and motion.locks == {'double'}
    assert len(rules) == 1 and rules[0].when == (('rf', '>=', 2),) and rules[0].preset == motion.id
    # the steps the file lacks at their shipped place: Dither's at 10 bits first
    # (mpv built-in in place of Deband right after Sharpen off, its place in the shipped order)
    assert ladder.order[:4] == ('dither10', 'sharpen', 'deband', 'denoise_temporal') and ladder.steps['sharpen'] == ps.StepSetting(
        True, (('outH', '>=', 2160),))
    assert ladder.mode == 'prune' and ladder.nothing == 'most'
    said = ' / '.join(problems)
    assert 'Restore luma only is a step' in said and 'condition the players cannot read' in said
    assert 'the step motion_off is not one the players offer' in said and 'margin' in said
    # Restore luma only is said once, as what it is (not also as an unknown choice)
    assert not any('Artifact removal luma' in p for p in problems)
    # an order or a fallback the players do not have is said, with what is used
    data['settings'] = {'mode': 'fastest', 'noneFits': 'drop all'}
    *_, ladder, problems = ps.import_flow(data, {'post': {}, 'pipeline': {}}, qt.LADDER, qt.SHIPPED, pipeline_of)
    said = ' / '.join(problems)
    assert ladder.mode == 'ranked' and ladder.nothing == 'nothing'
    assert 'the step-down order fastest is not one the players offer' in said
    assert 'fit, drop all is not a choice of the players: nothing is given up' in said
    # the user reads plain words: the players' names, the file's values as written, no Python quoting
    data['settings'] = {'mode': ['x'], 'noneFits': {'a': 1}}
    data['presets'][1]['motion'] = 'warp'
    *_, problems = ps.import_flow(data, {'post': {}, 'pipeline': {}}, qt.LADDER, qt.SHIPPED, pipeline_of)
    said = ' / '.join(problems)
    assert 'Motion on fast displays: Motion warp is not a choice of the players' in said
    assert 'the step-down order ["x"] is not one' in said and 'fit, {"a": 1} is not a choice' in said
    assert "'" not in said.replace("page's", '')
    # a preset without a name is named by its place
    del data['presets'][1]['name']
    *_, problems = ps.import_flow(data, {'post': {}, 'pipeline': {}}, qt.LADDER, qt.SHIPPED, pipeline_of)
    assert 'preset 2: Motion warp is not a choice of the players' in ' / '.join(problems)
    with pytest.raises(ValueError):
        ps.import_flow({'kind': 'other'}, {}, qt.LADDER, qt.SHIPPED, pipeline_of)


def test_the_imports_names_are_the_players_row_titles():
    from luxacris.preset_player import NAMES
    assert set(ps.FLOW_NAMES) == set(ps.FLOW_POST)
    for key, table in ps.FLOW_POST.items():
        setting = next(iter(next(iter(table.values()))))
        assert ps.FLOW_NAMES[key] == NAMES[setting], key


def test_the_pages_choices_read_as_choices_the_players_offer():
    """The page's choices are the players' saved ones: read as those are (config.shown_post), each is a choice the
    players offer (bns, the page's static blue noise from before it left the menus, too)."""
    from luxacris import config
    for key, table in ps.FLOW_POST.items():
        for value, post in table.items():
            for setting, shown in config.shown_post(post).items():
                assert isinstance(shown, bool) or shown in config.STORED_CHOICES[setting], (key, value, shown)


@pytest.mark.parametrize('broken', [
    {'presets': 'abc'}, {'presets': [{'id': 'a', 'locks': ['double', 3, 'bogus']}]},
    {'presets': [{'id': 'a', 'locks': 'all'}]}, {'presets': [{'id': ['x'], 'deband': ['auto'], 'name': 7}]},
    {'presets': [5, None, {'id': 'a'}], 'rules': {'x': 1}},
    {'presets': [{'id': 'a'}], 'rules': [{'preset': ['a']}, {'preset': 'a', 'when': 'srcH'},
                                         {'preset': 'a', 'when': [{'field': ['srcH'], 'op': '>='}]},
                                         {'preset': 'a', 'when': [{'field': 'srcH', 'op': ['>='], 'value': 1}]}]},
    {'ladder': [{'id': ['restore_luma']}, {'id': 'restore_luma', 'when': 'x'}, 7], 'settings': {'mode': ['ranked']}},
    {'ladder': 'restore_luma', 'settings': 'x'},
])
def test_a_malformed_export_is_read_as_far_as_it_goes_never_raises(broken):
    def pipeline_of(gate, model, above, below, chroma):
        return {}
    data = {'kind': 'luxacris-fit-flow', 'version': 1, **broken}
    presets, rules, ladder, problems = ps.import_flow(data, {'post': {}, 'pipeline': {}}, qt.LADDER, qt.SHIPPED,
                                                      pipeline_of)
    assert all(isinstance(p, ps.Preset) and p.locks <= set(ps.STAGES) for p in presets)
    assert (ladder is None or set(ladder.order) == set(qt.LADDER)) and problems
    # rules or steps that are not a list are left out: the player's own stay
    assert (rules is None) == (not isinstance(broken.get('rules'), list))
    settings = broken.get('settings') if isinstance(broken.get('settings'), dict) else {}
    assert (ladder is None) == (not isinstance(broken.get('ladder'), list) and 'mode' not in settings
                                and 'noneFits' not in settings)


def test_an_import_keeps_the_players_rules_and_ladder_where_the_file_has_none_and_says_what_it_replaced(
        tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    window = youtube(tmp_path, monkeypatch)
    try:
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, *a: shown.append(text))
        path = tmp_path / 'export.json'
        monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(path), ''))

        def load(**fields):
            path.write_text(json.dumps({'kind': 'luxacris-fit-flow', 'version': 1, **fields}), encoding='utf-8')
            window.preset_dialog('import')
            return shown[-1]
        one = {'presets': [{'id': 'a', 'name': 'Calm', 'motion': 'off', 'dither': 'bns'}]}
        rule = {'enabled': True, 'when': [{'field': 'srcH', 'op': '>=', 'value': '2160'}], 'preset': 'a'}
        said = load(**one, rules=[rule], ladder=[{'id': 'denoise_temporal_off', 'enabled': True, 'when': []}],
                    settings={'mode': 'prune', 'noneFits': 'keep'})
        assert said == 'Imported 1 preset · rules and step-down ladder replaced'
        # a choice the page no longer offers reads as the players read it saved, unsaid: static blue noise (bns)
        assert window.presets.library.presets[0].values['post']['dither'] == 'Blue noise'
        rules, ladder = window.presets.library.rules, window.presets.ladder()
        assert len(rules) == 1 and ladder.mode == 'prune' and ladder.order[:2] == ('dither10', 'denoise_temporal')
        # a file of presets alone keeps the user's rules and ladder, and says nothing replaced
        said = load(presets=[{'id': 'b', 'name': 'Bright', 'motion': 'off'}])
        assert said == 'Imported 1 preset'
        assert window.presets.library.rules == rules and window.presets.ladder() == ladder
        assert len(window.presets.library.presets) == 2
        # only a step-down setting: it applies to the user's own steps and order, the rules stay
        said = load(**one, settings={'mode': 'ranked', 'margin': 0})
        assert said == 'Imported 1 preset · step-down ladder replaced'
        assert window.presets.library.rules == rules
        assert window.presets.ladder() == ps.replace(ladder, mode='ranked')
        said = load(**one, settings={'noneFits': 'nothing'})
        assert window.presets.ladder() == ps.replace(ladder, mode='ranked', nothing='nothing')
        # a margin alone is no step-down setting the players take
        said = load(**one, settings={'margin': 5})
        assert said == 'Imported 1 preset · 1 left out (Playback log)'
        # rules alone, as a list (even empty): the user's are replaced, and the ladder stays
        said = load(**one, rules=[])
        assert said == 'Imported 1 preset · rules replaced'
        assert window.presets.library.rules == ()
    finally:
        window.close()


def test_the_import_dialog_says_why_a_file_could_not_be_imported(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    window = youtube(tmp_path, monkeypatch)
    try:
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, *a: shown.append(text))
        for content in ('{not json', json.dumps({'kind': 'other'})):
            path = tmp_path / 'export.json'
            path.write_text(content, encoding='utf-8')
            monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(path), ''))
            window.preset_dialog('import')
            assert shown[-1].startswith('The file could not be imported: '), shown
        assert shown[-1] == 'The file could not be imported: not a presets file'
        monkeypatch.setattr(window.presets, 'import_flow', lambda path: 1 / 0)
        window.preset_dialog('import')
        assert shown[-1] == 'The file could not be imported: its contents could not be read'
        assert window.presets.library.presets == ()
    finally:
        window.close()


# ---------------------------------------------------------------- Fit to this GPU's plan
def plan(**kw):
    return qt.Plan(**{'order': qt.LADDER, 'allowed': qt.SHIPPED, **kw})


def test_the_shipped_ladder_is_the_players_order():
    default = ps.default_ladder(qt.LADDER, qt.ON_AS_SHIPPED)
    assert qt.Plan(default.order, frozenset(s for s in default.order if default.steps[s].on)) == qt.DEFAULT_PLAN
    # Sharpen off, then mpv built-in in place of Deband: on as shipped, the ladder's last two steps
    assert default.order[-2:] == ('sharpen', 'deband') and default.steps['sharpen'].on and default.steps['deband'].on
    assert not any(default.steps[s].on for s in ('bilinear', 'dither', 'denoise'))
    # the colex order of the shipped steps over the ladder is RANKED (52 combinations)
    assert qt.combinations(plan()) == qt.RANKED
    # candidates on: every shipped combination first, then each again with the candidates (in the ladder's order)
    on = qt.combinations(plan(allowed=qt.SHIPPED | {'sharpen', 'dither'}))
    assert on[:52] == qt.RANKED and len(on) == 52 * 4
    assert on[52] == ('dither',) and on[104] == ('sharpen',) and on[156] == ('sharpen', 'dither')
    # the shipped ladder: every shipped combination, then Sharpen off, then Deband's step, then both; with Motion,
    # Motion's order first all the same
    shipped = qt.combinations(qt.DEFAULT_PLAN)
    assert shipped[:52] == qt.RANKED and (shipped[52], shipped[104], shipped[156]) == (
        ('sharpen',), ('deband',), ('deband', 'sharpen'))     # each combination in pipeline order
    moving = qt.combinations(qt.DEFAULT_PLAN, motion=True)
    assert moving[:52] == qt.MOTION_RANKED and moving[52] == ('sharpen',)


def test_a_lock_or_a_step_turned_off_is_never_taken():
    cost = qt.Costs(9.9, 7.0, 1.4, 0.6)
    budget = 1000 / 120
    assert qt.decide(cost, budget, UP2).steps == ('double',)
    no_double = plan(allowed=qt.SHIPPED - {'double', 'max', 'stream'})
    # without Double nothing the plan allows makes the frame fit: nothing is given up; with the ladder's 'most',
    # every allowed step that saves is taken, and Double is still not one of them
    assert qt.decide(cost, budget, UP2, plan=no_double) == qt.Decision((), False, 9.9)
    most = qt.decide(cost, budget, UP2, plan=plan(allowed=no_double.allowed, nothing='most'))
    assert not most.fits and most.steps == ('restore_chroma', 'restore')
    # nothing it allows makes the frame fit: nothing is given up, or (the ladder's 'most') every step that saves
    hopeless = qt.Costs(13.5, 2.0, 2.5, 1.0)
    assert qt.decide(hopeless, budget, UP2).steps == ()
    most = qt.decide(hopeless, budget, UP2, plan=plan(nothing='most'))
    assert not most.fits and most.steps == ('restore_chroma', 'restore', 'double')


def test_the_ladders_other_modes():
    budget = 1000 / 120                               # 8.33 ms
    # no Double: Denoise without Temporal saves Temporal's 0.5 ms, Restore luma only 0.4, Restore off 0.6 more
    cost = qt.Costs(9.2, 0.0, 1.0, 0.4, temporal=0.5)
    assert qt.decide(cost, budget).steps == ('denoise_temporal', 'restore_chroma')   # ranked: the players' order
    # the least total loss (dB): Restore off with luma only (0.27 + 0.56) before Denoise without Temporal with
    # luma only (0.48 + 0.56)
    least = qt.decide(cost, budget, plan=plan(mode='least'))
    assert least.steps == ('restore_chroma', 'restore') and least.fits
    # in the ladder's order until it fits
    order = ('restore_chroma', 'restore', 'denoise_temporal') + tuple(
        s for s in qt.LADDER if s not in ('restore_chroma', 'restore', 'denoise_temporal'))
    assert qt.decide(cost, budget, plan=plan(mode='cumulative', order=order)).steps == ('restore_chroma', 'restore')
    # then each earlier step it no longer needs is given back, the latest first
    cost = qt.Costs(8.9, 0.0, 1.0, 0.4, temporal=0.6)
    order = ('restore_chroma', 'denoise_temporal') + tuple(
        s for s in qt.LADDER if s not in ('restore_chroma', 'denoise_temporal'))
    assert qt.decide(cost, budget, plan=plan(mode='cumulative', order=order)).steps == (
        'denoise_temporal', 'restore_chroma')
    pruned = qt.decide(cost, budget, plan=plan(mode='prune', order=order))
    assert pruned.steps == ('denoise_temporal',) and pruned.fits
    assert qt.loss('double', UP2) == pytest.approx(1.403) and qt.loss('stream') is None and qt.loss('sharpen') == 0.28


def test_the_candidate_steps_save_what_was_measured():
    cost = qt.Costs(10.0, deband=0.5, dither=0.8, denoise=2.0, sharpen=0.12, spline36=0.25, temporal=0.2,
                    builtin=0.3)
    assert qt.saving('deband', cost) == pytest.approx(0.2)                     # Deband's less the built-in's
    assert qt.saving('deband', cost._replace(builtin=0.0)) == 0.0              # no estimate, no saving
    assert qt.builtin_deband_estimate(0.5, 'vulkan', 1920*1080, 'Balanced') == pytest.approx(
        0.5 * qt.BUILTIN_DEBAND_SHARE['Balanced'])
    assert qt.saving('dither', cost) == pytest.approx(0.8 * 1.15)
    assert qt.saving('denoise_temporal', cost) == pytest.approx(0.2)
    assert qt.saving('denoise', cost, steps=('denoise_temporal', 'denoise')) == pytest.approx(1.8)
    assert qt.predict(cost, ('denoise_temporal', 'denoise')) == pytest.approx(8.0)     # all of Denoise's passes
    assert qt.saving('sharpen', cost) == pytest.approx(0.12)
    assert qt.saving('bilinear', cost) == pytest.approx(0.25 * (1 - qt.BILINEAR_SHARE))
    # where Chroma runs, Bilinear in place of Spline36 has nothing to save
    chroma = qt.Costs(10.0, chroma=1.0)
    assert qt.saving('bilinear', chroma) == 0.0
    # Dither's is off in the shipped ladder: never taken unless turned on, and then after the shipped steps;
    # Sharpen's is on as shipped, after every shipped step
    slow = qt.Costs(9.0, dither=1.0)
    assert qt.decide(slow, 1000 / 120, UP2).steps == ()
    assert qt.decide(slow, 1000 / 120, UP2, plan=plan(allowed=qt.SHIPPED | {'dither'})).steps == ('dither',)
    assert qt.decide(qt.Costs(9.0, sharpen=1.0), 1000 / 120, UP2, plan=qt.DEFAULT_PLAN).steps == ('sharpen',)
    assert qt.shown(('denoise_temporal', 'denoise', 'double')) == ('denoise', 'double')
    assert qt.value(True, ('denoise_temporal', 'denoise'), False) == 'Auto · 1 step down'
    # not ranked by a figure of their own, but Sharpen's (the midpoint of what its Auto strength measured)
    assert all(qt.loss(step) is None for step in qt.CANDIDATES if step != 'sharpen')
    for name in qt.STEP_NAMES.values():
        assert 'Lux Acris' not in name


def test_a_cache_entry_from_before_the_candidates_reads_as_their_stages_not_measured():
    entry = qt.Costs(9.0, 3.0)._asdict()
    for field in ('deband', 'dither', 'denoise', 'sharpen', 'spline36', 'temporal', 'builtin'):
        entry.pop(field)
    assert qt._costs(entry) == qt.Costs(9.0, 3.0)


# ---------------------------------------------------------------- both players
def youtube(tmp_path, monkeypatch, name='player', settings=None):
    from PySide6.QtCore import QSettings
    from test_youtube_parity import make_youtube
    if settings is not None:
        values = QSettings(str(tmp_path / f'{name}.ini'), QSettings.Format.IniFormat)
        for key, value in settings.items():
            values.setValue(key, value)
        values.sync()
    return make_youtube(tmp_path, monkeypatch, name)


# Saved choices as a player saves them: text choices by their stored keys (config.stored_choice).
OLD = {'deband': False, 'debander': 'quality', 'sharpen': True, 'sharpener': 'high',
       'motion': 'smooth', 'dither': 'ed', 'gpuFit': 'keep', 'autoDefaults': True,
       'rescalePolicy': json.dumps({'chroma': 'spline36'})}


def saved(window):
    from luxacris import preset_player
    return preset_player.picture_values(window)


def test_a_new_wording_of_a_menu_label_keeps_the_saved_choice(tmp_path, monkeypatch):
    """Choices are saved by their keys, not their menu labels: a label worded anew in a later build still
    finds the saved choice, in the settings and in the presets' data. A saved value no choice has is said,
    and the default runs."""
    from PySide6.QtCore import QSettings
    from luxacris import config, preset_player
    window = youtube(tmp_path, monkeypatch)
    try:
        window.set_picture({'restorer': 'Restore · compressed video', 'dither': 'Blue noise'})
        window.presets.save_values(preset_player.window_values(window))       # Save to preset (Defaults)
    finally:
        window.close()
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    assert not settings.contains('restorer') and not settings.contains('dither')
    defaults = json.loads(settings.value('presets/defaults'))['values']['post']
    assert defaults['restorer'] == 'compressed' and defaults['dither'] == 'temporal'
    monkeypatch.delitem(config.RESTORERS, 'Restore · compressed video')
    monkeypatch.setitem(config.RESTORERS, 'Restore · for compressed video', 'compressed')
    from luxacris.browser_protocol import PICTURE
    monkeypatch.setitem(PICTURE, 'restorer', tuple(config.RESTORERS))     # the newer build's available labels
    again = youtube(tmp_path, monkeypatch)
    try:
        assert again.restorer.currentText() == 'Restore · for compressed video'
        assert again.presets.defaults.values['post']['restorer'] == 'Restore · for compressed video'
        assert again.dither.currentText() == 'Blue noise'
    finally:
        again.close()
    settings.setValue('dither', 'retired')
    settings.sync()
    third = youtube(tmp_path, monkeypatch)
    try:
        assert third.dither.currentText() == config.DEFAULT_DITHER
        assert 'Player: Dithering: the saved choice retired is not offered, Auto runs' in third.backend.last_log
    finally:
        third.close()


def test_a_saved_static_blue_noise_reads_as_blue_noise(tmp_path, monkeypatch):
    """Static blue noise is no longer a choice: a setting and a preset's value saved as it read as Blue noise, its
    family, and nothing is said."""
    from PySide6.QtCore import QSettings
    from luxacris import preset_player
    window = youtube(tmp_path, monkeypatch)
    try:
        window.set_picture({'dither': 'Blue noise'})
        window.presets.save_values(preset_player.window_values(window))       # Save to preset (Defaults)
    finally:
        window.close()
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    saved = json.loads(settings.value('presets/defaults'))
    assert saved['values']['post']['dither'] == 'temporal'
    saved['values']['post']['dither'] = 'static'
    settings.setValue('presets/defaults', json.dumps(saved))
    settings.setValue('dither', 'static')
    settings.sync()
    again = youtube(tmp_path, monkeypatch)
    try:
        assert again.presets.defaults.values['post']['dither'] == 'Blue noise'
        assert again.dither.currentText() == 'Blue noise'
        assert again.backend.last_log == ''     # mpv does not start here: the log holds all the player says
    finally:
        again.close()


@pytest.mark.parametrize('player', ['youtube', 'local'])
def test_saved_choices_become_the_defaults_preset_unchanged(tmp_path, monkeypatch, player):
    from PySide6.QtCore import QSettings
    from test_local_player import make_window
    if player == 'youtube':
        window = youtube(tmp_path, monkeypatch, settings=OLD)
        path = tmp_path / 'player.ini'
    else:
        window, _ = make_window(tmp_path, monkeypatch, settings=OLD)
        path = tmp_path / 'local.ini'
    try:
        before = saved(window)
        assert before['deband'] is False and before['sharpener'] == 'High' and before['motion'] == 'Smooth'
        assert window.rescale_policy.chroma == 'spline36'
        presets = window.presets
        assert presets.migrated and presets.effect == ps.DEFAULTS and not presets.changed()
        assert presets.defaults.values['post'] == before
        assert presets.row_value() == 'Defaults'
        assert 'Player: Presets: your picture choices are the Defaults preset' in window.backend.last_log
    finally:
        window.close()
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    # the saved choices an older build reads are as they were; the preset is kept beside them
    for key, value in OLD.items():
        if key != 'autoDefaults':
            assert str(settings.value(key)).lower() == str(value).lower(), key
    assert json.loads(settings.value('presets/defaults'))['values']['post']['motion'] == 'smooth'
    # the next start reads the preset, not a new migration
    if player == 'youtube':
        again = youtube(tmp_path, monkeypatch)
    else:
        again, _ = make_window(tmp_path, monkeypatch)
    try:
        assert not again.presets.migrated and saved(again) == before
    finally:
        again.close()


def test_with_native_settings_the_presets_are_shared_through_their_own_file(tmp_path, monkeypatch):
    """A player's own settings in the native format (the registry in production) share the presets through
    SHARED_SCOPE, here preset_player.SHARED_FILE (conftest: a file of the test's own), never LuxAcris\\Presets: an
    ini file of the test's own that says it is native stands in for them."""
    from PySide6.QtCore import QSettings
    from luxacris import preset_player

    # Exercise native routing even when the suite runs with a private settings directory.
    # Both shared destinations are explicit files supplied by conftest.
    from luxacris import settings_check
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', None)

    class Native(QSettings):
        def format(self):
            return QSettings.Format.NativeFormat
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=Native(str(tmp_path / 'native.ini'), QSettings.Format.IniFormat))
    try:
        assert Path(window.presets.shared.fileName()) == Path(preset_player.SHARED_FILE)
        window.presets.command({'op': 'new'})
        assert len(window.presets.library.presets) == 1
    finally:
        window.close()
    stored = QSettings(str(preset_player.SHARED_FILE), QSettings.Format.IniFormat).value(preset_player.LIBRARY_KEY)
    assert [p['name'] for p in json.loads(stored)['presets']] == ['Preset 1']


def test_a_preset_carries_the_levels_and_one_saved_before_them_runs_them_neutral(tmp_path, monkeypatch):
    """Defaults as 1.0.1 saved it holds no levels: it runs them neutral, unchanged, and a preset made with them
    brings them back; the Preset page names a changed level as its row does."""
    from PySide6.QtCore import QSettings
    from luxacris import config
    youtube(tmp_path, monkeypatch).close()              # its Defaults preset, made from the saved choices
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    defaults = json.loads(settings.value('presets/defaults'))
    for key in config.LEVELS:
        del defaults['values']['post'][key]             # as 1.0.1 saved it
    settings.setValue('presets/defaults', json.dumps(defaults))
    settings.sync()
    window = youtube(tmp_path, monkeypatch)
    try:
        presets = window.presets
        levels = (window.brightness, window.contrast, window.saturation)
        assert [box.value() for box in levels] == [0, 100, 100] and presets.changed() == {}
        window.set_picture({'brightness': 5, 'contrast': 110})
        assert presets.status() == ('In effect: Defaults · changed: Brightness: +5 (preset 0); '
                                    'Contrast: 110 % (preset 100 %)')
        presets.command({'op': 'new'})
        new = presets.effect
        presets.command({'op': 'choose', 'id': ps.DEFAULTS})
        assert [box.value() for box in levels] == [0, 100, 100]
        presets.command({'op': 'choose', 'id': new})
        assert [box.value() for box in levels] == [5, 110, 100]
    finally:
        window.close()


def test_a_named_preset_from_before_the_levels_takes_defaults_levels_unchanged(tmp_path, monkeypatch):
    """A preset 1.0.1 saved holds no levels: it runs Defaults' and reads as not changed."""
    from PySide6.QtCore import QSettings
    from luxacris import config, preset_player
    window = youtube(tmp_path, monkeypatch)
    try:
        window.set_picture({'brightness': 8, 'contrast': 120})
        window.presets.command({'op': 'save'})
        window.presets.command({'op': 'new'})
        named = window.presets.effect
    finally:
        window.close()
    shared = QSettings(str(tmp_path / preset_player.SHARED_INI), QSettings.Format.IniFormat)
    library = json.loads(shared.value(preset_player.LIBRARY_KEY))
    entry = next(p for p in library['presets'] if p['id'] == named)
    for key in config.LEVELS:
        entry['values']['post'].pop(key, None)              # as 1.0.1 saved it
    shared.setValue(preset_player.LIBRARY_KEY, json.dumps(library))
    shared.sync()
    window = youtube(tmp_path, monkeypatch)
    try:
        presets = window.presets
        presets.command({'op': 'choose', 'id': ps.DEFAULTS})
        presets.command({'op': 'choose', 'id': named})
        assert (window.brightness.value(), window.contrast.value(), window.saturation.value()) == (8, 120, 100)
        assert presets.changed() == {}
    finally:
        window.close()


def test_a_change_with_nothing_playing_is_the_presets_change_until_saved_or_dropped(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    window = youtube(tmp_path, monkeypatch)
    try:
        presets = window.presets
        window.set_picture({'deband': False})
        assert presets.changed() == {'post': {'deband': False}} and presets.row_value() == 'Defaults · changed'
        assert presets.defaults.values['post']['deband'] is True          # an ordinary change never edits it
        assert presets.status() == 'In effect: Defaults · changed: Debanding: Off (preset On)'
        presets.command({'op': 'back'})
        assert window.deband.isChecked() and not presets.changed()
        window.set_picture({'deband': False})
        presets.command({'op': 'save'})
        assert presets.defaults.values['post']['deband'] is False and not presets.changed()
        # a new preset from the choices in effect, chosen; Defaults keeps its own
        window.set_picture({'sharpen': False})
        presets.command({'op': 'new'})
        new = presets.effect
        assert new != ps.DEFAULTS and presets.chosen == new and presets.name() == 'Preset 1'
        assert presets.get(new).values['post']['sharpen'] is False and not presets.changed()
        assert presets.defaults.values['post']['sharpen'] is True
        # choosing Defaults puts its values in effect; the new preset's change waits for it
        window.set_picture({'motion': 'Smooth'})
        presets.command({'op': 'choose', 'id': ps.DEFAULTS})
        assert window.sharpen.isChecked() and window.motion.currentText() != 'Smooth'
        assert presets.changed(new) == {'post': {'motion': 'Smooth'}}
        presets.command({'op': 'choose', 'id': new})
        assert window.motion.currentText() == 'Smooth' and presets.changed() == {'post': {'motion': 'Smooth'}}
    finally:
        window.close()
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    assert settings.value('presets/chosen') == new and settings.value(f'working/{new}/motion') == 'smooth'
    assert not settings.contains(f'working/{new}/sharpen')
    again = youtube(tmp_path, monkeypatch)
    try:
        assert again.presets.effect == new and again.presets.changed() == {'post': {'motion': 'Smooth'}}
    finally:
        again.close()


def test_two_open_players_never_undo_each_others_preset_edits(tmp_path, monkeypatch):
    from test_local_player import make_window
    one = youtube(tmp_path, monkeypatch)
    two, _ = make_window(tmp_path, monkeypatch)
    try:
        assert one.presets.shared.fileName() == two.presets.shared.fileName()
        one.presets.command({'op': 'new'})
        first = one.presets.effect
        two.presets.command({'op': 'new'})           # it reads the other's first: both are kept
        second = two.presets.effect
        assert {p.id for p in two.presets.library.presets} == {first, second}
        one.presets.command({'op': 'lock', 'stage': 'double', 'on': True})
        two.presets.command({'op': 'rule', 'condition': 'sd', 'preset': second})
        one.presets.sync()
        assert one.presets.get(first).locks == {'double'} and ps.rule_for(one.presets.library.rules, 'sd')
        two.presets.sync()
        assert two.presets.get(first).locks == {'double'}
        one.presets.command({'op': 'delete', 'id': second})
        two.presets.sync()
        assert two.presets.get(second) is None and two.presets.effect == ps.DEFAULTS
        assert ps.rule_for(two.presets.library.rules, 'sd') is None
    finally:
        one.close()
        two.close()



@pytest.mark.parametrize('already_selected', [False, True])
def test_consecutive_videos_keep_the_rules_preset_without_switching_twice(tmp_path, monkeypatch, already_selected):
    window = youtube(tmp_path, monkeypatch)
    try:
        window.set_picture({'sharpen': False})
        model = window.presets
        model.command({'op': 'new'})
        named = model.effect
        if not already_selected:
            model.command({'op': 'choose', 'id': ps.DEFAULTS})
        model.command({'op': 'rule', 'condition': 'sd', 'preset': named})
        toggles, notes, messages = [], [], []
        window.sharpen.toggled.connect(toggles.append)
        monkeypatch.setattr(window, '_player_note', notes.append)
        monkeypatch.setattr(window, 'show_text', lambda text, *_: messages.append(text))
        for index in range(2):
            window.source = f'https://www.youtube.com/watch?v=fixture000{index}'
            window._event({'event': 'start-file'})
            window.video_params = {'w': 720, 'h': 576, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
            window.scale_state = Scaling((720, 576), (1920, 1080))
            model.video_known()
            switch = index == 0 and not already_selected
            assert toggles == ([False] if switch else [])
            assert [n for n in notes if n.startswith('Presets:')] == (
                [f'Presets: {model.name()} (rule: Source 576p or less)'] if switch else [])
            assert [m for m in messages if m.startswith('Preset:')] == ([f'Preset: {model.name()}'] if switch else [])
            assert model.effect == named and 'by rule' in model.row_value()
            toggles.clear()
            notes.clear()
            messages.clear()
    finally:
        window.close()


def test_a_rule_chooses_the_videos_preset_and_its_own_choices_stay_on_top(tmp_path, monkeypatch, media):
    from test_local_film import film_window
    from test_local_player import load
    folder, files = media
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        presets = window.presets
        window.set_picture({'sharpen': False})
        presets.command({'op': 'new'})                          # 'Preset 1': Sharpening off
        sd = presets.effect
        presets.command({'op': 'choose', 'id': ps.DEFAULTS})
        presets.command({'op': 'rule', 'condition': 'sd', 'preset': sd})
        assert window.sharpen.isChecked()
        load(window, fake, files['Ep 1.mkv'])
        window.set_picture({'deband': False})                   # this video's own choice
        window.video_params = {'w': 720, 'h': 576, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
        window.scale_state = Scaling((720, 576), (1920, 1080))
        presets.video_known()
        assert presets.effect == sd and presets.rule is not None and presets.row_value() == 'Preset 1 · by rule'
        assert not window.sharpen.isChecked() and not window.deband.isChecked()    # the video's own stays
        assert film.own() == {'post': {'deband': False}}
        assert 'Player: Presets: Preset 1 (rule: Source 576p or less)' in window.backend.last_log
        # home: the preset chosen in the menu is in effect again
        window.close_file()
        assert presets.effect == ps.DEFAULTS and window.sharpen.isChecked() and window.deband.isChecked()
    finally:
        window.close()


@pytest.mark.parametrize('condition, late', [
    ('hdr_out', lambda w: setattr(w, 'target_params', {'gamma': 'pq'})),
    ('hdr', lambda w: setattr(w, 'dv_profile', 8)),
    ('d3d11', lambda w: setattr(w, 'gpu_context', 'd3d11')),
    ('fast', lambda w: setattr(w, 'display_fps', 120.0)),
])
def test_a_rule_whose_field_is_known_late_chooses_then_and_says_so_on_screen(tmp_path, monkeypatch, condition,
                                                                             late):
    """A field a rule asks about may be known only after the first frame (the output's signal, Dolby Vision,
    the GPU interface, the display's rate): the rules choose again once it is known, and the switch is said
    on the picture (Preset: <name>) as well as in the Playback log."""
    from luxacris import preset_player
    window = youtube(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(preset_player, 'RECHECK_S', 0.0)
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, *a: shown.append(text))
        presets = window.presets
        window.set_picture({'sharpen': False})
        presets.command({'op': 'new'})                          # 'Preset 1'
        late_id = presets.effect
        presets.command({'op': 'choose', 'id': ps.DEFAULTS})
        presets.command({'op': 'rule', 'condition': condition, 'preset': late_id})
        for name in ('target_params', 'dv_profile', 'display_fps'):
            setattr(window, name, None)
        window.gpu_context = None
        window.video_fps = 24.0
        window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
        window.scale_state = Scaling((1920, 1080), (1920, 1080))
        if condition == 'hdr':
            window.video_params = {**window.video_params, 'gamma': None}
        presets.video_known()
        assert presets.effect == ps.DEFAULTS and condition in {k for k, (_, cl) in ps.CONDITIONS.items()
                                                              for c in cl if c[0] in presets.unknown}
        shown.clear()
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': False})
        assert presets.effect == ps.DEFAULTS                # nothing new is known: nothing chosen again
        late(window)
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': False})
        assert presets.effect == late_id and presets.rule is not None, condition
        assert 'Preset: Preset 1' in shown
        assert 'Player: Presets: Preset 1 (rule: ' in window.backend.last_log
        # a rule edited while the video plays: said on screen too
        shown.clear()
        presets.command({'op': 'rule', 'condition': condition, 'preset': None})
        assert presets.effect == ps.DEFAULTS and shown.count('Preset: Defaults') == 1
    finally:
        window.close()


@pytest.mark.parametrize('before_first_frame', [False, True])
def test_a_preset_chosen_by_hand_holds_for_the_video_over_a_late_field(tmp_path, monkeypatch, before_first_frame):
    """The rule "HDR output → Preset 1" cannot hold while the output is unknown: Defaults is in effect; the viewer
    then picks Preset 2. When the output becomes known the rules do not choose over that pick for this video;
    the next video's rules choose again."""
    from luxacris import preset_player
    window = youtube(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(preset_player, 'RECHECK_S', 0.0)
        presets = window.presets
        window.set_picture({'sharpen': False})
        presets.command({'op': 'new'})
        x = presets.effect
        window.set_picture({'deband': False})
        presets.command({'op': 'new'})
        y = presets.effect
        presets.command({'op': 'choose', 'id': ps.DEFAULTS})
        presets.command({'op': 'rule', 'condition': 'hdr_out', 'preset': x})
        window.target_params = None
        window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
        if not before_first_frame:
            window.scale_state = Scaling((1920, 1080), (1920, 1080))
            presets.video_known()
            assert presets.effect == ps.DEFAULTS and 'out' in presets.unknown
        presets.command({'op': 'choose', 'id': y})
        if before_first_frame:
            window.scale_state = Scaling((1920, 1080), (1920, 1080))
            presets.video_known()
        window.target_params = {'gamma': 'pq'}
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': False})
        assert presets.effect == y and presets.rule is None
        # the next video: the rules choose again, and the late field applies them
        presets.file_changed()
        presets.video_known()
        assert presets.effect == x and presets.rule is not None
    finally:
        window.close()


def test_an_imported_rule_is_removed_by_what_it_is_never_by_its_place(tmp_path, monkeypatch):
    window = youtube(tmp_path, monkeypatch)
    try:
        presets = window.presets
        presets.command({'op': 'new'})
        pid = presets.effect
        a = ps.Rule((('srcH', '>=', 1000), ('fps', '>', 50)), pid)
        b = ps.Rule((('srcH', '<', 700), ('fps', '>', 50)), pid)
        presets.library = ps.replace(presets.library, rules=(a, b))
        from luxacris import preset_menu
        rows = [r for r in preset_menu.rows(presets, 'preset_rules') if r.get('title', '').startswith('Remove: ')]
        change = rows[1]['change']
        presets.library = ps.replace(presets.library, rules=(b,))      # the other player removed `a` meanwhile
        presets.command(dict(change))
        assert presets.library.rules == ()
        presets.library = ps.replace(presets.library, rules=(a,))
        presets.command(dict(change))                                   # `b` is gone: nothing else goes
        assert presets.library.rules == (a,)
        from luxacris import browser_protocol
        assert browser_protocol.validate_preset(json.loads(json.dumps(change))) == json.loads(json.dumps(change))
        with pytest.raises(ValueError):
            browser_protocol.validate_preset({'op': 'unrule', 'when': [['srcH', '>=', 'x']], 'preset': pid})
    finally:
        window.close()


def test_fit_to_this_gpu_follows_the_presets_locks_and_the_ladder(tmp_path, monkeypatch):
    window = youtube(tmp_path, monkeypatch)
    try:
        presets = window.presets
        assert presets.plan() == qt.DEFAULT_PLAN
        presets.command({'op': 'lock', 'stage': 'double', 'on': True})
        assert {'double', 'max', 'stream'}.isdisjoint(presets.plan().allowed)
        assert presets.held('double') == 'Double locked in the preset Defaults'
        presets.command({'op': 'step', 'id': 'sharpen', 'on': True})
        presets.command({'op': 'when', 'id': 'sharpen', 'condition': 'shown2160'})
        assert 'sharpen' not in presets.plan().allowed            # nothing is shown yet: its condition does not hold
        assert presets.held('sharpen') == 'only when Shown at 2160p or more'
        window.scale_state = Scaling((1920, 1080), (3840, 2160))
        assert 'sharpen' in presets.plan().allowed
        presets.command({'op': 'move', 'id': 'sharpen', 'by': -1})
        assert presets.ladder().order.index('sharpen') == qt.LADDER.index('sharpen') - 1
        presets.command({'op': 'mode', 'mode': 'least'})
        presets.command({'op': 'nothing', 'nothing': 'most'})
        assert presets.plan().mode == 'least' and presets.plan().nothing == 'most'
        # a step taken before the plan allowed it no more is undone, said
        window.tier_steps = ('double',)
        presets.command({'op': 'ladder_reset'})
        presets.command({'op': 'lock', 'stage': 'double', 'on': True})
        assert window.tier_steps == ()
        assert 'Player: Fit to this GPU: Upscale in place of Double undone' in window.backend.last_log
        # only the disallowed step goes, with what builds on it; the rest stay, in the undo history too
        presets.command({'op': 'lock', 'stage': 'double', 'on': False})
        window.tier_steps = ('denoise_temporal', 'restore_chroma', 'double')
        window._tier_taken = [((), 8.3, 10.0, None), (('denoise_temporal',), 8.3, 9.0, None)]
        presets.command({'op': 'lock', 'stage': 'double', 'on': True})
        assert window.tier_steps == ('denoise_temporal', 'restore_chroma')
        assert window._tier_taken == [((), 8.3, 10.0, None), (('denoise_temporal',), 8.3, 9.0, None)]
        presets.command({'op': 'lock', 'stage': 'double', 'on': False})
        presets.command({'op': 'step', 'id': 'bilinear', 'on': True})
        window.doubler_asked = 'max'                    # Double Stream took the Double Movie of Double Max's step
        window.tier_steps = ('bilinear', 'max', 'stream')
        presets.command({'op': 'step', 'id': 'max', 'on': False})
        assert window.tier_steps == ('bilinear',)                       # Bilinear acts on no other step
        assert 'Double Movie in place of Double Max, Double Stream in place of Double Movie undone' in \
            window.backend.last_log
        # only what a step actually acted on: Double Movie asked for: Double Stream stays
        presets.command({'op': 'ladder_reset'})
        presets.command({'op': 'step', 'id': 'bilinear', 'on': True})
        window.doubler_asked = 'clean'
        window.tier_steps = ('bilinear', 'max', 'stream')
        presets.command({'op': 'step', 'id': 'max', 'on': False})
        assert window.tier_steps == ('bilinear', 'stream')
        # a step whose condition stops holding (a resize) is undone at the next property change
        from luxacris import preset_player
        monkeypatch.setattr(preset_player, 'RECHECK_S', 0.0)
        presets.command({'op': 'ladder_reset'})
        presets.command({'op': 'step', 'id': 'sharpen', 'on': True})
        presets.command({'op': 'when', 'id': 'sharpen', 'condition': 'shown2160'})
        clock = [100.0]
        monkeypatch.setattr(preset_player.time, 'monotonic', lambda: clock[0])
        replans = []
        real = window._tier_replan
        monkeypatch.setattr(window, '_tier_replan', lambda: (replans.append(window.scale_state), real())[1])

        def event(shown, after=0.1):
            clock[0] += after
            window.scale_state = Scaling((1920, 1080), shown)
            window._event({'event': 'property-change', 'name': 'eof-reached', 'data': False})
        event((3840, 2160), after=1.0)
        event((3840, 2160), after=1.0)
        window.tier_steps = ('restore_chroma', 'sharpen')
        # a drag across the condition's threshold: nothing is judged while the size keeps changing
        replans.clear()
        for height in (2000, 2200, 1900, 2300, 1080):
            event((height * 16 // 9, height))
        assert replans == [] and window.tier_steps == ('restore_chroma', 'sharpen')
        event((1920, 1080), after=0.3)                   # held 0.3 s: not yet
        assert replans == []
        event((1920, 1080), after=0.3)                   # held 0.6 s: judged once
        assert replans == [Scaling((1920, 1080), (1920, 1080))]
        assert window.tier_steps == ('restore_chroma',)
        assert 'Sharpen off undone' in window.backend.last_log
    finally:
        window.close()


def test_each_candidate_step_taken_is_said_on_its_row_never_silent(player):
    """Off means off for the candidate steps: what runs in a stepped stage's place is named on its row or
    status, with why (tests/test_no_silent_fallbacks.py's rule); the next file starts from the choices."""
    play(player)
    player.gpu_context = 'winvk'     # Deband can step here
    player.set_picture({'deband': True, 'debander': 'Deband · detail-preserving', 'dither': 'Error diffusion',
                        'denoise': True, 'denoiseTemporal': True, 'sharpen': True, 'sharpener': 'Medium'})
    before = player.picture_values()
    for step, key, said in (('deband', 'deband', 'mpv built-in · too slow on this GPU'),
                            ('dither', 'dither', 'Blue noise · too slow on this GPU'),
                            ('denoise_temporal', 'denoise', ' · temporal too slow'),
                            ('denoise', 'denoise', 'Off · too slow on this GPU')):
        player.tier_steps = (step,)
        player.apply_picture()
        assert said in player.picture_values()[key], (step, player.picture_values()[key])
    player.tier_steps = ('deband',)
    player.apply_picture()
    assert player.deband_status == 'mpv deband · Deband too slow on this GPU'
    uncached = [n for n in player.notes if 'not cached' in n]
    assert ('Player: Fit to this GPU: the costs measured before on this GPU are not used while mpv built-in in '
            'place of Deband is taken: this chain is measured as it plays, and not cached') in uncached
    # once per file for each set of candidate steps (Denoise without Temporal is a shipped step: its chain is cached)
    assert len(uncached) == len(set(uncached)) == 3
    player.tier_steps = ('sharpen',)
    player.apply_picture()
    assert player.sharpen_status == 'Sharpening off · too slow on this GPU'
    player.tier_steps = ('denoise',)
    player.apply_picture()
    assert player.denoise_status == 'Noise reduction off · Denoise too slow on this GPU'
    player.rescale_policy = player.rescale_policy._replace(chroma='spline36')
    player.tier_steps = ('bilinear',)
    player.apply_picture()
    assert player._chroma_scaler() == 'bilinear' and player.props.get('cscale') == 'bilinear'
    assert player._chroma_line().endswith(' · Spline36 too slow on this GPU')
    player.tier_steps = ()
    player.apply_picture()
    assert player._chroma_scaler() == 'spline36' and 'too slow' not in player._chroma_line()
    keys = ('deband', 'dither', 'denoise', 'sharpen')
    assert {k: player.picture_values()[k] for k in keys} == {k: before[k] for k in keys}
    assert 'too slow' not in player.deband_status + player.sharpen_status + player.denoise_status


# ---------------------------------------------------------------- the menus
def test_the_post_processing_page_leads_with_the_preset_and_its_pages_render(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QPushButton
    from luxacris import preset_menu
    from luxacris.player_ui import picture_rows
    window = youtube(tmp_path, monkeypatch)
    try:
        post = picture_rows(window, 'post')
        assert post[0]['title'] == 'Preset' and post[0]['page'] == 'presets' and post[0]['value'] == 'Defaults'
        for page in preset_menu.PAGES:
            rows = preset_menu.rows(window.presets, page)
            assert rows, page
            assert preset_menu.PARENTS[page] in (*preset_menu.PAGES, 'post')
        menu = window.settings_menu
        window.set_picture({'deband': False})
        menu.open_page('presets')
        titles = [b.property('title') for b in menu.page_widgets(QPushButton) if b.property('title')]
        assert titles[:4] == ['Preset', 'Defaults', 'Save to preset', 'Back to preset']
        assert 'Never step down' in titles and 'Step-down ladder' in titles and 'Import presets from a file…' in titles
        next(b for b in menu.page_widgets(QPushButton) if b.property('title') == 'Save to preset').click()
        assert window.presets.defaults.values['post']['deband'] is False and menu.page == 'presets'
        menu.open_page('fit_step_sharpen')
        titles = [b.property('title') for b in menu.page_widgets(QPushButton) if b.property('title')]
        assert 'On' in titles and 'Move earlier' in titles and 'Shown at 2160p or more' in titles
        assert window.presets.ladder().steps['sharpen'].on          # on as shipped: the click turns it off
        next(b for b in menu.page_widgets(QPushButton) if b.property('title') == 'On').click()
        assert not window.presets.ladder().steps['sharpen'].on and menu.page == 'fit_step_sharpen'
        menu.go_back()
        assert menu.page == 'fit_ladder'
        menu.hide()
        # the browser gets the pages when it shows them, without the desktop-only rows
        model = preset_menu.page_model(window.presets, 'presets')
        assert model['action'] == 'preset' and model['parent'] == 'post'
        assert not any(r['kind'] == 'command' for r in model['rows'])
    finally:
        window.close()


def test_motions_row_on_never_step_down_is_greyed_saying_why(tmp_path, monkeypatch):
    """Motion has no lock (it steps first, by its own rule): its row on Never step down is greyed and says so itself,
    in short beside it and whole as its tip (design 10 R6), in the data the browser renders and the gear menu."""
    from PySide6.QtWidgets import QPushButton
    from luxacris import preset_menu
    window = youtube(tmp_path, monkeypatch)
    try:
        row = preset_menu.rows(window.presets, 'preset_locks')[-1]
        assert (row['title'], row['enabled'], row['value'], row['tip']) == (
            'Motion', False, 'Steps first, no lock', preset_menu.MOTION_ROW)
        menu = window.settings_menu
        menu.open_page('preset_locks')
        button = next(b for b in menu.page_widgets(QPushButton) if b.property('title') == 'Motion')
        assert (button.isEnabled(), button.toolTip(), button.accessibleName()) == (
            False, preset_menu.MOTION_ROW, 'Motion Steps first, no lock')
        menu.hide()
    finally:
        window.close()


def test_the_browsers_presets_page_takes_in_the_other_players_edits(tmp_path, monkeypatch):
    """As the gear menu's: a presets page the in-page menu shows has the other player's edits."""
    import os
    from luxacris.browser_bridge import BrowserBridge
    from test_local_player import make_window
    one = youtube(tmp_path, monkeypatch)
    two, _ = make_window(tmp_path, monkeypatch)
    bridge = None
    try:
        bridge = BrowserBridge(one, name=f'luxacris-presets-{os.getpid()}-{id(one)}')
        one.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
        two.presets.command({'op': 'new'})
        rows = bridge.handle({'action': 'status', 'page': 'presets'})['pages']['presets']['rows']
        assert two.presets.name() in [r.get('title') for r in rows]
    finally:
        if bridge is not None:
            bridge.close()
        one.close()
        two.close()


def test_the_browser_asks_for_a_presets_page_and_sends_its_commands(tmp_path, monkeypatch):
    import os
    from luxacris.browser_bridge import BrowserBridge
    from luxacris.browser_protocol import validate
    window = youtube(tmp_path, monkeypatch)
    bridge = None
    try:
        bridge = BrowserBridge(window, name=f'luxacris-presets-{os.getpid()}-{id(window)}')
        window.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
        bridge.page_video = 'aqz-KE-bpKQ'  # as a page's hand-over of it, whose open records it
        window.loaded = True
        video = bridge.overlay_state()['video']
        reply = bridge.handle({'action': 'page', 'video': video, 'value': 'presets', 'page': 'presets'})
        assert reply['pages']['presets']['title'] == 'Preset' and 'menu' not in reply
        # A command's reply carries the page named, the one shown after it (not its value's, an older extension's).
        reply = bridge.handle({'action': 'preset', 'video': video, 'value': {'change': {'op': 'new'}, 'page': None},
                               'page': 'presets', 'pageRevision': reply['pages']['presets']['revision']})
        assert len(window.presets.library.presets) == 1 and list(reply['pages']) == ['presets']
        assert any(r.get('title') == window.presets.library.presets[0].name for r in reply['pages']['presets']['rows'])
        # An older extension names the page in the command's value.
        reply = bridge.handle({'action': 'preset', 'video': video, 'value': {'change': {'op': 'new'}, 'page': 'presets'}})
        assert len(window.presets.library.presets) == 2 and reply['pages']['presets']['rows'] and 'menu' in reply
        for bad in ({'op': 'rename', 'id': 'defaults', 'name': 'x'}, {'op': 'choose', 'id': '../x'},
                    {'op': 'lock', 'stage': 'nope', 'on': True}, {'op': 'move', 'id': 'sharpen', 'by': 5},
                    {'op': 'step', 'id': 'sharpen', 'on': 1}, {'op': 'save', 'extra': 1}):
            with pytest.raises(ValueError):
                validate({'action': 'preset', 'video': video, 'value': {'change': bad, 'page': None}})
        with pytest.raises(ValueError):
            validate({'action': 'page', 'video': video, 'value': 'subtitles'})      # the extension's own page
    finally:
        if bridge is not None:
            bridge.close()
        window.close()


def test_the_defaults_preset_holds_motions_auto(tmp_path, monkeypatch, media, shipped_display_defaults):
    """A fresh install's Defaults preset holds Motion's Auto in both players: the level Auto
    gives is no change to the preset. A preset that holds a level puts it in effect, and the preset that holds
    Auto brings Auto back. Closing saves Auto as `auto`, in the choices and in the preset."""
    from PySide6.QtCore import QSettings
    from PySide6.QtTest import QTest
    from luxacris import local_refresh
    from test_local_player import load, make_window
    from test_refresh_rate import FakeModes, pictures
    display = FakeModes(rates=(60,))
    monkeypatch.setattr(local_refresh, 'SYSTEM', display)
    folder, files = media
    browser = youtube(tmp_path, monkeypatch)
    try:
        assert browser.presets.defaults.values['post']['motion'] == 'Auto' and browser.motion_auto
    finally:
        browser.close()
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        presets = window.presets
        assert presets.defaults.values['post']['motion'] == 'Auto' and window.motion_auto
        assert not presets.changed() and presets.row_value() == 'Defaults'
        window.set_picture({'motion': 'Smooth'})                # nothing playing: the preset's change
        assert presets.changed() == {'post': {'motion': 'Smooth'}} and not window.motion_auto
        presets.command({'op': 'new'})                          # Preset 1: Smooth
        smooth = presets.effect
        presets.command({'op': 'choose', 'id': ps.DEFAULTS})
        assert window.motion_auto and window.motion.currentText() == 'Off' and not presets.changed()
        load(window, fake, files['Ep 1.mkv'])
        pictures(window, fake, 23.976)
        QTest.qWait(1)
        assert window.motion.currentText() == 'Remove judder' and window.motion_auto
        assert not presets.changed() and presets.row_value() == 'Defaults'
        presets.command({'op': 'choose', 'id': smooth})
        assert not window.motion_auto and window.motion.currentText() == 'Smooth'
        presets.command({'op': 'choose', 'id': ps.DEFAULTS})
        QTest.qWait(1)
        assert window.motion_auto and window.motion.currentText() == 'Remove judder'
        assert window.motion_mode == 'Smooth'           # the switch's kept mode stays the viewer's
    finally:
        window.close()
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    assert not settings.contains('motion')
    assert json.loads(settings.value('presets/defaults'))['values']['post']['motion'] == 'auto'
