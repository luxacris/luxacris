# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Picture processing in the browser on the real GPU: headless Chrome and Edge with throw-away profiles,
the extension's processing scripts on a local test page (tests/data/browser/processing.html), and
synthetic clips served from 127.0.0.1 (docs/dev/browser-processing.md).

The browser never shows a window and is muted; nothing is downloaded.
"""
import http.server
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
    """Restore, Deband and the levels run on the real GPU, timed by the gate first as one chain; the canvas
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
        assert len(gates) == 1 and all(g['ms'] > 0 and g['at'] > 0 for g in gates.values()), gates
        # The timing covers the canvas drawn (640x360) or more: its size is in the key.
        size = [int(n) for n in next(iter(gates)).split('@')[1].split('x')]
        assert size[0] >= 640 and size[1] >= 360, gates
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


def restore_planes(clips, name='restore.mkv', bits=8):
    """Writes the first frame's planes of Restore's golden input to the clips folder (/media/restore-planes.raw)."""
    raw = subprocess.run([hb.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-i',
                          str(hb.ROOT / 'tests' / 'data' / 'golden' / 'inputs' / name), '-frames:v', '1', '-f',
                          'rawvideo', '-pix_fmt', 'yuv420p' if bits == 8 else 'yuv420p10le', '-'],
                         check=True, capture_output=True, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
    (clips[0] / 'restore-planes.raw').write_bytes(raw)


# Restore luma only against the whole Restore, 8, 10 and 12 bits, on planes of a pattern in each depth's code units:
# the luma bit for bit Restore's own, and no chroma written (the chain keeps the chroma it read).
RESTORE_LUMA = '''(async () => {
  const {device} = await LuxAcrisChain.open();
  const planes = LuxAcrisChain.stagePlanes(128, 72);
  const result = [];
  for (const bits of [8, 10, 12]) {
    const values = planes.map(({width, height, components}) => Float32Array.from({length: width * height * components},
      (_, i) => (24 + (i * 37 + Math.floor(i / 31) * 9) % 210) * 2 ** (bits - 8)));
    const out = [];
    for (const form of [null, 'luma']) {
      out.push(await LuxAcrisChain.guarded(device, async () => {
        const stage = await LuxAcrisRestore.create(device, planes, 'compressed', bits, null, form);
        const usage = GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST | GPUBufferUsage.COPY_SRC;
        const sets = [0, 1].map(n => values.map(a => {
          const b = device.createBuffer({size: a.byteLength, usage});
          if (!n) device.queue.writeBuffer(b, 0, a);
          return b;
        }));
        const reads = values.map(a => device.createBuffer({size: a.byteLength,
          usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST}));
        const e = device.createCommandEncoder(), pass = e.beginComputePass();
        stage.encode(pass, sets[0], sets[1]);
        pass.end();
        reads.forEach((r, k) => e.copyBufferToBuffer(sets[1][k], 0, r, 0, r.size));
        device.queue.submit([e.finish()]);
        const got = [];
        for (const r of reads) { await r.mapAsync(GPUMapMode.READ); got.push(new Float32Array(r.getMappedRange()).slice()); }
        [...reads, ...sets.flat()].forEach(b => b.destroy());
        stage.destroy();
        return {lumaOnly: stage.lumaOnly, planes: got};
      }));
    }
    const differs = (a, b) => a.reduce((n, x, i) => n + (x !== b[i]), 0);
    const [whole, luma] = out;
    result.push({bits, lumaOnly: [whole.lumaOnly, luma.lumaOnly], lumaChanged: differs(whole.planes[0], values[0]),
      lumaDiffers: differs(luma.planes[0], whole.planes[0]),
      chromaWritten: [whole.planes[1], luma.planes[1]].map(p => p.some(v => v !== 0))});
  }
  return result;
})()'''


def test_restore_luma_only_runs_its_luma_net_alone_on_this_gpu(browser):
    """Restore luma only (the gate's step before Restore off), 8, 10 and 12 bits: its luma is Restore's own, bit for
    bit, and it writes no chroma, where the whole Restore writes both."""
    with open_page(browser, {'on': False}) as page:
        page.evaluate("loadFile(LuxAcrisSites.STAGE_FILES.restore)")
        result = page.evaluate(RESTORE_LUMA, timeout=120)
    assert [r['bits'] for r in result] == [8, 10, 12]
    for r in result:
        assert r['lumaOnly'] == [False, True], r
        assert r['lumaChanged'] > 0 and r['lumaDiffers'] == 0, r
        assert r['chromaWritten'] == [True, False], r


# Restore luma only in a chain on the GPU, 8, 10 and 12 bits, after Denoise and before Deband, Double and the scalers:
# the picture is the one a reference stage gives, Restore luma only with a copy of the chroma it read into the
# chroma it writes, bit for bit; and it differs from the chain without Restore.
RESTORE_LUMA_CHAIN = '''(async () => {
  const {device} = await LuxAcrisChain.open();
  const width = 128, height = 72, planes = LuxAcrisChain.stagePlanes(width, height);
  const space = {matrix: 'bt709', fullRange: false}, format = 'rgba16float';
  const input = device.createTexture({size: [width, height], format: 'rgba8unorm',
    usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST});
  const colors = new Uint8Array(width * height * 4);
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++)
    colors.set([60 + ((x * 3 + y * 2) % 130), 80 + ((x + y * 5) % 110), 70 + ((x * 5 + y) % 135), 255], (y * width + x) * 4);
  device.queue.writeTexture({texture: input}, colors, {bytesPerRow: width * 4}, [width, height]);
  const copy = device.createComputePipeline({layout: 'auto', compute: {entryPoint: 'main', module: device.createShaderModule({code: `
    @group(0) @binding(0) var<storage, read> src: array<f32>;
    @group(0) @binding(1) var<storage, read_write> dst: array<f32>;
    @compute @workgroup_size(64) fn main(@builtin(global_invocation_id) id: vec3<u32>) {
      if (id.x < arrayLength(&src)) { dst[id.x] = src[id.x]; }
    }`})}});
  async function render(bits, form, tail, size) {
    return LuxAcrisChain.guarded(device, async () => {
      const stages = [{name: 'denoise', stage: await LuxAcrisDenoise.create(device, planes, 'strong', bits)}];
      if (form) {
        const restore = await LuxAcrisRestore.create(device, planes, 'detail', bits, null, 'luma');
        stages.push({name: 'restore-luma', stage: form === 'luma' ? restore : {destroy: restore.destroy,
          encode(pass, inputs, outputs) {
            restore.encode(pass, inputs, outputs);
            pass.setPipeline(copy);
            pass.setBindGroup(0, device.createBindGroup({layout: copy.getBindGroupLayout(0), entries: [
              {binding: 0, resource: {buffer: inputs[1]}}, {binding: 1, resource: {buffer: outputs[1]}}]}));
            pass.dispatchWorkgroups(Math.ceil(inputs[1].size / 256));
          }}});
      }
      if (tail !== 'present') stages.push({name: 'deband', stage: await LuxAcrisDeband.create(device, planes, 'quality', bits)});
      if (tail.startsWith('double')) stages.push({name: 'double', stage: await LuxAcrisDouble.create(device, planes, 'on', bits)});
      if (tail.endsWith('downscale')) stages.push({name: 'downscale', stage: await LuxAcrisDownscale.create(device)});
      if (tail.endsWith('upscale')) stages.push({name: 'upscale', stage: await LuxAcrisUpscale.create(device)});
      const chain = LuxAcrisChain.create(device, {width, height, bits, planes, colour: LuxAcrisLogic.colours(space, bits)},
        stages, format);
      const target = device.createTexture({size, format, usage: GPUTextureUsage.RENDER_ATTACHMENT | GPUTextureUsage.COPY_SRC});
      const bytesPerRow = Math.ceil(size[0] * 8 / 256) * 256;
      const read = device.createBuffer({size: bytesPerRow * size[1], usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST});
      try {
        const e = device.createCommandEncoder();
        chain.encode(e, input.createView(), 'texture', target.createView(), {size, fullSize: size});
        e.copyTextureToBuffer({texture: target}, {buffer: read, bytesPerRow}, size);
        device.queue.submit([e.finish()]);
        await read.mapAsync(GPUMapMode.READ);
        return new Uint16Array(read.getMappedRange()).slice();
      } finally { read.destroy(); target.destroy(); chain.destroy(); }
    });
  }
  const out = [];
  const differs = (a, b) => a.reduce((n, x, i) => n + (x !== b[i]), 0);
  for (const bits of [8, 10, 12]) for (const [tail, size] of [['present', [128, 72]], ['double', [256, 144]],
      ['double-downscale', [224, 126]], ['double-upscale', [288, 162]], ['upscale', [192, 108]]]) {
    const luma = await render(bits, 'luma', tail, size);
    out.push([bits, tail, differs(luma, await render(bits, 'reference', tail, size)), differs(luma, await render(bits, null, tail, size))]);
  }
  input.destroy();
  return out;
})()'''


def test_restore_luma_only_in_a_chain_leaves_the_chroma_it_read_on_this_gpu(browser):
    """Restore luma only in a chain, 8, 10 and 12 bits, before Deband, Double, Double with Downscale or Upscale after
    it, and Upscale: the picture is, bit for bit, the one of a reference stage that copies the chroma it read into
    the chroma it writes, and differs from the chain without Restore."""
    with open_page(browser, {'on': False}) as page:
        page.evaluate("Promise.all(['restore', 'deband', 'double', 'downscale', 'upscale', 'denoise']"
                      ".map(s => loadFile(LuxAcrisSites.STAGE_FILES[s])))")
        result = page.evaluate(RESTORE_LUMA_CHAIN, timeout=120)
    assert len(result) == 15
    for bits, tail, mismatch, changed in result:
        assert mismatch == 0 and changed > 0, (bits, tail, mismatch, changed)


@pytest.fixture(scope='module')
def software(tmp_path_factory):
    """Chrome with WebGPU on SwiftShader, where a stage's run repeats exactly."""
    if not hb.executable('chrome'):
        pytest.skip('chrome is not installed')
    routes = {'/': hb.ROOT / 'tests' / 'data' / 'browser', '/ext/': hb.ROOT / 'edge-extension'}
    with hb.Server(routes) as site, hb.Browser('chrome', hb.CPU_FLAGS, scratch=tmp_path_factory.mktemp('software')) as b:
        yield b, site


# Deband's script and its copy from before its speed change of 2026-12-17 (tests/data/browser/deband-reference.js)
# on the same planes: bands with a textured part, in each depth's code units. Per size, bits and preset, the samples
# where the two differ and those Deband changed, per plane.
DEBAND_REFERENCE = '''(async () => {
  await loadFile(LuxAcrisSites.STAGE_FILES.deband);
  (0, eval)((await (await fetch('/deband-reference.js')).text())
    .replace('globalThis.LuxAcrisDeband =', 'globalThis.DebandReference ='));
  const {device, info} = await LuxAcrisChain.open();
  const usage = GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST | GPUBufferUsage.COPY_SRC;
  const picture = (w, h, comps, bits) => {
    const a = new Float32Array(w * h * comps);
    for (let c = 0; c < comps; c++) for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const v = x < 2 * w / 3 ? 60 + (x >> 3) + (y >> 4) + 0.3 * c
        : 110 + 50 * Math.sin(x * 0.031 + c) * Math.cos(y * 0.017) + 20 * ((x >> 4) & 1);
      a[(c * h + y) * w + x] = Math.round(v * 2 ** (bits - 8));
    }
    return a;
  };
  const run = (stage, planes, ins, preset, bits) => LuxAcrisChain.guarded(device, async () => {
    const outs = ins.map((b, k) => device.createBuffer({size: b.size, usage, label: `o${k}`}));
    const made = await stage.create(device, planes, preset, bits);
    const e = device.createCommandEncoder(), pass = e.beginComputePass();
    made.encode(pass, ins, outs);
    pass.end();
    const reads = outs.map(b => {
      const r = device.createBuffer({size: b.size, usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST});
      e.copyBufferToBuffer(b, 0, r, 0, b.size);
      return r;
    });
    device.queue.submit([e.finish()]);
    const out = [];
    for (const r of reads) { await r.mapAsync(GPUMapMode.READ); out.push(new Float32Array(r.getMappedRange()).slice()); r.destroy(); }
    made.destroy();
    outs.forEach(b => b.destroy());
    return out;
  });
  const count = (a, b) => a.reduce((n, x, i) => n + (x !== b[i]), 0);
  const out = [];
  for (const [w, h, bits] of [[643, 235, 8], [37, 21, 12], [17, 121, 10], [33, 241, 12], [1280, 720, 10]])
    for (const preset of ['quality', 'compressed']) {
      const planes = LuxAcrisChain.stagePlanes(w, h);
      const arrays = planes.map(p => picture(p.width, p.height, p.components, bits));
      const ins = arrays.map((a, k) => {
        const b = device.createBuffer({size: a.byteLength, usage, label: `i${k}`});
        device.queue.writeBuffer(b, 0, a);
        return b;
      });
      const now = await run(LuxAcrisDeband, planes, ins, preset, bits);
      const before = await run(DebandReference, planes, ins, preset, bits);
      out.push([w, h, bits, preset, now.map((p, k) => count(p, before[k])), now.map((p, k) => count(p, arrays[k]))]);
      ins.forEach(b => b.destroy());
    }
  return {adapter: info, out};
})()'''


def test_deband_draws_the_planes_of_its_script_from_before_its_speed_change(software):
    """On the software adapter, where a run repeats exactly, the page's Deband gives bit for bit the output planes of
    its script from before its speed change of 2026-12-17 (a kept copy), at odd sizes, sizes that end inside a part
    of the picture the GPU works on at once, a tiny video, 8, 10 and 12 bits and both presets; and Deband changes
    each case's picture, so the comparison holds something."""
    b, site = software
    query = urllib.parse.urlencode({'site': json.dumps({'on': False}), 'adapter': 'fallback'})
    with b.page(site.url('/processing.html?' + query)) as page:
        result = page.evaluate(DEBAND_REFERENCE, timeout=600)
    assert 'swiftshader' in json.dumps(result['adapter']).lower(), result['adapter']
    out = result['out']
    assert len(out) == 10
    assert all(o[4] == [0, 0] and o[5][0] > 0 for o in out), out


def hold_slow(page, slow, held=(), ms=1000):
    """Holds every chain that holds all the stages of a set in `slow` `ms` over what this GPU measured, keeps the
    timing of a chain in `held` (its stages joined) waiting until `window.release()`, records each timing's chain and
    size (`window.timings`), and has every chain timed again from another playback speed (the interval not known yet,
    so the first chain timed draws): the gate then steps down as on a slower GPU."""
    page.evaluate('''(async (slow, held, ms) => {
      const create = LuxAcrisChain.create, time = LuxAcrisChain.time;
      window.timings = [];
      LuxAcrisChain.create = (...args) => Object.assign(create(...args), {names: args[2].map(s => s.name)});
      LuxAcrisChain.time = async (device, chain, format, options) => {
        window.timings.push([chain.names.join('+'), options.size]);
        if (held.includes(chain.names.join('+'))) await new Promise(r => window.release = r);
        return (await time(device, chain, format, options)) +
          (slow.some(set => set.every(name => chain.names.includes(name))) ? ms : 0);
      };
      const v = document.getElementById('v');
      await new Promise(r => { v.addEventListener('ratechange', r, {once: true}); v.playbackRate = v.playbackRate === 1 ? 1.25 : 1; });
      store.gates = {};
      listeners.forEach(f => f({gates: {newValue: {}}}, 'local'));
    })(%s, %s, %s)''' % (json.dumps(slow), json.dumps(list(held)), ms))


def stored_reading(page, stages, ms):
    """Sets the stored readings of the chain of `stages` (its labels joined, as in its key) to `ms` and has the gate
    read the frame interval again (another playback speed): as on a GPU where that chain does or does not fit."""
    page.evaluate('''((stages, ms) => {
      for (const [key, entry] of Object.entries(store.gates))
        if (key.split('|').at(-1).split('@')[0] === stages && entry.ms) entry.ms = ms;
      listeners.forEach(f => f({gates: {newValue: structuredClone(store.gates)}}, 'local'));
      const v = document.getElementById('v');
      v.playbackRate = v.playbackRate === 1 ? 1.25 : 1;
    })(%s, %s)''' % (json.dumps(stages), ms))


def test_the_gate_steps_restore_down_to_its_luma_net_on_this_gpu(browser):
    """Where the whole Restore does not fit the 30 fps video (held 1000 ms over), the page runs Restore luma only on
    the real GPU, and the row says so."""
    with open_page(browser, {'on': True, 'restore': 'detail'}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['restore'])
        hold_slow(page, [['restore']])
        r = wait(page, lambda r: r['video']['running'] == ['restore-luma'])
        assert r['video']['stages'] == {'restore': 'On · luma only for this GPU'}
        frames = r['video']['frames']
        wait(page, lambda r: r['video']['frames'] >= frames + 10)
        keys = page.evaluate('Object.keys(store.gates)')
        assert any('|640x360|restore-luma:detail@' in k for k in keys), keys
        # The step's chain is timed at the size drawn only, which decides.
        sizes = [size for names, size in page.evaluate('window.timings') if names == 'restore-luma']
        assert sizes == [[640, 360]], page.evaluate('window.timings')


def test_a_late_chain_stops_at_once_where_its_replacement_was_timed_before_on_this_gpu(browser):
    """With Restore and Restore luma only both timed, where Restore's reading turns over the interval again (its stored
    reading set to 1000 ms) and Restore luma only's making is held: nothing is drawn with the late Restore meanwhile,
    though nothing is timed; then Restore luma only draws."""
    with open_page(browser, {'on': True, 'restore': 'detail'}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['restore'] and r['video']['frames'] >= 5)
        hold_slow(page, [['restore']])
        wait(page, lambda r: r['video']['running'] == ['restore-luma'])
        stored_reading(page, 'restore:detail', 1)
        wait(page, lambda r: r['video']['running'] == ['restore'])
        timed = len(page.evaluate('window.timings'))
        page.evaluate('''(() => {
          const create = LuxAcrisRestore.create;
          LuxAcrisRestore.create = async (...args) => {
            if (args[5] === 'luma') await new Promise(r => window.release = r);
            return create(...args);
          };
          window.release = null;
        })()''')
        stored_reading(page, 'restore:detail', 1000)
        page.evaluate('until(() => window.release, 20000)')
        frames = report(page)['video']['frames']
        time.sleep(0.5)
        assert report(page)['video']['frames'] == frames, 'nothing drawn with the late chain'
        assert page.evaluate('document.querySelector("canvas.luxacris-processing").style.visibility') == 'hidden'
        assert len(page.evaluate('window.timings')) == timed, 'nothing timed'
        page.evaluate('window.release()')
        wait(page, lambda r: r['video']['running'] == ['restore-luma'] and r['video']['frames'] > frames)


def test_a_chain_whose_own_buffers_cannot_be_made_gives_up_its_last_stage_there_only_on_this_gpu(browser):
    """Where the chain of Restore and Deband cannot be made (its own buffer larger than the device allows), Deband is
    off with the GPU's reason in that chain only and Restore runs whole; Deband alone is still tried, and runs."""
    with open_page(browser, {'on': True, 'restore': 'detail', 'deband': 'quality'}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['restore', 'deband'])
        page.evaluate('''(() => {
          const create = LuxAcrisChain.create;
          LuxAcrisChain.create = (device, info, stages, format) => {
            if (stages.map(s => s.name).join('+') === 'restore+deband')
              device.createBuffer({size: device.limits.maxBufferSize + 4, usage: GPUBufferUsage.STORAGE});
            return create(device, info, stages, format);
          };
          store.gates = {};
          listeners.forEach(f => f({gates: {newValue: {}}}, 'local'));
        })()''')
        r = wait(page, lambda r: r['video']['running'] == ['restore'])
        assert r['video']['stages'] == {'restore': 'On', 'deband': 'Off · the GPU could not run it'}
        assert r['video']['fit'] == 'Auto'
        failed = [k.split('|')[-2].split('@')[0] for k in page.evaluate('Object.keys(store.gates)') if 'failed' in k]
        assert failed and set(failed) == {'restore:detail+deband:quality'}, failed
        page.evaluate('setSite({on: true, deband: "quality"})')
        wait(page, lambda r: r['video']['running'] == ['deband'])


def test_the_gate_gives_restore_up_before_deband_on_this_gpu(browser):
    """Where Restore, in either form, does not fit beside Deband (held 1000 ms over), Restore goes first, as in the
    players, though it comes before Deband in the chain."""
    with open_page(browser, {'on': True, 'restore': 'detail', 'deband': 'quality'}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['restore', 'deband'])
        hold_slow(page, [['restore', 'deband'], ['restore-luma', 'deband']])
        r = wait(page, lambda r: r['video']['running'] == ['deband'])
        assert r['video']['stages']['deband'] == 'On'
        assert r['video']['stages']['restore'].startswith('Off · too slow on this GPU ('), r


@pytest.fixture(scope='module', params=['chrome', 'edge'])
def default_browser(clips, request, tmp_path_factory):
    """The browser as a viewer runs it: no developer features, so the GPU's clock reads rounded."""
    if not hb.executable(request.param):
        pytest.skip(f'{request.param} is not installed')
    folder = clips[0]
    routes = {'/': hb.ROOT / 'tests' / 'data' / 'browser', '/ext/': hb.ROOT / 'edge-extension', '/media/': folder}
    with hb.Server(routes) as site, hb.Server({'/media/': folder}) as other, hb.Browser(
            request.param, flags=(), scratch=tmp_path_factory.mktemp(request.param + '-default')) as b:
        yield b, site, other


LEVELS_TIMINGS = '''(async () => {
  const {device, features} = await LuxAcrisChain.open();
  const video = {width: 640, height: 360, bits: 8, colour: LuxAcrisLogic.colours({matrix: 'bt709', fullRange: false}, 8)};
  const chain = LuxAcrisChain.create(device, video, [], 'rgba8unorm');
  const out = [];
  for (let i = 0; i < 40; i++)
    out.push(await LuxAcrisChain.guarded(device, () => LuxAcrisChain.time(device, chain, 'rgba8unorm', {features})));
  chain.destroy();
  return {features, out};
})()'''


def test_a_chain_faster_than_the_rounded_clock_reads_as_one_step_of_it(default_browser):
    """In the browser as a viewer runs it, its GPU clock rounded, the levels alone (a few microseconds on this GPU)
    read as a time on each of 40 timings, never as none (the developer features' clock reads about 0.004 ms; this one
    a step of 0.01 ms or more), and the page runs them."""
    with open_page(default_browser, {'on': True, 'contrast': 110}) as page:
        r = wait(page, lambda r: r['video'] and r['video']['running'] == ['levels'])
        assert r['video']['stages'] == {'levels': 'On'}
        assert all(g['ms'] > 0 for g in page.evaluate('store.gates').values())
        got = page.evaluate(LEVELS_TIMINGS, timeout=120)
    assert 'timestamp-query' in got['features'], got
    assert all(isinstance(t, (int, float)) and t > 0 for t in got['out']), got
    assert min(got['out']) >= 0.01, got


def test_keep_my_choices_draws_the_chain_as_chosen_on_this_gpu(browser):
    """Keep my choices: where Restore (held 1000 ms over what this GPU measured) does not fit the interval, it still
    runs whole on the real GPU, and the Fit to this GPU row says frames drop, as in the players."""
    with open_page(browser, {'on': True, 'restore': 'detail', 'gpuFit': 'keep'}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['restore'] and r['video']['frames'] >= 5)
        assert report(page)['video']['fit'] == 'Keep my choices'
        hold_slow(page, [['restore']])
        r = wait(page, lambda r: r['video']['fit'] == 'Keep my choices · frames drop')
        assert r['video']['running'] == ['restore'] and r['video']['stages'] == {'restore': 'On'}
        frames = r['video']['frames']
        wait(page, lambda r: r['video']['frames'] >= frames + 10)


def test_a_late_chain_is_not_drawn_while_a_lighter_one_is_timed_on_this_gpu(browser):
    """Where the chain drawn turns out over the interval (Restore held 1000 ms over), it is not drawn while the gate
    times Restore luma only (that timing held until released): the page's own picture shows; then the lighter chain
    draws."""
    with open_page(browser, {'on': True, 'restore': 'detail'}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['restore'] and r['video']['frames'] >= 5)
        hold_slow(page, [['restore']], held=['restore-luma'])
        page.evaluate('until(() => window.release, 20000)')
        r = report(page)
        assert r['video']['stages'] == {'restore': 'Timing this GPU…'} and r['video']['fit'] == 'Auto · measuring…', r
        frames = r['video']['frames']
        time.sleep(0.5)
        assert report(page)['video']['frames'] == frames, 'nothing drawn with the late chain'
        assert page.evaluate('document.querySelector("canvas.luxacris-processing").style.visibility') == 'hidden'
        page.evaluate('window.release()')
        r = wait(page, lambda r: r['video']['running'] == ['restore-luma'])
        assert r['video']['fit'] == 'Auto · 1 step down'
        wait(page, lambda r: r['video']['frames'] > frames)


def test_a_stage_that_cannot_be_made_is_off_with_its_own_reason_on_this_gpu(browser):
    """A Restore whose creation makes the GPU report an error (a buffer larger than the device allows) is off with
    the GPU's reason, read in its own error scopes (Deband comes after it) and kept apart from the timings; Deband
    runs."""
    with open_page(browser, {'on': True, 'restore': 'detail', 'deband': 'quality'}) as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['restore', 'deband'])
        page.evaluate('''(() => {
          const create = LuxAcrisRestore.create;
          LuxAcrisRestore.create = async (device, ...rest) => {
            device.createBuffer({size: device.limits.maxBufferSize + 4, usage: GPUBufferUsage.STORAGE});
            return create(device, ...rest);
          };
          store.gates = {};
          listeners.forEach(f => f({gates: {newValue: {}}}, 'local'));
        })()''')
        r = wait(page, lambda r: r['video']['running'] == ['deband'])
        assert r['video']['stages'] == {'restore': 'Off · the GPU could not run it', 'deband': 'On'}
        assert r['video']['fit'] == 'Auto'
        failed = {k.split('|')[-2]: g['fail'] for k, g in page.evaluate('store.gates').items() if '|failed@' in k}
        assert failed == {'restore:detail': 'gpu-error'}


@pytest.mark.parametrize('name, bits', [('restore.mkv', 8), ('restore10.mkv', 10)])
def test_restore_on_the_planes_of_its_golden_input(browser, clips, name, bits):
    """The translated Restore on the planes of the player's Restore input (tests/data/golden/inputs), 8- and
    10-bit: every pass compiles and runs on the real GPU, both nets change their plane (measured:
    luma 0.46-1.89, chroma 0.11-0.40 8-bit codes on average), the compressed preset more
    than detail, every value is finite, and the same input gives the same output. How close it is to
    the player's own output is checked outside this repository (docs/dev/browser-processing.md, Limits)."""
    restore_planes(clips, name, bits)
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
  const channels = a => [0, 1].map(k => error(a.subarray(k * cw * ch, (k + 1) * cw * ch), w * h + k * cw * ch));
  const out = {noise: error(y, 0), chromaNoise: channels(c)};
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
    const result = {error: error(got[0], 0), chroma: channels(got[1]), sum,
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
        assert [g['ms'] > 0 for k, g in gates.items() if '|3840x2160|restore:detail@' in k] == [True], gates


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
    """Both levels compile and run on the real GPU through the device the chain opens, lower the luma error
    against the clean picture (measured: 4.0 codes of noise to 1.2 keeping grain, 0.6 removing it) and that of
    each colour channel by itself to under three quarters of its noise (measured: 2.0 codes to 1.2 and 1.1 keeping
    grain, 0.4 removing it), the level that removes grain the more on luma, and give the same output for the same
    input. How close it is to the player's own output is checked outside this repository
    (docs/dev/browser-processing.md, Limits)."""
    _denoise_planes(clips[0])
    with open_page(browser, {'on': False}) as page:
        page.evaluate("loadFile(LuxAcrisSites.STAGE_FILES.denoise)")
        r = page.evaluate(DENOISE_PLANES, timeout=120)
    (medium, again), strong = r['medium'], r['strong']
    assert 3.5 < r['noise'] < 4.5, r
    for level in (medium, strong):
        assert level['finite']
        assert level['error'] < r['noise'] / 2, r
        assert all(e < 0.75 * n for e, n in zip(level['chroma'], r['chromaNoise'], strict=True)), r
    assert strong['error'] < medium['error'], r
    assert again == medium


DENOISE_FLAT = """(async () => {
  const open = async limits => (await navigator.gpu.requestAdapter()).requestDevice({requiredLimits: limits});
  const devices = {chain: (await LuxAcrisChain.open()).device,
    default: await open({maxComputeWorkgroupStorageSize: 32768}), plain: await open({})};
  const noise = i => (Math.imul(i + 1, 2654435761) >>> 24) % 9 - 4;
  const picture = (w, h, luma, colour) => {
    const cw = Math.ceil(w / 2), ch = Math.ceil(h / 2);
    return [[{index: 0, width: w, height: h, components: 1}, {index: 1, width: cw, height: ch, components: 2}],
      [Float32Array.from({length: w * h}, (_, i) => luma(i % w, Math.floor(i / w), i)),
        Float32Array.from({length: cw * ch * 2},
          (_, i) => colour(i % cw, Math.floor(i / cw) % ch, Math.floor(i / (cw * ch)), i))]];
  };
  // A flat picture with a noisy ramp in its middle, on luma and on both colour channels.
  const inside = (x, y, s) => x >= 256 / s && x < 384 / s && y >= 128 / s && y < 232 / s;
  const far = (x, y, s) => x < 192 / s || x >= 448 / s || y < 64 / s || y >= 296 / s;
  const ramp = (x, y, s, c) => inside(x, y, s) ? 70 + c * 40 + (60 / s) * (x - 256 / s) / (128 / s)
    : [100, 128, 96][s - 1 + c];
  const [planes, clean] = picture(640, 360, (x, y) => ramp(x, y, 1, 0), (x, y, c) => ramp(x, y, 2, c));
  const noisy = picture(640, 360, (x, y, i) => ramp(x, y, 1, 0) + (inside(x, y, 1) ? noise(i) : 0),
    (x, y, c, i) => ramp(x, y, 2, c) + (inside(x, y, 2) ? noise(i) / 2 : 0));
  // A flat picture with one-code spots near the edges of the areas each layout's workgroups cover, on luma and on the
  // second colour channel only, and in the last column and row.
  const spots = new Set(['0 656 200', '0 300 369', '1 328 90']);
  for (const [p, sides, steps, oy, ox] of [[0, [41, 25], [0, 2, 4, 6], 11, 13], [1, [25, 15], [0, 3, 6], 5, 6]]) {
    for (const t of sides) for (const d of steps) {
      spots.add(`${p} ${3 * t + d} ${t + oy + d}`);
      spots.add(`${p} ${t + ox + d} ${3 * t + d}`);
    }
  }
  const spotted = picture(657, 370, (x, y) => spots.has(`0 ${x} ${y}`) ? 101 : 100,
    (x, y, c) => c === 1 ? (spots.has(`1 ${x} ${y}`) ? 97 : 96) : 128);
  // A flat picture with detail on luma and, elsewhere, on the second colour channel only.
  const one = picture(640, 360, (x, y, i) => x >= 200 && x < 400 && y >= 100 && y < 250 ? 100 + noise(i) : 100,
    (x, y, c, i) => c === 1 ? (x >= 50 && x < 150 && y >= 20 && y < 90 ? 96 + noise(i) : 96) : 128);
  const run = async (device, [sizes, data], level) => {
    const usage = GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST | GPUBufferUsage.COPY_SRC;
    const sets = [0, 1].map(n => data.map((a, k) => {
      const b = device.createBuffer({size: a.byteLength, usage, label: `p${n}${k}`});
      if (n === 0) device.queue.writeBuffer(b, 0, a);
      return b;
    }));
    device.pushErrorScope('validation');
    const stage = await LuxAcrisDenoise.create(device, sizes, level, 8);
    const e = device.createCommandEncoder();
    const pass = e.beginComputePass();
    stage.encode(pass, sets[0], sets[1]);
    pass.end();
    const reads = data.map(a => device.createBuffer({size: a.byteLength,
      usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST}));
    reads.forEach((r, k) => e.copyBufferToBuffer(sets[1][k], 0, r, 0, r.size));
    device.queue.submit([e.finish()]);
    const failed = await device.popErrorScope();
    if (failed) throw new Error(failed.message);
    const got = [];
    for (const r of reads) { await r.mapAsync(GPUMapMode.READ); got.push(new Float32Array(r.getMappedRange()).slice()); r.unmap(); }
    stage.destroy();
    return got;
  };
  const out = {}, first = {};
  for (const [name, device] of Object.entries(devices)) {
    for (const level of ['medium', 'strong']) {
      const outputs = [];
      for (const input of [noisy, spotted, one]) outputs.push(await run(device, input, level));
      const flat = [0, 0];
      let error = 0, before = 0;
      outputs[0].forEach((a, k) => {
        const {width: w, height: h} = planes[k], s = k + 1;
        a.forEach((v, i) => {
          const x = i % w, y = Math.floor(i / w) % h;
          if (far(x, y, s)) flat[k] = Math.max(flat[k], Math.abs(v - clean[k][i]));
          if (inside(x, y, s) && k === 0) {
            error += (v - clean[0][i]) ** 2;
            before += (noisy[1][0][i] - clean[0][i]) ** 2;
          }
        });
      });
      // Samples whose bits differ from the chain's output for the same picture and level, per picture and plane.
      const bits = outputs.flat().map(a => new Uint32Array(a.buffer));
      first[level] ??= bits;
      out[name + ' ' + level] = {flat, error: Math.sqrt(error / before),
        finite: outputs.flat().every(a => a.every(Number.isFinite)),
        differ: bits.map((a, k) => a.filter((v, i) => v !== first[level][k][i]).length),
        limits: [device.limits.maxComputeWorkgroupStorageSize, device.limits.maxComputeInvocationsPerWorkgroup]};
    }
  }
  return out;
})()"""


def test_denoise_keeps_a_flat_picture_flat_beside_detail_on_this_gpu(browser):
    """Both levels, in each of the page's layouts (on the chain's device, which allows 512 threads, and on devices with
    256 threads and 32 KiB or WebGPU's default 16 KiB of workgroup memory): on a flat picture with a noisy ramp in its
    middle every value is finite, the picture away from the ramp keeps its value on both planes (measured: within
    0.017 of a code) and the ramp's error against the clean ramp is under 1.1 times the noisy ramp's, strong's under
    medium's (measured: 1.00 times at medium, 0.79 at strong); and every layout gives the same output, bit for bit,
    on that picture, on a flat one with one-code spots on luma and on one colour channel near the edges of the areas
    each layout's workgroups cover, and on a flat one with detail on one colour channel only."""
    with open_page(browser, {'on': False}) as page:
        page.evaluate("loadFile(LuxAcrisSites.STAGE_FILES.denoise)")
        r = page.evaluate(DENOISE_FLAT, timeout=120)
    assert r['chain medium']['limits'][1] >= 512, r
    assert r['default medium']['limits'] == [32768, 256] and r['plain medium']['limits'] == [16384, 256], r
    for name, level in r.items():
        assert level['finite'], (name, r)
        assert max(level['flat']) < 0.1, (name, r)
        assert level['error'] < 1.1, (name, r)
        assert level['differ'] == [0] * 6, (name, r)
    for device in ('chain', 'default', 'plain'):
        assert r[device + ' strong']['error'] < r[device + ' medium']['error'], r


def test_denoise_runs_first_on_the_video_on_this_gpu(browser):
    """Denoise and Restore after it run on the video, in the players' order, timed as one chain."""
    with open_page(browser, {'on': True, 'restore': 'detail', 'denoise': 'strong'}) as page:
        r = wait(page, lambda r: r['video'] and r['video']['frames'] >= 10)
        assert r['video']['running'] == ['denoise', 'restore']
        assert r['video']['stages'] == {'denoise': 'On', 'restore': 'On'}
        keys = page.evaluate('Object.keys(store.gates)')
        assert [k.split('|')[-1].split('@')[0] for k in keys] == ['denoise:strong+restore:detail'], keys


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
  // A scaler drawing a picture of `from` at `to`; the passes its plan runs there are kept.
  const used = {upscale: [], downscale: []};
  const scaled = (name, from, to) => {
    const plan = (name === 'upscale' ? LuxAcrisUpscale : LuxAcrisDownscale).plan(...from, ...to);
    used[name].push(...Array.from(plan.steps, s => s.pass));
    return scaler(name);
  };
  const draw = async (stages, [ow, oh], view) => {
    const chain = LuxAcrisChain.create(device, info, await Promise.all(stages), 'rgba32float');
    const target = device.createTexture({size: [ow, oh], format: 'rgba32float',
      usage: GPUTextureUsage.RENDER_ATTACHMENT | GPUTextureUsage.COPY_SRC});
    // A copy's rows are whole multiples of 256 bytes.
    const row = Math.ceil(ow * 16 / 256) * 256;
    const read = device.createBuffer({size: row * oh, usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST});
    device.pushErrorScope('validation');
    const e = device.createCommandEncoder();
    chain.encode(e, device.importExternalTexture({source: v}), 'external', target.createView(), view);
    e.copyTextureToBuffer({texture: target}, {buffer: read, bytesPerRow: row}, [ow, oh]);
    device.queue.submit([e.finish()]);
    const failed = await device.popErrorScope();
    if (failed) throw new Error(failed.message);
    await read.mapAsync(GPUMapMode.READ);
    const mapped = new Float32Array(read.getMappedRange()), out = new Float32Array(ow * oh * 4);
    for (let y = 0; y < oh; y++) out.set(mapped.subarray(y * row / 4, y * row / 4 + ow * 4), y * ow * 4);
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
  // stage, with one, doubled), and through Rescale's scalers at sizes that run each of their passes.
  const up = to => [[one, scaled('upscale', [w, h], to)], [scaler('upscale')], to, {size: to}];
  const down = to => [[one, scaled('downscale', [w, h], to)], [scaler('downscale')], to, {size: to}];
  const cases = {
    'its size': [[one], [], at(1), {}],
    'doubled': [[two], [], at(2), {}],
    'shown larger': [[one], [], at(1.5), {}],
    'shown smaller, cropped': [[one], [], [512, 270], {rect: {x: 0.1, y: 0, width: 0.8, height: 1}}],
    'handed to a scaler': [[handed], [], at(1), {size: at(1)}],
    'handed to a scaler after a stage': [[one, handed], [], at(1), {size: at(1)}],
    'handed to a scaler, doubled': [[two, handed], [], at(2), {size: at(2)}],
    'upscaled': up(at(1.5)),
    'upscaled by 2': up(at(2)),
    'upscaled by 4/3': up(at(4 / 3)),
    'upscaled, width only': up([Math.round(1.5 * w), h]),
    'upscaled, height only': up([w, Math.round(1.5 * h)]),
    'downscaled': down(at(0.75)),
    'downscaled to a third': down(at(1 / 3)),
    'downscaled to a fifth': down(at(0.2)),
    'doubled, then downscaled': [[one, two, scaled('downscale', at(2), at(1.5))], [two, scaler('downscale')], at(1.5),
      {size: at(1.5)}],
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
  const passes = Object.fromEntries(Object.entries(used).map(([k, v]) => [k, [...new Set(v)].sort()]));
  return {cases: out, mean: sum / count / 3, colour: spread / count, size: [w, h], passes};
})()"""


@pytest.mark.parametrize('codec', ['h264', 'vp9'])
def test_a_stage_that_changes_nothing_leaves_the_picture_as_shown(browser, clips, codec):
    """A plane stage that leaves its planes as they are gives the picture the video shows without one: at its size;
    after a doubling stage whose luma is the picture's own enlarged, at twice its size; shown larger, and smaller and
    cropped, by the browser's sampling; as the picture a scaler is handed, with no stage, with one, and doubled; and
    enlarged by Upscale or reduced by Downscale (at sizes that run every pass of each), also after the doubling,
    against the same scaler without the stage.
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
    assert len(r['cases']) == 16
    assert r['passes'] == {'upscale': list(range(6)), 'downscale': list(range(6))}, r['passes']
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
    """The QImage of our mpv's picture of `clip`'s frame at 0.5 s for an `output` (its options), the levels'
    reference shader (levels.generate) in its `form` with `levels_opts` (None: none)."""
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
    the same frame a site's saved levels give the definition's picture on the page, and its reference shader in our
    mpv gives the same: each within the rounding of its 8-bit frame of the definition on its own unchanged frame, and
    the two changes within a code of each other (measured on the RX 9070 XT, Vulkan, Chrome and Edge: the page 0.6,
    our mpv 1.2, the changes 1; repeats 0)."""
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
    # A different alpha across tile boundaries catches a store from a neighbour or a constant.
    flat = [v for y, row in enumerate(rgb) for x, px in enumerate(row)
            for v in (*px, ((x + 3 * y) % 256) / 256)]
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
                assert o[3] == flat[(y * w + x) * 4 + 3]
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


# The browser's subtitles (docs/dev/browser-processing.md, "The browser's subtitles"), drawn by the page on two tracks:
# markup, settings and a second track's line at 0-3 s; vertical text, ruby and the second track alone at 3-5 s; cues that
# come and go at 5-10 s; right-to-left text at its start or end at 10-13 s; ruby in cues of several lines at 13-16 s.
# [start, end, text, settings, track]
PAGE_CUES = [
    [0, 3, 'Bottom line one', {}, 0],
    [0, 3, 'Second cue <b>bold</b>\nwith <i>two</i> lines', {}, 0],
    [0, 3, 'Top left <c.yellow>class</c> text that is long enough to wrap in forty per cent',
     {'line': 0, 'align': 'start', 'position': 10, 'size': 40}, 0],
    [0, 3, '<c.a>past</c> <00:00:01.000><c.b>now</c> <00:00:02.500><c.c>later</c> tail', {'line': 3, 'position': 20, 'size': 30}, 0],
    [0, 3, 'Middle percent', {'line': 50, 'snapToLines': False, 'align': 'end'}, 0],
    [0, 3, 'percent one', {'line': 40, 'snapToLines': False, 'position': 50, 'size': 50}, 0],
    [0, 3, 'percent two', {'line': 41, 'snapToLines': False, 'position': 50, 'size': 50}, 0],
    [0, 3, 'second track', {}, 1],
    [3, 5, '縦書きの\n字幕', {'vertical': 'rl', 'line': 0, 'align': 'start'}, 0],
    [3, 5, '<ruby>漢<rt>かん</rt></ruby> <v Bob>voice</v> <u>under</u> &lrm;שלום', {'line': 0, 'size': 50, 'position': 30}, 0],
    [3, 5, 'second track alone', {'size': 50}, 1],
    [5, 7, 'first A', {}, 0],
    [6, 9, 'second B', {}, 0],
    [8, 10, 'third C', {}, 0],
    [10, 13, 'שלום start', {'align': 'start', 'size': 40, 'line': 0}, 0],
    [10, 13, 'שלום end at 30', {'align': 'end', 'position': 30, 'size': 40, 'line': 2}, 0],
    [10, 13, 'שלום start at 70', {'align': 'start', 'position': 70, 'size': 40, 'line': 4}, 0],
    [10, 13, 'שלום end', {'align': 'end', 'size': 40, 'line': 6}, 0],
    [10, 13, 'שלום start at 20', {'align': 'start', 'position': 20, 'size': 30, 'line': 8}, 0],
    [13, 14, '<ruby>漢<rt>かん</rt></ruby>\nBottom', {}, 0],
    [14, 15, '<ruby>漢<rt>かん</rt></ruby>\nMiddle\nBottom', {}, 0],
    [15, 16, 'Top\n<ruby>漢<rt>かん</rt></ruby>\nBottom', {}, 0],
]
ADD_CUES = """(cues => {
  const tracks = [v.addTextTrack('subtitles', 'page', 'en'), v.addTextTrack('subtitles', 'page 2', 'en')];
  for (const [start, end, text, settings, track] of cues) tracks[track].addCue(Object.assign(new VTTCue(start, end, text), settings));
  for (const track of tracks) track.mode = 'showing';
})(%s)"""
# Chrome and Edge started with this caption style (--force-caption-style, which sets these two colours over the
# browser's own style), and the values of Windows' ClosedCaptionProperties that map to it (caption_style.py): yellow
# text, blue at 25 % behind it, the rest at Windows' default.
FORCED = {'text-color': 'rgba(255,255,0,1)', 'background-color': 'rgba(0,0,255,0.25098039215686274)'}
WINDOWS = {'fontColor': 6, 'fontOpacity': 1, 'fontSize': 0, 'fontStyle': 0, 'fontEffect': 0, 'backgroundColor': 5,
           'backgroundOpacity': 3, 'regionColor': 0, 'regionOpacity': 0}
DEFAULTS = dict.fromkeys(WINDOWS, 0)
SEEK = """(async t => {
  v.pause();
  await new Promise(r => { v.addEventListener('seeked', r, {once: true}); v.currentTime = t; });
  await new Promise(r => setTimeout(r, 300));
})(%s)"""
# A cue box as the page shows it: its text, its box's and its cue's rectangles, their style and the cue's parts.
READ_CUE = """function () {
  const r = this.getBoundingClientRect(), cue = this.firstElementChild, c = cue.getBoundingClientRect();
  const s = getComputedStyle(cue), b = getComputedStyle(this);
  return {text: this.textContent, box: [r.x, r.y, r.width, r.height], cue: [c.x, c.y, c.width, c.height],
    style: [s.fontFamily, s.fontSize, s.lineHeight, s.color, s.backgroundColor, s.fontVariant, s.textShadow, s.unicodeBidi,
      b.textAlign, b.writingMode, b.direction],
    parts: Array.from(cue.querySelectorAll('*')).map(e => {
      const p = getComputedStyle(e);
      return [e.textContent, p.color, p.fontWeight, p.fontStyle, p.fontSize, p.textDecorationLine];
    })};
}"""


def captioned_browser(name, style, tmp_path_factory, clips):
    """A headless `name` started with the caption style `style` (--force-caption-style), and its local sites."""
    folder = clips[0]
    routes = {'/': hb.ROOT / 'tests' / 'data' / 'browser', '/ext/': hb.ROOT / 'edge-extension', '/media/': folder}
    flags = (*hb.GPU_FLAGS, '--force-caption-style=' + json.dumps(style, separators=(',', ':')))
    return hb.Server(routes), hb.Server({'/media/': folder}), hb.Browser(name, flags=flags,
                                                                          scratch=tmp_path_factory.mktemp(name))


@pytest.fixture(scope='module', params=['chrome', 'edge'])
def captioned(clips, request, tmp_path_factory):
    """Chrome or Edge with the yellow on blue caption style (FORCED)."""
    if not hb.executable(request.param):
        pytest.skip(f'{request.param} is not installed')
    site, other, browser = captioned_browser(request.param, FORCED, tmp_path_factory, clips)
    with site, other, browser:
        yield browser, site, other


@pytest.fixture(scope='module')
def subtitled(clips):
    """A flat 20 s clip, served beside the other clips."""
    folder = clips[0]
    clip = folder / 'flat.mp4'
    if not clip.exists():
        subprocess.run([hb.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                        f'color=c=0x406080:s={W}x{H}:r=30:d=20', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                        '-color_range', 'tv', '-x264-params', hb.BT709, '-g', '15', '-movflags', '+faststart', str(clip)],
                       check=True, stdin=subprocess.DEVNULL, capture_output=True, creationflags=hb.NO_WINDOW, timeout=300)
    return '/media/flat.mp4'


def drawn_cues(page):
    """{'browser': the cue boxes the browser draws inside the video, 'layer': those drawn over the canvas}, each by
    its text (READ_CUE), read over DevTools: both shadow trees are closed to the page's scripts."""
    page.call('DOM.enable')
    root = page.call('DOM.getDocument', depth=-1, pierce=True)['root']
    nodes = {'browser': [], 'layer': []}

    def walk(node):
        attrs = dict(zip(node.get('attributes', [])[::2], node.get('attributes', [])[1::2]))
        if attrs.get('pseudo') == '-webkit-media-text-track-container':
            nodes['browser'] += node.get('children', [])
        if 'luxacris-captions' in attrs.get('class', '').split():
            nodes['layer'] += node['shadowRoots'][0]['children'][0].get('children', [])
        for child in node.get('children', []) + node.get('shadowRoots', []):
            walk(child)
    walk(root)
    read = {}
    for side, found in nodes.items():
        boxes = []
        for node in found:
            target = page.call('DOM.resolveNode', nodeId=node['nodeId'])['object']['objectId']
            boxes.append(page.call('Runtime.callFunctionOn', objectId=target, functionDeclaration=READ_CUE,
                                   returnByValue=True)['result']['value'])
        read[side] = sorted(boxes, key=lambda c: c['text'])
    return read


def same_cues(page, where, apart=0):
    """The layer's cue boxes are the browser's: the same texts, styles and parts, and rectangles `apart` px at most.
    Returns the browser's."""
    drawn = drawn_cues(page)
    browser, layer = drawn['browser'], drawn['layer']
    assert [c['text'] for c in layer] == [c['text'] for c in browser], where
    for ours, theirs in zip(layer, browser):
        assert ours['style'] == theirs['style'], (where, theirs['text'], ours['style'], theirs['style'])
        assert ours['parts'] == theirs['parts'], (where, theirs['text'], ours['parts'], theirs['parts'])
        for key in ('box', 'cue'):
            off = max(abs(a - b) for a, b in zip(ours[key], theirs[key]))
            assert off <= apart, (where, theirs['text'], key, ours[key], theirs[key])
    return browser


def subtitle_pixels(page, cues):
    """The largest difference (0-255) between the page's capture with Compare original (the browser's own subtitles
    over the video) and without (the layer's over the canvas) within the cues' rectangles, and the pixels compared."""
    from PySide6.QtGui import QImage
    shots = []
    for original in (True, False):
        page.evaluate(f'LuxAcrisProcessing.setCompare({str(original).lower()});'
                      'new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))')
        shots.append(QImage.fromData(page.screenshot()))
    largest, count = 0, 0
    for cue in cues:
        x, y, w, h = cue['cue']
        for py in range(max(0, int(y)), min(shots[0].height(), int(y + h) + 1)):
            for px in range(max(0, int(x)), min(shots[0].width(), int(x + w) + 1)):
                a, b = (s.pixelColor(px, py).getRgb()[:3] for s in shots)
                largest = max(largest, *(abs(i - j) for i, j in zip(a, b)))
                count += 1
    return largest, count


def opened(browser, clip, box='640x360', **params):
    """The test page with Sharpen on, `clip` playing and the page's cues (PAGE_CUES), Windows' caption style answered
    as WINDOWS unless `params` say otherwise; once processing draws."""
    page = open_page(browser, {'on': True, 'sharpen': 'low'}, src=clip, box=box,
                     **{'windows': json.dumps(WINDOWS), **params})
    wait(page, lambda r: r['video'] and r['video']['running'] == ['sharpen'] and r['video']['frames'] > 0)
    page.evaluate(ADD_CUES % json.dumps(PAGE_CUES, ensure_ascii=False))
    return page


@pytest.mark.parametrize('box', ['640x360', '640x480'])
def test_the_browsers_subtitles_show_over_the_picture_as_the_browser_draws_them(captioned, subtitled, box):
    """A text track the browser shows is drawn over the processed picture, which stays on: each cue at its time, in the
    box, place and style the browser gives it (its own boxes read from the page, the same to the pixel), in the caption
    style the browser has (here forced yellow on blue), with its markup and its parts still to come grey; a cue that
    comes laid out against those shown, a second track's below the first's, right-to-left text at its start or end,
    ruby in cues of several lines; a capture of the headless page shows the same subtitles with Compare original and
    without. In a taller box the browser's own show in the picture's bars."""
    with opened(captioned, subtitled, box) as page:
        seen = {}
        for t in (1.5, 2.7, 4, 5.5, 6.5, 8.5, 11, 13.5, 14.5, 15.5):
            page.evaluate(SEEK % t)
            cues = same_cues(page, (box, t))
            assert report(page)['video']['status'] is None, (box, t)
            seen[t] = [c['text'] for c in cues if c['box'][1] < int(box.split('x')[1])]
            largest, count = subtitle_pixels(page, cues)
            assert count > 0 and largest == 0, (box, t, largest, count)
        assert len(seen[1.5]) == 8 and len(seen[4]) == 3 and {'first A', 'second B'} <= set(seen[6.5]), seen
        assert seen[8.5] == ['second B', 'third C'], seen
        # Cues that come and go while Compare original shows the browser's own keep the browser's places: A, then B
        # above it, then A gone and B still above.
        page.evaluate(SEEK % 5.5)
        page.evaluate('LuxAcrisProcessing.setCompare(true)')
        for t in (6.5, 7.5):
            page.evaluate(SEEK % t)
        page.evaluate('LuxAcrisProcessing.setCompare(false); new Promise(r => setTimeout(r, 300))')
        assert [c['text'] for c in same_cues(page, (box, 'after Compare'))] == ['second B']
        # Turned off on the site, they go and the picture stays processed; on again, they come back.
        page.evaluate("v.textTracks[0].mode = 'hidden'; new Promise(r => setTimeout(r, 300))")
        assert drawn_cues(page)['layer'] == []
        assert report(page)['video']['status'] is None and report(page)['video']['running'] == ['sharpen']
        page.evaluate("v.textTracks[0].mode = 'showing'; new Promise(r => setTimeout(r, 300))")
        assert [c['text'] for c in same_cues(page, (box, 'on again'))] == ['second B']


def test_the_browsers_subtitles_follow_the_video_as_it_plays_and_a_zoomed_page(captioned, subtitled):
    """Playing, the layer shows a cue from the browser's cue change; in a container zoomed 1.25 times from the start its
    boxes are the browser's (whose font the zoom enlarges twice), in a video scaled down they are scaled with it, and in a
    container zoomed later the browser keeps its font, as the layer does; a new size lays them out again."""
    with opened(captioned, subtitled, boxstyle='zoom:1.25') as page:
        page.evaluate(SEEK % 1.5)
        cues = same_cues(page, 'zoomed from the start')
        assert cues[0]['style'][1] == '22.5px', cues[0]
        page.evaluate("v.style.transform = 'scale(0.8)'; v.style.transformOrigin = '0 0'; v.dispatchEvent(new Event('resize'))")
        page.evaluate(SEEK % 1.6)
        wait(page, lambda r: r['video']['running'] == ['sharpen'])
        cues = same_cues(page, 'scaled', apart=1 / 64)
        assert cues[0]['box'][2] == 640, cues[0]
        # On a screen of 1.5 device pixels to the CSS pixel.
        page.call('Emulation.setDeviceMetricsOverride', width=1000, height=800, deviceScaleFactor=1.5, mobile=False)
        page.evaluate("v.style.transform = ''; v.dispatchEvent(new Event('resize'))")
        page.evaluate(SEEK % 13.5)
        wait(page, lambda r: r['video']['running'] == ['sharpen'])
        same_cues(page, 'device pixels 1.5')
    with opened(captioned, subtitled) as page:
        page.evaluate(SEEK % 4.8)
        page.evaluate("v.play(); new Promise(r => v.requestVideoFrameCallback(function next(now, m) {"
                      " if (m.mediaTime > 5.2) r(); else v.requestVideoFrameCallback(next); }))")
        assert 'first A' in [c['text'] for c in drawn_cues(page)['layer']]
        page.evaluate("box.style.zoom = '1.25'; v.dispatchEvent(new Event('resize'))")
        page.evaluate(SEEK % 1.5)
        wait(page, lambda r: r['video']['running'] == ['sharpen'])
        cues = same_cues(page, 'zoom')
        assert cues[0]['box'][2] == 800 and cues[0]['style'][1] == '18px', cues[0]
        page.evaluate("box.style.zoom = ''; box.style.width = '480px'; box.style.height = '480px'; v.dispatchEvent(new Event('resize'))")
        page.evaluate('new Promise(r => setTimeout(r, 500))')
        wait(page, lambda r: r['video']['running'] == ['sharpen'])
        cues = same_cues(page, 'resized')
        assert cues[0]['box'][2] == 480 and cues[0]['style'][1] == '24px', cues[0]


def test_the_browsers_own_caption_style_when_windows_gives_its_defaults(clips, subtitled, tmp_path_factory):
    """Where every value of Windows' caption style is its default, the browser draws its own (sans-serif, black at
    80 %), and so does the layer."""
    for name in ('chrome', 'edge'):
        if not hb.executable(name):
            continue
        site, other, browser = captioned_browser(name, {}, tmp_path_factory, clips)
        with site, other, browser, opened((browser, site, other), subtitled, windows=json.dumps(DEFAULTS)) as page:
            page.evaluate(SEEK % 1.5)
            cues = same_cues(page, name)
            assert cues[0]['style'][4] == 'rgba(0, 0, 0, 0.8)', cues[0]
            assert subtitle_pixels(page, cues)[0] == 0


def test_the_browsers_subtitles_keep_the_picture_off_where_their_style_is_not_known(captioned, subtitled):
    """No reading of Windows' caption style (no browser connection): processing off with the reason while the track
    shows, on again when it goes."""
    with opened(captioned, subtitled, windows='') as page:
        page.evaluate(SEEK % 1.5)
        wait(page, lambda r: r['video']['status'] == "Off · the browser's subtitles would be covered")
        assert report(page)['video']['running'] == [] and drawn_cues(page)['layer'] == []
        page.evaluate("for (const t of v.textTracks) t.mode = 'hidden'; new Promise(r => setTimeout(r, 300))")
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])


# The page's subtitle files and the style sheets it cannot read, read again (docs/dev/browser-processing.md, "Files read
# again"), from stand-ins on the page's origin and another site's (127.0.0.1 on two ports) that keep each request's
# headers. The page's cookie, which the browser sends to 127.0.0.1 on any port, tells the page's own requests from the
# extension's. [start, end, settings, text]: a file's cues with each line and position alignment.
SUBS = """WEBVTT

1
00:00:00.000 --> 00:00:20.000 line:70%,end
the end of its box at 70 %

00:00:00.000 --> 00:00:20.000 line:20%,center position:30%,line-left size:40%
centred on 20 %, from 30 %

00:00:00.000 --> 00:00:20.000 line:85%
at 85 %

00:00:00.000 --> 00:00:20.000 position:90%,line-right size:30%
its right at 90 %

00:00:00.000 --> 00:00:20.000 line:-2 align:start
on the second line from the bottom
"""
STYLED_SUBS = 'WEBVTT\n\nSTYLE\n::cue { color: lime }\n\n00:00:00.000 --> 00:00:20.000\nstyled by its file\n'


def slowly(seconds, answer):
    """A server that answers after `seconds`, as a slow site may."""
    return lambda headers: (time.sleep(seconds), answer)[1]


ENDING = 'WEBVTT\n\n00:00:00.000 --> 00:00:20.000 line:85%,end\nthe end of its box at 85 %\n'
LATIN = '.vidéo video::cue { color: red }\n'


class Latin(str):
    """CSS text the stand-in sends in windows-1252."""
    def encode(self, *args):
        return super().encode('windows-1252')
CSS, VTT = {'Content-Type': 'text/css'}, {'Content-Type': 'text/vtt'}
ANYONE = {'Access-Control-Allow-Origin': '*', 'Cache-Control': 'max-age=600'}
# Never from the cache: each request, the extension's too, reaches the stand-in.
UNCACHED = {'Cache-Control': 'no-store'}


def refused_without_cookie(body, kind, given):
    """A server that answers the page (with its cookie) and refuses a request without it, as a signed-in site may;
    `given`: what it answers without the cookie."""
    return lambda headers: (200, body, kind) if 'cookie' in headers else given


THE_PAGE = {'/subs.vtt': (200, SUBS, {**VTT, 'Cache-Control': 'max-age=600'}), '/styled.vtt': (200, STYLED_SUBS, VTT),
            '/signed.vtt': refused_without_cookie(SUBS, {**VTT, **UNCACHED}, (403, 'no', {'Content-Type': 'text/plain'})),
            '/rejected.vtt': (200, '<html>no subtitles</html>', {**VTT, **UNCACHED}),
            '/slow.vtt': slowly(0.6, (200, SUBS, {**VTT, **UNCACHED})), '/never.vtt': (200, SUBS, {**VTT, **UNCACHED}),
            '/ending.vtt': (200, ENDING, {**VTT, **UNCACHED}),
            '/ending-2.vtt': (200, ENDING.replace('the end of its box at 85 %', 'the second file'), {**VTT, **UNCACHED}),
            '/style-import.vtt': (200, 'WEBVTT\n\nSTYLE\n@import url("/cue-import.css");\n\n'
                                       '00:00:00.000 --> 00:00:20.000 line:85%,end\nstyle imported\n', {**VTT, **UNCACHED}),
            '/cue-import.css': (200, '::cue { color: red }', {**CSS, **UNCACHED}),
            # The same cue with another line alignment at each address: a read at the wrong one draws it elsewhere.
            '/old-base/track.vtt': (200, ENDING, {**VTT, **UNCACHED}),
            '/new-base/track.vtt': (200, ENDING.replace('85%,end', '85%'), {**VTT, **UNCACHED}),
            '/compare.vtt': (200, SUBS, {**VTT, **UNCACHED})}
ANOTHER_SITE = {
    '/font.css': (200, '@font-face { font-family: "Page Font"; src: url(/page-font.woff2); }\n'
                       '.title { font-family: "Page Font"; }\n', {**CSS, **ANYONE}),
    # Its import at its full address: a parse of the sheet that loaded it would show as a request of its own.
    '/cue.css': lambda headers: (200, f'@import url(http://{headers["host"]}/cue-rule.css) screen;\n.title {{ color: red }}\n',
                                 {**CSS, **ANYONE}),
    '/cue-rule.css': (200, 'video::cue { color: red }\n', {**CSS, 'Access-Control-Allow-Origin': '*', **UNCACHED}),
    '/closed.css': (200, '.title { color: red }\n', {**CSS, **UNCACHED}),
    '/closed-read.css': (200, '.title { color: red }\n', {**CSS, 'Access-Control-Allow-Origin': '*', **UNCACHED}),
    '/hidden.css': (200, '.title { color: red }\n', {**CSS, 'Access-Control-Allow-Origin': '*', **UNCACHED}),
    '/latin.css': (200, Latin(LATIN), {'Content-Type': 'text/css; charset=windows-1252', 'Access-Control-Allow-Origin': '*',
                                       **UNCACHED}),
    '/typed.css': refused_without_cookie('.title { color: red }\n', {**CSS, **UNCACHED},
                                         (200, '<html>sign in</html>', {'Content-Type': 'text/html', **ANYONE})),
    # Decoded as the browser decodes them: a UTF-8 BOM over a windows-1252 label, an ASCII sheet labelled ISO-8859-1.
    '/bom.css': (200, b'\xef\xbb\xbf' + LATIN.encode('utf-8'), {'Content-Type': 'text/css; charset=windows-1252',
                                                                 'Access-Control-Allow-Origin': '*', **UNCACHED}),
    '/iso.css': (200, 'video::cue { color: red }\n', {'Content-Type': 'text/css; charset=ISO-8859-1',
                                                       'Access-Control-Allow-Origin': '*', **UNCACHED}),
    # Addresses that have nothing (404): one with CORS on its answer, as a site serving its sheets to any origin sends it,
    # and one without, whose answer the read from an opaque origin cannot see.
    '/missing.css': (404, 'gone', {**CSS, 'Access-Control-Allow-Origin': '*', **UNCACHED}),
    '/missing-closed.css': (404, 'gone', {**CSS, **UNCACHED}),
    '/missing-early.css': (404, 'gone', {**CSS, 'Access-Control-Allow-Origin': '*', **UNCACHED}),
    '/import-404.css': (200, '@import url(missing.css);\n.title { color: red }\n', {**CSS, **ANYONE, **UNCACHED}),
    # An import with no label in its parent's windows-1252.
    '/parent-latin.css': (200, '@import url(child-latin.css);\n', {'Content-Type': 'text/css; charset=windows-1252',
                                                                   'Access-Control-Allow-Origin': '*', **UNCACHED}),
    '/child-latin.css': (200, Latin(LATIN), {**CSS, 'Access-Control-Allow-Origin': '*', **UNCACHED}),
    # A site that lets only the page's origin read it: an opaque read's `Origin: null` is not allowed.
    '/page-only.css': lambda headers: (200, '.title { color: red }\n', {**CSS, **UNCACHED, 'Access-Control-Allow-Origin':
                                       headers['origin'] if headers.get('origin', 'null') != 'null' else 'http://127.0.0.1:1'})}


class _Recording(hb._Handler):
    """hb.Server's handler, with files of its own ({path: (status, text, headers), or a function of the request's
    headers giving them}) served as given, and each request's path and headers kept in `log`."""
    files, log = {}, []

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        headers = {k.lower(): v for k, v in self.headers.items()}
        self.log.append((path, headers))
        own = self.files.get(path)
        if own is None:
            return super().do_GET()
        status, text, given = own(headers) if callable(own) else own
        body = text if isinstance(text, bytes) else text.encode()
        self.send_response(status)
        for name, value in {**given, 'Content-Length': str(len(body))}.items():
            self.send_header(name, value)
        http.server.SimpleHTTPRequestHandler.end_headers(self)
        self.wfile.write(body)


class Recorded(hb.Server):
    """A stand-in site on 127.0.0.1: `routes` as hb.Server serves them, `files` (_Recording) and the request log."""

    def __init__(self, routes, files):
        self.log = []
        handler = type('Handler', (_Recording,), {'routes': dict(routes), 'files': dict(files), 'log': self.log})
        self.http = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)

    def requests(self, path):
        """[(the page's own: its cookie sent, the extension's)] for `path`: the extension's are its fetches (Sec-Fetch-Dest
        empty)."""
        found = [h for p, h in self.log if p == path]
        return ([h for h in found if h.get('sec-fetch-dest') != 'empty'], [h for h in found if h.get('sec-fetch-dest') == 'empty'])


@pytest.fixture
def stand_ins(captioned, clips):
    """The captioned browser with the page on one stand-in and another site on a second."""
    routes = {'/': hb.ROOT / 'tests' / 'data' / 'browser', '/ext/': hb.ROOT / 'edge-extension', '/media/': clips[0]}
    with Recorded(routes, THE_PAGE) as page, Recorded({}, ANOTHER_SITE) as other:
        yield captioned[0], page, other


LINK = """new Promise(r => { const l = Object.assign(document.createElement('link'), {rel: 'stylesheet', href: %s});
  l.onload = l.onerror = r; document.head.append(l); })"""
TRACK = """new Promise(r => { for (const t of v.textTracks) t.mode = 'hidden';
  const t = v.appendChild(Object.assign(document.createElement('track'), {kind: 'subtitles', src: %s}));
  t.addEventListener('load', r, {once: true}); t.addEventListener('error', r, {once: true}); t.track.mode = 'showing'; })"""


def read_page(stand_ins, subtitled, **params):
    """The test page on the page's stand-in with Sharpen on, its cookie set, once processing draws."""
    b, site, other = stand_ins
    page = open_page((b, site, other), {'on': True, 'sharpen': 'low'}, src=subtitled, box='640x360',
                     **{'windows': json.dumps(WINDOWS), **params})
    wait(page, lambda r: r['video'] and r['video']['running'] == ['sharpen'] and r['video']['frames'] > 0)
    page.evaluate("document.cookie = 'viewer=signed-in; path=/'")
    return page


def test_a_sites_subtitle_file_and_sheets_from_another_site_read_again_keep_processing_on(stand_ins, subtitled):
    """A subtitle file the page loads and another site's sheet it cannot read (here one that only loads a font, served
    to any origin) are read again from the addresses the page used, and processing stays on with the file's cues where
    the browser draws them, each line and position alignment the file gives them included; the font the sheet names is
    never loaded. The file is answered by the browser's cache (the stand-in sees no request of the extension's); the
    sheet is read by the worker from an opaque origin, once, with `Origin: null` and no cookie or Referer."""
    b, site, other = stand_ins
    with read_page(stand_ins, subtitled) as page:
        page.evaluate(LINK % json.dumps(other.url('/font.css')))
        page.evaluate(TRACK % json.dumps('/subs.vtt'))
        page.evaluate(SEEK % 1.5)
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        wait(page, lambda r: len(drawn_cues(page)['layer']) == 5, timeout=10)
        cues = same_cues(page, 'a file read again')
        assert subtitle_pixels(page, cues)[0] == 0
        page.evaluate('new Promise(r => setTimeout(r, 2200))')         # two scans: nothing read again
        own, ours = site.requests('/subs.vtt')
        assert len(own) == 1 and 'cookie' in own[0] and ours == [], (own, ours)
        own, ours = other.requests('/font.css')
        assert len(own) == 1 and len(ours) == 1 and ours[0].get('origin') == 'null', (own, ours)
        assert not {'cookie', 'referer'} & set(ours[0]), ours
        assert other.requests('/page-font.woff2') == ([], [])


def test_a_sheet_or_file_read_again_that_styles_the_subtitles_keeps_processing_off(stand_ins, subtitled):
    """A rule for the subtitles in another site's sheet read again (here through its import, which the browser loaded
    and which is read again too, once, with no cookie) or in a subtitle file's STYLE block keeps processing off with the
    style reason; the sheet read again loads nothing itself."""
    b, site, other = stand_ins
    with read_page(stand_ins, subtitled) as page:
        page.evaluate(TRACK % json.dumps('/subs.vtt'))
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        page.evaluate(LINK % json.dumps(other.url('/cue.css')))
        wait(page, lambda r: r['video']['status'] == "Off · the site's subtitle style cannot be matched")
        own, ours = other.requests('/cue-rule.css')
        assert len(own) == 1 and len(ours) == 1 and 'cookie' not in ours[0], (own, ours)
        page.evaluate("document.querySelector('link').remove()")
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        page.evaluate(TRACK % json.dumps('/styled.vtt'))
        wait(page, lambda r: r['video']['status'] == "Off · the site's subtitle style cannot be matched")


def test_a_sheet_or_file_that_cannot_be_read_again_keeps_processing_off(stand_ins, subtitled):
    """Another site's sheet served without CORS, one answered with another type without the page's cookie, and a file
    refused without it keep processing off with the reason, each asked for once: no read again on the scans."""
    b, site, other = stand_ins
    with read_page(stand_ins, subtitled) as page:
        page.evaluate(TRACK % json.dumps('/subs.vtt'))
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        for server, path, add in ((other, '/closed.css', LINK), (other, '/typed.css', LINK), (site, '/signed.vtt', TRACK)):
            page.evaluate(add % json.dumps(server.url(path) if add == LINK else path))
            wait(page, lambda r: r['video']['status'] == "Off · the site's subtitle style cannot be read")
            page.evaluate('new Promise(r => setTimeout(r, 2200))')
            assert report(page)['video']['status'] == "Off · the site's subtitle style cannot be read", path
            own, ours = server.requests(path)
            assert len(own) == 1 and len(ours) == 1 and not {'cookie', 'referer'} & set(ours[0]), (path, own, ours)
            assert add == TRACK or ours[0].get('origin') == 'null', ours
            page.evaluate("document.querySelector('link')?.remove(); v.querySelector('track[src$=\"signed.vtt\"]')?.remove()")
            if add == LINK:
                wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])


def test_the_browsers_subtitles_keep_the_browsers_order_and_follow_the_page_at_once(captioned, subtitled):
    """A cue the page edits while it shows goes after those shown, as the browser lays it out (here A, made two lines,
    above B); a cue whose tracks ahead change keeps its place, as the browser keeps it; a rule the page writes into a
    sheet turns processing off within the video's next frames, not at the next scan, and its removal on again."""
    with opened(captioned, subtitled) as page:
        page.evaluate(SEEK % 6.5)
        same_cues(page, 'A and B')
        page.evaluate("Array.from(v.textTracks[0].cues).find(c => c.text === 'first A').text = 'first A\\nedited'")
        deadline = time.monotonic() + 5
        while 'first A\nedited' not in [c['text'] for c in drawn_cues(page)['layer']] and time.monotonic() < deadline:
            time.sleep(0.1)
        browser = same_cues(page, 'A edited')
        a, b = (next(c for c in browser if c['text'].startswith(t)) for t in ('first A', 'second B'))
        assert a['box'][1] < b['box'][1], (a, b)
        page.evaluate(SEEK % 1.5)
        before = next(c for c in same_cues(page, 'two tracks') if c['text'] == 'second track')
        page.evaluate("v.textTracks[0].mode = 'hidden'; new Promise(r => setTimeout(r, 300))")
        assert same_cues(page, 'the track ahead hidden') == [before]
        page.evaluate("v.textTracks[0].mode = 'showing'; window.sheet = document.head.appendChild("
                      "document.createElement('style')).sheet; v.play()")
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        frames = """(rule => new Promise(r => { rule(); let n = 0;
          v.requestVideoFrameCallback(function next() { if (++n >= 3) r(); else v.requestVideoFrameCallback(next); }); }))"""
        page.evaluate(frames + "(() => sheet.insertRule('#box video::cue { color: red }'))")
        assert report(page)['video']['status'] == "Off · the site's subtitle style cannot be matched"
        page.evaluate('sheet.deleteRule(0)')
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])


# Every animation frame's status from the page's turning its subtitles on, for 1.5 s.
STATUSES = """new Promise(r => { %s; const seen = [], started = performance.now();
  requestAnimationFrame(function next() { seen.push(LuxAcrisProcessing.report().video.status);
    if (performance.now() - started < 1500) requestAnimationFrame(next); else r(seen); }); })"""


def test_windows_caption_style_is_read_ahead_and_again_until_it_comes(captioned, subtitled):
    """Windows' caption style is asked when processing starts: subtitles turned on later (its answer 1 s late) never
    turn processing off, and one reading serves the page. An ask with no answer (no browser connection) keeps processing
    off while subtitles show, and the next scan asks again: on with no subtitles turned off and on."""
    with open_page(captioned, {'on': True, 'sharpen': 'low'}, src=subtitled, box='640x360', windows=json.dumps(WINDOWS),
                   windowsDelay='1000') as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['sharpen'] and r['video']['frames'] > 0)
        page.evaluate('new Promise(r => setTimeout(r, 1200))')
        seen = page.evaluate(STATUSES % (ADD_CUES % json.dumps(PAGE_CUES, ensure_ascii=False)))
        assert len(seen) > 10 and set(seen) == {None}, seen
        page.evaluate('new Promise(r => setTimeout(r, 2200))')      # two scans with subtitles shown
        assert page.evaluate('window.captionAsked') == 1
        same_cues(page, 'read ahead')
    with open_page(captioned, {'on': True, 'sharpen': 'low'}, src=subtitled, box='640x360', windows=json.dumps(WINDOWS),
                   windowsFail='1') as page:
        wait(page, lambda r: r['video'] and r['video']['running'] == ['sharpen'] and r['video']['frames'] > 0)
        seen = page.evaluate(STATUSES % (ADD_CUES % json.dumps(PAGE_CUES, ensure_ascii=False)))
        assert "Off · the browser's subtitles would be covered" in seen, seen
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'], timeout=5)
        assert page.evaluate('window.captionAsked') == 2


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



READING, UNREAD = "Off · reading the site's subtitles", "Off · the site's subtitle style cannot be read"
# The page's fetch, as the content script calls it, notes the load state of the <track> it asks for
# (document.documentElement.dataset.trackStateAtRead).
TRACK_STATE = """const read = globalThis.fetch;
  globalThis.fetch = (url, ...rest) => {
    const track = Array.from(document.querySelectorAll('track')).find(t => t.src === url);
    if (track) document.documentElement.dataset.trackStateAtRead = track.readyState;
    return read(url, ...rest);
  };"""
# Every animation frame's status for `seconds` from `start` (an expression), with its time in ms: [[ms, status]].
TIMELINE = """new Promise(r => { %s; const seen = [], started = performance.now();
  requestAnimationFrame(function next() { seen.push([performance.now() - started, LuxAcrisProcessing.report().video.status]);
    if (performance.now() - started < %d) requestAnimationFrame(next); else r(seen); }); })"""


def test_files_are_read_only_after_the_browsers_load_and_where_the_layer_would_draw(stand_ins, subtitled):
    """A track the browser rejects is never read; a file is read after the browser's own load of it, and while it is read
    a cue to show keeps the picture off with its own words, never "cannot be read" (here a file the site keeps from
    caches and serves in 0.6 s, its cue from the start: the time it stays off is printed); with no reading of Windows'
    caption style, or a video off for another reason, nothing is read."""
    b, site, other = stand_ins
    with read_page(stand_ins, subtitled) as page:
        page.evaluate(TRACK % json.dumps('/rejected.vtt'))
        page.evaluate('new Promise(r => setTimeout(r, 1500))')
        assert page.evaluate("v.querySelector('track').readyState") == 3
        assert site.requests('/rejected.vtt')[1] == [] and report(page)['video']['status'] is None
        page.evaluate(TRACK_STATE)
        seen = page.evaluate(TIMELINE % ("""for (const t of v.textTracks) t.mode = 'hidden';
          const t = v.appendChild(Object.assign(document.createElement('track'), {kind: 'subtitles', src: '/slow.vtt'}));
          t.track.mode = 'showing'""", 3000))
        off = [ms for ms, status in seen if status is not None]
        assert UNREAD not in {status for _, status in seen} and {s for _, s in seen if s} <= {READING}, seen
        assert seen[-1][1] is None and off, seen
        print(b.path, 'unprocessed while the file is read: %.0f ms (from %.0f ms to %.0f ms)' % (
            off[-1] - off[0], off[0], off[-1]))
        own, ours = site.requests('/slow.vtt')
        assert len(own) == 1 and len(ours) == 1, (own, ours)
        assert [h.get('sec-fetch-dest') for p, h in site.log if p == '/slow.vtt'] == ['track', 'empty']
        assert page.evaluate("document.documentElement.dataset.trackStateAtRead") == '2', 'after the browser\'s load'
        page.evaluate(SEEK % 1.5)
        same_cues(page, 'read after the load')
    for params, setup, status in (({'windows': ''}, '', "Off · the browser's subtitles would be covered"),
                                  ({}, "v.style.transform = 'scaleX(-1)'", 'Off · the site turns, skews or mirrors the video')):
        with read_page(stand_ins, subtitled, **params) as page:
            page.evaluate(setup)
            page.evaluate(LINK % json.dumps(other.url('/closed-read.css')))
            page.evaluate(TRACK % json.dumps('/never.vtt'))
            page.evaluate(SEEK % 1.5)
            wait(page, lambda r: r['video']['status'] == status)
            page.evaluate('new Promise(r => setTimeout(r, 1500))')
            assert site.requests('/never.vtt')[1] == [] and other.requests('/closed-read.css')[1] == [], status


def test_a_cue_is_laid_out_again_as_its_files_alignments_come(stand_ins, subtitled):
    """A showing track whose file the page changes, and a track loaded while hidden then shown (a language switch): its
    cue where the browser draws it, with the new file's line alignment."""
    b, site, other = stand_ins
    with read_page(stand_ins, subtitled) as page:
        page.evaluate(TRACK % json.dumps('/subs.vtt'))
        page.evaluate(SEEK % 1.5)
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        page.evaluate("""new Promise(r => { const t = v.querySelector('track'); t.addEventListener('load', r, {once: true});
          t.src = '/ending.vtt'; })""")
        page.evaluate(SEEK % 1.6)
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        wait(page, lambda r: [c['text'] for c in drawn_cues(page)['layer']] == ['the end of its box at 85 %'], timeout=10)
        same_cues(page, 'the file changed')
        page.evaluate("""new Promise(r => { const t = v.appendChild(Object.assign(document.createElement('track'),
          {kind: 'subtitles', src: '/ending-2.vtt'})); t.track.mode = 'hidden'; t.addEventListener('load', r, {once: true}); })""")
        page.evaluate("v.textTracks[0].mode = 'hidden'; v.textTracks[1].mode = 'showing'")
        page.evaluate(SEEK % 1.7)
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        wait(page, lambda r: [c['text'] for c in drawn_cues(page)['layer']] == ['the second file'], timeout=10)
        same_cues(page, 'a language switch')


def test_a_sheet_read_again_is_read_from_an_opaque_origin_and_decoded_as_the_browser_decodes_it(stand_ins, subtitled):
    """Another site's sheet the page loaded with its referrer hidden is read again with nothing of the page: `Origin:
    null`, no Referer, no cookie; sheets decoded as the browser decodes them (windows-1252, a BOM over its label, an
    ASCII sheet labelled ISO-8859-1) count with their rules; a sheet or an import at an address that has nothing (404)
    holds nothing and leaves processing on, one whose 404 the read cannot see keeps it off with the reason; one that
    cannot be read, added again by the page, is not asked for again; a file's STYLE import is left out, as the browsers
    leave it."""
    b, site, other = stand_ins
    styled = "Off · the site's subtitle style cannot be matched"
    with read_page(stand_ins, subtitled) as page:
        page.evaluate(TRACK % json.dumps('/subs.vtt'))
        page.evaluate(SEEK % 1.5)
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        page.evaluate("""new Promise(r => { const l = Object.assign(document.createElement('link'),
          {rel: 'stylesheet', href: %s, referrerPolicy: 'no-referrer'}); l.onload = l.onerror = r; document.head.append(l); })"""
                      % json.dumps(other.url('/hidden.css')))
        page.evaluate('new Promise(r => setTimeout(r, 1200))')
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        own, ours = other.requests('/hidden.css')
        assert len(own) == 1 and not {'referer', 'origin'} & set(own[0]), own
        assert len(ours) == 1 and ours[0].get('origin') == 'null' and not {'cookie', 'referer'} & set(ours[0]), ours
        page.evaluate("document.querySelector('link').remove(); box.className = 'vidéo'")
        for path in ('/latin.css', '/bom.css', '/iso.css', '/parent-latin.css'):
            page.evaluate(LINK % json.dumps(other.url(path)))
            wait(page, lambda r: r['video']['status'] == styled)
            page.evaluate("document.querySelector('link').remove()")
            wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        # A sheet at an address that has nothing (404), and an import at it: read once, nothing the browser applies; a 404
        # whose answer the read cannot see (no CORS on it): not known.
        for path in ('/missing.css', '/import-404.css'):
            page.evaluate(LINK % json.dumps(other.url(path)))
            page.evaluate('new Promise(r => setTimeout(r, 1200))')
            assert report(page)['video']['status'] is None, path
            page.evaluate("document.querySelector('link').remove()")
        assert len(other.requests('/missing.css')[1]) == 1 and len(other.requests('/import-404.css')[1]) == 1
        page.evaluate(LINK % json.dumps(other.url('/missing-closed.css')))
        wait(page, lambda r: r['video']['status'] == UNREAD)
        page.evaluate("document.querySelector('link').remove()")
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        for _ in range(2):
            page.evaluate(LINK % json.dumps(other.url('/closed.css')))
            wait(page, lambda r: r['video']['status'] == UNREAD)
            page.evaluate("document.querySelector('link').remove()")
            wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        assert len(other.requests('/closed.css')[0]) == 2 and len(other.requests('/closed.css')[1]) == 1
        page.evaluate(TRACK % json.dumps('/style-import.vtt'))
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        assert site.requests('/cue-import.css') == ([], [])


def test_a_file_is_read_where_the_browser_loaded_it_and_once_the_processed_picture_shows(stand_ins, subtitled):
    """A track the browser loaded under one <base> and shown after the page changed it is read at the address the browser
    loaded it from, its cue drawn where the browser draws it; a track shown while Compare original shows is read only
    when the processed picture shows again."""
    b, site, other = stand_ins
    with read_page(stand_ins, subtitled) as page:
        page.evaluate("""new Promise(r => { document.head.prepend(Object.assign(document.createElement('base'), {href: '/old-base/'}));
          for (const t of v.textTracks) t.mode = 'hidden';
          const t = v.appendChild(Object.assign(document.createElement('track'), {kind: 'subtitles', src: 'track.vtt'}));
          t.addEventListener('load', r, {once: true}); t.track.mode = 'hidden'; })""")
        page.evaluate("document.querySelector('base').href = '/new-base/'; v.textTracks[0].mode = 'showing'")
        page.evaluate(SEEK % 1.5)
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        wait(page, lambda r: len(drawn_cues(page)['layer']) == 1, timeout=10)
        same_cues(page, 'the address of the load')
        assert len(site.requests('/old-base/track.vtt')[1]) == 1 and site.requests('/new-base/track.vtt') == ([], [])
        page.evaluate("document.querySelector('base').remove(); LuxAcrisProcessing.setCompare(true)")
        page.evaluate(TRACK % json.dumps('/compare.vtt'))
        page.evaluate('new Promise(r => setTimeout(r, 1500))')
        assert site.requests('/compare.vtt')[1] == [], 'nothing read while Compare original shows'
        page.evaluate('LuxAcrisProcessing.setCompare(false)')
        wait(page, lambda r: r['video']['status'] is None and r['video']['running'] == ['sharpen'])
        page.evaluate('new Promise(r => setTimeout(r, 500))')
        assert len(site.requests('/compare.vtt')[1]) == 1


PLAY = ('<!doctype html><meta charset="utf-8"><style>body { margin: 0 } #box { width: 640px; height: 360px } video { display: '
        'block; width: 100%; height: 100% }</style><div id="box"><video id="v" src="/media/flat.mp4" autoplay loop muted '
        'playsinline></video></div><script>const v = document.querySelector("video");</script>')
# A page whose resource timing records nothing, with another site's sheet (%s) and a default track (%s) the browser
# loads before the content script starts (at document_idle).
EARLY = ('<!doctype html><meta charset="utf-8"><script>performance.setResourceTimingBufferSize(0)</script>'
         '<link rel="stylesheet" href="%s"><style>body { margin: 0 } #box { width: 640px; height: 360px } video { display: '
         'block; width: 100%%; height: 100%% }</style><div id="box"><video id="v" src="/media/flat.mp4" autoplay loop muted '
         'playsinline><track default kind="subtitles" src="%s"></video></div>'
         '<script>const v = document.querySelector("video");</script>')
# The page's report in the isolated world, given to the page through its DOM.
ISOLATED_STATE = """(() => { document.dispatchEvent(new Event('report-captions'));
  return JSON.parse(document.documentElement.getAttribute('data-report') || 'null')?.video; })()"""


@pytest.fixture(scope='module', params=['chrome', 'edge'])
def isolated(request, clips, subtitled, tmp_path_factory):
    """The processing scripts as a real extension's content scripts (their own isolated world) on the page's stand-in,
    with its offscreen document and sandboxed page for the read of another site's sheet (processing/read.js, as the
    extension's worker runs it); Windows' caption style answered as WINDOWS and the page's report given to the page
    through its DOM. Another site on a second stand-in."""
    if not hb.executable(request.param):
        pytest.skip(f'{request.param} is not installed')
    scratch = tmp_path_factory.mktemp('isolated')
    (scratch / 'play.html').write_text(PLAY, encoding='utf-8')
    ext = scratch / 'ext'
    (ext / 'processing').mkdir(parents=True)
    files = ['logic.js', 'chain.js', 'sharpen.js', 'content.js']
    for file in [*files, 'read.js', 'offscreen.html', 'offscreen.js', 'sandbox.html', 'sandbox.js']:
        (ext / 'processing' / file).write_bytes((hb.ROOT / 'edge-extension' / 'processing' / file).read_bytes())
    (ext / 'report.js').write_text("document.addEventListener('report-captions', () => document.documentElement.setAttribute("
                                   "'data-report', JSON.stringify(LuxAcrisProcessing.report())));\n" + TRACK_STATE,
                                   encoding='utf-8')
    (ext / 'manifest.json').write_text(json.dumps({
        'name': 'Captions test', 'version': '1.0', 'manifest_version': 3, 'permissions': ['storage', 'offscreen'],
        'background': {'service_worker': 'background.js'}, 'sandbox': {'pages': ['processing/sandbox.html']},
        'content_scripts': [{'matches': ['http://127.0.0.1/*'], 'js': [*(f'processing/{f}' for f in files), 'report.js']}]}),
        encoding='utf-8')
    hidden = {'/hidden-page.html': (200, PLAY, {'Content-Type': 'text/html', 'Referrer-Policy': 'no-referrer'})}
    with Recorded({}, ANOTHER_SITE) as other, Recorded({'/play.html': scratch / 'play.html', '/media/': clips[0]}, {
            **THE_PAGE, **hidden, '/early-page.html': (200, EARLY % (other.url('/missing-early.css'), '/early.vtt'),
                                                       {'Content-Type': 'text/html'}),
            '/early.vtt': (200, SUBS, {**VTT, **UNCACHED})}) as site:
        (ext / 'background.js').write_text(
            "importScripts('processing/read.js');\n"
            f"chrome.storage.local.set({{sites: {{[{site.url('')!r}]: {{on: true, sharpen: 'low'}}}}}});\n"
            "chrome.runtime.onMessage.addListener((message, sender, reply) => {\n"
            f"  if (message.type === 'processing-captions') reply({{ok: true, values: {json.dumps(WINDOWS)}}});\n"
            "  if (message.type !== 'processing-read') return;\n"
            "  LuxAcrisRead.elsewhere(message.url).then(reply, () => reply(null));\n"
            "  return true;\n});",
            encoding='utf-8')
        flags = (*hb.GPU_FLAGS, '--force-caption-style=' + json.dumps(FORCED, separators=(',', ':')))
        with hb.Browser(request.param, flags=flags, extension=ext, scratch=scratch) as browser:
            yield browser, site, other


def test_in_an_extensions_own_world_files_are_read_only_after_the_browsers_load_and_where_the_layer_would_draw(isolated):
    """The same, the content script in a real extension's isolated world: a track the browser rejects never read; a file
    read after the browser's own load, with no cookie or Referer; nothing read for a mirrored video."""
    browser, site, other = isolated
    state = ISOLATED_STATE
    with browser.page(site.url('/play.html')) as page:
        page.wait(f"{state}?.running.includes('sharpen')", timeout=20)
        page.evaluate("document.cookie = 'viewer=signed-in; path=/'")
        page.evaluate(TRACK % json.dumps('/rejected.vtt'))
        page.evaluate(TRACK % json.dumps('/slow.vtt'), timeout=10)
        page.wait(f"{state}?.status === null && document.querySelector('.luxacris-captions') !== null", timeout=10)
        assert site.requests('/rejected.vtt')[1] == []
        own, ours = site.requests('/slow.vtt')
        assert len(own) == 1 and 'cookie' in own[0] and len(ours) == 1 and not {'cookie', 'referer'} & set(ours[0])
        assert [h.get('sec-fetch-dest') for p, h in site.log if p == '/slow.vtt'] == ['track', 'empty']
        assert page.evaluate("document.documentElement.dataset.trackStateAtRead") == '2', 'after the browser\'s load'
    with browser.page(site.url('/play.html')) as page:
        page.wait(f"{state}?.running.includes('sharpen')", timeout=20)
        page.evaluate("v.style.transform = 'scaleX(-1)'")
        page.evaluate(TRACK % json.dumps('/never.vtt'), timeout=10)
        page.wait(f"{state}?.status === 'Off · the site turns, skews or mirrors the video'", timeout=10)
        page.evaluate('new Promise(r => setTimeout(r, 1500))')
        assert site.requests('/never.vtt')[1] == []


def test_in_an_extensions_own_world_another_sites_sheet_is_read_with_nothing_of_the_page_or_the_extension(isolated):
    """On a page whose server hides its address from other sites (`Referrer-Policy: no-referrer`, which the content
    script cannot see), another site's sheet is read again by the extension's offscreen document from its sandboxed page:
    `Origin: null`, no Referer, no cookie, nothing of the extension in any header; its rule counts. A sheet its site lets
    only the page's origin read cannot be read (off with the reason); one at an address that has nothing (404) holds
    nothing (on)."""
    browser, site, other = isolated
    styled = "Off · the site's subtitle style cannot be matched"
    with browser.page(site.url('/hidden-page.html')) as page:
        page.wait(f"{ISOLATED_STATE}?.running.includes('sharpen')", timeout=20)
        page.evaluate("document.cookie = 'viewer=signed-in; path=/'")
        page.evaluate(TRACK % json.dumps('/subs.vtt'), timeout=10)
        page.wait(f"{ISOLATED_STATE}?.status === null", timeout=10)
        for path, status in (('/cue-rule.css', styled), ('/page-only.css', UNREAD), ('/missing.css', None)):
            page.evaluate(LINK % json.dumps(other.url(path)), timeout=10)
            page.evaluate('new Promise(r => setTimeout(r, 1500))')
            page.wait(f"{ISOLATED_STATE}?.status === {json.dumps(status)}", timeout=10)
            page.evaluate("document.querySelector('link').remove()")
            page.wait(f"{ISOLATED_STATE}?.status === null", timeout=10)
        own, ours = other.requests('/cue-rule.css')
        assert len(own) == 1 and not {'origin', 'referer'} & set(own[0]), own
        assert len(ours) == 1 and ours[0].get('origin') == 'null' and not {'cookie', 'referer'} & set(ours[0]), ours
        assert not any(browser.extension_id in str(v) or 'extension' in str(v).lower() for v in ours[0].values()), ours
        assert len(other.requests('/page-only.css')[1]) == 1 and len(other.requests('/missing.css')[1]) == 1


def test_in_an_extensions_own_world_loads_before_the_content_script_started_are_read(isolated):
    """A default track and another site's sheet the page loaded before the content script started, on a page whose
    resource timing records nothing: the track's file is read at its address, its cues drawn, processing on; the sheet,
    whose load failed (404), is read once, answers 404 again and holds nothing: processing stays on."""
    browser, site, other = isolated
    with browser.page(site.url('/early-page.html')) as page:
        page.wait(f"{ISOLATED_STATE}?.running.includes('sharpen')", timeout=20)
        page.wait(f"{ISOLATED_STATE}?.status === null && document.querySelector('.luxacris-captions') !== null", timeout=10)
        assert page.evaluate("performance.getEntriesByType('resource').length") == 0
        assert len(site.requests('/early.vtt')[1]) == 1 and len(other.requests('/missing-early.css')[1]) == 1
