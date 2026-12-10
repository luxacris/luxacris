# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Child of test_extension_youtube, on the test's hidden desktop."""
import sys
import time
from pathlib import Path

from browser_extension import until
import headless_browser as hb
from hidden_desktop import off_the_input_desktop

VIDEO = 'aqz-KE-bpKQ'
TOGGLE = '.luxacris-toggle'
CHECKED = "document.querySelector('.luxacris-toggle')?.getAttribute('aria-checked')"
TIMEOUT = 400    # the run's own limit (test_extension_youtube)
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


def handoff(name, extension, scratch):
    if not off_the_input_desktop():
        return 'Windows could not verify a desktop distinct from the input desktop'
    with hb.Browser(name, flags=(*hb.CPU_FLAGS, '--window-size=1280,800'), extension=extension, scratch=Path(scratch)) as browser:
        with browser.page(browser.extension_url('popup.html')) as popup:
            popup.press('#location', 'End')
            popup.wait('chrome.storage.session.get("preferredMode").then(r => r.preferredMode === "detached")')
        worker = browser.worker()
        with browser.page('about:blank') as page:
            nav = page.call('Page.navigate', url=f'https://www.youtube.com/watch?v={VIDEO}&hl=en&t=30', timeout=60)
            if 'errorText' in nav:
                return f'YouTube watch page unavailable: {nav["errorText"]}'
            page.wait('document.readyState === "complete" && location.protocol === "https:"', 45)
            http = page.evaluate("performance.getEntriesByType('navigation')[0]?.responseStatus")
            if http and http >= 400:
                return f'YouTube watch page returned HTTP {http}'
            ready = switch_ready(page)
            if ready is not True:
                return f'YouTube declined signed-out playback: {ready["unavailable"]}'
            video = "document.querySelector('video.html5-main-video')"
            page.evaluate("(() => {const p = document.querySelector('#movie_player');"
                          " p.mute(); p.setVolume(0); p.playVideo()})()")
            page.wait(f"!!{video} && {video}.muted && {video}.volume === 0 && !{video}.paused"
                      f" && {video}.currentTime >= 30")
            assert switch_ready(page) is True
            opened = time.monotonic()
            start = page.evaluate(f'{video}.currentTime')
            page.click(TOGGLE)
            page.wait("document.querySelector('.luxacris-toggle')?.getAttribute('aria-busy') === 'false'")
            assert page.evaluate(CHECKED) == 'true', page.evaluate("document.querySelector('.luxacris-note')?.textContent")

            def status():
                state = worker.evaluate('native({action:"status"})', timeout=20)
                assert state.get('ok') and not state.get('error'), state
                return state

            state = until(status, lambda s: s.get('loaded') and not s.get('loading'), 95)
            since_open = time.monotonic() - opened
            assert start - 0.5 <= state['position'] <= start + since_open + 0.5, (start, state['position'], since_open)
            assert state['video'] == VIDEO and state['mode'] == 'detached', state
            assert not state['paused'] and state['muted'] and state['volume'] == 0, state
            page.wait(f'{CHECKED} === "true" && document.querySelector(".luxacris-timeline")'
                      '?.getAttribute("aria-disabled") === "false"')
            assert page.evaluate(f'{video}.paused')
            held = page.evaluate(f'{video}.currentTime')
            # Seek from the page. A return to zero or to the held page position is now distinguishable.
            for kind in ('rawKeyDown', 'keyUp'):
                page.call('Input.dispatchKeyEvent', type=kind, key='l', code='KeyL', windowsVirtualKeyCode=76)
            sought = until(status, lambda s: s['position'] >= state['position'] + 8)
            playing = until(status, lambda s: not s['paused'] and s['position'] > sought['position'] + 1)
            assert playing['muted'] and playing['volume'] == 0
            assert page.evaluate(f'[{video}.paused, {video}.currentTime]') == [True, held]
            # YouTube's own M, twice: its unmute and mute reach the player (at volume 0) as a key's changes, which the
            # player says on the picture.
            worker.evaluate('(() => {const pass = native; globalThis.keyed = [];'
                            ' native = message => (keyed.push(message), pass(message)); return true;})()')
            for muted in (False, True):
                for kind in ('rawKeyDown', 'keyUp'):
                    page.call('Input.dispatchKeyEvent', type=kind, key='m', code='KeyM', windowsVirtualKeyCode=77)
                assert until(status, lambda s: s['muted'] is muted)['volume'] == 0
            keyed = worker.evaluate("keyed.filter(m => m.action === 'mute').map(m => [m.value, m.byKey === true])")
            assert keyed == [[False, True], [True, True]], keyed
            # YouTube's own Down, twice with its player focused: to 0 (the player's volume already) and at 0, the end of
            # the range; each is said. With the focus outside its player YouTube leaves Down to the page (a scroll):
            # nothing is said.
            def downs():
                return worker.evaluate("keyed.filter(m => m.action === 'volume').map(m => [m.value, m.byKey === true])")

            def down():
                for kind in ('rawKeyDown', 'keyUp'):
                    page.call('Input.dispatchKeyEvent', type=kind, key='ArrowDown', code='ArrowDown',
                              windowsVirtualKeyCode=40)
            page.evaluate("document.querySelector('#movie_player').focus()")
            for count in (1, 2):
                down()
                assert until(downs, lambda said: len(said) == count) == [[0, True]] * count
            page.evaluate('document.activeElement.blur()')
            down()
            time.sleep(1)
            assert downs() == [[0, True]] * 2 and status()['volume'] == 0
            assert switch_ready(page) is True
            switched = time.monotonic()
            page.click(TOGGLE)
            page.wait(f'{CHECKED} === "false"')
            page.wait("document.querySelector('.luxacris-note')?.textContent.includes('Browser playback restored')")
            released = status()
            assert released['paused'] and released['position'] >= playing['position'], released
            page.wait(f'!{video}.paused')
            returned = page.evaluate(f'{video}.currentTime')
            # mpv reports at frame intervals. Allow playback since the switch, including the wait for YouTube.
            assert released['position'] - 0.5 <= returned <= released['position'] + time.monotonic() - switched + 0.5, (
                playing['position'], returned, released['position'])
            page.wait(f'{video}.currentTime > {returned}')


if __name__ == '__main__':
    unavailable = handoff(*sys.argv[1:])
    if unavailable:
        print(unavailable)
        sys.exit(77)
