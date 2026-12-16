# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""RCA's matrix-core variant (luxacris.rca.mma): what the generator writes, that the plain
shader and the doubler's shaders do not change, and how the player picks the variant:
matrix cores on Vulkan, the plain shader elsewhere, and a fallback that always says why."""
import os
import re
import struct
from pathlib import Path

import pytest

from luxacris import doubler, matrix_cores as MC, rca, shader_warmup
from luxacris.rca import mma as RM
from luxacris.rca import shader as S
from test_auto_choices import change, playing, rca_shaders
from test_shader_warmup import FakeWarmup, player  # noqa: F401


RDNA4 = MC.Device('AMD Radeon RX 9070 XT', MC.AMD, 0x7550, True, True, ((16, 16, 16, 0, 0, 1, 1, 3),))
REAL_DEVICE, REAL_PREFETCH, REAL_ANSWERED = MC.device, MC.prefetch, MC.answered    # before the routine fixtures stub them


@pytest.fixture(autouse=True)
def rdna4(monkeypatch):
    """The GPU mpv's Vulkan renderer runs on, as the allow-list sees it (no real probe)."""
    monkeypatch.setattr(MC, 'device', lambda: RDNA4)


def blocks(text):
    return [b for b in re.split(r'\n(?=//!(?:HOOK|BUFFER|PARAM))', text) if b.startswith('//!')]


def hooks(text):
    """Hook blocks by pass name, the matrix variant's ' mma' tag left out of the key."""
    return {re.search(r'//!DESC (.*?)(?: mma)?\n', b).group(1): b for b in blocks(text) if b.startswith('//!HOOK')}


def untagged(block):
    return re.sub(r'(//!DESC [^\n]*) mma\n', r'\1\n', block)


def test_matrix_cores_run_the_hidden_layers_and_chromas_first_and_last_layers():
    text = S.generate(1920, 1080, 8, mma=True)
    hk = hooks(text)
    assert list(hk) == ['RCA Y L0', 'RCA Y L1', 'RCA Y L2', 'RCA Y L3', 'RCA Y L4', 'RCA Y guide',
                        'RCA C L0', 'RCA C L1', 'RCA C L2', 'RCA C L3', 'RCA C L4']
    for name, b in hk.items():
        matrix = name[-2:] in ('L1', 'L2', 'L3') or name in ('RCA C L0', 'RCA C L4')
        assert ('coopMatMulAdd' in b) == matrix and ('GL_KHR_cooperative_matrix' in b) == matrix, name
        assert (f'//!BIND RCA_{name[4]}_S' in b) == matrix, name
    assert '//!COMPUTE 1 1 64 1' in hk['RCA Y L1'] and '//!WIDTH 60' in hk['RCA Y L1'] and '//!HEIGHT 135' in hk['RCA Y L1']
    assert '//!COMPUTE 32 8 64 1' in hk['RCA C L4']
    assert '//!COMPUTE 1 1 8 8' in hk['RCA Y L0']          # luma's first layer stays scalar
    assert '//!COMPUTE 1 1 64 1' in hk['RCA C L0'] and '//!WIDTH 30' in hk['RCA C L0'] and '//!HEIGHT 68' in hk['RCA C L0']   # chroma's from slots: 16x4 cells a group
    plain = hooks(S.generate(1920, 1080, 8))
    for name in ('RCA Y L0', 'RCA Y L4', 'RCA Y guide'):    # the very same scalar passes, but for the tag
        assert untagged(hk[name]) == plain[name] != hk[name], name
    # every pass of the matrix variant says so in its name (a failure or a vo-passes entry
    # tells the variants apart: luxacris.player_failures._other_variant); the plain variant's never do
    assert all(re.search(r'//!DESC RCA [YC] \w+ mma\n', b) for b in hk.values())
    assert not any(' mma' in re.search(r'//!DESC .*', b).group(0) for b in plain.values())
    assert 'matrix cores' in text.splitlines()[2]           # the title, after the licence header
    # chroma's epilogue adds a (Cb, Cr) residual pair to each of the cell's 4 pixels
    assert hk['RCA C L4'].count('STOREC(p, LOADC(p) + 4.0 * vec2(a0.') == 4
    assert 'RCA_NOSTORE' not in text


@pytest.mark.parametrize('staged', [False, True])
def test_the_matrix_last_layer_for_both_nets(monkeypatch, staged):
    """LAST=True puts luma's last layer on the matrix cores too (measured no faster)."""
    monkeypatch.setattr(RM, 'LAST', True)
    monkeypatch.setattr(RM, 'STAGED_LAST', staged)
    hk = hooks(S.generate(1920, 1080, 8, mma=True))
    assert 'coopMatMulAdd' in hk['RCA Y L4'] and '//!COMPUTE 32 8 64 1' in hk['RCA Y L4']
    if staged:      # staged in shared memory, then added row by row (coalesced)
        assert hk['RCA Y L4'].count('4.0 * a0.') == 4 and hk['RCA C L4'].count('4.0 * vec2(a0.') == 4
        assert hk['RCA Y L4'].count('STOREPIX(p, LOADPIX(p) + sres[q.y][q.x]);') == 1
        assert hk['RCA C L4'].count('STOREC(p, LOADC(p) + sres[q.y][q.x]);') == 1
    else:
        assert hk['RCA Y L4'].count('STOREPIX(p, LOADPIX(p) + 4.0 * a0.') == 4
        assert hk['RCA C L4'].count('STOREC(p, LOADC(p) + 4.0 * vec2(a0.') == 4


def test_the_plain_shader_has_no_matrix_code():
    text = S.generate(1920, 1080, 8)
    assert 'coopmat' not in text and '_S1' not in text and 'matrix cores' not in text.splitlines()[2]
    assert S.generate(1920, 1080, 8, mma=False) == text


def test_matrix_core_weights_are_the_nets_weights_in_fp16():
    text = S.generate(1920, 1080, 8, mma=True)
    d = S.load_weights(S.LUMA_NET)
    buf = next(b for b in blocks(text) if b.startswith('//!BUFFER RCA_Y_S2'))
    raw = bytes.fromhex(buf.strip().splitlines()[-1])
    ws = struct.unpack(f'<{len(raw) // 2}e', raw)
    w = d['W'][2][0]                                     # [out][in][ky][kx]
    assert len(ws) == 9 * 16 * 16                        # 1 output block x 1 input chunk x 9 taps
    for t in (0, 4, 8):
        ky, kx = divmod(t, 3)
        for i in (0, 7, 15):
            for n in (0, 9, 15):
                assert ws[t * 256 + i * 16 + n] == struct.unpack('<e', struct.pack('<e', w[n][i][ky][kx]))[0]
    last = next(b for b in blocks(text) if b.startswith('//!BUFFER RCA_C_S4'))      # 16 -> Cb, Cr x 4 pixels
    ws = struct.unpack('<2304e', bytes.fromhex(last.strip().splitlines()[-1]))
    assert all(ws[t * 256 + i * 16 + n] == 0 for t in range(9) for i in range(16) for n in range(8, 16))
    assert any(ws[t * 256 + i * 16 + n] != 0 for t in range(9) for i in range(16) for n in range(8))


def test_matrix_core_pass_text_is_shared_by_every_size_and_preset_of_a_bucket():
    def programs(text):
        keep = [ln for ln in text.splitlines() if not ln.startswith(('//!WHEN', '//!WIDTH', '//!HEIGHT', '// '))]
        return [ln for ln in keep if not re.fullmatch(r'[\d.]+', ln)]          # the strength default
    assert programs(S.generate(1920, 1080, 8, mma=True)) == programs(
        S.generate(1280, 720, 8, preset='compressed', hdr=True, mma=True))


def test_planar_and_interleaved_layouts(monkeypatch):
    inter = S.generate(1920, 1080, 8, mma=True)
    assert 'NPIX' not in inter and 'FB[base * 2u + 0u]' in inter
    monkeypatch.setattr(RM, 'LAYOUT', 'planar')
    planar = S.generate(1920, 1080, 8, mma=True)
    assert 'NPIX' in planar and 'FB[(0u) * NPIX + base]' in planar


def test_shader_files_compile_classes_and_warm_up_jobs(tmp_path):
    fmt = rca.VideoFormat(1920, 1080, 8)
    plain, mma = rca.shader_file(fmt, 'detail', tmp_path), rca.shader_file(fmt, 'detail', tmp_path, mma=True)
    assert '-mma-' in mma.name and '-mma-' not in plain.name
    assert 'coopMatMulAdd' in mma.read_text(encoding='utf-8')
    cls = rca.compile_class(rca.VideoFormat(1280, 720, 10), mma=True)
    assert cls == rca.VideoFormat(1920, 1080, 10, mma=True) and not rca.compile_class(fmt).mma
    assert rca.shader_file(cls, 'detail', tmp_path).name.split('-mma-')[0] == 'rca-1920x1080-10bit-22-sdr-detail'
    assert all(job[0].mma for job in shader_warmup.rca_prewarm(True))
    assert shader_warmup.rca_prewarm(False) == shader_warmup.PREWARM
    assert MC.decide('winvk')[0] and not MC.decide('d3d11')[0] and not MC.decide('')[0]


def rca_on(window, context=''):
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    if context:
        change(window, 'current-gpu-context', context)
    window.restorer.setCurrentText('Restore · compressed video')
    return rca_shaders(window)


def test_vulkan_runs_the_matrix_cores_and_says_so(player):
    window = player
    shaders = rca_on(window, 'winvk')
    assert len(shaders) == 1 and '-mma-' in shaders[0] and window.rca_mma
    assert window.artifact_status.startswith('Restore compressed video · matrix cores · 1280×720')
    assert any(line.startswith('Artifact removal: Restore compressed video · matrix cores')
               for line in window.processing_lines())
    assert window.picture_state()['artifactStatus'] == window.artifact_status


def test_direct3d_11_runs_the_plain_shader_and_says_nothing(player):
    window = player
    window.rca_warmup.warm = True       # a hand-picked preset waits for its programs on Direct3D 11
    shaders = rca_on(window, 'd3d11')
    assert len(shaders) == 1 and '-mma-' not in shaders[0] and not window.rca_mma
    assert 'matrix cores' not in window.artifact_status
    change(window, 'current-gpu-context', 'winvk')          # a switch of the renderer applies at once
    assert '-mma-' in rca_shaders(window)[0]


def vo_passes(window, *names):
    """A vo-passes reply, as mpv answers the player's pass check, through its own dispatch."""
    window._hook_request, window._hook_asked = 9001, window._hook_generation     # asked now (_check_hooks)
    window._event({'request_id': 9001, 'error': 'success', 'data': {
        'fresh': [{'desc': n, 'samples': [1000], 'last': 1000, 'count': 1} for n in names], 'redraw': []}})


def test_a_failing_matrix_core_shader_falls_back_visibly(player):
    window = player
    rca_on(window, 'winvk')
    messages, diagnostic = [], window._diagnostic
    window._diagnostic = lambda m: (messages.append(m), diagnostic(m))
    window._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed: RCA Y L1 mma ...')
    assert window.rca_mma_failed == 'its shader failed' and not window.rca_failed and not window.rca_mma
    shaders = rca_shaders(window)
    assert len(shaders) == 1 and '-mma-' not in shaders[0]
    assert window.artifact_status.startswith('Restore compressed video · without matrix cores (its shader failed) · ')
    assert 'Player: Restore: matrix cores unavailable (its shader failed); running without them' in messages
    # libplacebo repeats the matrix variant's failure for frames already queued: its passes'
    # names carry the ' mma' tag, so that says nothing about the plain shader
    for layer in (1, 2, 3):
        window._diagnostic(f'[vo/gpu-next/libplacebo] Failed executing hook RCA Y L{layer} mma')
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook RCA Y guide mma')
    assert not window.rca_failed and '-mma-' not in rca_shaders(window)[0]
    assert window.artifact_status.startswith('Restore compressed video · without matrix cores (its shader failed) · ')
    # a vo-passes reply asked before the switch lists the matrix passes (luma L0, L4 and the
    # guide copy are the same programs in both): the plain shader has not run yet
    plain = window._hook_paths['rca']
    vo_passes(window, 'RCA Y L0 mma', 'RCA Y L1 mma', 'RCA Y guide mma', 'RCA C L4 mma', 'PMP Y L0')
    assert plain not in window._hook_seen
    vo_passes(window, 'RCA Y L0', 'RCA Y L1', 'RCA Y guide', 'RCA C L4', 'PMP Y L0')
    assert plain in window._hook_seen
    # the plain shader's own failure turns artifact removal off
    window._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed: RCA Y L1 ...')
    assert window.rca_failed and rca_shaders(window) == []
    assert window.artifact_status == 'Artifact removal off · Restore shader failed on this GPU'
    assert window.picture_values()['artifacts'] == 'Off · failed on this GPU'     # the row says it too, not Auto · off


def test_the_plain_shader_failing_before_it_has_rendered_turns_artifact_removal_off(player):
    """libplacebo may disable a failing hook after its first error instead of repeating it:
    the plain variant's first failure counts at once, its pass names tell it from the matrix
    variant's (no waiting window in which it could be lost)."""
    window = player
    rca_on(window, 'winvk')
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook RCA Y L1 mma')
    assert window.rca_mma_failed and not window.rca_failed
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook RCA Y L1')
    assert window.rca_failed and rca_shaders(window) == []
    assert window.artifact_status == 'Artifact removal off · Restore shader failed on this GPU'


def compile_log(*source):
    """libplacebo's compile log of a failing pass, as one message (abridged from a real one)."""
    lines = ["shaderc output:", "input:129: error: '#error' : forced failure ( test )",
             "shaderc compile status 'error' (1 errors, 0 warnings)",
             'vk_compile_glsl(gpu, tmp, GLSL_SHADER_COMPUTE, params->glsl_shader, &comp): VK_ERROR_INITIALIZATION_FAILED',
             'compute shader source:', '[  1] #version 450'] + [f'[{i + 2:3}] {s}' for i, s in enumerate(source)]
    return '\r\n'.join(f'[vo/gpu-next/libplacebo] {line}' for line in lines)


HOOK_FAILED = ('[vo/gpu-next/libplacebo]   Backtrace:\r\n[vo/gpu-next/libplacebo] Failed creating render pass for '
               'dispatch\r\n[vo/gpu-next/libplacebo] Failed executing hook, disabling')


def test_failures_as_libplacebo_reports_them_turn_each_variant_off_in_turn(player):
    """What a GPU rejecting both variants really logs (mpv's Vulkan renderer): the failing
    pass's compile log (its source: RCA's texture names, and a matrix pass's cooperative
    matrices) and then, as its own message, a failure naming nothing ("Failed executing
    hook, disabling": libplacebo reports it once). The compile log attributes it, so the
    plain variant's failure counts right after the fallback, not 5 s later, when it is gone."""
    window = player
    rca_on(window, 'winvk')
    window._diagnostic(compile_log('#extension GL_KHR_cooperative_matrix : require', '#define RCA_FA _8',
                                   '#define RCA_Y_S1 _11'))
    assert not window.rca_mma_failed            # a log alone changes nothing
    window._diagnostic(HOOK_FAILED)
    assert window.rca_mma_failed == 'its shader failed' and not window.rca_failed
    window._diagnostic(compile_log('#define RCA_FA _8', '#define RCA_Y_0_raw _b'))
    window._diagnostic(HOOK_FAILED)
    assert window.rca_failed and rca_shaders(window) == []
    assert window.artifact_status == 'Artifact removal off · Restore shader failed on this GPU'


def test_a_late_matrix_compile_log_is_no_verdict_on_the_plain_shader(player):
    window = player
    rca_on(window, 'winvk')
    window._diagnostic(compile_log('#extension GL_KHR_cooperative_matrix : require', '#define RCA_FA _8'))
    window._diagnostic(HOOK_FAILED)
    assert window.rca_mma_failed and not window.rca_mma
    window._diagnostic(compile_log('#extension GL_KHR_cooperative_matrix : require', '#define RCA_FA _8'))
    window._diagnostic(HOOK_FAILED)                     # the matrix variant's, for a queued frame
    assert not window.rca_failed and rca_shaders(window)


def test_an_unnamed_failure_long_after_a_compile_log_keeps_the_old_rule(player, monkeypatch):
    """A compile log older than COMPILE_LOG_S says nothing about a later failure: that one is
    an unnamed failure as before (blamed on the largest running shader, not within 5 s of
    the last fallback)."""
    import luxacris.app
    window = player
    rca_on(window, 'winvk')
    window._diagnostic(compile_log('#define PMP_TEX _3'))
    monkeypatch.setattr('luxacris.player_failures.COMPILE_LOG_S', -1.0)
    window._diagnostic(HOOK_FAILED)
    assert window.rca_mma_failed and not window.deband_failed


MATRIX_LOG = compile_log('#extension GL_KHR_cooperative_matrix : require', '#define RCA_FA _8',
                         '#define RCA_Y_S1 _11') + '\r\n' + HOOK_FAILED


def test_a_compile_log_split_between_reads_at_any_line_still_attributes_the_failure(player):
    """mpv's output reaches the player in reads that end wherever the pipe had data, and
    libplacebo writes the compile log line by line: split anywhere between its lines (also
    right after "compute shader source:", before the lines naming the shader), the failure
    after it is still the matrix variant's."""
    window = player
    rca_on(window, 'winvk')
    lines = MATRIX_LOG.split('\r\n')
    for cut in range(1, len(lines)):
        window.rca_mma_failed = ''
        window.apply_picture()
        assert window.rca_mma, cut
        window._diagnostic('\r\n'.join(lines[:cut]))
        window._diagnostic('\r\n'.join(lines[cut:]))
        assert window.rca_mma_failed == 'its shader failed' and not window.rca_failed, cut


def test_mpvs_output_is_read_in_whole_lines_wherever_a_read_ends(player, monkeypatch):
    """A read can also end mid-line (inside "Failed executing hook", or inside a line naming
    the shader): the backend holds the rest of the line until the read that completes it, so
    the player sees every line whole, in order, at every split point."""
    backend = player.backend
    seen = []
    monkeypatch.setattr(backend, '_log', lambda data: seen.extend(bytes(data).decode().splitlines()))
    data = (MATRIX_LOG + '\r\n').encode()
    for cut in range(1, len(data)):
        seen.clear()
        backend._lines('stderr', data[:cut])
        backend._lines('stderr', data[cut:])
        assert seen == MATRIX_LOG.split('\r\n') and not backend._partial, cut
    backend._lines('stderr', b'[cplayer] no newline yet')
    assert seen[-1] != '[cplayer] no newline yet'
    backend._lines('stderr', b'', final=True)           # mpv is done: the rest is a line too
    assert seen[-1] == '[cplayer] no newline yet' and not backend._partial


def test_a_compile_log_from_the_last_file_says_nothing_about_the_next(player):
    """A compile log is the current file's: one left over from the last file (its failure
    never came) does not attribute a failure in the next file, which keeps the unnamed rule."""
    import time
    window = player
    rca_on(window, 'winvk')
    window._diagnostic(compile_log('#extension GL_KHR_cooperative_matrix : require', '#define RCA_FA _8'))
    window._event({'event': 'start-file'})
    assert window._compile_log is None
    rca_on(window)
    window._fallback_at = time.monotonic()      # within the unnamed rule's 5 s: no culprit
    window._diagnostic(HOOK_FAILED)
    assert window.rca_mma and not window.rca_mma_failed


def test_another_shader_failing_meanwhile_falls_back_on_its_own(player):
    """A different generated shader failing while the matrix variant's failure still echoes:
    that shader falls back, artifact removal keeps its plain variant."""
    window = player
    window.rca_warmup.warm = True       # Deband's programs are prepared: Auto Deband runs
    rca_on(window, 'winvk')
    assert 'pmp' in window.active_shaders
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook RCA Y L1 mma')
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook PMP Y L0')
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook RCA Y L2 mma')
    assert window.deband_failed and 'pmp' not in window.active_shaders
    assert not window.rca_failed and window.rca_mma_failed and rca_shaders(window)


def test_a_new_file_while_the_matrix_failure_still_echoes(player):
    """The next video starts with the plain variant (the matrix cores failed on this GPU), and
    a late echo of the matrix variant's failure does not turn it off; its own failure does."""
    window = player
    rca_on(window, 'winvk')
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook RCA Y L1 mma')
    window._event({'event': 'start-file'})
    shaders = rca_on(window)
    assert shaders and '-mma-' not in shaders[0] and not window.rca_mma
    assert 'without matrix cores (its shader failed)' in window.artifact_status
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook RCA Y L2 mma')
    assert not window.rca_failed and rca_shaders(window)
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook RCA Y L2')
    assert window.rca_failed and rca_shaders(window) == []


def test_a_matrix_core_warm_up_that_fails_falls_back_visibly(player):
    from test_auto_choices import H264
    window, warm = player, player.rca_warmup
    change(window, 'current-gpu-context', 'winvk')
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [{**H264, 'demux-bitrate': 3e6}])
    job = window._rca_job()
    assert job[0].mma and warm.requested[-1] == job and rca_shaders(window) == []
    window._rca_warmed(job, False, shader_warmup.SHADER)
    assert window.rca_mma_failed == 'its shader did not compile'
    plain = window._rca_job()
    assert not plain[0].mma and warm.requested[-1] == plain
    warm.warm = True
    window._rca_warmed(plain, True)
    shaders = rca_shaders(window)
    assert shaders and '-mma-' not in shaders[0]
    assert 'without matrix cores (its shader did not compile)' in window.artifact_status


@pytest.mark.parametrize('w,h', [(1920, 1080), (641, 359), (3840, 2160)])
def test_every_matrix_core_hook_has_the_plain_shaders_gate(w, h):
    """Same plane gate (and the same 'unless' condition) as the plain passes, whatever
    form that gate takes (exact, or with a decoder's padding: luxacris.hook_gate)."""
    def gates(text):
        return {name: re.search(r'//!WHEN [^\n]*', b).group(0) for name, b in hooks(text).items()}
    for unless in ('', doubler.runs_when()):
        plain, mma = (gates(S.generate(w, h, 10, luma_unless=unless, mma=m)) for m in (False, True))
        assert mma == plain and len(mma) == 11 and mma['RCA Y L1'] != mma['RCA C L1']
        assert unless in mma['RCA Y L1'] and (not unless or unless not in mma['RCA C L1'])   # luma only


def test_the_player_shader_file_on_disk_is_the_generated_text(tmp_path):
    fmt = rca.VideoFormat(1920, 1080, 8)
    p = rca.shader_file(fmt, 'compressed', tmp_path, mma=True)
    assert Path(p).read_text(encoding='utf-8') == S.generate(1920, 1080, 8, preset='compressed', mma=True)


@pytest.mark.parametrize('name,vendor,ok', [
    ('AMD Radeon RX 9070 XT', MC.AMD, True), ('AMD Radeon RX 7900 XTX', MC.AMD, True),
    ('AMD Radeon 780M Graphics', MC.AMD, True), ('AMD Radeon PRO W7800', MC.AMD, True),
    ('AMD Radeon(TM) 780M', MC.AMD, True), ('AMD Radeon RX 7400', MC.AMD, True), ('AMD Radeon RX 7300', MC.AMD, True),
    ('AMD Radeon RX 6800 XT', MC.AMD, False), ('AMD Radeon RX 5700', MC.AMD, False),
    ('AMD Radeon(TM) Graphics', MC.AMD, False), ('AMD Radeon RX 580', MC.AMD, False),
    ('NVIDIA GeForce RTX 2060', MC.NVIDIA, True), ('NVIDIA GeForce RTX 4090', MC.NVIDIA, True),
    ('NVIDIA RTX A4000', MC.NVIDIA, True), ('NVIDIA GeForce GTX 1660 SUPER', MC.NVIDIA, False),
    ('NVIDIA GeForce GTX 1080', MC.NVIDIA, False),
    ('Intel(R) Arc(TM) A770 Graphics', MC.INTEL, False), ('Intel(R) Arc(TM) B580 Graphics', MC.INTEL, False),
    ('Intel(R) Iris(R) Xe Graphics', MC.INTEL, False), ('Some GPU', 0x1234, False)])
def test_matrix_cores_only_where_known_fast_and_stable(name, vendor, ok):
    allowed, why = MC.allowed(MC.Device(name, vendor))
    assert allowed == ok and bool(why) != ok, why


def test_the_device_must_offer_the_extension_and_the_16x16x16_fp16_shape():
    assert MC.allowed(RDNA4) == (True, '')
    assert MC.allowed(MC.Device('AMD Radeon RX 9070 XT', MC.AMD, extension=False))[0] is False
    only_int8 = MC.Device('AMD Radeon RX 9070 XT', MC.AMD, extension=True, shapes=((16, 16, 16, 3, 3, 5, 5, 3),))
    assert MC.allowed(only_int8) == (False, 'AMD Radeon RX 9070 XT lacks 16x16x16 fp16 matrices')
    nv8 = MC.Device('NVIDIA GeForce RTX 3080', MC.NVIDIA, extension=True, shapes=((16, 8, 16, 0, 0, 1, 1, 3),))
    assert not MC.allowed(nv8)[0]
    assert MC.allowed(None) == (False, 'GPU unknown')


def test_the_probe_prefers_a_discrete_device():
    igpu = MC.Device('AMD Radeon(TM) Graphics', MC.AMD, discrete=False)
    assert MC.pick([igpu, RDNA4]) == RDNA4 and MC.pick([igpu]) == igpu and MC.pick([]) is None


@pytest.mark.parametrize('other,small,large', [
    ({}, False, True),
    ({'workgroup_size': (16, 31, 1)}, False, False),
    ({'workgroup_size': (15, 32, 1)}, False, False),
    ({'workgroup_size': ()}, False, False),
    ({'workgroup_invocations': 256}, False, False),
    ({'shared_memory': 16384}, True, False),
    ({'shared_memory': 0}, True, False),
])
@pytest.mark.parametrize('reverse', [False, True])
def test_denoise_fits_both_adapters_but_matrix_properties_stay_with_the_preferred_one(
        monkeypatch, fresh_probe, other, small, large, reverse):
    from dataclasses import replace
    preferred = replace(RDNA4, shared_memory=65536, workgroup_invocations=1024, workgroup_size=(1024, 1024, 64))
    second = MC.Device('integrated', 1, discrete=False, shared_memory=32768, workgroup_invocations=512,
                       workgroup_size=(16, 32, 1))
    alternate = replace(second, **other)
    adapters = [alternate, preferred] if reverse else [preferred, alternate]
    monkeypatch.setattr(MC, 'probe_vulkan', lambda: adapters)
    answer = MC.device()
    assert answer == replace(preferred, shared_memory=alternate.shared_memory,
                             workgroup_invocations=alternate.workgroup_invocations, workgroup_size=alternate.workgroup_size)
    assert MC.answered() is answer
    assert shader_warmup.denoise_layout('vulkan') == (small, large, large)
    assert shader_warmup.denoise_layout('d3d11') == (False, True, False)


def test_only_vulkan_asks_and_only_vulkan_explains():
    assert MC.decide('winvk') == (True, '') and MC.decide('d3d11') == (False, '') and MC.decide('') == (False, '')


def test_an_untested_gpu_runs_the_plain_shader_and_says_why(player, monkeypatch):
    monkeypatch.setattr(MC, 'device', lambda: MC.Device('Intel(R) Arc(TM) A770 Graphics', MC.INTEL))
    window = player
    shaders = rca_on(window, 'winvk')
    assert len(shaders) == 1 and '-mma-' not in shaders[0] and not window.rca_mma
    assert window.artifact_status.startswith(
        'Restore compressed video · without matrix cores (not used on this GPU: Intel: untested) · ')
    assert not window._rca_job()[0].mma


@pytest.mark.parametrize('fuse,names', [
    ('mid', ['RCA Y L0', 'RCA Y L1L2', 'RCA Y L3', 'RCA Y L4', 'RCA Y guide', 'RCA C L0', 'RCA C L1L2', 'RCA C L3', 'RCA C L4']),
    ('all', ['RCA Y L0', 'RCA Y L1L2', 'RCA Y L3', 'RCA Y L4', 'RCA Y guide', 'RCA C L0', 'RCA C L1L2', 'RCA C L3L4'])])
def test_fused_pairs_stay_available_but_off(monkeypatch, fuse, names):
    """Layer pairs in one pass measured slower than one pass per layer (measured),
    so they are off; the knob still writes consistent shaders for further work."""
    assert RM.FUSE is False
    monkeypatch.setattr(RM, 'FUSE', fuse)
    hk = hooks(S.generate(1920, 1080, 8, mma=True))
    assert list(hk) == names
    pair = hk['RCA Y L1L2']
    assert pair.count('coopMatMulAdd') == 2 * 9 and 'RCA_FA' in pair and 'RCA_FB' in pair
    assert re.search(r'//!COMPUTE \d+ \d+ %d 1' % RM.FUSE_THREADS, pair)
    # the pair's weights: both layers' B matrices, the second from uvec4 288 on
    assert re.search(r'//!VAR uvec4 WS_\w+\[576\]', S.generate(1920, 1080, 8, mma=True))


@pytest.mark.parametrize('last,staged', [('chroma', False), (True, False), (True, True)])
def test_the_matrix_last_layer_copies_a_decoders_padding(monkeypatch, last, staged):
    """Pixels inside the hooked plane but past the picture (IMG; Vulkan Video's coded
    1920x1088 for H.264 1080p, see luxacris.hook_gate) are written back unchanged, as the
    plain last pass does, and the workgroups cover the whole plane (COMPUTE block)."""
    monkeypatch.setattr(RM, 'LAST', last)
    monkeypatch.setattr(RM, 'STAGED_LAST', staged)
    hk = hooks(S.generate(1920, 1080, 8, mma=True))
    for name, copy in (('RCA C L4', 'STOREC(p, LOADC(p));'), ('RCA Y L4', 'STOREPIX(p, LOADPIX(p));')):
        b = hk[name]
        if 'coopMatMulAdd' not in b:
            continue
        assert f'{RM.PAD} {copy}' in b, name
        if not staged:      # cells past the picture copy their pixels before leaving
            assert ('if (any(greaterThanEqual(cell, CELLS))) { for (int j = 0; j < 4; j++) { '
                    f'ivec2 p = cell * 2 + ivec2(j & 1, j >> 1); if (all(lessThan(p, ivec2(HOOKED_size)))) {copy} }} return; }}') in b
        assert '//!COMPUTE 32 8 64 1' in b and '//!WIDTH' not in b


def test_the_first_layer_on_matrix_cores_is_the_same_conv_offset_by_128(monkeypatch):
    """FIRST: the first layer as an im2col GEMM. A rows are the cell's inputs minus 128
    (exact in fp16), B blocks the fp16 weights in the plain pass's input order, and the
    bias absorbs the offset with the very weights the GEMM uses (off: the default is
    chroma's slot layer, 's2d-c')."""
    assert RM.FIRST == 's2d-c'
    d = S.load_weights(S.LUMA_NET)
    src, sbuf = RM.layer0(d)
    w, b = d['W'][0]
    assert len(sbuf) == 3 * 256 and src.count('coopMatMulAdd') == 3 * 4
    f16 = RM._f16
    for j, i, n in ((0, 0, 0), (2, 3, 5), (5, 5, 15), (3, 2, 9)):
        r = j * 6 + i
        assert sbuf[r * 16 + n] == f16(w[n][(j % 2) * 2 + i % 2][j // 2][i // 2] / 32.0)
        assert f'sX[t * 48u + {r}u] = float16_t(px[o.y + {j}][o.x + {i}] - 128.0);' in src
    assert all(x == 0.0 for x in sbuf[36 * 16:])                      # padded K rows
    assert src.count('float16_t(0.0)') == 12
    comp = [b[n] + 128.0 * sum(sbuf[r * 16 + n] for r in range(36)) for n in range(16)]
    assert 0 < max(abs(c - x) for c, x in zip(comp, b)) < 0.01      # zero-DC nets; fp16 rounding still counts
    dc = S.load_weights(S.CHROMA_NET)
    src_c, sbuf_c = RM.layer0(dc)
    assert len(sbuf_c) == 3 * 5 * 256 and src_c.count('coopMatMulAdd') == 3 * 5 * 4    # 3 x 72 inputs, K 80
    monkeypatch.setattr(RM, 'FIRST', True)
    hk = hooks(S.generate(1920, 1080, 8, mma=True))
    assert 'coopMatMulAdd' in hk['RCA Y L0'] and 'coopMatMulAdd' in hk['RCA C L0']
    assert '//!BIND RCA_Y_S0' in hk['RCA Y L0'] and '//!COMPUTE 1 1 64 1' in hk['RCA Y L0']


def test_lumas_last_layer_with_4_cells_a_row_is_the_same_conv(monkeypatch):
    """LAST4: luma's 16 -> 4 last layer as a GEMM whose rows are groups of 4 cells and whose
    16 outputs are (cell offset, residual). Multiplying the 18 B blocks the way the shader
    does (A row g, block (ky, s) = the 16 inputs of cell 4g + s - 1 in kernel row ky) gives
    the plain 3x3 conv of every cell, and the pass writes the plane like the others."""
    import random
    d = S.load_weights(S.LUMA_NET)
    w = d['W'][-1][0]                                                 # [4][16][3][3]
    sb = RM.last4_weights(d)
    B = lambda ky, s, c, n: sb[((ky * 6 + s) * 16 + c) * 16 + n]       # block (ky, s), row c, column n
    rnd = random.Random(1)
    feat = [[[rnd.gauss(0, 1) for _ in range(16)] for _ in range(66)] for _ in range(3)]   # 3 cell rows, 64 cells + halo
    acc = [[0.0] * 16 for _ in range(16)]                             # (group g, n = o * 4 + j)
    for ky in range(3):
        for s in range(6):
            for g in range(16):
                row = feat[ky][4 * g + s]                              # A rows 4 cells apart
                for n in range(16):
                    acc[g][n] += sum(row[c] * B(ky, s, c, n) for c in range(16))
    for x in range(64):
        for j in range(4):
            want = sum(feat[ky][x + kx][c] * w[j][c][ky][kx] for ky in range(3) for kx in range(3) for c in range(16))
            assert abs(acc[x // 4][(x % 4) * 4 + j] - want) < 1e-9
    assert RM.LAST4 is False
    monkeypatch.setattr(RM, 'LAST4', True)
    hk = hooks(S.generate(1920, 1080, 8, mma=True))
    b = hk['RCA Y L4']
    assert b.count('coopMatMulAdd') == 1 and 'for (uint b = 0u; b < 18u; b++)' in b
    assert '//!COMPUTE 128 8 256 1' in b and '//!BIND RCA_Y_S' in b
    monkeypatch.setattr(RM, 'LAST4_THREADS', 64)                    # one subgroup runs every row
    b64 = hooks(S.generate(1920, 1080, 8, mma=True))['RCA Y L4']
    assert b64.count('coopMatMulAdd') == RM.LAST4_ROWS and '//!COMPUTE 128 8 64 1' in b64
    assert f'{RM.PAD} STOREPIX(p, LOADPIX(p));' in b
    assert 'continue; }' in b and 'STOREPIX(p, LOADPIX(p) + ' in b
    plain = hooks(S.generate(1920, 1080, 8, mma=False))
    assert re.search(r'//!WHEN.*', b).group(0) == re.search(r'//!WHEN.*', plain['RCA Y L4']).group(0)


@pytest.mark.parametrize('why', [shader_warmup.TIMED_OUT, shader_warmup.NO_MPV, shader_warmup.NO_FILE])
def test_a_warm_up_that_could_not_run_keeps_the_matrix_cores(player, why):
    """A timeout, a warm-up mpv that exited, or a file that could not be written says nothing
    about the matrix-core programs: the player's own mpv compiles them."""
    from test_auto_choices import H264
    window, warm = player, player.rca_warmup
    change(window, 'current-gpu-context', 'winvk')
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [{**H264, 'demux-bitrate': 3e6}])
    job = window._rca_job()
    assert job[0].mma
    window._rca_warmed(job, False, why)
    assert window.rca_mma_failed == '' and window._rca_job()[0].mma


@pytest.mark.parametrize('error', [AssertionError('a generator check'), OSError('disk full'), ValueError('bad weights')])
def test_a_matrix_core_shader_that_cannot_be_written_falls_back_to_plain_visibly(player, monkeypatch, error):
    real = rca.shader_file

    def shader_file(fmt, preset, directory, unless='', mma=None):
        if mma:
            raise error
        return real(fmt, preset, directory, unless, mma)
    monkeypatch.setattr(rca, 'shader_file', shader_file)
    window = player
    shaders = rca_on(window, 'winvk')
    assert len(shaders) == 1 and '-mma-' not in shaders[0] and not window.rca_mma and not window.rca_failed
    assert window.rca_mma_failed == 'its shader could not be written'
    assert window.artifact_status.startswith(
        'Restore compressed video · without matrix cores (its shader could not be written) · ')


def test_a_shader_neither_variant_can_be_written_does_not_blame_the_matrix_cores(player, monkeypatch):
    """A full disk fails the plain shader too: artifact removal is off because its shader could
    not be written, and the matrix cores stay available for the next try."""
    def shader_file(*args, **kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(rca, 'shader_file', shader_file)
    window = player
    assert rca_on(window, 'winvk') == []
    assert window.rca_mma_failed == '' and not window.rca_failed and window._rca_mma()
    assert window.artifact_status == 'Artifact removal off · Restore shader could not be written'


def test_switching_to_direct3d_11_while_the_matrix_cores_run(player):
    """mpv falling back from Vulkan to Direct3D 11 during playback: the plain shader is applied
    once its Direct3D 11 programs are prepared (the hand-picked preset waits there, saying so),
    and the line stops mentioning matrix cores (Direct3D 11 has none to offer)."""
    from luxacris.app import PREPARING
    window = player
    assert '-mma-' in rca_on(window, 'winvk')[0] and window.rca_mma
    change(window, 'current-gpu-context', 'd3d11')
    assert rca_shaders(window) == [] and window.picture_values()['artifacts'] == PREPARING
    assert window.artifact_status.startswith('Artifact removal off · Restore compressed video once it is prepared')
    window.rca_warmup.warm = True
    window._rca_warmed(window._rca_job(), True)
    shaders = rca_shaders(window)
    assert len(shaders) == 1 and '-mma-' not in shaders[0] and not window.rca_mma
    assert 'matrix cores' not in window.artifact_status and not window.rca_mma_failed
    change(window, 'current-gpu-context', 'winvk')
    assert '-mma-' in rca_shaders(window)[0]


def test_generating_rca_and_the_doubler_on_two_threads_at_once():
    """The player writes the doubler on its shader worker while it writes Restore on the
    GUI thread; both switch the doubler emitter's module settings. Every shader generated in
    parallel equals the one generated alone, and the settings end as they began.
    Both threads run until each has generated TARGET shaders (both mma values, interleaved
    every 0.5 ms); DEADLINE only ends a stalled run. A fixed 3 s window gave the GUI thread
    only 10 under suite load."""
    import sys
    import threading
    import time
    from luxacris.doubler import glsl as dg
    fmt = doubler.VideoFormat(1920, 1080, 8)
    ref = {m: doubler.generate(fmt, 'clean', mma=m) for m in (False, True)}
    rref = {m: S.generate(1920, 1080, 8, mma=m) for m in (False, True)}
    state = {k: getattr(dg, k) for k in dg.MMA_STATE}
    bad, stop, counts = [], threading.Event(), [0, 0]
    TARGET, DEADLINE = 25, 60.0

    def doubler_worker():
        while not stop.is_set():
            m = counts[0] % 2 == 0
            counts[0] += 1
            if doubler.generate(fmt, 'clean', mma=m) != ref[m]:
                bad.append(('doubler', m))
    switch = sys.getswitchinterval()
    sys.setswitchinterval(0.0005)
    try:
        worker = threading.Thread(target=doubler_worker)
        worker.start()
        t0 = time.monotonic()
        while min(counts) < TARGET and worker.is_alive() and time.monotonic() < t0 + DEADLINE:
            m = counts[1] % 3 != 0
            counts[1] += 1
            if S.generate(1920, 1080, 8, mma=m) != rref[m]:
                bad.append(('rca', m))
        stop.set()
        worker.join()
    finally:
        sys.setswitchinterval(switch)
    assert not bad, (counts, bad[:5])                   # a race between the two threads
    assert min(counts) >= TARGET, f'stalled: {counts} shaders generated in {DEADLINE:.0f} s'
    assert {k: getattr(dg, k) for k in dg.MMA_STATE} == state


def test_plane_hooks_with_matrix_cores_need_a_buffer_list():
    d = S.load_weights(S.LUMA_NET)
    with pytest.raises(ValueError, match='buffers'):
        S.plane_hooks(d, 1920, 1080, '', mma=True)


@pytest.mark.parametrize('bits', [32, 64])
def test_the_vulkan_properties_include_the_compute_limits(monkeypatch, bits):
    import sys
    data = bytearray(824)
    struct.pack_into('<4I', data, 4, 17, MC.AMD, 0x7550, 2)
    data[20:23] = b'GPU'
    struct.pack_into('<3I', data, 508, 77, 32768, 23)
    struct.pack_into('<6I', data, 524, 99, 512, 16, 32, 1, 77)
    monkeypatch.setattr(sys, 'maxsize', 2**(bits - 1) - 1)
    limits = (32768, 512, (16, 32, 1)) if bits == 64 else (0, 0, ())
    assert MC._device_properties(data) == (17, MC.AMD, 0x7550, 2, 'GPU', *limits)


@pytest.mark.parametrize('kind', [0, 1, 2, 3, 4])
def test_the_software_device_does_not_limit_the_hardware_renderer(kind):
    data = bytearray(824)
    struct.pack_into('<I', data, 16, kind)
    props = MC._device_properties(data)
    if kind == 4:
        assert props is None
    else:
        assert props[3] == kind


def test_the_vulkan_probe_runs_in_a_child_process(monkeypatch):
    """The probe's child prints the devices as JSON; a child that crashes, prints nonsense or
    hangs past PROBE_TIMEOUT finds nothing (the DXGI names decide then), never an exception."""
    import json
    import sys
    rows = [{'name': 'AMD Radeon RX 9070 XT', 'vendor': MC.AMD, 'device_id': 0x7550, 'discrete': True,
             'extension': True, 'shapes': [[16, 16, 16, 0, 0, 1, 1, 3]], 'source': 'vulkan'}]
    from dataclasses import replace
    with_limit = [dict(rows[0], shared_memory=65536)]
    full = [dict(with_limit[0], workgroup_invocations=768, workgroup_size=[256, 64, 32])]
    for code, found in ((f'print({json.dumps(json.dumps(rows))})', [RDNA4]),
                        (f'print({json.dumps(json.dumps(with_limit))})', [replace(RDNA4, shared_memory=65536)]),
                        (f'print({json.dumps(json.dumps(full))})', [replace(RDNA4, shared_memory=65536,
                                                                             workgroup_invocations=768,
                                                                             workgroup_size=(256, 64, 32))]),
                        ('import os; os._exit(3221225477)', []),           # an access violation in a layer
                        ('print("not json")', []),
                        ('import time; time.sleep(30)', [])):
        monkeypatch.setattr(MC, 'probe_command', lambda code=code: ([sys.executable, '-c', code], None))
        monkeypatch.setattr(MC, 'PROBE_TIMEOUT', 1.0 if 'sleep' in code else 10.0)    # only the hung child waits it out
        assert MC.probe_vulkan() == found, code


@pytest.fixture
def fresh_probe(monkeypatch):
    """The real device(), answered() and prefetch() with nothing probed yet; the session's state after."""
    monkeypatch.setattr(MC, 'device', REAL_DEVICE)
    monkeypatch.setattr(MC, 'answered', REAL_ANSWERED)
    monkeypatch.setattr(MC, 'prefetch', REAL_PREFETCH)
    monkeypatch.setenv('LUXACRIS_GPU_API', 'auto')
    monkeypatch.setattr(MC, '_dxgi_adapters', lambda: [MC.Device('AMD Radeon RX 9070 XT', MC.AMD, source='dxgi')])
    for cache in (MC._device, MC._dxgi_device):
        cache.cache_clear()
    MC._LISTENERS.clear()
    try:
        yield
    finally:
        MC.shutdown()
        for _ in range(250):
            if not MC._PENDING.is_set():
                break
            import time
            time.sleep(0.02)
        for cache in (MC._device, MC._dxgi_device):
            cache.cache_clear()
        MC._LISTENERS.clear()


def test_a_decision_never_waits_for_the_probe_and_a_hung_probe_ends_with_the_player(monkeypatch, fresh_probe):
    """A hung Vulkan layer: the GUI thread's decision goes by the DXGI names at once, and
    shutdown() (the window closing, or the interpreter's exit) kills the probe's child,
    after which the callback says the answer is there (the DXGI names, the probe found nothing)."""
    import sys
    import threading
    import time
    monkeypatch.setattr(MC, 'probe_command', lambda: ([sys.executable, '-c', 'import time; time.sleep(60)'], None))
    monkeypatch.setattr(MC, 'PROBE_TIMEOUT', 60.0)
    known = threading.Event()
    MC.prefetch(known.set)
    start = time.monotonic()
    assert MC.device() is MC.PENDING and MC.answered() is MC.PENDING and MC.decide('winvk') == (True, '')
    assert time.monotonic() - start < 1.0
    for _ in range(250):
        if MC._CHILD.get('proc') is not None:
            break
        time.sleep(0.02)
    child = MC._CHILD['proc']
    assert child.poll() is None and not known.is_set()
    MC.shutdown()
    assert known.wait(5) and child.poll() is not None
    assert MC.device() == MC.answered() == MC.Device('AMD Radeon RX 9070 XT', MC.AMD, source='dxgi')


def test_no_probe_when_the_player_is_told_to_use_direct3d_11(monkeypatch, fresh_probe):
    def no_child():
        raise AssertionError('probed')
    monkeypatch.setattr(MC, 'probe_command', no_child)
    monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')
    called = []
    MC.prefetch(lambda: called.append(1))
    assert not MC._PENDING.is_set() and called == [] and not MC.decide('d3d11')[0]
    assert MC.answered() is None        # Temporal's memory check on Direct3D 11 starts no probe either


def test_the_picture_is_applied_again_once_the_probe_answers(player, monkeypatch):
    """Decided by the DXGI names while the probe ran; its answer differs (an adapter the
    names allowed, but without the 16x16x16 fp16 shape): the plain shader, with the reason."""
    window = player
    assert '-mma-' in rca_on(window, 'winvk')[0]
    monkeypatch.setattr(MC, 'device', lambda: MC.Device('AMD Radeon RX 9070 XT', MC.AMD, shapes=((16, 16, 16, 0, 0, 0, 0, 3),)))
    window.matrix_cores_known.emit()            # from the probe's thread in the player (queued)
    shaders = rca_shaders(window)
    assert shaders and '-mma-' not in shaders[0] and not window.rca_mma
    assert 'without matrix cores (not used on this GPU: AMD Radeon RX 9070 XT lacks 16x16x16 fp16 matrices)' \
        in window.artifact_status


def test_the_probes_answer_from_its_own_thread_reaches_the_player_queued(player, monkeypatch):
    """As the probe really answers: the signal is emitted on the probe's thread, and the
    picture is applied again on the GUI thread once the queued call is delivered."""
    import threading
    from PySide6.QtWidgets import QApplication
    from test_doubler_player import wait_for
    window = player
    assert '-mma-' in rca_on(window, 'winvk')[0]
    monkeypatch.setattr(MC, 'device', lambda: MC.Device('AMD Radeon RX 9070 XT', MC.AMD, shapes=((16, 16, 16, 0, 0, 0, 0, 3),)))
    applied = []
    real_apply = window.apply_picture
    monkeypatch.setattr(window, 'apply_picture', lambda: applied.append(threading.current_thread()) or real_apply())
    probe = threading.Thread(target=window.matrix_cores_known.emit, name='matrix-cores-probe')
    probe.start()
    probe.join(5)
    assert wait_for(QApplication.instance(), lambda: applied, seconds=5)
    assert applied == [threading.main_thread()] and not window.rca_mma
    assert 'not used on this GPU' in window.artifact_status


@pytest.mark.skipif(os.name != 'nt', reason='Windows Job objects')
def test_a_probe_child_ends_with_a_player_that_dies_without_cleaning_up(tmp_path):
    """A player that crashes (no closeEvent, no atexit): the Job object ends the hung probe."""
    import ctypes
    import subprocess
    import sys
    script = tmp_path / 'crash.py'
    script.write_text(
        'import os, sys, threading, time\n'
        'from luxacris import matrix_cores as MC\n'
        f'MARK = {str(tmp_path / "pid")!r}\n'
        "PROBE = 'import os, time; open(%r, \"w\").write(str(os.getpid())); time.sleep(60)' % MARK\n"
        "MC.probe_command = lambda: ([sys.executable, '-c', PROBE], None)\n"
        'threading.Thread(target=MC.probe_vulkan, daemon=True).start()\n'
        'while not (MC._CHILD.get("proc") and os.path.exists(MARK) and open(MARK).read()): time.sleep(0.01)\n'
        "print(MC._CHILD['proc'].pid, open(MARK).read(), flush=True)\n"
        'os._exit(3)\n', encoding='utf-8')
    root = str(Path(MC.__file__).resolve().parent.parent)      # this checkout's luxacris
    env = {**os.environ, 'PYTHONPATH': root}
    done = subprocess.run([sys.executable, str(script)], cwd=root, env=env,
                          capture_output=True, text=True, timeout=60, creationflags=MC.NO_WINDOW)
    assert done.returncode == 3, done.stderr
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    for pid in map(int, done.stdout.split()):     # the child, and the interpreter running the probe
        handle = k32.OpenProcess(0x00100000, False, pid)        # SYNCHRONIZE
        if handle:
            try:
                assert k32.WaitForSingleObject(ctypes.c_void_p(handle), 5000) == 0, 'the probe outlived its player'
            finally:
                k32.CloseHandle(ctypes.c_void_p(handle))


def test_the_probe_command_is_the_module_or_the_frozen_cores_probe_mode(monkeypatch, tmp_path):
    import sys
    cmd, cwd = MC.probe_command()
    assert cmd[1:] == ['-m', 'luxacris.matrix_cores'] and (Path(cwd) / 'luxacris' / 'matrix_cores.py').is_file()
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(tmp_path / 'luxacris-core.exe'))
    assert MC.probe_command() == ([str(tmp_path / 'luxacris-core.exe'), MC.PROBE_ARG], str(tmp_path))
    entry = (Path(__file__).resolve().parent.parent / 'scripts' / 'frozen_entry.py').read_text(encoding='utf-8')
    assert f"mode == '{MC.PROBE_ARG}'" in entry and 'probe_main as main' in entry


@pytest.mark.integration
def test_the_real_probe_reads_the_devices_as_the_in_process_one_does():
    """The ctypes layouts (VkPhysicalDeviceProperties, VkCooperativeMatrixPropertiesKHR): the
    child's devices equal an in-process probe's, and each has a name and a known vendor."""
    child = MC.probe_vulkan()
    assert child == MC._vulkan_devices()
    assert child and all(d.name and d.vendor for d in child)
    for d in child:
        assert all(len(s) == 8 and s[2] > 0 for s in d.shapes)
        if d.vendor == MC.AMD and MC._AMD_OK.search(d.name):
            assert d.extension and (16, 16, 16, 0, 0, 1, 1, 3) in d.shapes, d


def test_lumas_first_layer_from_slots_is_the_same_conv(monkeypatch):
    """FIRST='s2d': a slot holds a cell row's 2 pixel rows x the 6 pixel columns of the 3-cell
    window (kx folded into K); 3 products per row block (hi + lo weight parts: 6) give the
    plain first layer's conv to fp32 precision, and the bias absorbs the 128 offset."""
    import random
    d = S.load_weights(S.LUMA_NET)
    w = d['W'][0][0]
    sb, tot = RM.l0s_weights(d)
    assert len(sb) == 2 * 3 * 256
    Bw = lambda ky, k, n: sb[(ky * 16 + k) * 16 + n] + sb[((3 + ky) * 16 + k) * 16 + n]
    rnd = random.Random(2)
    px = [[rnd.uniform(0, 255) for _ in range(36)] for _ in range(12)]       # the staged 18 x 6-cell tile
    for x, j in ((0, 0), (7, 2), (15, 3)):
        o = (2 * x, 2 * j)
        for n in (0, 5, 15):
            want = sum(px[o[1] + ky * 2 + dy][o[0] + kx * 2 + dx] * w[n][dy * 2 + dx][ky][kx] / 32.0
                       for ky in range(3) for kx in range(3) for dy in range(2) for dx in range(2))
            got = sum((px[2 * (j + ky) + k // 6][2 * x + k % 6] - 128.0) * Bw(ky, k, n)
                      for ky in range(3) for k in range(12)) + 128.0 * tot[n]
            assert abs(got - want) < 1e-5 * max(1.0, abs(want)), (x, j, n, got, want)
    assert all(sb[(ky * 16 + k) * 16 + n] == 0.0 for ky in range(6) for k in range(12, 16) for n in range(16))
    monkeypatch.setattr(RM, 'FIRST', 's2d-y')
    hk = hooks(S.generate(1920, 1080, 8, mma=True))
    assert hk['RCA Y L0'].count('coopMatMulAdd') == 2 * 4 and '//!COMPUTE 1 1 64 1' in hk['RCA Y L0']
    assert 'coopMatMulAdd' not in hk['RCA C L0']                      # luma only
    monkeypatch.setattr(RM, 'FIRST', 's2d')
    hk = hooks(S.generate(1920, 1080, 8, mma=True))
    assert 'coopMatMulAdd' in hk['RCA Y L0'] and 'coopMatMulAdd' in hk['RCA C L0']


def test_chromas_first_layer_from_slots_is_the_same_conv(monkeypatch):
    """FIRST='s2d' for chroma: a 32-half slot per cell (2x2 Cb/Cr, 4x4 luma guide, 8 zeros);
    per tap 2 K blocks of the slot. With the weights' hi + lo parts the GEMM is the plain
    first layer's conv (layer0_c's channel order) to fp32 precision."""
    import random
    d = S.load_weights(S.CHROMA_NET)
    w = d['W'][0][0]
    sb, tot = RM.l0c_weights(d)
    assert len(sb) == 2 * 18 * 256
    Bw = lambda t, k, n: sb[(t * 32 + k) * 16 + n] + sb[((18 + t * 2) * 16 + k) * 16 + n]
    rnd = random.Random(3)
    cells = {(x, y): {'cb': [[rnd.uniform(0, 255) for _ in range(2)] for _ in range(2)],
                      'cr': [[rnd.uniform(0, 255) for _ in range(2)] for _ in range(2)],
                      'y': [[rnd.uniform(0, 255) for _ in range(4)] for _ in range(4)]} for x in range(3) for y in range(3)}

    def slot(c):         # the shader's packing order (sA[4s] .. sA[4s + 3])
        return ([c['cb'][0][0], c['cb'][0][1], c['cr'][0][0], c['cr'][0][1],
                 c['cb'][1][0], c['cb'][1][1], c['cr'][1][0], c['cr'][1][1]]
                + [c['y'][dy][dx] for dy in range(4) for dx in range(4)] + [None] * 8)
    for n in (0, 7, 15):
        want = 0.0
        for ky in range(3):
            for kx in range(3):
                c = cells[(kx, ky)]
                for dy in range(2):
                    for dx in range(2):
                        want += (c['cb'][dy][dx] * w[n][dy * 2 + dx][ky][kx] + c['cr'][dy][dx] * w[n][4 + dy * 2 + dx][ky][kx]) / 32
                for dy in range(4):
                    for dx in range(4):
                        want += c['y'][dy][dx] * w[n][8 + dy * 4 + dx][ky][kx] / 32
        got = 128.0 * tot[n] + sum((v - 128.0) * Bw(ky * 3 + kx, k, n)
                                   for ky in range(3) for kx in range(3)
                                   for k, v in enumerate(slot(cells[(kx, ky)])) if v is not None)
        assert abs(got - want) < 1e-5 * max(1.0, abs(want)), (n, got, want)
    assert RM._C_SLOT[:8] == [0, 1, 4, 5, 2, 3, 6, 7] and RM._C_SLOT[8:24] == list(range(8, 24))
    monkeypatch.setattr(RM, 'FIRST', 's2d-c')
    hk = hooks(S.generate(1920, 1080, 8, mma=True))
    assert 'coopMatMulAdd' in hk['RCA C L0'] and 'coopMatMulAdd' not in hk['RCA Y L0']


def test_fused_pairs_v2_keep_the_epilogue_on_the_matrix_cores(monkeypatch):
    """FUSE='mid2' (off): hidden layers in pairs, conditioning folded into fp32 weights scaled
    per workgroup, bias as a product with ones, ReLU on the accumulators; the pass list keeps
    the gates and the plain passes' names for what stays unfused."""
    assert RM.FUSE is False
    monkeypatch.setattr(RM, 'FUSE', 'mid2')
    d = S.load_weights(S.LUMA_NET)
    ps, _, _ = RM.plan(d, 1920, 1080)
    assert [p['name'] for p in ps] == ['L0', 'L1L2', 'L3', 'L4']
    pair = ps[1]
    assert pair['sfmt'] == 'f' and len(pair['sbuf']) == 2 * 9 * 256
    w = d['W'][1][0]
    assert pair['sbuf'][(4 * 16 + 3) * 16 + 7] == float(w[7][3][1][1])              # layer 1, tap 4, input 3, output 7
    assert pair['src'].count('coopMatMulAdd') == 2 * 10 and 'C[i] = max(C[i], 0.)' in pair['src']
    hk = hooks(S.generate(1920, 1080, 8, mma=True))
    assert set(hk) >= {'RCA Y L1L2', 'RCA Y L3', 'RCA C L1L2', 'RCA C L3'}
    plain = hooks(S.generate(1920, 1080, 8, mma=False))
    gate = re.search(r'//!WHEN.*', plain['RCA Y L1']).group(0)
    assert re.search(r'//!WHEN.*', hk['RCA Y L1L2']).group(0) == gate


def test_a_line_without_a_newline_is_not_held_forever(player, monkeypatch):
    """Output that never ends its line is passed on once it outgrows PARTIAL_LIMIT."""
    from luxacris import backend as backend_module
    backend = player.backend
    seen = []
    monkeypatch.setattr(backend, '_log', lambda data: seen.append(bytes(data)))
    backend._lines('stderr', b'x' * backend_module.PARTIAL_LIMIT)
    assert backend._partial.get('stderr') and not any(seen)
    backend._lines('stderr', b'x')
    assert b''.join(seen) == b'x' * (backend_module.PARTIAL_LIMIT + 1) and not backend._partial


def test_failure_message_keeps_a_part_line_while_mpv_still_runs(player, monkeypatch):
    """failure_message can come while mpv idles after a failed file: a part line stays held
    for the read that completes it, and is passed on only once mpv has exited."""
    from PySide6.QtCore import QProcess
    backend = player.backend
    seen = []
    monkeypatch.setattr(backend, '_log', lambda data: seen.extend(bytes(data).decode().splitlines()))
    backend._partial['stderr'] = b'[vo/gpu-next/libplacebo] Failed exec'
    monkeypatch.setattr(backend.process, 'state', lambda: QProcess.ProcessState.Running)
    backend.failure_message()
    assert not seen and backend._partial['stderr']
    backend._lines('stderr', b'uting hook, disabling\n')
    assert seen == ['[vo/gpu-next/libplacebo] Failed executing hook, disabling']
    backend._partial['stderr'] = b'[cplayer] last words'
    monkeypatch.setattr(backend.process, 'state', lambda: QProcess.ProcessState.NotRunning)
    backend.failure_message()
    assert seen[-1] == '[cplayer] last words' and not backend._partial


def test_an_integrated_gpu_with_a_carve_out_is_not_taken_for_the_discrete_one():
    """DXGI lists an integrated GPU with 512 MB of dedicated memory first, the discrete one after."""
    gib = 1 << 30
    assert MC.discrete_by_memory([gib // 2, 8 * gib]) == [False, True]
    assert MC.discrete_by_memory([8 * gib, 8 * gib]) == [True, True]
    assert MC.discrete_by_memory([gib // 4]) == [False]
    assert MC.discrete_by_memory([]) == []
