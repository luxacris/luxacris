# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""luxacris/shader_forms.py: a plugin's shader file in its form before the film grain and in its form after
a Dolby Vision full enhancement layer."""
import pytest

from luxacris import shader_forms, shader_write


def test_before_grain_moves_a_plane_shader_before_the_film_grain():
    """Each plane stage the directives and the header name, and the GLSL names of those textures, become the
    stage before the grain; the frames ahead and the other stages keep their names."""
    text = ('// Probe\n// Hooks: LUMA CHROMA CHROMA_SCALED\n// Reads: LUMA NEXT_LUMA\n'
            '//!HOOK LUMA\n//!BIND HOOKED\n//!BIND NEXT_LUMA\n//!SAVE GUIDE\n//!WHEN LUMA.w 100 >\n//!DESC p 1\n'
            'vec4 hook() { return LUMA_tex(LUMA_pos) + NEXT_LUMA_tex(NEXT_LUMA_pos) * NEXT_LUMA_valid; }\n\n'
            '//!HOOK CHROMA\n//!BIND HOOKED\n//!BIND LUMA\n//!BIND GUIDE\n//!WIDTH LUMA.w\n//!DESC p 2\n'
            'vec4 hook() { return HOOKED_tex(HOOKED_pos) * LUMA_mul; } // LUMA\n\n'
            '//!HOOK CHROMA_SCALED\n//!BIND HOOKED\n//!DESC p 3\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n')
    assert shader_forms.before_grain(text) == (
        '// Probe\n// Hooks: LUMA_PREGRAIN CHROMA_PREGRAIN CHROMA_SCALED\n// Reads: LUMA_PREGRAIN NEXT_LUMA\n'
        '//!HOOK LUMA_PREGRAIN\n//!BIND HOOKED\n//!BIND NEXT_LUMA\n//!SAVE GUIDE\n//!WHEN LUMA_PREGRAIN.w 100 >\n'
        '//!DESC p 1\nvec4 hook() { return LUMA_PREGRAIN_tex(LUMA_PREGRAIN_pos) + NEXT_LUMA_tex(NEXT_LUMA_pos) * '
        'NEXT_LUMA_valid; }\n\n'
        '//!HOOK CHROMA_PREGRAIN\n//!BIND HOOKED\n//!BIND LUMA_PREGRAIN\n//!BIND GUIDE\n//!WIDTH LUMA_PREGRAIN.w\n'
        '//!DESC p 2\nvec4 hook() { return HOOKED_tex(HOOKED_pos) * LUMA_PREGRAIN_mul; } // LUMA\n\n'
        '//!HOOK CHROMA_SCALED\n//!BIND HOOKED\n//!DESC p 3\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n')
    assert shader_forms.before_grain('//!HOOK MAIN\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n') \
        == '//!HOOK MAIN\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n'


def test_before_grain_leaves_the_other_header_fields_and_its_version_follows_its_rules():
    """Only the interface fields of the header are renamed (a Param's words stay). The moved file's name carries
    BEFORE_GRAIN_VERSION: a change to the rewrite changes this text, and then the version must change with it,
    or players keep the files the earlier rule wrote."""
    import hashlib
    text = ('// Probe\n// Hooks: LUMA\n// Writes: LUMA\n// Param: s (LUMA strength)\n'
            '//!HOOK LUMA\n//!BIND HOOKED\n//!BIND NEXT_LUMA\n//!WHEN LUMA.w 100 >\n//!WIDTH CHROMA.w\n'
            'vec4 hook() { return LUMA_tex(LUMA_pos) + RGB_texOff(0) + NEXT_LUMA_tex(NEXT_LUMA_pos); } // LUMA\n')
    moved = shader_forms.before_grain(text)
    assert '// Param: s (LUMA strength)\n' in moved and '// Writes: LUMA_PREGRAIN\n' in moved
    pinned = {1: 'eb4a955d1b68'}
    digest = hashlib.sha256(moved.encode()).hexdigest()[:12]
    assert pinned.get(shader_forms.BEFORE_GRAIN_VERSION) == digest, digest
    assert shader_forms.BEFORE_GRAIN_SUFFIX.endswith(str(shader_forms.BEFORE_GRAIN_VERSION))


def test_the_shader_before_the_grain_is_written_once_beside_its_source(tmp_path, monkeypatch):
    source = tmp_path / 'deband-abc123.glsl'
    source.write_text('//!HOOK LUMA\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n',
                      encoding='utf-8')
    path = shader_forms.before_grain_path(source)
    assert path == tmp_path / f'deband-abc123{shader_forms.BEFORE_GRAIN_SUFFIX}.glsl' and not path.exists()
    assert shader_forms.before_grain_file(source) == path
    assert path.read_text(encoding='utf-8').startswith('//!HOOK LUMA_PREGRAIN\n')
    monkeypatch.setattr(shader_forms, 'write_once', lambda *_: pytest.fail('written again'))
    assert shader_forms.before_grain_file(source) == path
    assert shader_forms.before_grain_file(source, on=False) == source == shader_forms.before_grain_path(source, False)


@pytest.mark.parametrize('plugin', ['denoise', 'denoise-temporal', 'deband', 'restore', 'restore-xdbl'])
def test_denoise_restore_and_deband_move_before_the_grain_whole(tmp_path, plugin):
    """Every hook of the three plugins' shaders moves, the next frame's planes stay bound, and the header still
    says what the passes do."""
    from luxacris import denoise as dnz, pmp_deband, rca
    if plugin.startswith('denoise'):
        strength = next(s for s in dnz.STRENGTHS if s.endswith('temporal') == plugin.endswith('temporal'))
        path = dnz.shader_file(dnz.VideoFormat(1280, 720, 10, (2, 2)), strength, tmp_path)
    elif plugin == 'deband':
        path = pmp_deband.shader_file(pmp_deband.VideoFormat(1280, 720, 10, (2, 2)), 'quality', tmp_path)
    else:
        path = rca.shader_file(rca.VideoFormat(1280, 720, 10, (2, 2)), 'detail', tmp_path,
                               'OUTPUT.w 3000 >' if plugin.endswith('xdbl') else '')
    before, text = path.read_text(encoding='utf-8'), shader_forms.before_grain_file(path).read_text(encoding='utf-8')
    hooks = {line.split()[1] for line in text.splitlines() if line.startswith('//!HOOK ')}
    assert hooks == {'LUMA_PREGRAIN', 'CHROMA_PREGRAIN'}
    assert ('NEXT_LUMA' in text) == ('NEXT_LUMA' in before) == (plugin == 'denoise-temporal')
    head, passes = shader_write.read_header(text), shader_write.hook_interface(shader_write.passes(text))
    assert all(head[key] == ' '.join(passes[key]) for key in ('Hooks', 'Reads', 'Writes'))


def test_after_layer_runs_a_plane_shader_on_the_picture_with_the_dolby_vision_layer():
    """Each LUMA and CHROMA pass hooks the stage after the layer and reads (and, where it wrote its plane, saves)
    the luma saved from the stage, or the chroma reduced to its siting; a last pass adds what they changed. Every
    //!WHEN is the luma's gate on the stage, and the header follows the passes. The form's passes and textures
    are named by the shader's pass prefix (not a parameter's description), so two forms in one chain keep their
    own."""
    from luxacris.hook_gate import plane_gate
    text = ('// Probe\n// Hooks: LUMA CHROMA\n// Reads: HOOKED\n// Writes: LUMA CHROMA\n'
            '//!PARAM s\n//!DESC Strength: what the passes assume\n//!TYPE float\n1.0\n\n'
            f'//!HOOK LUMA\n{plane_gate(64, 32)}\n//!BIND HOOKED\n//!SAVE GUIDE\n//!COMPONENTS 1\n//!DESC p 1\n'
            'vec4 hook() { return HOOKED_texOff(0); }\n\n'
            '//!HOOK LUMA\n//!BIND HOOKED\n//!BIND GUIDE\n//!DESC p 2\n'
            'vec4 hook() { return HOOKED_tex(HOOKED_pos) + GUIDE_tex(GUIDE_pos); }\n\n'
            f'//!HOOK CHROMA\n{plane_gate(32, 16)}\n//!BIND HOOKED\n//!BIND LUMA\n//!WIDTH HOOKED.w\n'
            '//!HEIGHT HOOKED.h\n//!COMPUTE 8 8\n//!DESC p 3\n'
            'void hook() { imageStore(out_image, ivec2(0), texelFetch(HOOKED_raw, ivec2(0), 0) * LUMA_mul); }\n')
    out = shader_forms.after_layer(text, 64, 32, 'left')
    head, passes = shader_write.read_header(out), shader_write.hook_interface(shader_write.passes(out))
    assert head['Hooks'] == head['Writes'] == 'DOVI_COMPOSED' and head['Reads'] == 'HOOKED'
    assert all(head[key] == ' '.join(passes[key]) for key in ('Hooks', 'Reads', 'Writes'))
    blocks = out.split('//!HOOK ')[1:]
    assert len(blocks) == 6 and all(b.startswith('DOVI_COMPOSED\n') for b in blocks)
    assert all(plane_gate(64, 32) in b for b in blocks)
    assert '//!SAVE LUXACRIS_EL_P_Y0\n//!WIDTH 64\n//!HEIGHT 32\n//!COMPONENTS 1' in blocks[0]
    assert '//!SAVE LUXACRIS_EL_P_C0\n//!WIDTH 32\n//!HEIGHT 16\n//!COMPONENTS 2' in blocks[1]
    assert ('//!BIND LUXACRIS_EL_P_Y0\n//!SAVE GUIDE\n//!COMPONENTS 1\n//!DESC p 1\n//!WIDTH 64\n'
            '//!HEIGHT 32\n') in blocks[2]
    assert 'return LUXACRIS_EL_P_Y0_texOff(0);' in blocks[2]
    assert '//!SAVE LUXACRIS_EL_P_Y1\n//!COMPONENTS 1\n//!WIDTH 64\n//!HEIGHT 32\n' in blocks[3]
    assert 'LUXACRIS_EL_P_Y0_tex(LUXACRIS_EL_P_Y0_pos) + GUIDE_tex' in blocks[3]
    assert ('//!BIND LUXACRIS_EL_P_C0\n//!BIND LUXACRIS_EL_P_Y1\n//!WIDTH LUXACRIS_EL_P_C0.w\n'
            '//!HEIGHT LUXACRIS_EL_P_C0.h\n') in blocks[4]
    assert 'texelFetch(LUXACRIS_EL_P_C0_raw, ivec2(0), 0) * LUXACRIS_EL_P_Y1_mul' in blocks[4]
    assert '//!SAVE LUXACRIS_EL_P_C1\n//!COMPONENTS 2\n' in blocks[4]
    assert all(f'//!BIND LUXACRIS_EL_P_{n}\n' in blocks[5] for n in ('Y0', 'Y1', 'C0', 'C1'))
    assert 'vec2(0.0, 0.5)' in blocks[5]
    # the form's own passes and textures carry the first pass name's first word (a plugin's pass prefix)
    assert [b.split('//!DESC ')[1].splitlines()[0] for b in (blocks[0], blocks[1], blocks[5])] == [
        'P after the layer 1', 'P after the layer 2', 'P after the layer 3']
    assert '0.25 * c(o + ivec2(0, 0))' in blocks[1] and '0.125 * c(o + ivec2(-1, 1))' in blocks[1]


def test_after_layer_refuses_what_it_cannot_carry():
    from luxacris.hook_gate import plane_gate
    luma = f'//!HOOK LUMA\n{plane_gate(64, 32)}\n//!BIND HOOKED\nvec4 hook() {{ return HOOKED_tex(HOOKED_pos); }}\n'
    assert shader_forms.after_layer(luma, 64, 32, 'top-left').count('//!HOOK ') == 3      # no chroma pass
    for text, siting in ((luma, 'bottom'), (luma.replace('LUMA', 'MAIN'), 'left'),
                         (luma.replace('//!BIND HOOKED', '//!BIND NEXT_LUMA'), 'left'),
                         (luma.replace(plane_gate(64, 32), '//!WHEN OUTPUT.w 3000 >'), 'left'),
                         ('//!HOOK MAIN\n//!BIND HOOKED\n', 'left')):
        with pytest.raises(ValueError):
            shader_forms.after_layer(text, 64, 32, siting)


def test_the_form_after_the_layer_is_written_once_beside_its_source_and_its_version_follows_its_rules(
        tmp_path, monkeypatch):
    """The form's name carries AFTER_LAYER_VERSION and the siting: a change to the rewrite changes these texts (one
    per siting), and then the version must change with it, or players keep the files the earlier rule wrote."""
    import hashlib
    from luxacris.hook_gate import plane_gate
    source = tmp_path / 'deband-abc123.glsl'
    source.write_text(f'{shader_write.licence_line(shader_write.APACHE)}\n// {shader_write.COPYRIGHT}\n'
                      '//!PARAM s\n//!DESC Strength\n//!TYPE float\n1.0\n\n'
                      f'//!HOOK LUMA\n{plane_gate(64, 32)}\n//!BIND HOOKED\n//!DESC PMP 1\n'
                      'vec4 hook() { return HOOKED_tex(HOOKED_pos); }\n'
                      f'//!HOOK CHROMA\n{plane_gate(32, 16)}\n//!BIND HOOKED\n'
                      'vec4 hook() { return HOOKED_tex(HOOKED_pos); }\n', encoding='utf-8')
    digests = {}
    for siting in shader_forms.SITINGS:
        path = shader_forms.after_layer_path(source, siting)
        assert path == tmp_path / f'deband-abc123{shader_forms.AFTER_LAYER_SUFFIX}-{siting}.glsl' and not path.exists()
        assert shader_forms.after_layer_file(source, 64, 32, siting) == path
        digests[siting] = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    pinned = {4: {'left': '32c0fef5a925', 'top-left': 'c257894020d4', 'centre': '82e927af76a7'}}
    assert pinned.get(shader_forms.AFTER_LAYER_VERSION) == digests, digests
    assert shader_forms.AFTER_LAYER_SUFFIX.endswith(str(shader_forms.AFTER_LAYER_VERSION))
    monkeypatch.setattr(shader_forms, 'write_once', lambda *_: pytest.fail('written again'))
    assert shader_forms.after_layer_file(source, 64, 32, siting) == path       # the last siting's, not written again


@pytest.mark.parametrize('plugin', ['deband', 'restore'])
def test_restore_and_deband_have_a_form_after_the_layer(tmp_path, plugin):
    from luxacris import pmp_deband, rca
    if plugin == 'deband':
        path = pmp_deband.shader_file(pmp_deband.VideoFormat(1280, 720, 10, (2, 2)), 'quality', tmp_path)
    else:
        path = rca.shader_file(rca.VideoFormat(1280, 720, 10, (2, 2), True), 'detail', tmp_path)
    text = shader_forms.after_layer_file(path, 1280, 720, 'top-left').read_text(encoding='utf-8')
    assert {line.split()[1] for line in text.splitlines() if line.startswith('//!HOOK ')} == {'DOVI_COMPOSED'}
    plugin_passes = text.split('//!HOOK ')[3:-1]
    assert plugin_passes and not any('HOOKED_' in b or '//!BIND HOOKED' in b for b in plugin_passes)


def test_the_form_after_the_layer_is_gpl_3_only_and_restores_other_files_stay_apache(tmp_path):
    """The form after the layer carries the GPL-3.0-only licence line in place of its source's (its added passes
    come from this GPL-3.0-only module): Restore's form says GPL-3.0-only and nothing of Apache-2.0, and the rest of
    its header but the fields that follow the passes (the copyright line, the title, the interface) is its source's.
    Restore's plain shader and its form before the grain keep Apache-2.0. Deband's licence line comes after its
    title: its form's header is its source's but the fields that follow the passes, and reads as a header."""
    from luxacris import pmp_deband, rca
    follow = ('// Hooks: ', '// Reads: ', '// Writes: ')

    def head(text):
        return [line for line in text[:text.index('//!')].split('\n') if not line.startswith(follow)]
    restore = rca.shader_file(rca.VideoFormat(1280, 720, 10, (2, 2), True), 'detail', tmp_path)
    before = shader_forms.before_grain_file(restore)
    form = shader_forms.after_layer_file(restore, 1280, 720, 'top-left')
    plain, before, form = (p.read_text(encoding='utf-8') for p in (restore, before, form))
    apache, gpl_only = shader_write.licence_line(shader_write.APACHE), shader_write.licence_line(shader_write.GPL_ONLY)
    assert head(plain)[0] == head(before)[0] == apache and head(form) == [gpl_only, *head(plain)[1:]]
    assert shader_write.APACHE not in form
    deband = pmp_deband.shader_file(pmp_deband.VideoFormat(1280, 720, 10, (2, 2)), 'quality', tmp_path)
    plain, form = (p.read_text(encoding='utf-8') for p in (
        deband, shader_forms.after_layer_file(deband, 1280, 720, 'top-left')))
    assert head(form) == head(plain) and shader_write.read_header(form)
