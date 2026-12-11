# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The installed extension's toolbar popup, site permissions and picture in headless Chrome and Edge."""
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

import pytest

import golden_frames as gf
import headless_browser as hb
from browser_extension import browser_build, browser_name, browser_root, extension, host_registration, until, version
from scripts.register_browser import extension_id

pytestmark = [pytest.mark.integration, pytest.mark.serial]
W, H = 640, 360
VIDEO = """<!doctype html><title>Colour test</title><style>*{margin:0}video{display:block;width:640px;height:360px}</style>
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


def own_host(extension, browser_root, browser_name):
    """The extension's copy calls a native host of its own name (stand_in registers one): nothing it sends, an Off
    at the access taken back for one, reaches a player installed on this PC."""
    name, _, _ = host_registration(browser_root, browser_name)
    worker = extension / 'background.js'
    text = worker.read_text(encoding='utf-8')
    declaration = 'const HOST = "com.luxacris.player";'
    assert text.count(declaration) == 1
    worker.write_text(text.replace(declaration, f'const HOST = "{name}";'), encoding='utf-8')
    return extension


@pytest.fixture
def browser(browser_name, browser_root, extension):
    own_host(extension, browser_root, browser_name)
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
            assert [value for value, _, _ in rows] == ['off', 'auto', 'auto', 'on', 'auto', 'auto']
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
                          lambda v: 'levels' in v['running'] and
                          (v['stages'].get('deband') == 'On' or
                           v['stages'].get('deband', '').startswith('Off · too slow')), 30)
            stages = video['stages']
            # Debanding is on exactly where the gate's time for the chain with it fits the frame's interval: on, the
            # gate's reading of the chain drawn fits; off as too slow, the time it says is over the interval.
            fits = stages['deband'] == 'On'
            assert ('deband' in video['running']) == fits, video
            if fits:
                assert 0 < video['gpuMs'] and (video['frameMs'] is None or video['gpuMs'] <= video['frameMs']), video
            else:
                slow = float(re.search(r'\(([\d.]+) ms per frame\)', stages['deband']).group(1))
                assert video['frameMs'] is not None and slow + 0.5 > video['frameMs'], video

            def same_stages(popup):
                for stage in ('deband', 'levels'):
                    popup.wait(f'document.querySelector("#{stage}-state").textContent === {json.dumps(stages[stage])}')

            use_controls(browser, page, same_stages)
        assert page.evaluate(documents) == before


def rgb(png):
    """The pixels of a PNG (bytes or a path) as one 32-bit RGB image."""
    from PySide6.QtGui import QImage
    image = QImage.fromData(png) if isinstance(png, bytes) else QImage(str(png))
    return image.convertToFormat(QImage.Format.Format_RGB32)


def at_half_a_second(page):
    """The page's video paused on its frame at 0.5 s, drawn."""
    page.evaluate('(async () => { const v = document.querySelector("video"); v.pause(); v.currentTime = 0.5;'
                  ' await new Promise(r => v.onseeked = r); await new Promise(r => setTimeout(r, 500)); })()')


def test_the_popup_shows_playback_info_and_downloads_the_players_shots(browser, video_site, tmp_path):
    """On a processed page the popup's Playback info says what the page plays and runs, kept current while it is open;
    its shots are PNG files the browser downloads into its download folder (here the test's), named as the players
    name theirs: the processed picture exactly as the page shows it, and the page's own picture of the same frame."""
    site, _ = video_site
    url = site.url('/video.html')
    pattern = f'http://{urlsplit(url).hostname}/*'
    downloads = tmp_path / 'downloads'
    downloads.mkdir()
    browser.pipe_call('Browser.setDownloadBehavior', behavior='allow', downloadPath=str(downloads))
    worker = browser.worker()
    with browser.page(url, 'document.querySelector("video")?.currentTime > 0') as page:
        if not page.evaluate('navigator.gpu?.requestAdapter().then(a => !!a)'):
            pytest.skip('no WebGPU adapter on the loopback video page')
        request_site(browser, popup_for(browser, page), pattern)
        grant(browser, pattern)
        until(lambda: worker.evaluate(REGISTERED), lambda matches: matches == [[pattern]])
        lines = "document.querySelector('#info').textContent.split('\\n')"

        def saturate_and_read(popup):
            popup.press('#saturation', 'End')
            popup.wait("document.querySelector('#levels-state').textContent === 'On'")
            # The open popup's lines follow the page: the time per frame once the page has seen the frame rate.
            popup.wait(f"{lines}[1]?.includes(' ms per frame at ')")
            assert popup.evaluate("document.querySelector('#info-title').textContent") == 'Playback info'
            read.extend(popup.evaluate(lines))

        read = []
        use_controls(browser, page, saturate_and_read)
        # The players' order; the clip's own 30 fps; the size the time was read at, where not the size drawn.
        assert read[0] == 'Input: 640×360 · 30 fps · 8-bit 4:2:0', read
        assert re.fullmatch(r'Fit to this GPU: Auto · \d+\.\d of 33\.3 ms per frame at 30 fps( · timed at \d+×\d+)?',
                            read[1]), read
        assert read[2] == 'Output: SDR · 16-bit float', read
        assert read[3].startswith('Renderer: WebGPU · ') and 'swiftshader' not in read[3].lower(), read
        at_half_a_second(page)
        shown = rgb(page.screenshot({'x': 0, 'y': 0, 'width': W, 'height': H}))

        def shoot(popup):
            note = lambda: popup.evaluate("document.querySelector('#shot-state').textContent")
            assert popup.evaluate("document.querySelector('#pair').disabled") is False
            # Below the popup's first screen: scrolled to, as a person does.
            popup.evaluate("document.querySelector('#pair').scrollIntoView({block: 'center'})")
            popup.click('#pair')
            until(note, lambda text: text ==
                  "Screenshots handed to the browser's downloads · Colour test 0-00-00.500 original and processed")
            # Under Compare original the page shows its own picture of the same frame: Screenshot without subtitles
            # takes that, and the lines say Compare in Fit's place.
            popup.evaluate("document.querySelector('#compare').scrollIntoView({block: 'center'})")
            popup.click('#compare')
            popup.wait("document.querySelector('#compare').getAttribute('aria-checked') === 'true'")
            popup.wait(f"{lines}[1] === 'Compare: original picture, effects off'")
            popup.evaluate("document.querySelector('#shot').scrollIntoView({block: 'center'})")
            popup.click('#shot')
            until(note, lambda text: text == "Screenshot handed to the browser's downloads · Colour test 0-00-00.500.png")

        use_controls(browser, page, shoot)
        page.wait('new Promise(r => setTimeout(() => r(true), 300))')
        plain = rgb(page.screenshot({'x': 0, 'y': 0, 'width': W, 'height': H}))
    names = ['Colour test 0-00-00.500 original.png', 'Colour test 0-00-00.500 processed.png',
             'Colour test 0-00-00.500.png']
    until(lambda: sorted(p.name for p in downloads.iterdir()), lambda found: found == names)
    original, processed, compared = (rgb(downloads / name) for name in names)
    assert (processed.width(), processed.height()) == (original.width(), original.height()) == (W, H)
    assert processed == shown, 'the processed picture as the page shows it'
    assert original == plain, "the page's own picture of that frame"
    assert compared == plain, 'under Compare original, the picture the page shows'
    assert processed != plain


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


# The browser sign-in's ends (background.js, owe and settle) as the browser runs them: its permission event, its
# alarm waking a stopped worker, a private window's tab closing. A stand-in host answers in place of the player.
STAND_IN = """import json, msvcrt, os, struct, sys
msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
log, reply = {log!r}, {reply!r}
while True:
    head = sys.stdin.buffer.read(4)
    if len(head) < 4:
        break
    message = json.loads(sys.stdin.buffer.read(struct.unpack('<I', head)[0]))
    with open(log, 'a', encoding='utf-8') as out:
        out.write(json.dumps(message) + '\\n')
    with open(reply, encoding='utf-8') as answer:
        data = json.dumps({{**json.load(answer), 'requestId': message.get('requestId')}}).encode()
    sys.stdout.buffer.write(struct.pack('<I', len(data)) + data)
    sys.stdout.buffer.flush()
"""


@pytest.fixture
def stand_in(browser_name, browser_root):
    """A native host registered for this browser under the name the extension copy calls (browser): it writes each
    message to host.jsonl and answers with reply.json (the player's answer)."""
    from types import SimpleNamespace
    from scripts import register_browser
    name, key, manifest = host_registration(browser_root, browser_name)
    log, reply = browser_root / 'host.jsonl', browser_root / 'reply.json'
    reply.write_text(json.dumps({'ok': True, 'signedIn': False}), encoding='utf-8')
    script = browser_root / 'stand_in_host.py'
    script.write_text(STAND_IN.format(log=str(log), reply=str(reply)), encoding='utf-8')
    python = Path(sys.executable).with_name('pythonw.exe')
    launcher = browser_root / 'stand_in_host.bat'
    launcher.write_text(f'@"{python}" "{script}" %*\r\n', encoding='utf-8')
    register_browser.register(key, manifest, {**register_browser.host_manifest(hb.ROOT, browser_name), 'name': name,
                                              'path': str(launcher)}, builder=lambda: None)

    def messages():
        return [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()] if log.is_file() else []

    return SimpleNamespace(messages=messages,
                           reply=lambda answer: reply.write_text(json.dumps(answer), encoding='utf-8'))


def offs(stand_in):
    return [m for m in stand_in.messages() if m.get('action') == 'signin' and m.get('value') is None]


def signers(worker):
    return worker.evaluate('chrome.storage.local.get("signinIds").then(r => r.signinIds || {})')


def settled(browser):
    """The extension's worker, once what its install queued has run (its `chain`)."""
    worker = browser.worker()
    worker.evaluate('chain.then(() => true)')
    return worker


def test_taking_the_sign_in_access_back_asks_the_player_with_no_tab(stand_in, browser, site):
    worker = browser.worker()
    switch = "document.querySelector('#signin').getAttribute('aria-checked')"
    with browser.page(site.url('/index.html')) as page, popup_for(browser, page) as popup:
        popup.wait("document.querySelector('#signin-state').textContent !== ''")
        popup.click('#signin')
        popup.wait(f'{switch} === "true"')
        worker.evaluate('chrome.storage.local.set({signIn: true}).then(() => true)')
        popup.click('#signin')
        popup.wait(f'{switch} === "false"')
    sent = until(lambda: offs(stand_in), lambda found: len(found) >= 2)
    ids = signers(worker)
    assert [(m.get('video'), m['signer']) for m in sent] == [(None, ids['signIn']), (None, ids['signInIncognito'])]
    assert worker.evaluate('chrome.storage.local.get(["signIn", "signinOwed"]).then(r => [r.signIn, r.signinOwed])') == [
        False, []]


def test_the_switchs_last_off_asks_the_player_once(stand_in, browser, site):
    """The last kind's Off gives the access back, which fires the browser's own event: that asks nothing more."""
    import time
    worker = settled(browser)
    switch = "document.querySelector('#signin').getAttribute('aria-checked')"
    with browser.page(site.url('/index.html')) as page, popup_for(browser, page) as popup:
        popup.wait("document.querySelector('#signin-state').textContent !== ''")
        popup.click('#signin')
        popup.wait(f'{switch} === "true"')
    url = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    worker.evaluate(f'chrome.storage.local.set({{signIn: true}}).then(() => chrome.storage.session.set({{ownerTab: 7, '
                    f'ownerVideo: "aqz-KE-bpKQ", playId: "{"a" * 32}", ownerKey: "signIn"}})).then(() => true)')
    sender = json.dumps({'tab': {'id': 7, 'url': url, 'incognito': False}, 'frameId': 0, 'url': url})
    worker.evaluate(f'handle({{type: "signin", video: "aqz-KE-bpKQ", value: false}}, {sender}).then(() => true)')
    assert worker.evaluate('chrome.permissions.contains({permissions: ["cookies"]})') is False
    time.sleep(2)       # the browser's event for the access given back reaches the worker meanwhile
    worker.evaluate('chain.then(() => true)')
    assert [(m.get('video'), m['signer']) for m in offs(stand_in)] == [('aqz-KE-bpKQ', signers(worker)['signIn'])]


def test_an_owed_off_is_asked_again_by_the_alarm_after_the_worker_stops(stand_in, browser):
    stand_in.reply({'ok': False, 'busy': True, 'error': 'The desktop player is busy.'})
    worker = settled(browser)
    worker.evaluate('chrome.storage.local.set({signinOwed: ["signIn"]}).then(() => settle()).then(() => true)')
    assert len(offs(stand_in)) == 1
    assert worker.evaluate('chrome.alarms.get("signinOwed").then(a => a && a.periodInMinutes)') == 0.5
    stand_in.reply({'ok': True, 'signedIn': False})
    url = browser.extension_url('background.js')
    target, = [t for t in browser.targets() if t['type'] == 'service_worker' and t['url'] == url]
    worker.close()
    browser.pipe_call('Target.closeTarget', targetId=target['id'])
    until(browser.targets, lambda ts: not any(t['type'] == 'service_worker' and t['url'] == url for t in ts))
    # Nothing else wakes the worker: the alarm does, within its period, and the Off it asks is confirmed.
    until(lambda: offs(stand_in), lambda found: len(found) >= 2, seconds=90)
    worker = browser.worker()
    until(lambda: worker.evaluate('chrome.storage.local.get("signinOwed").then(r => r.signinOwed)'), lambda o: o == [])
    assert worker.evaluate('chrome.alarms.get("signinOwed").then(a => a || null)') is None


def test_closing_a_private_window_ends_its_sign_in(stand_in, browser_name, browser_root, extension):
    own_host(extension, browser_root, browser_name)
    with hb.Browser(browser_name, extension=extension, scratch=browser_root, incognito=True) as browser:
        worker = settled(browser)
        if not worker.evaluate('chrome.extension.isAllowedIncognitoAccess()'):
            pytest.skip('this browser does not load an unpacked extension for private windows over DevTools')
        # A private window's hand-over, its sign-in on; the player since plays another hand-over of that video, so
        # the tab's close releases nothing and asks the private Off alone.
        window, tab = worker.evaluate('chrome.windows.create({incognito: true, url: "about:blank"})'
                                      '.then(w => [w.id, w.tabs[0].id])')
        worker.evaluate(f'chrome.storage.local.set({{signInIncognito: true}}).then(() => chrome.storage.session.set('
                        f'{{ownerTab: {tab}, ownerVideo: "aqz-KE-bpKQ", playId: "{"a" * 32}", ownerKey: "signInIncognito"}}))'
                        '.then(() => true)')
        stand_in.reply({'ok': True, 'signedIn': False, 'playId': 'b' * 32})
        worker.evaluate(f'chrome.windows.remove({window}).then(() => true)')
        sent = until(lambda: offs(stand_in), bool)
        assert [(m.get('video'), m['signer']) for m in sent] == [(None, signers(worker)['signInIncognito'])]
        assert [m['action'] for m in stand_in.messages()] == ['status', 'signin'], 'its tab\'s close, then the Off'
        assert worker.evaluate('chrome.storage.session.get("ownerTab").then(r => r.ownerTab ?? null)') is None


def test_the_menu_says_the_extension_is_older_once_its_folder_is_replaced(browser, browser_name, site, extension):
    """The installer replaces the player's copy of the extension's files while the browser runs what it loaded: the
    menu runs the folder's code and says the extension is older than the version in its folder from the two manifests
    by itself, while the worker keeps the code it loaded and gets no New versions here (no host answers, so the
    player's version is not known). In a profile that does not allow the extension in private windows, the menu
    also says how, in its browser's words."""
    loaded = browser.worker().evaluate('chrome.runtime.getManifest().version')
    manifest = json.loads((extension / 'manifest.json').read_text(encoding='utf-8'))
    manifest['version'] = '999.0.0'
    (extension / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    worker = extension / 'background.js'
    worker.write_text(worker.read_text(encoding='utf-8') + '\nself.replaced = true;\n', encoding='utf-8')
    with browser.page(site.url('/index.html')) as page, popup_for(browser, page) as popup:
        popup.wait("!document.querySelector('#older').hidden")
        assert popup.evaluate("document.querySelector('#older').textContent") == (
            f"This extension ({loaded}) is older than the version in its folder (999.0.0): click Reload on its card in the "
            "browser's extensions page, then refresh YouTube.")
        assert popup.evaluate("document.querySelector('#versions').hidden") is True
        popup.wait("!document.querySelector('#private').hidden")
        words = {'edge': 'In InPrivate windows ', 'chrome': 'In incognito windows '}[browser_name]
        assert popup.evaluate("document.querySelector('#private').textContent").startswith(words)
    assert browser.worker().evaluate('self.replaced === true') is False, 'the worker runs the code it loaded'


@pytest.mark.parametrize('player, than', [('999.0.0', 'the desktop player'), ('0.0.1', 'the version in its folder')],
                         ids=['players-folder', 'own-folder'])
def test_the_menu_names_what_the_extension_is_behind(stand_in, browser, site, extension, player, than):
    """With the player's version from the host (a stand-in's New versions): the folder replaced to the player's version
    (Browser setup's, the player's own copy) is "the desktop player"; a folder of the viewer's own replaced before the
    player was updated is "the version in its folder"."""
    stand_in.reply({'ok': True, 'title': 'New versions', 'status': 'Version 999.0.0. Not checked yet.',
                    'switch': 'Tell me about new versions', 'on': True, 'reason': '', 'warning': '', 'note': '',
                    'download': None, 'tip': '', 'version': player})
    loaded = browser.worker().evaluate('chrome.runtime.getManifest().version')
    manifest = json.loads((extension / 'manifest.json').read_text(encoding='utf-8'))
    manifest['version'] = '999.0.0'
    (extension / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    with browser.page(site.url('/index.html')) as page, popup_for(browser, page) as popup:
        popup.wait("!document.querySelector('#versions').hidden")
        popup.wait(f"document.querySelector('#older').textContent.includes({json.dumps(than)})")
        assert popup.evaluate("document.querySelector('#older').textContent") == (
            f"This extension ({loaded}) is older than {than} (999.0.0): click Reload on its card in the browser's "
            "extensions page, then refresh YouTube.")
