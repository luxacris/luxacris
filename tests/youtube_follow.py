# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Child of test_extension_youtube, on the test's hidden desktop: what YouTube plays after a video's end follows in
the desktop player.

A short public video handed off near its start, three times: alone, YouTube counts down to the video its Autoplay
picks (an ad YouTube plays first plays in the page) and the player opens that video; as the first of a two-video
list, the player opens the list's next entry; with YouTube's Autoplay off, YouTube's end screen stays and the player
stays at the end. Signed out, muted, a throw-away profile.

Signed out in a headless browser YouTube's own player stops a long video with its error after half a minute to a
minute of streaming ("Something went wrong"), with or without the extension; the first video is short so that its
end comes before that. Where YouTube's player shows an error all the same, or YouTube's ads in the page last longer
than the check waits, the check says so and skips: the follow could not be seen."""
import sys
import time
from pathlib import Path

from browser_extension import until
import headless_browser as hb
from hidden_desktop import off_the_input_desktop
from youtube_handoff import CHECKED, TOGGLE, switch_ready

SHORT, LISTED = 'jNQXAC9IVRw', 'aqz-KE-bpKQ'     # 19 s; the list's second entry
VIDEO = "document.querySelector('#movie_player video.html5-main-video')"
NOTE = "document.querySelector('.luxacris-note')?.textContent || ''"
PAGE = """(() => {const p = document.querySelector('#movie_player'), v = document.querySelector('#movie_player video.html5-main-video');
  const error = document.querySelector('#movie_player .ytp-error-content-wrap, ytd-player-error-message-renderer');
  return {video: new URL(location.href).searchParams.get('v'), time: v && Math.round(v.currentTime * 10) / 10,
    player: (p?.className || '').split(/\\s+/).filter(c => /^(ad-showing|ad-interrupting|ended-mode|countdown-running)$/.test(c)),
    error: error?.getClientRects().length ? error.textContent.trim().replace(/\\s+/g, ' ') : null,
    autoplay: document.querySelector('.ytp-autonav-toggle-button')?.getAttribute('aria-checked'),
    note: document.querySelector('.luxacris-note')?.textContent || ''};})()"""
AUTOPLAY = '.ytp-autonav-toggle-button'
ADS = 420     # seconds of ads the page may play before what follows (ads of 217 s and 305 s were seen)


class YouTubeStopped(Exception):
    """YouTube's own player showed its error in the page: what follows cannot be seen."""


def handed_off(page, status, url):
    """The short video's page, its consent declined, muted, its own content playing, then handed to the player."""
    nav = page.call('Page.navigate', url=url, timeout=60)
    if 'errorText' in nav:
        raise YouTubeStopped(f'YouTube watch page unavailable: {nav["errorText"]}')
    page.wait('document.readyState === "complete" && location.protocol === "https:"', 45)
    ready = switch_ready(page)
    if ready is not True:
        raise YouTubeStopped(f'YouTube declined signed-out playback: {ready["unavailable"]}')
    page.evaluate("(() => {const p = document.querySelector('#movie_player'); p.mute(); p.setVolume(0); p.playVideo()})()")
    page.wait(f"!!{VIDEO} && {VIDEO}.muted && !{VIDEO}.paused && {VIDEO}.currentTime >= 1 && {VIDEO}.duration < 30"
              " && !document.querySelector('#movie_player.ad-showing, #movie_player.ad-interrupting')", 60 + ADS)
    assert switch_ready(page) is True
    page.click(TOGGLE)
    page.wait("document.querySelector('.luxacris-toggle')?.getAttribute('aria-busy') === 'false'", 60)
    assert page.evaluate(CHECKED) == 'true', page.evaluate(NOTE)
    return until(status, lambda s: s.get('loaded') and not s.get('loading') and s['video'] == SHORT, 95)


def after_end(page, status, done, seconds):
    """Reads the player and the page each second until `done(state, page)`; returns them with the page's notes seen
    meanwhile. Time while the page plays an ad counts against ADS, not `seconds`: YouTube decides its length.
    YouTubeStopped where YouTube's player shows its error on the short video, whose end the case needs, or its ads
    outlast ADS; a timeout lists each change seen, with its second. An error on the video YouTube moved to is no
    reason: the page hands that video over as it starts, long before YouTube's player stops it."""
    start = last = time.monotonic()
    left, ads, notes, changes, before = seconds, ADS, [], [], None
    while True:
        state, shown = status(), page.evaluate(PAGE)
        seen = [state['video'], state.get('end'), {key: value for key, value in shown.items() if key != 'time'}]
        if seen != before:
            changes.append([round(time.monotonic() - start), round(state['position']), shown['time'], *seen])
            before = seen
        if shown['note'] and shown['note'] not in notes:
            notes.append(shown['note'])
        if shown['error'] and shown['video'] == SHORT:
            raise YouTubeStopped(f"YouTube's player stopped in the page: {shown['error']}")
        if done(state, shown):
            return state, shown, notes
        now = time.monotonic()
        if {'ad-showing', 'ad-interrupting'} & set(shown['player']):
            ads -= now - last
        else:
            left -= now - last
        last = now
        if ads <= 0:
            raise YouTubeStopped(f'YouTube played ads in the page for more than {ADS} s: what follows was not seen')
        if left <= 0:
            raise AssertionError('\n'.join(map(str, changes)))
        time.sleep(1)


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

        def follows(state, shown):
            return shown['video'] != SHORT and state['video'] == shown['video'] and state.get('loaded') \
                and not state.get('loading') and not state['paused']

        try:
            # Autoplay: YouTube's countdown, an ad where YouTube plays one, then its pick in the player.
            with browser.page('about:blank') as page:
                handed_off(page, status, f'https://www.youtube.com/watch?v={SHORT}&hl=en')
                state, shown, notes = after_end(page, status, follows, 120)
                print('autoplay: the player plays', state['video'], 'after', notes, flush=True)
            # A list: its next entry.
            with browser.page('about:blank') as page:
                handed_off(page, status, f'https://www.youtube.com/watch_videos?video_ids={SHORT},{LISTED}&hl=en')
                state, shown, notes = after_end(page, status, follows, 90)
                assert state['video'] == LISTED, state
                print('list: the player plays', state['video'], 'after', notes, flush=True)
            # Autoplay off: the end screen stays, and so does the player, at the end.
            with browser.page('about:blank') as page:
                handed_off(page, status, f'https://www.youtube.com/watch?v={SHORT}&hl=en')
                page.evaluate(f"document.querySelector('{AUTOPLAY}').click()")
                page.wait(f"document.querySelector('{AUTOPLAY}').getAttribute('aria-checked') === 'false'", 10)
                state, shown, notes = after_end(page, status, lambda s, p: s.get('end') == 'finished'
                                                and 'ended-mode' in p['player'], 90)
                ended = time.monotonic()
                # Longer than YouTube's countdown: nothing moves.
                state, shown, notes = after_end(page, status, lambda s, p: time.monotonic() - ended >= 20, 30)
                assert state['video'] == SHORT and state.get('end') == 'finished', state
                assert shown['video'] == SHORT and 'ended-mode' in shown['player'], shown
                assert 'countdown-running' not in shown['player'], shown
                print('autoplay off: the player stays at the end of', state['video'], 'after', notes, flush=True)
                page.click(TOGGLE)
                page.wait(f'{CHECKED} === "false"', 30)
        except YouTubeStopped as stopped:
            return str(stopped)
    return None


if __name__ == '__main__':
    unavailable = run(*sys.argv[1:])
    if unavailable:
        print(unavailable)
        sys.exit(77)
