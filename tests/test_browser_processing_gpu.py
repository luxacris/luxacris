# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Picture processing in the browser on the real GPU: headless Chrome and Edge with throw-away profiles,
the extension's processing scripts on a local test page (tests/data/browser/processing.html), and
synthetic clips served from 127.0.0.1 (docs/dev/browser-processing.md).

The browser never shows a window and is muted; nothing is downloaded.
"""
import json
import subprocess
import time
import urllib.parse

import pytest

import golden_frames as gf
import headless_browser as hb

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not hb.ffmpeg(), reason='needs FFmpeg for the test clips')]
W, H = 640, 360


@pytest.fixture(scope='module')
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp('browser-clips')
    y4m = folder / 'banded.y4m'
    gf.write_y4m(y4m, gf.banded(W, H, 255, 3), frames=30)
    sdr = hb.encode(y4m, folder / 'banded.mp4', '-crf', '18', '-preset', 'veryfast', '-g', '30', '-r', '30')
    pq = hb.encode(y4m, folder / 'pq.mp4', '-crf', '18', '-preset', 'veryfast', '-r', '30', colours=hb.PQ)
    return folder, sdr, pq


@pytest.fixture(scope='module', params=['chrome', 'edge'])
def browser(clips, request, tmp_path_factory):
    if not hb.executable(request.param):
        pytest.skip(f'{request.param} is not installed')
    folder = clips[0]
    routes = {'/': hb.ROOT / 'tests' / 'data' / 'browser', '/ext/': hb.ROOT / 'edge-extension', '/media/': folder}
    with hb.Server(routes) as site, hb.Server({'/media/': folder}) as other, hb.Browser(
            request.param, scratch=tmp_path_factory.mktemp(request.param)) as b:
        yield b, site, other


def open_page(browser, site=None, src='/media/banded.mp4', **params):
    b, server, _ = browser
    query = {'site': json.dumps(site or {'on': True}), 'src': src, **params}
    return b.page(server.url('/processing.html?' + urllib.parse.urlencode(query)))


def report(page):
    return page.evaluate('LuxAcrisProcessing.report()')


def wait(page, test, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = report(page)
        if test(r):
            return r
        time.sleep(0.1)
    raise AssertionError(f'timed out: {r}')


def picture(png):
    """Luma-ish samples (mean of R, G, B) of a screenshot on a 4-pixel grid: {(x, y): value}."""
    from PySide6.QtGui import QImage
    image = QImage.fromData(png)
    return {(x, y): sum(image.pixelColor(x, y).getRgb()[:3]) / 3
            for y in range(0, image.height(), 4) for x in range(0, image.width(), 4)}


def edges(png):
    """The mean step between neighbouring pixels of a screenshot, in grey levels: what sharpening raises."""
    from PySide6.QtGui import QImage
    image = QImage.fromData(png).convertToFormat(QImage.Format.Format_Grayscale8)
    w, h, line = image.width(), image.height(), image.bytesPerLine()
    data = bytes(image.constBits())
    steps = [abs(data[y * line + x + 1] - data[y * line + x]) for y in range(h) for x in range(w - 1)]
    return sum(steps) / len(steps)


def test_auto_times_and_draws_the_stream_presets_on_start_and_after_a_choice(browser):
    modes = {'on': True, 'restore': 'auto', 'deband': 'auto', 'double': 'on', 'sharpen': 'auto'}
    with open_page(browser, modes, box='1280x720') as page:
        stages = ['restore', 'deband', 'double', 'sharpen']
        wait(page, lambda r: r['video'] and r['video']['running'] == stages)
        gates = page.evaluate('store.gates')
        assert any('|restore:detail+deband:compressed+double:on+sharpen:medium@' in k for k in gates)
        page.evaluate('setSite({on:true, sharpen:"low"})')
        wait(page, lambda r: r['video'] and r['video']['running'] == ['sharpen'])
        manual = page.evaluate('store.gates')
        assert len(manual) == len(gates) + 1 and any('|sharpen:low@' in k for k in manual)
        page.evaluate(f'setSite({json.dumps(modes)})')
        wait(page, lambda r: r['video'] and r['video']['running'] == stages)
        assert page.evaluate('store.gates') == manual


def test_the_chain_runs_over_the_video_on_this_gpu_and_keeps_the_letterbox(browser):
    """Restore, Deband and the levels run on the real GPU, each timed by the gate first; the canvas
    covers the picture only (a 16:9 video in a 4:3 box keeps its bars) and shows a brighter
    picture when brightness is raised."""
    site = {'on': True, 'restore': 'compressed', 'deband': 'quality', 'brightness': 10}
    with open_page(browser, site, box='640x480') as page:
        r = wait(page, lambda r: r['video'] and r['video']['frames'] >= 10)
        assert 'swiftshader' not in str(r['adapter']).lower()
        assert r['video']['status'] is None
        assert r['video']['stages'] == {'restore': 'On', 'deband': 'On', 'levels': 'On'}
        assert r['video']['running'] == ['restore', 'deband', 'levels']
        gates = page.evaluate('store.gates')
        assert len(gates) == 3 and all(g['ms'] > 0 and g['at'] > 0 for g in gates.values()), gates
        rect = page.evaluate('(() => { const r = document.querySelector("canvas.luxacris-processing")'
                             '.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })()')
        assert rect == [0, 60, 640, 360]
        page.evaluate('(async () => { const v = document.getElementById("v"); v.pause(); v.currentTime = 0.5;'
                      ' await new Promise(r => v.onseeked = r); await new Promise(r => setTimeout(r, 300)); })()')
        clip = {'x': 0, 'y': 0, 'width': 640, 'height': 480}
        shown = picture(page.screenshot(clip))
        page.evaluate('setSite({on: false}); new Promise(r => setTimeout(r, 300))')
        assert page.evaluate('document.querySelector("canvas.luxacris-processing")') is None
        plain = picture(page.screenshot(clip))
    bars = [k for k in shown if k[1] < 56 or k[1] >= 424]
    inside = [k for k in shown if 64 <= k[1] < 416]
    assert max(abs(shown[k] - plain[k]) for k in bars) <= 1
    lift = sum(shown[k] - plain[k] for k in inside) / len(inside)
    assert lift > 5, lift


def press(page, key='b', code='KeyB', **options):
    page.call('Input.dispatchKeyEvent', type='rawKeyDown', key=key, code=code, **options)
    page.call('Input.dispatchKeyEvent', type='keyUp', key=key, code=code)


def test_compare_key_belongs_to_the_focused_processed_document_outside_typing(browser):
    with open_page(browser, {'on': True, 'brightness': 10}) as page:
        page.evaluate("v.style.cssText = 'width:640px;height:360px'; v.parentElement.replaceWith(v); v.tabIndex = 0")
        wait(page, lambda r: r['video'] and r['video']['running'])
        page.evaluate("""window.pageKeys = [];
            document.addEventListener('keydown', e => pageKeys.push(e.key));
            const host = document.body.appendChild(document.createElement('div'));
            const input = host.attachShadow({mode: 'open'}).appendChild(document.createElement('input'));
            input.focus();""")
        press(page)
        page.evaluate("input.blur()")
        for modifiers in (1, 2, 4, 8):  # Alt, Ctrl, Meta, Shift
            press(page, modifiers=modifiers)
        press(page, 'v', 'KeyB')  # a Latin layout's typed shortcut
        page.evaluate("document.body.dispatchEvent(new KeyboardEvent('keydown', {key:'b', bubbles:true}))")
        assert page.evaluate('pageKeys') == ['b'] * 5 + ['v', 'b']
        assert not report(page)['video']['compare']
        page.call('Input.dispatchKeyEvent', type='rawKeyDown', key='и', code='KeyB')
        assert report(page)['video']['compare']
        press(page, 'и', 'KeyB', autoRepeat=True)
        assert report(page)['video']['compare']
        assert len(page.evaluate('pageKeys')) == 7

        page.evaluate("""const embed = document.body.appendChild(document.createElement('iframe'));
            embed.contentDocument.body.tabIndex = 0;
            embed.contentDocument.body.focus();""")
        press(page)
        assert report(page)['video']['compare']
        page.evaluate("embed.remove(); v.focus()")
        assert page.evaluate('document.activeElement === v && v.parentElement === document.body')
        press(page)
        assert not report(page)['video']['compare']
        page.evaluate("v.controls = true")
        wait(page, lambda r: not r['video']['canCompare'])
        press(page)
        assert len(page.evaluate('pageKeys')) == 8
        assert not report(page)['video']['compare']


def test_compare_key_owns_the_press_and_release_on_visible_player_controls(browser):
    with open_page(browser, {'on': True, 'brightness': 10}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'])
        page.evaluate("""window.keys = [];
            for (const type of ['keydown', 'keyup']) document.addEventListener(type, () => keys.push(type));
            const controls = document.querySelector('#box').appendChild(document.createElement('div'));
            controls.style.cssText = 'position:absolute; left:0; bottom:0';
            controls.innerHTML = '<input type=range><input type=checkbox><input type=radio><button>Play</button>';
            const outside = document.body.appendChild(document.createElement('button'));""")
        for index in range(4):
            page.evaluate(f'controls.children[{index}].focus()')
            page.call('Input.dispatchKeyEvent', type='rawKeyDown', key='b', code='KeyB')
            page.evaluate('outside.focus()')
            page.call('Input.dispatchKeyEvent', type='keyUp', key='b', code='KeyB')
            assert page.evaluate('keys') == []
            assert report(page)['video']['compare'] is (index % 2 == 0)
        press(page)
        assert page.evaluate('keys') == ['keydown', 'keyup']
        page.evaluate("""outside.blur(); document.body.style.height = '300vh'; scrollTo(0, innerHeight * 2);
            new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))""")
        assert page.evaluate('v.getBoundingClientRect().bottom < 0')
        press(page)
        assert page.evaluate('keys') == ['keydown', 'keyup'] * 2
        assert not report(page)['video']['compare']


@pytest.mark.parametrize('layout', [
    pytest.param('<div id="bar"></div><div id="media"></div>', id='plyr'),
    pytest.param('<div><div id="media"></div><div><div id="bar"></div></div></div>', id='jw-player'),
    pytest.param('<div id="bar"></div>', id='video-js'),
    pytest.param('<section><div><div><div id="media"></div></div></div></section>'
                 '<aside><div id="bar"></div></aside>', id='nested-overlay'),
])
def test_compare_key_follows_focus_across_player_layouts(browser, layout):
    with open_page(browser, {'on': True, 'brightness': 10}) as page:
        page.evaluate(f"""const root = document.querySelector('#box');
            root.tabIndex = 0;
            root.style.border = '2px solid';
            root.insertAdjacentHTML('beforeend', {json.dumps(layout)});
            const media = root.querySelector('#media');
            if (media) media.append(v);
            v.style.cssText = 'width:640px;height:360px';
            const bar = root.querySelector('#bar');
            bar.style.cssText = 'position:absolute; left:0; bottom:0';
            bar.innerHTML = '<input type=range aria-label=Seek>';
            const seek = bar.firstChild;
            window.pageKeys = [];
            for (const type of ['keydown', 'keyup']) document.addEventListener(type, () => pageKeys.push(type));""")
        wait(page, lambda r: r['video'] and r['video']['running'])
        for target, original in [('seek', True), ('root', False)]:
            assert page.evaluate(f'{target}.focus(); document.activeElement === {target}')
            press(page)
            assert report(page)['video']['compare'] is original, target
            assert page.evaluate('pageKeys') == []


def test_compare_key_leaves_focus_outside_the_video_to_the_page(browser):
    with open_page(browser, {'on': True, 'brightness': 10}) as page:
        page.evaluate("""const area = document.querySelector('#box');
            area.tabIndex = 0;
            area.style.cssText = 'width:760px;height:440px';
            v.style.cssText = 'position:absolute;left:20px;top:20px;width:640px;height:360px';
            area.insertAdjacentHTML('beforeend', '<button id=below>More</button><a id=side href="#">Details</a>');
            const below = area.querySelector('#below'), side = area.querySelector('#side');
            below.style.cssText = 'position:absolute;left:30px;top:380px';
            side.style.cssText = 'position:absolute;left:650px;top:30px';
            window.pageKeys = [];
            for (const type of ['keydown', 'keyup']) document.addEventListener(type, () => pageKeys.push(type));""")
        wait(page, lambda r: r['video'] and r['video']['running'])
        for target in ('area', 'below', 'side'):
            assert page.evaluate(f'{target}.focus(); document.activeElement === {target}')
            press(page)
            assert not report(page)['video']['compare'], target
        # A link crossing the left or top edge, or collapsed by the layout, is outside too.
        for style in ('left:10px;top:40px', 'left:40px;top:10px', 'left:40px;top:40px;width:0;height:0'):
            assert page.evaluate(f"side.style.cssText = 'position:absolute;{style}'; document.activeElement === side")
            press(page)
            assert not report(page)['video']['compare'], style
        assert page.evaluate('pageKeys') == ['keydown', 'keyup'] * 6


def test_compare_leaves_player_editors_and_composition_their_letter(browser):
    with open_page(browser, {'on': True, 'brightness': 10}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'])
        page.evaluate("""const fields = document.querySelector('#box').appendChild(document.createElement('div'));
            fields.style.cssText = 'position:absolute; inset:0';
            fields.innerHTML = '<input><textarea></textarea><select></select><div contenteditable>Comment</div>'
                + '<div tabindex=0 role=textbox>Message</div><div tabindex=0 role=searchbox>Find</div>'
                + '<div tabindex=0 role=combobox>Choose</div><div id=host></div>';
            const host = fields.lastElementChild, closed = host.attachShadow({mode:'closed'});
            const editor = closed.appendChild(document.createElement('input'));
            // This page supplies the extension APIs. The browser does the actual key retargeting.
            chrome.dom = {openOrClosedShadowRoot: el => el === host ? closed : el.shadowRoot};
            window.keys = [];
            for (const type of ['keydown', 'keyup']) document.addEventListener(type, () => keys.push(type));""")
        for index in range(8):
            page.evaluate(f"(fields.children[{index}] === host ? editor : fields.children[{index}]).focus()")
            page.call('Input.dispatchKeyEvent', type='keyDown', key='b', text='b', code='KeyB')
            page.call('Input.dispatchKeyEvent', type='keyUp', key='b', code='KeyB')
            assert not report(page)['video']['compare'], index
            assert page.evaluate('keys') == ['keydown', 'keyup'] * (index + 1)
        assert page.evaluate('editor.value') == 'b'
        # Supply the composing flag on a browser-delivered key independently of text-field focus.
        page.evaluate("editor.blur(); Object.defineProperty(KeyboardEvent.prototype, 'isComposing', {get: () => true}); true")
        press(page)
        assert page.evaluate('keys') == ['keydown', 'keyup'] * 9
        assert not report(page)['video']['compare']


def test_compare_return_during_timing_names_the_view_it_selected(browser):
    with open_page(browser, {'on': True, 'brightness': 10}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'])
        press(page)
        page.evaluate("""const time = LuxAcrisChain.time;
            LuxAcrisChain.time = async (...args) => {
              await new Promise(resolve => window.finishTiming = resolve);
              return time(...args);
            };
            store.gates = {}; listeners.forEach(f => f({gates:{newValue:{}}}, 'local'));
            until(() => !!window.finishTiming)""")
        press(page)
        assert not report(page)['video']['compare']
        assert page.evaluate("document.querySelector('.luxacris-compare-notice')?.innerText") == 'Processed'
        page.evaluate('finishTiming()')
        wait(page, lambda r: r['video']['running'])


def test_compare_return_reports_why_the_chosen_stage_stayed_off(browser):
    with open_page(browser, {'on': True, 'double': 'on'}, box='1280x720') as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['double'])
        press(page)
        page.evaluate("document.querySelector('#box').style.cssText = 'width:640px;height:360px'")
        stage = wait(page, lambda r: 'Not needed (1:1)' in r['video']['stages']['double'])
        press(page)
        picture = report(page)['video']
        assert not picture['compare']
        assert picture['status'] == stage['video']['stages']['double']
        assert page.evaluate("document.querySelector('.luxacris-compare-notice')?.innerText") == picture['status']


def test_compare_key_briefly_shows_the_picture_in_effect(browser):
    with open_page(browser, {'on': True, 'brightness': 10}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'])
        notice = "document.querySelector('.luxacris-compare-notice')"
        for text in ('Original', 'Processed'):
            press(page)
            assert page.evaluate(f'{notice}?.innerText') == text
            assert page.evaluate(f'{notice}.getBoundingClientRect().width > 0 && '
                                 f"getComputedStyle({notice}).pointerEvents === 'none'")
        page.evaluate(f'until(() => !{notice})')
        press(page)
        page.evaluate("v.controls = true")
        reason = wait(page, lambda r: r['video']['status'])['video']['status']
        press(page)
        assert page.evaluate(f'{notice}?.innerText') == reason
        assert not report(page)['video']['running']


def test_double_runs_on_this_gpu_when_the_video_is_shown_enlarged(browser):
    """Double, with Deband before it, runs on the real GPU when the 640x360 video is shown at twice
    its size, timed by the gate first; shown at its own size it stays off with the reason."""
    site = {'on': True, 'deband': 'quality', 'double': 'on'}
    with open_page(browser, site, box='1280x720') as page:
        r = wait(page, lambda r: r['video'] and r['video']['frames'] >= 10)
        assert 'swiftshader' not in str(r['adapter']).lower()
        assert r['video']['status'] is None
        assert r['video']['stages'] == {'deband': 'On', 'double': 'On · Double'}
        assert r['video']['running'] == ['deband', 'double']
        gates = page.evaluate('store.gates')
        assert any(k.endswith('deband:quality+double:on@1280x720') and g['ms'] > 0 for k, g in gates.items()), gates
        rect = page.evaluate('(() => { const r = document.querySelector("canvas.luxacris-processing")'
                             '.getBoundingClientRect(); return [r.width, r.height]; })()')
        assert rect == [1280, 720]
    with open_page(browser, site) as page:
        r = wait(page, lambda r: r['video'] and r['video']['frames'] >= 5)
        assert r['video']['stages'] == {'deband': 'On',
                                        'double': 'On · Not needed (1:1)'}
        assert r['video']['running'] == ['deband']


RESTORE_PLANES = '''(async () => {
  const adapter = await navigator.gpu.requestAdapter({powerPreference: 'high-performance'});
  const device = await adapter.requestDevice({requiredFeatures: [...adapter.features].filter(f => f === 'shader-f16')});
  const bits = @BITS@, w = 640, h = 360, cw = 320, ch = 180;
  const bytes = await (await fetch('/media/restore-planes.raw')).arrayBuffer();
  const raw = bits > 8 ? new Uint16Array(bytes) : new Uint8Array(bytes);
  const y = Float32Array.from(raw.subarray(0, w * h)), c = Float32Array.from(raw.subarray(w * h));
  const usage = GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST | GPUBufferUsage.COPY_SRC;
  const sets = [0, 1].map(n => [y, c].map((a, k) => {
    const b = device.createBuffer({size: a.byteLength, usage, label: `p${n}${k}`});
    if (n === 0) device.queue.writeBuffer(b, 0, a);
    return b;
  }));
  const planes = [{index: 0, width: w, height: h, components: 1}, {index: 1, width: cw, height: ch, components: 2}];
  const out = {};
  for (const preset of ['detail', 'compressed', 'detail']) {
    device.pushErrorScope('validation');
    const stage = await LuxAcrisRestore.create(device, planes, preset, bits);
    const e = device.createCommandEncoder();
    const pass = e.beginComputePass();
    stage.encode(pass, sets[0], sets[1]);
    pass.end();
    const reads = [y, c].map(a => device.createBuffer({size: a.byteLength,
      usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST}));
    reads.forEach((r, k) => e.copyBufferToBuffer(sets[1][k], 0, r, 0, r.size));
    device.queue.submit([e.finish()]);
    const error = await device.popErrorScope();
    if (error) throw new Error(error.message);
    const result = [];
    for (const [k, r] of reads.entries()) {
      await r.mapAsync(GPUMapMode.READ);
      const v = new Float32Array(r.getMappedRange()), a = [y, c][k];
      let sum = 0, finite = true;
      for (let i = 0; i < v.length; i++) { sum += Math.abs(v[i] - a[i]); finite &&= Number.isFinite(v[i]); }
      result.push({change: sum / v.length / 2 ** (bits - 8), finite, sample: Array.from(v.subarray(5000, 5016))});
    }
    stage.destroy();
    out[preset] = out[preset] ? [out[preset], result] : result;
  }
  return out;
})()'''


@pytest.mark.parametrize('name, bits', [('restore.mkv', 8), ('restore10.mkv', 10)])
def test_restore_on_the_planes_of_its_golden_input(browser, clips, name, bits):
    """The translated Restore on the planes of the player's Restore input (tests/data/golden/inputs), 8- and
    10-bit: every pass compiles and runs on the real GPU, both nets change their plane (measured:
    luma 0.46-1.89, chroma 0.11-0.40 8-bit codes on average), the compressed preset more
    than detail, every value is finite, and the same input gives the same output. How close it is to
    the player's own output is checked outside this repository (docs/dev/browser-processing.md, Limits)."""
    raw =subprocess.run([hb.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-i',
                          str(hb.ROOT / 'tests' / 'data' / 'golden' / 'inputs' / name), '-frames:v', '1', '-f',
                          'rawvideo', '-pix_fmt', 'yuv420p' if bits == 8 else 'yuv420p10le', '-'],
                         check=True, capture_output=True, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
    (clips[0] / 'restore-planes.raw').write_bytes(raw)
    with open_page(browser, {'on': False}) as page:
        page.evaluate("loadFile(LuxAcrisSites.STAGE_FILES.restore)")
        r = page.evaluate(RESTORE_PLANES.replace('@BITS@', str(bits)), timeout=120)
    (detail, again), compressed = r['detail'], r['compressed']
    for result in (detail, compressed):
        assert all(p['finite'] for p in result)
        assert all(0.01 < p['change'] < 5 for p in result), result
    assert all(c > d for c, d in zip((p['change'] for p in compressed), (p['change'] for p in detail)))
    assert again == detail


RESTORE_TILED = '''(async () => {
  const {device} = await LuxAcrisChain.open();
  const tw = 640, th = 360, n = 6, planes = LuxAcrisChain.stagePlanes(tw * n, th * n);
  const [{width: w, height: h}, {width: cw, height: ch}] = planes;
  const raw = new Uint8Array(await (await fetch('/media/restore-4k-planes.raw')).arrayBuffer());
  const y = Float32Array.from(raw.subarray(0, w * h)), c = Float32Array.from(raw.subarray(w * h));
  const usage = GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST | GPUBufferUsage.COPY_SRC;
  const sets = [0, 1].map(k => [y, c].map((a, p) => {
    const b = device.createBuffer({size: a.byteLength, usage, label: `p${k}${p}`});
    if (k === 0) device.queue.writeBuffer(b, 0, a);
    return b;
  }));
  device.pushErrorScope('validation');
  const stage = await LuxAcrisRestore.create(device, planes, 'detail', 8);
  const e = device.createCommandEncoder();
  const pass = e.beginComputePass();
  stage.encode(pass, sets[0], sets[1]);
  pass.end();
  const reads = [y, c].map(a => device.createBuffer({size: a.byteLength, usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST}));
  reads.forEach((r, k) => e.copyBufferToBuffer(sets[1][k], 0, r, 0, r.size));
  device.queue.submit([e.finish()]);
  const error = await device.popErrorScope();
  if (error) throw new Error(error.message);
  const out = [];
  for (const r of reads) { await r.mapAsync(GPUMapMode.READ); out.push(new Float32Array(r.getMappedRange()).slice()); r.unmap(); }
  stage.destroy();
  // Per plane (chroma: Cb above Cr, one plane cw wide and 2 * ch high), per tile: the mean change, and the
  // largest difference from the same place in the centre tile (2, 2) of its own plane.
  const result = {};
  for (const [name, o, a, pw, tx, ty, rows] of [['luma', out[0], y, w, tw, th, n], ['chroma', out[1], c, cw, tw / 2, th / 2, 2 * n]]) {
    const tiles = [];
    for (let j = 0; j < rows; j++) for (let i = 0; i < n; i++) {
      let change = 0, diff = 0;
      const cj = j < n ? 2 : n + 2;
      for (let yy = 0; yy < ty; yy++) for (let xx = 0; xx < tx; xx++) {
        const k = (j * ty + yy) * pw + i * tx + xx, centre = (cj * ty + yy) * pw + 2 * tx + xx;
        change += Math.abs(o[k] - a[k]);
        diff = Math.max(diff, Math.abs(o[k] - o[centre]));
      }
      tiles.push({i, j, change: change / (tx * ty), diff, inside: i > 0 && i < n - 1 && j % n > 0 && j % n < n - 1});
    }
    result[name] = tiles;
  }
  return result;
})()'''


def test_restore_restores_every_part_of_a_4k_picture(browser, clips):
    """Restore on 3840x2160 planes tiled 6x6 from its golden input's 640x360 frame: each tile inside the picture
    sees the same neighbourhood and must come out as the centre tile does, and the tiles on the picture's edges
    change about as much (a pass run on part of the picture, or told another plane size, fails it)."""
    raw = subprocess.run([hb.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-i',
                          str(hb.ROOT / 'tests' / 'data' / 'golden' / 'inputs' / 'restore.mkv'), '-frames:v', '1', '-f',
                          'rawvideo', '-pix_fmt', 'yuv420p', '-'],
                         check=True, capture_output=True, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
    tw, th, n = 640, 360, 6

    def tiled(plane, pw, ph):
        return b''.join(plane[r * pw:(r + 1) * pw] * n for r in range(ph)) * n
    y, u, v = raw[:tw * th], raw[tw * th:tw * th * 5 // 4], raw[tw * th * 5 // 4:]
    (clips[0] / 'restore-4k-planes.raw').write_bytes(tiled(y, tw, th) + tiled(u, tw // 2, th // 2)
                                                     + tiled(v, tw // 2, th // 2))
    with open_page(browser, {'on': False}) as page:
        page.evaluate("loadFile(LuxAcrisSites.STAGE_FILES.restore)")
        r = page.evaluate(RESTORE_TILED, timeout=180)
    for name, tiles in r.items():
        centre = [t['change'] for t in tiles if (t['i'], t['j']) == (2, 2)][0]
        assert 0.01 < centre < 5, (name, centre)
        assert max(t['diff'] for t in tiles if t['inside']) <= 1e-3, name
        assert all(0.5 < t['change'] / centre < 2 for t in tiles if not t['inside']), (name, centre, tiles)


DENOISE_PLANES = """(async () => {
  const {device} = await LuxAcrisChain.open();
  const w = 640, h = 360, cw = 320, ch = 180;
  const noisy = new Uint8Array(await (await fetch('/media/denoise-noisy.raw')).arrayBuffer());
  const clean = new Uint8Array(await (await fetch('/media/denoise-clean.raw')).arrayBuffer());
  const y = Float32Array.from(noisy.subarray(0, w * h)), c = Float32Array.from(noisy.subarray(w * h));
  const usage = GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST | GPUBufferUsage.COPY_SRC;
  const sets = [0, 1].map(n => [y, c].map((a, k) => {
    const b = device.createBuffer({size: a.byteLength, usage, label: `p${n}${k}`});
    if (n === 0) device.queue.writeBuffer(b, 0, a);
    return b;
  }));
  const planes = [{index: 0, width: w, height: h, components: 1}, {index: 1, width: cw, height: ch, components: 2}];
  const error = (v, k) => {
    let s = 0;
    for (let i = 0; i < v.length; i++) s += (v[i] - clean[k + i]) ** 2;
    return Math.sqrt(s / v.length);
  };
  const out = {noise: error(y, 0), chromaNoise: error(c, w * h)};
  for (const level of ['medium', 'strong', 'medium']) {
    device.pushErrorScope('validation');
    const stage = await LuxAcrisDenoise.create(device, planes, level, 8);
    const e = device.createCommandEncoder();
    const pass = e.beginComputePass();
    stage.encode(pass, sets[0], sets[1]);
    pass.end();
    const reads = [y, c].map(a => device.createBuffer({size: a.byteLength,
      usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST}));
    reads.forEach((r, k) => e.copyBufferToBuffer(sets[1][k], 0, r, 0, r.size));
    device.queue.submit([e.finish()]);
    const failed = await device.popErrorScope();
    if (failed) throw new Error(failed.message);
    const got = [];
    for (const r of reads) { await r.mapAsync(GPUMapMode.READ); got.push(new Float32Array(r.getMappedRange()).slice()); r.unmap(); }
    let sum = 0;
    got.forEach((a, k) => { for (let i = 0; i < a.length; i++) sum += a[i] * (i % (89 + 8 * k)); });
    const result = {error: error(got[0], 0), chroma: error(got[1], w * h), sum,
      finite: got.every(a => a.every(Number.isFinite))};
    stage.destroy();
    out[level] = out[level] ? [out[level], result] : result;
  }
  return out;
})()"""


def test_restore_runs_on_a_4k_video_on_this_gpu(browser, clips):
    """Restore chosen by hand is not held to 1080p: on a 3840x2160 video it runs, timed by the gate at that size."""
    uhd = clips[0] / 'banded-2160.mp4'
    if not uhd.exists():
        hb.encode(clips[0] / 'banded.y4m', uhd, '-vf', 'scale=3840:2160', '-crf', '18', '-preset', 'veryfast',
                  '-g', '30', '-r', '30')
    with open_page(browser, {'on': True, 'restore': 'detail'}, src='/media/banded-2160.mp4') as page:
        r = wait(page, lambda r: r['video'] and r['video']['frames'] >= 5, timeout=60)
        assert (r['video']['width'], r['video']['height']) == (3840, 2160)
        assert r['video']['stages'] == {'restore': 'On'}
        assert r['video']['running'] == ['restore']
        gates = page.evaluate('store.gates')
        assert [g['ms'] > 0 for k, g in gates.items() if k.endswith('|3840x2160|restore:detail')] == [True], gates


def _denoise_planes(folder):
    """A noisy 8-bit 4:2:0 frame (a ramp with steps, camera-like noise of 4 codes on luma and 2 on chroma) and the
    same frame clean, as the raw planes DENOISE_PLANES reads."""
    import random
    rng = random.Random(1)
    clean = [[min(235, 40 + (150 * x) // W + (24 if (x // 80) % 2 else 0) + (40 * y) // H) for x in range(W)]
             for y in range(H)]
    noisy = [[max(0, min(255, round(v + rng.gauss(0, 4)))) for v in row] for row in clean]
    chroma = [128 + (20 * x) // (W // 2) for _ in range(2) for _ in range(H // 2) for x in range(W // 2)]
    grainy = [max(0, min(255, round(v + rng.gauss(0, 2)))) for v in chroma]
    (folder / 'denoise-noisy.raw').write_bytes(bytes(v for row in noisy for v in row) + bytes(grainy))
    (folder / 'denoise-clean.raw').write_bytes(bytes(v for row in clean for v in row) + bytes(chroma))


def test_denoise_on_noisy_planes_runs_both_levels_on_this_gpu(browser, clips):
    """Both levels compile and run on the real GPU through the device the chain opens (Denoise needs more
    workgroup memory than WebGPU's default), lower the luma error against the clean picture (measured: 4.0
    codes of noise to 1.2 keeping grain, 0.6 removing it) and on chroma, the level that removes grain the more
    on luma, and give the same output for the same input. How close it is to the player's own output is checked
    outside this repository (docs/dev/browser-processing.md, Limits)."""
    _denoise_planes(clips[0])
    with open_page(browser, {'on': False}) as page:
        page.evaluate("loadFile(LuxAcrisSites.STAGE_FILES.denoise)")
        r = page.evaluate(DENOISE_PLANES, timeout=120)
    (medium, again), strong = r['medium'], r['strong']
    assert 3.5 < r['noise'] < 4.5, r
    for level in (medium, strong):
        assert level['finite']
        assert level['error'] < r['noise'] / 2 and level['chroma'] < r['chromaNoise'], r
    assert strong['error'] < medium['error'], r
    assert again == medium


def test_denoise_runs_first_on_the_video_on_this_gpu(browser):
    """Denoise is timed alone, then with Restore after it, and both run on the video, in the players' order."""
    with open_page(browser, {'on': True, 'restore': 'detail', 'denoise': 'strong'}) as page:
        r = wait(page, lambda r: r['video'] and r['video']['frames'] >= 10)
        assert r['video']['running'] == ['denoise', 'restore']
        assert r['video']['stages'] == {'denoise': 'On', 'restore': 'On'}
        keys = page.evaluate('Object.keys(store.gates)')
        assert sorted(k.split('|')[-1] for k in keys) == ['denoise:strong', 'denoise:strong+restore:detail'], keys


SAME_PICTURE = """(async () => {
  const {device} = await LuxAcrisChain.open();
  const v = document.getElementById('v');
  await until(() => v.readyState >= 2 && v.currentTime > 0.2);
  v.pause();
  await new Promise(r => setTimeout(r, 300));
  const w = v.videoWidth, h = v.videoHeight;
  const copy = device.createComputePipeline({layout: 'auto', compute: {entryPoint: 'main', module: device.createShaderModule({
    code: `@group(0) @binding(0) var<storage, read> a: array<f32>;
@group(0) @binding(1) var<storage, read_write> b: array<f32>;
@compute @workgroup_size(64) fn main(@builtin(global_invocation_id) id: vec3u) {
  if (id.x < arrayLength(&b)) { b[id.x] = a[id.x]; }
}`})}});
  // A plane stage that changes nothing: it copies its planes. Doubled: a luma twice the size that is the
  // picture's own luma enlarged as the chain enlarges it to find the doubled luma's change (none).
  const same = {encode(pass, from, to) {
    pass.setPipeline(copy);
    for (const k of [0, 1]) {
      pass.setBindGroup(0, device.createBindGroup({layout: copy.getBindGroupLayout(0), entries: [
        {binding: 0, resource: {buffer: from[k]}}, {binding: 1, resource: {buffer: to[k]}}]}));
      pass.dispatchWorkgroups(Math.ceil(to[k].size / 4 / 64));
    }
  }};
  const enlarge = device.createComputePipeline({layout: 'auto', compute: {entryPoint: 'main', module: device.createShaderModule({
    code: `@group(0) @binding(0) var<storage, read> y: array<f32>;
@group(0) @binding(1) var<storage, read_write> o: array<f32>;
fn y0(p: vec2i) -> f32 { let q = clamp(p, vec2i(0), vec2i(${w}, ${h}) - 1); return y[q.y * ${w} + q.x]; }
@compute @workgroup_size(8, 8) fn main(@builtin(global_invocation_id) id: vec3u) {
  let p = vec2i(id.xy);
  if (any(p >= vec2i(${2 * w}, ${2 * h}))) { return; }
  let u = (vec2f(p) + 0.5) * 0.5 - 0.5;
  let f = floor(u);
  let t = u - f;
  let q = vec2i(f);
  let e = vec2i(1, 0);
  let s = vec2i(0, 1);
  o[p.y * ${2 * w} + p.x] = mix(mix(y0(q), y0(q + e), t.x), mix(y0(q + s), y0(q + e + s), t.x), t.y);
}`})}});
  const output = device.createBuffer({size: 16 * w * h, usage: GPUBufferUsage.STORAGE});
  const doubled = {doubles: true, output, encode(pass, from) {
    pass.setPipeline(enlarge);
    pass.setBindGroup(0, device.createBindGroup({layout: enlarge.getBindGroupLayout(0), entries: [
      {binding: 0, resource: {buffer: from[0]}}, {binding: 1, resource: {buffer: output}}]}));
    pass.dispatchWorkgroups(Math.ceil(w / 4), Math.ceil(h / 4));
  }};
  const info = {width: w, height: h, bits: 8, colour: LuxAcrisLogic.colours({matrix: 'bt709', fullRange: false}, 8)};
  const scaler = async name => ({name, stage: await (name === 'upscale' ? LuxAcrisUpscale : LuxAcrisDownscale).create(device)});
  const draw = async (stages, [ow, oh], view) => {
    const chain = LuxAcrisChain.create(device, info, await Promise.all(stages), 'rgba32float');
    const target = device.createTexture({size: [ow, oh], format: 'rgba32float',
      usage: GPUTextureUsage.RENDER_ATTACHMENT | GPUTextureUsage.COPY_SRC});
    const read = device.createBuffer({size: ow * oh * 16, usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST});
    device.pushErrorScope('validation');
    const e = device.createCommandEncoder();
    chain.encode(e, device.importExternalTexture({source: v}), 'external', target.createView(), view);
    e.copyTextureToBuffer({texture: target}, {buffer: read, bytesPerRow: ow * 16}, [ow, oh]);
    device.queue.submit([e.finish()]);
    const failed = await device.popErrorScope();
    if (failed) throw new Error(failed.message);
    await read.mapAsync(GPUMapMode.READ);
    const out = new Float32Array(read.getMappedRange()).slice();
    read.unmap();
    chain.destroy();
    return out;
  };
  const one = {name: 'same', stage: same}, two = {name: 'same', stage: doubled};
  // A scaler that hands on the picture it is given, at that picture's size: what a scaler reads.
  const handed = {name: 'scaler', stage: {resizes: true, encode: (pass, picture) => picture, destroy() {}}};
  const at = f => [Math.round(f * w), Math.round(f * h)];
  // [the stages, the stages it is compared with, the size shown, the view]: at the picture's size, doubled,
  // shown larger and smaller (cropped) by the browser's own sampling, the picture a scaler is handed (with no
  // stage, with one, doubled), and through Rescale's scalers.
  const cases = {
    'its size': [[one], [], at(1), {}],
    'doubled': [[two], [], at(2), {}],
    'shown larger': [[one], [], at(1.5), {}],
    'shown smaller, cropped': [[one], [], [512, 270], {rect: {x: 0.1, y: 0, width: 0.8, height: 1}}],
    'handed to a scaler': [[handed], [], at(1), {size: at(1)}],
    'handed to a scaler after a stage': [[one, handed], [], at(1), {size: at(1)}],
    'handed to a scaler, doubled': [[two, handed], [], at(2), {size: at(2)}],
    'upscaled': [[one, scaler('upscale')], [scaler('upscale')], at(1.5), {size: at(1.5)}],
    'downscaled': [[one, scaler('downscale')], [scaler('downscale')], at(0.75), {size: at(0.75)}],
    'doubled, then downscaled': [[one, two, scaler('downscale')], [two, scaler('downscale')], at(1.5), {size: at(1.5)}],
  };
  const out = {};
  let sum = 0, spread = 0, count = 0;
  for (const [name, [stages, compared, shown, view]] of Object.entries(cases)) {
    const plain = await draw(compared, shown, view), processed = await draw(stages, shown, view);
    let largest = 0, apart = 0;
    for (let i = 0; i < plain.length; i++) {
      if (i % 4 === 3) continue;
      const d = Math.abs(processed[i] - plain[i]);
      largest = Math.max(largest, d);
      apart += d > 0.5 / 255;
    }
    out[name] = {largest, apart};
    if (name === 'its size') {
      for (let i = 0; i < plain.length; i += 4) {
        sum += plain[i] + plain[i + 1] + plain[i + 2];
        spread += Math.abs(plain[i] - plain[i + 2]);
        count++;
      }
    }
  }
  return {cases: out, mean: sum / count / 3, colour: spread / count, size: [w, h]};
})()"""


@pytest.mark.parametrize('codec', ['h264', 'vp9'])
def test_a_stage_that_changes_nothing_leaves_the_picture_as_shown(browser, clips, codec):
    """A plane stage that leaves its planes as they are gives the picture the video shows without one: at its size;
    after a doubling stage whose luma is the picture's own enlarged, at twice its size; shown larger, and smaller and
    cropped, by the browser's sampling; as the picture a scaler is handed, with no stage, with one, and doubled; and
    enlarged by Upscale or reduced by Downscale, also after the doubling, against the same scaler without the stage.
    On a colourful clip in H.264 (the browser hands the page its picture converted) and in VP9 (its decoded planes,
    where the hardware decodes it), equal within the processed picture's half-float storage on every pixel."""
    folder = clips[0]
    source = folder / 'colour.y4m'
    if not source.exists():
        luma = [[16 + round(c * 219 / 255) for c in row] for row in gf.scene(W, H, 255)]
        gf.write_frames(source, [(luma, *gf.colour_planes(W, H, 8))] * 30)
    name = f'colour-{codec}' + ('.mp4' if codec == 'h264' else '.webm')
    if codec == 'h264':
        hb.encode(source, folder / name, '-crf', '12', '-preset', 'veryfast', '-r', '30')
    else:
        subprocess.run([hb.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y', '-i', str(source), '-c:v',
                        'libvpx-vp9', '-crf', '12', '-b:v', '0', '-pix_fmt', 'yuv420p', '-color_range', 'tv',
                        '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-r', '30',
                        str(folder / name)], check=True, stdin=subprocess.DEVNULL, capture_output=True,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=300)
    with open_page(browser, {'on': False}, src=f'/media/{name}') as page:
        page.evaluate("Promise.all(['upscale', 'downscale'].map(s => loadFile(LuxAcrisSites.STAGE_FILES[s])))")
        r = page.evaluate(SAME_PICTURE, timeout=180)
    assert r['size'] == [W, H] and 0.2 < r['mean'] < 0.8 and r['colour'] > 0.05, r
    assert len(r['cases']) == 10
    for case, found in r['cases'].items():
        assert found['largest'] <= 2 ** -11 and found['apart'] == 0, (case, found)


@pytest.fixture(scope='module')
def colours(clips):
    """A clip whose colours all lie inside the RGB range: the test scene at mid levels, chroma with detail."""
    folder = clips[0]
    luma = [[16 + round(219 * (0.2 + 0.6 * c / 255)) for c in row] for row in gf.scene(W, H, 255)]
    u, v = ([[128 + round((c - 128) * 0.4) for c in row] for row in plane] for plane in gf.colour_planes(W, H, 8))
    y4m = folder / 'colours.y4m'
    gf.write_y4m(y4m, luma, frames=30, chroma=(u, v))
    return hb.encode(y4m, folder / 'colours.mp4', '-crf', '18', '-preset', 'veryfast', '-g', '30', '-r', '30')


def pixels(image, step=4):
    """{(x, y): (r, g, b)} of a QImage on a `step`-pixel grid, 8 pixels in from its edges."""
    return {(x, y): image.pixelColor(x, y).getRgb()[:3]
            for y in range(8, image.height() - 8, step) for x in range(8, image.width() - 8, step)}


def page_shot(browser, site):
    """{(x, y): (r, g, b)} of the page's picture of the colours clip's frame at 0.5 s with `site`'s choices."""
    from PySide6.QtGui import QImage
    with open_page(browser, site, src='/media/colours.mp4') as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == (['levels'] if len(site) > 1 else [])
             and page.evaluate('document.getElementById("v").currentTime') > 0.3)
        page.evaluate('(async () => { const v = document.getElementById("v"); v.pause(); v.currentTime = 0.5;'
                      ' await new Promise(r => v.onseeked = r); await new Promise(r => setTimeout(r, 500)); })()')
        return pixels(QImage.fromData(page.screenshot({'x': 0, 'y': 0, 'width': W, 'height': H})))


def mpv_shot(clip, folder, name, output, levels_opts=None, form='direct'):
    """The QImage of our mpv's picture of `clip`'s frame at 0.5 s for an `output` (its options), the players' levels
    shader in its `form` with `levels_opts` (None: none)."""
    from PySide6.QtGui import QImage
    from luxacris import levels, mpv_probe
    args = ['--vo=gpu-next', '--gpu-api=vulkan', '--hwdec=no', '--ytdl=no', '--start=0.5', *gf.PLAIN, *output]
    passes = ()
    if levels_opts is not None:
        args += ['--glsl-shaders=' + str(levels.shader_file(form, folder)),
                 '--glsl-shader-opts=' + ','.join(f'{key}={value}' for key, value in levels_opts.items())]
        passes = ('luxacris levels',)
    shot = folder / f'{name}.png'
    result = mpv_probe.run(gf.mpv_exe(), clip, args, size=(W, H), shot=shot, passes=passes, paused=True, timeout=180)
    assert shot.exists() and result.get('reason') == 'passes', result
    return QImage(str(shot))


SDR_TARGET = ('--target-trc=bt.1886', '--target-prim=bt.709', '--target-colorspace-hint=no')
# A PQ BT.2020 output with the SDR white at 203 nits, the shot taken in its own colours at 16 bits per channel
PQ_TARGET = ('--target-trc=pq', '--target-prim=bt.2020', '--target-peak=1000', '--target-colorspace-hint=no',
             '--hdr-reference-white=203', '--tone-mapping=clip', '--hdr-compute-peak=no', '--gamut-mapping-mode=clip',
             '--screenshot-tag-colorspace=yes', '--screenshot-high-bit-depth=yes')


def test_the_levels_change_the_frame_alike_on_the_page_and_in_the_players(browser, colours, tmp_path):
    """Brightness, Contrast and Saturation are one definition (luxacris.levels.apply, the page's as it shipped): on
    the same frame a site's saved levels give the definition's picture on the page, and the players' shader in our
    mpv gives the same: each within the rounding of its 8-bit frame of the definition on its own unchanged frame, and
    the two changes within a code of each other (measured on the RX 9070 XT, Vulkan, Chrome and Edge: the page 0.6,
    the players 1.2, the changes 1; repeats 0)."""
    from luxacris import levels
    chosen = {'brightness': 6, 'contrast': 130, 'saturation': 60}
    shown = {}
    for name, site in (('plain', {'on': True}), ('levels', {'on': True, **chosen})):
        shown[f'page {name}'] = page_shot(browser, site)
        shown[f'mpv {name}'] = pixels(mpv_shot(colours, tmp_path, name, SDR_TARGET,
                                               levels.shader_opts(**chosen) if name == 'levels' else None))
    worst = {'page': 0, 'mpv': 0, 'between': 0}
    for at, page_plain in shown['page plain'].items():
        assert max(abs(a - b) for a, b in zip(page_plain, shown['mpv plain'][at])) <= 1, at      # the same frame
        for place in ('page', 'mpv'):
            want = levels.apply([c / 255 for c in shown[f'{place} plain'][at]], **chosen)
            worst[place] = max(worst[place], *(abs(min(w, 1.0) * 255 - got)
                                               for w, got in zip(want, shown[f'{place} levels'][at])))
        changes = [[after - before for after, before in zip(shown[f'{place} levels'][at], shown[f'{place} plain'][at])]
                   for place in ('page', 'mpv')]
        worst['between'] = max(worst['between'], *(abs(a - b) for a, b in zip(*changes)))
    assert worst['page'] <= 1 and worst['mpv'] <= 1.5 and worst['between'] <= 1, worst


def test_on_a_pq_output_the_players_levels_give_the_sdr_outputs_picture_and_the_pages(browser, colours, tmp_path):
    """SDR video on an HDR display: the players' levels work in the video's own BT.709 colours relative to the SDR
    white (luxacris.levels), so the frame our mpv renders for a PQ BT.2020 output, taken back to BT.709 relative to
    the SDR white (203 nits here) and coded with gamma 2.4, is the picture the same levels give on an SDR output and
    on the page, where the frame's colours lie inside the RGB range: within PQ_SAME codes of 255 (measured on the
    RX 9070 XT, Vulkan, Chrome and Edge: the SDR output 1.3 and the page 1.6 at most; repeats 0)."""
    from luxacris import levels
    back = levels.transform('bt.2020', 'bt.709')
    for case, chosen in enumerate(({'brightness': 6, 'contrast': 130, 'saturation': 60},
                                   {'brightness': 0, 'contrast': 150, 'saturation': 0})):
        sdr = pixels(mpv_shot(colours, tmp_path, f'sdr{case}', SDR_TARGET, levels.shader_opts(**chosen)))
        pq = mpv_shot(colours, tmp_path, f'pq{case}', PQ_TARGET,
                      levels.shader_opts(**chosen, into=back, white=203.0), form='pq')
        page = page_shot(browser, {'on': True, **chosen})
        worst = {'sdr': 0, 'page': 0}
        for (x, y), want in sdr.items():
            colour = pq.pixelColor(x, y)
            light = levels._apply_matrix(back, [levels.pq_to_nits(c) / 203.0
                                                for c in (colour.redF(), colour.greenF(), colour.blueF())])
            got = [255 * min(max(levels._power(c, 1 / 2.4), 0.0), 1.0) for c in light]
            worst['sdr'] = max(worst['sdr'], *(abs(a - b) for a, b in zip(got, want)))
            worst['page'] = max(worst['page'], *(abs(a - b) for a, b in zip(got, page[(x, y)])))
        assert worst['sdr'] <= PQ_SAME and worst['page'] <= PQ_SAME, (chosen, worst)


PQ_SAME = 2


def test_sharpen_runs_on_this_gpu_on_the_picture_as_shown(browser):
    """Sharpen, after Deband and the levels, runs on the real GPU on the picture as shown, timed by
    the gate first at the screen's size; alone, it shows the video's own picture sharpened: no
    shift, nothing else (the plain video within a few codes), and its edges steeper (measured on the
    RX 9070 XT: 1.12 times the plain video's mean step between neighbouring pixels)."""
    site = {'on': True, 'deband': 'quality', 'contrast': 105, 'sharpen': 'high'}
    with open_page(browser, site) as page:
        r = wait(page, lambda r: r['video'] and r['video']['frames'] >= 10)
        assert 'swiftshader' not in str(r['adapter']).lower()
        assert r['video']['status'] is None
        assert r['video']['stages'] == {'deband': 'On', 'levels': 'On', 'sharpen': 'On'}
        assert r['video']['running'] == ['deband', 'levels', 'sharpen']
        screen = page.evaluate('[screen.width,screen.height].map(n => Math.round(n*devicePixelRatio)).join("x")')
        gates = page.evaluate('store.gates')
        assert any(k.endswith(f'deband:quality+levels+sharpen:high@{screen}') and g['ms'] > 0
                   for k, g in gates.items()), gates
    with open_page(browser, {'on': True, 'sharpen': 'high'}) as page:
        r = wait(page, lambda r: r['video'] and r['video']['frames'] >= 10)
        assert r['video']['running'] == ['sharpen']
        page.evaluate('(async () => { const v = document.getElementById("v"); v.pause(); v.currentTime = 0.5;'
                      ' await new Promise(r => v.onseeked = r); await new Promise(r => setTimeout(r, 300)); })()')
        clip = {'x': 0, 'y': 0, 'width': W, 'height': H}
        sharpened = page.screenshot(clip)
        page.evaluate('setSite({on: false}); new Promise(r => setTimeout(r, 300))')
        unsharpened = page.screenshot(clip)
    shown, plain = picture(sharpened), picture(unsharpened)
    diff = [shown[k] - plain[k] for k in shown]
    assert abs(sum(diff) / len(diff)) < 1, sum(diff) / len(diff)
    assert sum(abs(d) for d in diff) / len(diff) < 2
    assert edges(sharpened) > 1.05 * edges(unsharpened), (edges(sharpened), edges(unsharpened))


SHARPEN_PICTURE = '''(async () => {
  const adapter = await navigator.gpu.requestAdapter({powerPreference: 'high-performance'});
  const device = await adapter.requestDevice();
  const w = @W@, h = @H@, row = Math.ceil(w * 8 / 256) * 256;
  const data = new Float32Array(await (await fetch('/media/sharpen-in.raw')).arrayBuffer());
  const src = device.createTexture({size: [w, h], format: 'rgba32float',
    usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST});
  device.queue.writeTexture({texture: src}, data, {bytesPerRow: w * 16}, {width: w, height: h});
  const dst = device.createTexture({size: [w, h], format: 'rgba16float',
    usage: GPUTextureUsage.STORAGE_BINDING | GPUTextureUsage.COPY_SRC});
  const out = {};
  for (const strength of LuxAcrisSharpen.strengths) {
    device.pushErrorScope('validation');
    const stage = await LuxAcrisSharpen.create(device, null, strength);
    const e = device.createCommandEncoder();
    const pass = e.beginComputePass();
    stage.encode(pass, src.createView(), dst.createView(), w, h);
    pass.end();
    const read = device.createBuffer({size: row * h, usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST});
    e.copyTextureToBuffer({texture: dst}, {buffer: read, bytesPerRow: row}, {width: w, height: h});
    device.queue.submit([e.finish()]);
    const error = await device.popErrorScope();
    if (error) throw new Error(error.message);
    await read.mapAsync(GPUMapMode.READ);
    const bytes = new Uint8Array(read.getMappedRange());
    let s = '';
    for (let y = 0; y < h; y++) s += String.fromCharCode(...bytes.subarray(y * row, y * row + w * 8));
    out[strength] = btoa(s);
    read.unmap();
    stage.destroy();
  }
  return out;
})()'''


def _sharpen_model(rgb, amount, core, wtex, ov, kappa, unit=1 / 255, luma=(0.2126, 0.7152, 0.0722)):
    """The player's Sharpen pass (luxacris/sharpen.py, its GLSL line by line) on an RGB picture
    (rows of [r, g, b]), in double precision: the luma's 3x3 neighbourhood (edges clamped), the cored
    unsharp mask, the coherence weight and the peak-aware limit, the result added to R, G and B."""
    h, w = len(rgb), len(rgb[0])
    y = [[px[0] * luma[0] + px[1] * luma[1] + px[2] * luma[2] for px in row] for row in rgb]
    core2 = (core * unit) ** 2
    out = []
    for j in range(h):
        up, mid, down = y[max(j - 1, 0)], y[j], y[min(j + 1, h - 1)]
        row = []
        for i in range(w):
            il, ir = max(i - 1, 0), min(i + 1, w - 1)
            c, n, s, wv, e = mid[i], up[i], down[i], mid[il], mid[ir]
            nw, ne, sw, se = up[il], up[ir], down[il], down[ir]
            big_d = c - (4.0 * c + 2.0 * (n + s + wv + e) + (nw + ne + sw + se)) * (1.0 / 16.0)
            d = big_d ** 3 / (big_d * big_d + core2 + 1e-20)
            ax, ay = ne - n + e - c, c - n + e - ne
            bx, by = n - nw + c - wv, wv - nw + c - n
            cx, cy = c - wv + s - sw, sw - wv + s - c
            ex, ey = e - c + se - s, s - c + se - e
            jxx = ax * ax + bx * bx + cx * cx + ex * ex
            jyy = ay * ay + by * by + cy * cy + ey * ey
            jxy = ax * ay + bx * by + cx * cy + ex * ey
            tr, df = jxx + jyy, jxx - jyy
            coh = (df * df + 4.0 * jxy * jxy) / (tr * tr + 1e-20)
            d *= amount * (wtex + (1.0 - wtex) * coh)
            mx, mn = max(n, s, wv, e, nw, ne, sw, se, c), min(n, s, wv, e, nw, ne, sw, se, c)
            r = mx - mn
            if d > 0.0:
                ext = max(c - max(n, s), c - max(wv, e), c - max(nw, se), c - max(ne, sw))
            else:
                ext = max(min(n, s) - c, min(wv, e) - c, min(nw, se) - c, min(ne, sw) - c)
            lim = (mx - c if d > 0.0 else c - mn) + ov * r * min(max(ext * coh / (kappa * r + 1e-6), 0.0), 1.0)
            d *= lim / (lim * lim + d * d + 1e-20) ** 0.5
            row.append([v + d for v in rgb[j][i]])
        out.append(row)
    return out


def test_sharpen_on_a_picture_is_the_players_pass(browser, clips):
    """The translated Sharpen of each strength on the real GPU, on a picture of rings, a checker and
    fine noise (203 x 117: blocks cut at both edges), is the player's pass computed on the CPU
    (_sharpen_model) to within one fp16 step at 1.0; alpha passes through; a stronger strength
    changes the picture more."""
    import base64
    import math
    import random
    import struct

    from luxacris import sharpen
    w, h = 203, 117
    half = struct.Struct('<e')
    noise = random.Random(1)

    def f16(v):                          # the chain's pictures are rgba16float
        return half.unpack(half.pack(min(max(v, 0.0), 1.0)))[0]
    rgb = []
    for y in range(h):
        row = []
        for x in range(w):
            rings = 0.5 + 0.35 * math.cos(((x - w / 2) ** 2 + (y - h / 2) ** 2) / 60.0)
            checker = ((x // 6 + y // 6) % 2) * 0.25
            g = noise.gauss(0.0, 0.01)
            row.append([f16(rings + g), f16(0.6 * rings + checker), f16(1.0 - rings + 0.5 * g)])
        rgb.append(row)
    flat = [v for row in rgb for px in row for v in (*px, 1.0)]
    (clips[0] / 'sharpen-in.raw').write_bytes(struct.pack(f'<{len(flat)}f', *flat))
    with open_page(browser, {'on': False}) as page:
        page.evaluate("loadFile(LuxAcrisSites.STAGE_FILES.sharpen)")
        r = page.evaluate(SHARPEN_PICTURE.replace('@W@', str(w)).replace('@H@', str(h)), timeout=120)
    assert list(r) == list(sharpen.STRENGTHS)
    change = {}
    for strength, data in r.items():
        values = struct.unpack(f'<{w * h * 4}e', base64.b64decode(data))
        model = _sharpen_model(rgb, **sharpen.preset(strength))
        errors, moved = [], []
        for y in range(h):
            for x in range(w):
                o = values[(y * w + x) * 4:(y * w + x) * 4 + 4]
                assert o[3] == 1.0
                errors += [abs(a - b) for a, b in zip(o[:3], model[y][x])]
                moved += [abs(a - b) for a, b in zip(o[:3], rgb[y][x])]
        # Measured: at most 0.00049, 0.00008 on average; a 5 % larger amount gives 0.005-0.007 and 0.0015.
        assert max(errors) < 1e-3 and sum(errors) / len(errors) < 2e-4, (strength, max(errors), sum(errors) / len(errors))
        change[strength] = sum(moved) / len(moved)
    assert 0.0005 < change['low'] < change['medium'] < change['high'], change


@pytest.mark.parametrize('case, params, text', [
    ('protected', {'eme': '1'}, 'Off · protected video'),
    ('cross-origin', {'cross': '1'}, "Off · this site's video cannot be read"),
    ('hdr', {'src': '/media/pq.mp4'}, 'Off · HDR video is not processed in the browser'),
    ('no-webgpu', {'nogpu': '1'}, 'Off · no WebGPU'),
])
def test_a_video_that_cannot_be_processed_stays_off_and_is_never_drawn_over(browser, case, params, text):
    params = dict(params)
    if params.pop('cross', None):
        params['src'] = browser[2].url('/media/banded.mp4')
    with open_page(browser, {'on': True, 'deband': 'quality'}, **params) as page:
        r = wait(page, lambda r: r['video'] and r['video']['status'])
        page.evaluate('new Promise(r => setTimeout(r, 300))')
        r = report(page)
        assert r['video']['status'] == text
        assert r['video']['stages'] == {'deband': text}
        assert r['video']['frames'] == 0
        assert page.evaluate('(() => { const c = document.querySelector("canvas.luxacris-processing");'
                             ' return !c || c.style.visibility === "hidden"; })()')


@pytest.mark.parametrize(('box', 'expected'), [('960x540', ['upscale']), ('320x180', ['downscale']),
                                               ('1120x630', ['double', 'downscale']),
                                               ('1440x810', ['double', 'upscale'])])
def test_rescale_draws_at_the_selected_size(browser, box, expected):
    with open_page(browser, {'on': True, 'double': 'rescale', 'brightness': 1}, box=box) as page:
        page.evaluate('v.pause()')
        result = wait(page, lambda r: r['video'] and r['video']['running'] == expected + ['levels'])
        assert result['video']['frames'] > 0
        assert page.evaluate('document.querySelector("canvas.luxacris-processing").width') == int(box.split('x')[0])
        region = {'x': 0, 'y': 0, 'width': 300, 'height': 160}
        processed = picture(page.screenshot(region))
        page.evaluate('setSite({on:true,double:"off",brightness:1})')
        wait(page, lambda r: r['video'] and r['video']['running'] == ['levels'])
        assert processed != picture(page.screenshot(region))

@pytest.mark.parametrize(('factor', 'stages'), [(1.25, ['upscale']), (1.5, ['double','downscale'])])
def test_rescale_copies_the_visible_pixels_of_a_fractionally_placed_picture(browser, tmp_path, factor, stages):
    flags = (*hb.GPU_FLAGS, f'--force-device-scale-factor={factor}', '--window-size=1280,800')
    name = 'edge' if browser[0].path == hb.executable('edge') else 'chrome'
    with hb.Browser(name, flags=flags, scratch=tmp_path) as scaled, open_page(
            (scaled, *browser[1:]), {'on': True, 'double': 'on'}, box='768x432') as page:
        assert page.evaluate('devicePixelRatio') == factor
        page.evaluate('v.pause()')
        wait(page, lambda r: r['video'] and r['video']['running'] == stages)
        def capture(x, height, y=0, width=768, start=250):
            page.evaluate(f"""(async () => {{
              const before = LuxAcrisProcessing.report().video.frames;
              box.style.cssText = 'width:{width}px;height:{height}px;left:{x}px;top:{y}px';
              v.style.objectPosition = '100% 50%';
              v.style.objectFit = 'cover';
              v.dispatchEvent(new Event('resize'));
              await until(() => LuxAcrisProcessing.report().video.frames > before &&
                document.querySelector('canvas.luxacris-processing')?.height === {height} * {factor});
            }})()""")
            from PySide6.QtGui import QImage
            frame = QImage.fromData(page.screenshot())
            left = int(x * factor + 0.5)
            top = int(height * factor) // 2 + int(y * factor)
            return [frame.pixel(left + i, top + j) for j in range(-20, 20) for i in range(start, start + 150)]
        reference = capture(0, 432)
        assert len(set(reference)) > 2
        for x in (1, 2, 3):
            assert capture(x, 432) == reference
        assert capture(1, 400) == capture(0, 432, -16)
        assert capture(0, 432, width=704) == capture(0, 432, start=250 + round(64 * factor))


def test_a_larger_video_loaded_paused_can_process_its_first_presented_frame(browser):
    with open_page(browser, {'on': True, 'double':'on', 'brightness':12}, box='960x300') as page:
        page.call('Emulation.setDeviceMetricsOverride', width=1400, height=800, deviceScaleFactor=1, mobile=False)
        wait(page, lambda r: r['video'] and r['video']['frames'])
        page.evaluate("""window.nextVideo=v.cloneNode();nextVideo.muted=true;
          nextVideo.style.cssText='position:absolute;left:0;top:320px;width:1000px;height:563px';
          document.body.append(nextVideo)""")
        page.wait('nextVideo.paused && nextVideo.readyState >= 2')
        page.wait("""!box.querySelector('canvas') && (nextVideo.nextElementSibling?.style.visibility === 'visible'
          || LuxAcrisProcessing.report().video?.stages.double === 'Waiting for the video…')""")
        page.evaluate('nextVideo.play()')
        page.wait("nextVideo.nextElementSibling?.style.visibility === 'visible'")
        assert report(page)['video']['running'] == ['upscale', 'levels']


@pytest.mark.parametrize('transform', ['transform:scale(1.25)', 'transform:scale(1.25,1.5)', 'zoom:1.25'])
def test_scaled_container_keeps_the_canvas_over_the_video(browser, transform):
    with open_page(browser, {'on': True, 'double':'on'}, box='768x432') as page:
        page.evaluate(f"box.style.cssText += ';{transform};transform-origin:0 0;margin:8px';"
                      "LuxAcrisProcessing.report();v.dispatchEvent(new Event('resize'))")
        wait(page, lambda r: r['video'] and r['video']['running'] == ['upscale'])
        page.wait("document.querySelector('.luxacris-processing')?.width === 960")
        boxes = page.evaluate("""[v, v.nextElementSibling].map(e=>{
          const {x,y,width,height}=e.getBoundingClientRect();return [x,y,width,height]})""")
        assert boxes[0] == boxes[1]
        assert boxes[0][2] == 960
        page.evaluate("box.style.transform='skewX(8deg)';v.dispatchEvent(new Event('resize'))")
        wait(page, lambda r: r['video']['stages']['double'] == 'Off · the site turns, skews or mirrors the video')
        assert report(page)['video']['running'] == []


def test_an_unmatched_picture_position_recovers_when_the_site_moves_it_back(browser):
    with open_page(browser, {'on':True, 'double':'on'}, box='760x432') as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['upscale'])
        page.evaluate("v.style.objectFit='cover';v.style.objectPosition='calc(100% - 3px) 50%'")
        wait(page, lambda r: r['video']['stages']['double'] == 'Off · the picture position cannot be matched')
        assert report(page)['video']['running'] == []
        page.evaluate("v.style.objectPosition='right center'")
        wait(page, lambda r: r['video']['running'] == ['upscale'])


@pytest.mark.parametrize('sizing', ['content-box', 'border-box'])
def test_scaled_padding_keeps_the_canvas_inside_the_picture(browser, sizing):
    with open_page(browser, {'on': True, 'brightness': 1}) as page:
        page.evaluate(f"box.style.cssText+=';transform:scale(1.25);transform-origin:0 0';"
                      f"v.style.cssText='width:640px;height:360px;box-sizing:{sizing};"
                      "padding:10px;border:6px solid black;object-fit:fill'")
        size = (800,450) if sizing == 'content-box' else (760,410)
        wait(page, lambda r: r['video'] and r['video']['running'] == ['levels'])
        page.wait(f"v.nextElementSibling.width === {size[0]}")
        assert page.evaluate("(() => {const r=v.nextElementSibling.getBoundingClientRect();"
                             "return [r.x,r.y,r.width,r.height]})()") == [20,20,*size]


def test_equal_area_video_boxes_give_the_canvas_to_the_first_in_document_order(browser):
    with open_page(browser, {'on': False}) as page:
        page.evaluate("""(async () => {
            const second = v.cloneNode();
            second.removeAttribute('id');
            second.style.cssText = 'width:720px;height:320px';
            v.after(second);
            await second.play();
            setSite({on:true, brightness:10});
        })()""")
        wait(page, lambda r: r['video'] and r['video']['frames'])
        assert page.evaluate("document.querySelector('canvas.luxacris-processing').previousElementSibling === v")


def test_paused_sticky_video_keeps_its_canvas_aligned_on_repeated_scrolls(browser):
    with open_page(browser, {'on': True, 'brightness': 10}) as page:
        wait(page, lambda r: r['video'] and r['video']['frames'])
        page.evaluate("""v.pause();
            box.style.cssText = 'position:relative;margin-top:100px;width:640px;height:calc(100vh + 640px)';
            v.style.cssText = 'position:sticky;top:20px;height:360px';
            window.canvas = v.nextElementSibling;""")
        page.wait("canvas.getBoundingClientRect().top === 100")
        positions = page.evaluate("""(async () => {
            const positions = [];
            for (const y of [320, 0, 320, 0]) {
                scrollTo(0, y);
                await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
                positions.push([v.getBoundingClientRect().top, canvas.getBoundingClientRect().top]);
            }
            return positions;
        })()""")
        assert positions == [[20, 20], [100, 100], [20, 20], [100, 100]]


def test_fixed_player_and_canvas_escape_the_article_clip(browser):
    with open_page(browser, {'on': True, 'brightness': 15}) as page:
        wait(page, lambda r: r['video'] and r['video']['frames'])
        page.evaluate("""v.pause();box.style.cssText='position:relative;overflow:hidden;width:20px;height:20px';
          v.style.cssText='position:fixed;left:40px;top:30px;width:400px;height:225px';
          v.dispatchEvent(new Event('play'))""")
        page.wait("v.nextElementSibling?.width === 400 && v.nextElementSibling.style.visibility === 'visible'")
        page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        patch = {'x':80,'y':60,'width':50,'height':40}
        drawn = picture(page.screenshot(patch))
        page.evaluate('LuxAcrisProcessing.setCompare(true)')
        original = picture(page.screenshot(patch))
        assert sum(drawn.values()) > sum(original.values())


@pytest.mark.parametrize('own', ["v.style.translate='0px 0px 100px'", "v.style.transform='translateZ(100px)'"])
def test_shared_depth_and_the_videos_own_depth(browser, own):
    with open_page(browser, {'on': True, 'brightness': 12}) as page:
        wait(page, lambda r: r['video'] and r['video']['frames'])
        page.evaluate("v.pause();box.style.transform='perspective(1px) translateZ(0)';"
                      "v.dispatchEvent(new Event('resize'))")
        page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        assert report(page)['video']['running'] == ['levels']
        patch = {'x':75,'y':75,'width':40,'height':40}
        drawn = picture(page.screenshot(patch))
        page.evaluate(own + ";v.dispatchEvent(new Event('resize'))")
        page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        assert report(page)['video']['running'] == ['levels']
        page.evaluate("box.style.cssText+=';transform:none;perspective:500px;transform-style:preserve-3d';"
                      + own + ";v.dispatchEvent(new Event('resize'))")
        off = wait(page, lambda r: r['video']['status'] == 'Off · the site moves the video in depth')
        assert off['video']['running'] == []
        assert picture(page.screenshot(patch)) != drawn


@pytest.mark.parametrize(('start', 'target', 'old', 'new'), [
    ('960x540', (512, 288), 'upscale', 'downscale'), ('512x288', (960, 540), 'downscale', 'upscale')])
def test_resize_presents_a_smooth_picture_while_the_new_scaler_is_timed(browser, start, target, old, new):
    with open_page(browser, {'on': True, 'double': 'on'}, box=start) as page:
        page.call('Emulation.setDeviceMetricsOverride', width=1100, height=600, deviceScaleFactor=1, mobile=False)
        page.evaluate('v.pause()')
        wait(page, lambda r: r['video'] and r['video']['running'] == [old])
        page.evaluate("""const time = LuxAcrisChain.time;
          LuxAcrisChain.time = async (...args) => {await new Promise(r=>window.releaseTiming=r);return time(...args)}""")
        page.evaluate(f"box.style.width='{target[0]}px';box.style.height='{target[1]}px'")
        page.wait(f"!!window.releaseTiming && v.nextElementSibling.width==={target[0]}")
        assert report(page)['video']['running'] == [old]
        crop = {'x':0, 'y':0, 'width':512, 'height':288}
        shown = picture(page.screenshot(crop))
        # Sample the same paused raster with each reference filter, through the same canvas and compositor.
        page.evaluate("""const bind = GPUDevice.prototype.createBindGroup;
          GPUDevice.prototype.createBindGroup = function(desc) {
            const entries = desc.entries.map(e => e.resource instanceof GPUSampler
              ? {...e, resource:this.createSampler({minFilter:window.filter,magFilter:window.filter})} : e);
            return bind.call(this, {...desc, entries});
          }""")
        errors = []
        for mode in ('linear', 'nearest'):
            before = report(page)['video']['frames']
            page.evaluate(f"window.filter='{mode}';v.dispatchEvent(new Event('resize'))")
            wait(page, lambda r: r['video']['frames'] > before)
            pixels = picture(page.screenshot(crop))
            errors.append(sum(abs(value - pixels[p]) for p, value in shown.items()) / len(shown))
        assert errors[0] < errors[1], errors
        page.evaluate('GPUDevice.prototype.createBindGroup=bind;LuxAcrisChain.time=time;releaseTiming()')
        wait(page, lambda r: r['video']['running'] == [new])
