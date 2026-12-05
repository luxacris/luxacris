# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The installed extension's toolbar popup, site permissions and picture in headless Chrome and Edge."""
import json
from urllib.parse import urlsplit

import pytest

import golden_frames as gf
import headless_browser as hb
from browser_extension import browser_build, browser_name, browser_root, extension, until, version
from scripts.register_browser import extension_id

pytestmark = [pytest.mark.integration, pytest.mark.serial]
W, H = 640, 360
VIDEO = """<!doctype html><style>*{margin:0}video{display:block;width:640px;height:360px}</style>
<video src="/colour.mp4" autoplay muted loop playsinline></video>
<script>setInterval(() => parent.postMessage([performance.timeOrigin, document.querySelector('video').currentTime],
'*'), 100)</script>"""
EMBED = """<!doctype html><style>*{margin:0}iframe{display:block;border:0;width:640px;height:360px}</style>
<script>window.origins = []; onmessage = e => {const [origin, time] = e.data;
if (!origins.includes(origin)) origins.push(origin); window.frameTime = time}</script>
<iframe src="FRAME" allow="autoplay"></iframe>"""
POWER = "document.querySelector('#power').getAttribute('aria-checked')"
STATUS = "document.querySelector('#status').textContent"
ASKED = 'chrome.storage.session.get("asked").then(r => r.asked || null)'
REGISTERED = 'chrome.scripting.getRegisteredContentScripts().then(rs => rs.map(r => r.matches))'


@pytest.fixture
def browser(browser_name, browser_root, extension):
    with hb.Browser(browser_name, extension=extension, scratch=browser_root) as b:
        yield b
    assert b.errors == []
    assert b.process.poll() is not None and not b.profile.exists()


@pytest.fixture
def site(tmp_path):
    (tmp_path / 'index.html').write_text('<!doctype html><title>Local page</title>', encoding='utf-8')
    with hb.Server({'/': tmp_path}) as server:
        yield server


@pytest.fixture(scope='module')
def video_site(tmp_path_factory):
    if not hb.ffmpeg():
        pytest.skip('needs FFmpeg for the synthetic colour clip')
    folder = tmp_path_factory.mktemp('colour')
    clip = folder / 'colour.y4m'
    gf.write_y4m(clip, gf.scene(W, H, 255), frames=30, chroma=gf.colour_planes(W, H, 8))
    hb.encode(clip, folder / 'colour.mp4', '-crf', '18', '-preset', 'veryfast', '-r', '30')
    (folder / 'video.html').write_text(VIDEO, encoding='utf-8')
    with hb.Server({'/': folder}) as server:
        frame = server.url('/video.html').replace('127.0.0.1', 'localhost')
        (folder / 'embed.html').write_text(EMBED.replace('FRAME', frame), encoding='utf-8')
        yield server, frame


def popup_for(browser, page):
    popup = browser.popup(page)
    popup.wait("!!document.querySelector('#status')?.textContent")
    return popup


def use_controls(browser, page, action):
    """Edge can dismiss a toolbar popup after a page screenshot. Reopen it for an absolute setting or a read."""
    from websockets.exceptions import ConnectionClosed

    def apply():
        try:
            with popup_for(browser, page) as popup:
                popup.wait(f'{POWER} === "true" && {STATUS}.startsWith("{W}×{H}")')
                action(popup)
        except ConnectionClosed:
            return False
        return True

    until(apply, bool)


def test_installed_version_worker_and_toolbar(browser, site):
    assert browser.extension_id == extension_id()
    assert browser.worker().evaluate('chrome.runtime.getManifest().version') == version()
    with browser.page(site.url('/index.html')) as page, popup_for(browser, page) as popup:
        assert popup.evaluate('chrome.runtime.getManifest().version') == version()
        assert popup.evaluate("document.querySelector('#host').textContent") == urlsplit(site.url('/')).netloc
        assert popup.evaluate(POWER) == 'false' and popup.evaluate(STATUS) == 'Off'


def request_site(browser, popup, pattern, refuse=False):
    """Record the exact request before the browser can close the toolbar popup at its prompt."""
    from websockets.exceptions import ConnectionClosed
    popup.evaluate("""(() => {
      const request = chrome.permissions.request.bind(chrome.permissions);
      chrome.permissions.request = args => {
        localStorage.setItem('testRequests', JSON.stringify([...JSON.parse(localStorage.testRequests || '[]'), args]));
        return REFUSE ? Promise.resolve(false) : request(args);
      };
    })()""".replace('REFUSE', json.dumps(refuse)))
    try:
        popup.click('#power')
    except ConnectionClosed:
        if refuse:
            raise
    if refuse:
        popup.wait(f"{STATUS} === 'Allow access to this site to process its video.'")
        assert popup.evaluate(POWER) == 'false'
        popup.close()
    else:
        until(browser.targets, lambda ts: all(t['id'] != popup.target['id'] for t in ts))
        popup.ws.close()
    with browser.page(browser.extension_url('manifest.json')) as ext:
        assert ext.evaluate('JSON.parse(localStorage.testRequests)') == [{'origins': [pattern]}]


def grant(browser, pattern):
    """The browser's own permission dialog needs a person. Grant the requested origin in extension settings."""
    origin = json.dumps(pattern)
    with browser.page('chrome://extensions/') as settings:
        settings.evaluate(f'chrome.developerPrivate.addHostPermission("{browser.extension_id}", {origin})')
    with browser.page(browser.extension_url('manifest.json')) as ext:
        reply = ext.call('Runtime.evaluate', expression=f'chrome.permissions.request({{origins:[{origin}]}})',
                         awaitPromise=True, returnByValue=True, userGesture=True)
        assert reply['result'].get('value') is True, reply


def frames(worker, tab):
    return worker.evaluate(f"""chrome.scripting.executeScript({{target: {{tabId: {tab}, allFrames: true}},
      func: () => ({{site: location.origin, processing: !!globalThis.LuxAcrisProcessing,
                     report: globalThis.LuxAcrisProcessing?.report()}})}}).then(rs => rs.map(r => r.result))""")


def picture(page):
    """Mean chroma spread and mean luma of the same pixels on this static video."""
    from PySide6.QtGui import QImage
    image = QImage.fromData(page.screenshot({'x': 0, 'y': 0, 'width': W, 'height': H}))
    assert (image.width(), image.height()) == (W, H)
    spread = luma = 0
    count = 0
    for y in range(0, H, 4):
        for x in range(0, W, 4):
            rgb = image.pixelColor(x, y).getRgb()[:3]
            spread += max(rgb) - min(rgb)
            luma += sum(c * weight for c, weight in zip(rgb, (0.2126, 0.7152, 0.0722)))
            count += 1
    return spread / count, luma / count


@pytest.mark.parametrize('embedded', [False, True], ids=['page', 'frame'])
def test_site_permission_and_picture(browser, video_site, embedded):
    site, frame = video_site
    url = site.url('/embed.html' if embedded else '/video.html')
    origin = (frame if embedded else url).rsplit('/', 1)[0]
    pattern = f'http://{urlsplit(origin).hostname}/*'
    worker = browser.worker()
    held = 'chrome.permissions.getAll().then(p => p.origins)'
    original = set(worker.evaluate(held))
    ready = 'window.frameTime > 0' if embedded else 'document.querySelector("video")?.currentTime > 0'
    with browser.page(url, ready) as page:
        if not page.evaluate('navigator.gpu?.requestAdapter().then(a => !!a)'):
            pytest.skip('no WebGPU adapter on the loopback video page')
        documents = '[performance.timeOrigin, window.origins || []]'
        before = page.evaluate(documents)
        if embedded:
            assert len(before[1]) == 1
        plain, luma = picture(page)
        popup = popup_for(browser, page)
        if embedded:
            popup.wait('document.querySelector("#sites").options.length === 2')
            choices = popup.evaluate('[...document.querySelector("#sites").options].map(o => o.textContent)')
            assert choices == [urlsplit(url).netloc + ' · this page', urlsplit(frame).netloc + ' · embedded']
            popup.press('#sites', 'ArrowDown')
        popup.wait(f'document.querySelector("#sites").value === {json.dumps(origin)}')
        request_site(browser, popup, pattern)
        asked = until(lambda: worker.evaluate(ASKED), bool)
        assert asked['site'] == origin
        grant(browser, pattern)
        until(lambda: worker.evaluate(REGISTERED), lambda matches: matches == [[pattern]])
        assert set(worker.evaluate(held)) - original == {pattern}

        def set_saturation(popup):
            rows = popup.evaluate("""[...document.querySelectorAll('.stage select')].map(select => {
              const sample = select.cloneNode(false);
              sample.append(select.selectedOptions[0].cloneNode(true));
              sample.style.cssText = 'position:absolute;max-width:none';
              select.after(sample);
              const needed = sample.offsetWidth;
              sample.remove();
              return [select.value, select.offsetWidth, needed];
            })""")
            assert [value for value, _, _ in rows] == ['auto', 'auto', 'on', 'auto']
            assert all(width >= needed for _, width, needed in rows), rows
            popup.press('#saturation', 'End')
            popup.wait("document.querySelector('#levels-state').textContent === 'On'")

        use_controls(browser, page, set_saturation)
        states = until(lambda: frames(worker, asked['tabId']), lambda rows: any(
            row['site'] == origin and (video := (row.get('report') or {}).get('video')) and
            'levels' in video['running'] for row in rows))
        assert {f['site'] for f in states if f['processing']} == {origin}, states
        if embedded:
            assert any(f['site'] == url.rsplit('/', 1)[0] for f in states), states
        report = next(f['report'] for f in states if f['site'] == origin)
        assert 'swiftshader' not in str(report['adapter']).lower()
        assert report['video']['stages']['levels'] == 'On' and report['video']['frames'] > 0, report
        saturated, new_luma = picture(page)
        assert plain > 0 and saturated > 1.3 * plain and abs(luma - new_luma) < 10, (plain, saturated, luma, new_luma)
        if not embedded:
            def set_deband(popup):
                popup.press('#deband', 'Home')
                popup.press('#deband', 'ArrowDown')
                popup.press('#deband', 'ArrowDown')
                assert popup.evaluate("document.querySelector('#deband').value") == 'compressed'

            use_controls(browser, page, set_deband)
            video = until(lambda: frames(worker, asked['tabId'])[0]['report']['video'],
                          lambda v: v['stages'].get('levels') == 'On' and
                          (v['stages'].get('deband') == 'On' or
                           v['stages'].get('deband', '').startswith('Off · too slow')), 30)
            stages = video['stages']
            gates = worker.evaluate('chrome.storage.local.get("gates").then(r => r.gates)')
            prefix = 'restore:detail+' if stages['restore'] == 'On' else ''
            measured, = [v['ms'] for k, v in gates.items() if k.endswith(f'|{W}x{H}|{prefix}deband:compressed')]
            fits = video['fps'] is None or measured <= 1000 / video['fps']
            assert measured > 0 and (stages['deband'] == 'On') == fits, (video, measured)
            assert ('deband' in video['running']) == fits, video

            def same_stages(popup):
                for stage in ('deband', 'levels'):
                    popup.wait(f'document.querySelector("#{stage}-state").textContent === {json.dumps(stages[stage])}')

            use_controls(browser, page, same_stages)
        assert page.evaluate(documents) == before


@pytest.mark.parametrize('refused', [True, False], ids=['refusal', 'closed-prompt'])
def test_later_grant_leaves_site_off(browser, site, refused):
    url = site.url('/index.html')
    pattern = 'http://127.0.0.1/*'
    worker = browser.worker()
    with browser.page(url) as page:
        popup = popup_for(browser, page)
        request_site(browser, popup, pattern, refuse=refused)
        if not refused:
            assert until(lambda: worker.evaluate(ASKED), bool)['site'] == url.rsplit('/', 1)[0]
        contains = f'chrome.permissions.contains({{origins:[{json.dumps(pattern)}]}})'
        assert worker.evaluate(contains) is False
        with popup_for(browser, page) as reopened:
            assert reopened.evaluate(STATUS) == 'Off'
            until(lambda: worker.evaluate(ASKED), lambda asked: asked is None)
        grant(browser, pattern)
        assert worker.evaluate(contains) is True
        with popup_for(browser, page) as reopened:
            assert reopened.evaluate(POWER) == 'false' and reopened.evaluate(STATUS) == 'Off'
            tab = reopened.evaluate("chrome.tabs.query({active:true,currentWindow:true}).then(ts => ts[0].id)")
            assert not worker.evaluate('chrome.storage.local.get("sites").then(r => Object.keys(r.sites || {}))')
            assert worker.evaluate(REGISTERED) == []
            assert [f['processing'] for f in frames(worker, tab)] == [False]


def test_sign_in_switch_grants_and_removes_cookies(browser, site):
    worker = browser.worker()
    cookies = 'chrome.permissions.contains({permissions:["cookies"]})'
    with browser.page(site.url('/index.html')) as page, popup_for(browser, page) as popup:
        switch = "document.querySelector('#signin').getAttribute('aria-checked')"
        label = "document.querySelector('#signin-state').textContent"
        popup.wait(f'{label} !== ""')
        off = popup.evaluate(label)
        assert popup.evaluate(switch) == 'false' and worker.evaluate(cookies) is False
        popup.click('#signin')
        popup.wait(f'{switch} === "true"')
        assert popup.evaluate(label).startswith('Allowed. Use my browser sign-in') and worker.evaluate(cookies) is True
        popup.click('#signin')
        popup.wait(f'{switch} === "false"')
        assert popup.evaluate(label) == off and worker.evaluate(cookies) is False
