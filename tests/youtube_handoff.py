# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Child of test_extension_youtube, on the test's hidden desktop."""
import sys

from browser_extension import until
import headless_browser as hb
from hidden_desktop import off_the_input_desktop

VIDEO = 'aqz-KE-bpKQ'
TOGGLE = '.luxacris-toggle'
CHECKED = "document.querySelector('.luxacris-toggle')?.getAttribute('aria-checked')"
REJECT = """(() => {
  const box = document.querySelector('ytd-consent-bump-v2-lightbox');
  if (!box && location.hostname !== 'consent.youtube.com') return false;
  const buttons = (box || document).querySelectorAll('button');
  const reject = [...buttons].find(b => b.getClientRects().length &&
    /reject all|reject the use|rejeitar tudo/i.test(b.getAttribute('aria-label') + ' ' + b.textContent));
  if (reject) { reject.click(); return true; }
  return false;
})()"""


def switch_ready(page):
    """Reveal YouTube's controls and wait until the switch can receive a mouse click."""
    declined = False

    def hit():
        nonlocal declined
        if not declined and page.evaluate(REJECT):
            declined = True
            return 'declined consent'
        point = page.evaluate("""(() => {
          const status = window.ytInitialPlayerResponse?.playabilityStatus;
          if (status && status.status !== 'OK') return {unavailable: status.reason || status.status};
          if (!document.querySelector('ytd-watch-metadata h1') || !document.querySelector('#movie_player')?.pauseVideo)
            return 'waiting for the watch page';
          const r = document.querySelector('.luxacris-toggle')?.getBoundingClientRect();
          return r?.width ? [r.x + r.width / 2, r.y + r.height / 2] : 'waiting for the extension switch';
        })()""")
        if not isinstance(point, list):
            return point
        x, y = point
        page.call('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y)
        return page.evaluate(f"""(() => {{
          const t = document.querySelector('.luxacris-toggle'), hit = document.elementFromPoint({x}, {y});
          return t && !t.disabled && t.contains(hit) ? true : [hit?.tagName, hit?.className, {x}, {y}];
        }})()""")
    return until(hit, lambda result: result is True or isinstance(result, dict), 45)


def handoff(name, extension):
    if not off_the_input_desktop():
        return 'Windows could not verify a desktop distinct from the input desktop'
    with hb.Browser(name, flags=(*hb.CPU_FLAGS, '--window-size=1280,800'), extension=extension) as browser:
        with browser.page(browser.extension_url('popup.html')) as popup:
            popup.press('#location', 'End')
            popup.wait('chrome.storage.session.get("preferredMode").then(r => r.preferredMode === "detached")')
        worker = browser.worker()
        with browser.page('about:blank') as page:
            nav = page.call('Page.navigate', url=f'https://www.youtube.com/watch?v={VIDEO}&hl=en', timeout=60)
            if 'errorText' in nav:
                return f'YouTube watch page unavailable: {nav["errorText"]}'
            page.wait('document.readyState === "complete" && location.protocol === "https:"', 45)
            http = page.evaluate("performance.getEntriesByType('navigation')[0]?.responseStatus")
            if http and http >= 400:
                return f'YouTube watch page returned HTTP {http}'
            ready = switch_ready(page)
            if ready is not True:
                return f'YouTube declined signed-out playback: {ready["unavailable"]}'
            page.evaluate("(() => {const p = document.querySelector('#movie_player');"
                          " p.mute(); p.setVolume(0); p.pauseVideo()})()")
            page.wait("(() => {const v = document.querySelector('video.html5-main-video');"
                      " return !!v && v.muted && v.volume === 0 && v.paused})()")
            page.click(TOGGLE)

            def status():
                return worker.evaluate('native({action:"status"})', timeout=20)
            # The closed player is a normal status while the open request starts it.
            state = until(status, lambda s: s.get('loaded') and not s.get('loading'), 95)
            assert state['ok'] and state['video'] == VIDEO and state['mode'] == 'detached', state
            assert state['paused'] and state['muted'] and state['volume'] == 0, state
            page.wait(f'{CHECKED} === "true" && document.querySelector(".luxacris-timeline")'
                      '?.getAttribute("aria-disabled") === "false"')
            # The page now knows the loaded player, so its K shortcut controls that player.
            page.call('Input.dispatchKeyEvent', type='rawKeyDown', key='k', code='KeyK', windowsVirtualKeyCode=75)
            page.call('Input.dispatchKeyEvent', type='keyUp', key='k', code='KeyK', windowsVirtualKeyCode=75)
            playing = until(status, lambda s: s.get('paused') is False and s['position'] > state['position'] + 1)
            assert playing['muted'] and playing['volume'] == 0
            assert switch_ready(page) is True
            page.click(TOGGLE)
            page.wait(f'{CHECKED} === "false"')
            page.wait("document.querySelector('.luxacris-note')?.textContent.includes('Browser playback restored')")
            page.wait("!document.querySelector('video.html5-main-video').paused")
            returned = page.evaluate("document.querySelector('video.html5-main-video').currentTime")
            page.wait(f"document.querySelector('video.html5-main-video').currentTime > {returned}")
            assert status()['paused']


if __name__ == '__main__':
    unavailable = handoff(*sys.argv[1:])
    if unavailable:
        print(unavailable)
        sys.exit(77)
