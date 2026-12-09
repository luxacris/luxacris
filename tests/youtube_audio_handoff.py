# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Child of test_extension_youtube, on the test's hidden desktop: the audio track at a handoff and at a return.

A public video with several audio tracks: German chosen in YouTube's player goes to the desktop player with
the video, French picked there, the player's time moved on; switched back, the page plays French from the
player's time. A public video with a described track: the described track chosen in YouTube's player goes to
the desktop player as the described track and comes back as it. Signed out, muted, a throw-away profile."""
import sys
from pathlib import Path

from browser_extension import until
import headless_browser as hb
from hidden_desktop import off_the_input_desktop
from youtube_handoff import CHECKED, TOGGLE, switch_ready

DUBBED, DESCRIBED = '0e3GPea1Tyg', 'BJ_PrIVI5Ac'
TIMEOUT = 400    # the run's own limit (test_extension_youtube)
VIDEO = "document.querySelector('video.html5-main-video')"
NOTE = "document.querySelector('.luxacris-note')?.textContent || ''"
# The page's track as the extension reads it (page-audio.js), and YouTube's own choice of one (its menu's call).
READ = """(() => {let got = null; const take = e => {got = JSON.parse(e.detail)};
  document.addEventListener('luxacris-audio', take); document.dispatchEvent(new Event('luxacris-audio-read'));
  document.removeEventListener('luxacris-audio', take); return got && got.key;})()"""
CHOOSE = """(test => {const p = document.getElementById('movie_player');
  const track = (p.getAvailableAudioTracks() || []).find(t => Object.values(t).some(v => v && test(v)));
  if (!track) return false; p.setAudioTrack(track); return true;})"""


def opened(page, video):
    """The watch page of `video`, its consent declined, muted and its own content playing past 20 s (an ad YouTube
    starts it with played out first); False where YouTube refuses."""
    nav = page.call('Page.navigate', url=f'https://www.youtube.com/watch?v={video}&hl=en&t=20', timeout=60)
    if 'errorText' in nav:
        return f'YouTube watch page unavailable: {nav["errorText"]}'
    page.wait('document.readyState === "complete" && location.protocol === "https:"', 45)
    ready = switch_ready(page)
    if ready is not True:
        return f'YouTube declined signed-out playback: {ready}'
    page.evaluate("(() => {const p = document.querySelector('#movie_player'); p.mute(); p.setVolume(0); p.playVideo()})()")
    # The video's own content: no ad on the player, and the element's length the video's.
    page.wait(f"!!{VIDEO} && {VIDEO}.muted && !{VIDEO}.paused && {VIDEO}.currentTime >= 20"
              " && !document.querySelector('#movie_player.ad-showing, #movie_player.ad-interrupting')"
              f" && Math.abs({VIDEO}.duration - window.ytInitialPlayerResponse?.videoDetails?.lengthSeconds) < 2", 150)
    return None


def chosen(page, test, key):
    """A track chosen in YouTube's player (`test` on the object holding its id and name); the page plays it."""
    assert page.evaluate(f'{CHOOSE}(v => {test})'), test
    page.wait(f"!{VIDEO}.paused && {VIDEO}.readyState >= 2", 30)
    until(lambda: page.evaluate(READ), lambda read: read == key, 20)


def handed_off(page, status, key):
    assert switch_ready(page) is True
    page.click(TOGGLE)
    page.wait("document.querySelector('.luxacris-toggle')?.getAttribute('aria-busy') === 'false'", 60)
    assert page.evaluate(CHECKED) == 'true', page.evaluate(NOTE)
    return until(status, lambda s: s.get('loaded') and not s.get('loading') and s.get('audio') == key, 120)


def returned(page, status):
    """Switched back: the status the player released with, once the page says the return is done."""
    assert switch_ready(page) is True
    page.click(TOGGLE)
    page.wait(f'{CHECKED} === "false"', 30)
    page.wait(f"({NOTE}).includes('Browser playback restored')", 60)
    return status()


def run(name, extension, scratch):
    if not off_the_input_desktop():
        return 'Windows could not verify a desktop distinct from the input desktop'
    with hb.Browser(name, flags=(*hb.CPU_FLAGS, '--window-size=1280,800'), extension=extension,
                    scratch=Path(scratch)) as browser:
        with browser.page(browser.extension_url('popup.html')) as popup:
            popup.press('#location', 'End')
            popup.wait('chrome.storage.session.get("preferredMode").then(r => r.preferredMode === "detached")')
        worker = browser.worker()

        def status():
            state = worker.evaluate('native({action:"status"})', timeout=20)
            assert state.get('ok') and not state.get('error'), state
            return state

        with browser.page('about:blank') as page:
            unavailable = opened(page, DUBBED)
            if unavailable:
                return unavailable
            chosen(page, "/^de\\./.test(v.id || '')", 'de')
            state = handed_off(page, status, 'de')
            reply = worker.evaluate(f'native({{action:"audio", video:"{DUBBED}", value:"fr"}})', timeout=20)
            assert reply.get('ok'), reply
            state = until(status, lambda s: s.get('audio') == 'fr' and not s.get('paused'), 30)
            # The player's time moves on past the page's: a return to the page's old place shows.
            later = until(status, lambda s: s['position'] >= state['position'] + 8, 30)
            released = returned(page, status)
            assert released['position'] >= later['position'], released
            assert page.evaluate(READ) == 'fr', page.evaluate(NOTE)
            back = page.evaluate(f'[{VIDEO}.currentTime, {VIDEO}.paused]')
            assert abs(back[0] - released['position']) < 5 and not back[1], (back, released['position'], page.evaluate(NOTE))
            print('dubbed: handed off on de, French picked, returned at', round(back[0], 1), 'of',
                  round(released['position'], 1), '·', page.evaluate(NOTE), flush=True)

            unavailable = opened(page, DESCRIBED)
            if unavailable:
                return unavailable
            chosen(page, "/descriptive/i.test(v.name || '')", 'en-desc')
            handed_off(page, status, 'en-desc')
            returned(page, status)
            assert page.evaluate(READ) == 'en-desc', page.evaluate(NOTE)
            print('described: handed off and returned on en-desc ·', page.evaluate(NOTE), flush=True)
    return None


if __name__ == '__main__':
    unavailable = run(*sys.argv[1:])
    if unavailable:
        print(unavailable)
        sys.exit(77)
