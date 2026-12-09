# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Child of test_extension_youtube, on the test's hidden desktop: what YouTube plays after a video's end follows in
the desktop player. One case at one playback location (In the page or a detached window) a run.

A short public video handed off near its start, then:
- autoplay: YouTube's end screen counts down to the video its Autoplay picks, the ads YouTube plays first play in
  the page to their end, and then the page hands that video to the player;
- list: as the first of a two-video list, the page hands the list's next entry to the player;
- autoplay-off: with YouTube's Autoplay off, YouTube's end screen and the player stay at the end.
The case reads the player and the page four times a second and checks the order it saw: the player's end; in autoplay,
YouTube's countdown on the short video; no ad shown when the page hands the next video over; the page's lines only
the hand-off's own and, once an ad showed, the ad's; no click on YouTube's player from the hand-off on (the page
leaves YouTube's controls to the viewer). Signed out, muted, a throw-away profile.

Signed out in a headless browser, YouTube's own player stopped a long video (aqz-KE-bpKQ, 2026-12-09) with its
error ("Something went wrong") 38 to 48 s after it started and about 20 s after a seek, with or without the
extension: the first video is short so that its end comes first. A case skips, saying why, where YouTube's player
shows its error on the short video before its end, or YouTube's ads play for more than ADS seconds: what follows was
not seen. Anything else that runs past the case's own time fails, listing each change seen."""
import sys
import time
from pathlib import Path

from browser_extension import until
import headless_browser as hb
from hidden_desktop import off_the_input_desktop
from youtube_handoff import CHECKED, TOGGLE, switch_ready

SHORT, LISTED = 'jNQXAC9IVRw', 'aqz-KE-bpKQ'     # 19 s; the list's second entry
CASES = ('autoplay', 'list', 'autoplay-off')
LOCATIONS = ('attached', 'detached')
ADS = 420        # seconds of YouTube's ads a case waits through (ads of 217 s and 305 s were seen)
SECONDS = 180    # a case's own time besides the ads
TIMEOUT = 1000   # the run's: the browser, the page and the hand-off's waits, SECONDS and ADS
HANDOFF = {'Connecting to the desktop player…', 'Opening video in the desktop player…', 'Connected to the desktop player.'}
AD_LINE = 'YouTube is playing an ad in the browser.'
AUTOPLAY = '.ytp-autonav-toggle-button'
PLAY = "(() => {const p = document.querySelector('#movie_player'); p.mute(); p.setVolume(0); p.playVideo()})()"
# Clicks on YouTube's player, which the page never makes (the check's own come before it reads them).
CLICKS = r"""window.__clicks = [];
document.addEventListener('click', e => e.target?.closest?.('#movie_player') &&
  window.__clicks.push(String(e.target.className || e.target.tagName)), true);"""
PAGE = r"""(() => {const p = document.querySelector('#movie_player'), v = document.querySelector('#movie_player video.html5-main-video');
  const shown = e => !!e?.getClientRects().length, note = document.querySelector('.luxacris-note');
  const error = document.querySelector('#movie_player .ytp-error-content-wrap, ytd-player-error-message-renderer');
  return {video: new URL(location.href).searchParams.get('v'), time: v && Math.round(v.currentTime * 10) / 10,
    duration: v && v.duration, paused: !v || v.paused, muted: !!v?.muted,
    player: (p?.className || '').split(/\s+/).filter(c => /^(ad-showing|ad-interrupting|ended-mode|countdown-running)$/.test(c)),
    // YouTube's ad: its player's classes, or anything shown in its ad module.
    ad: /\bad-(showing|interrupting)\b/.test(p?.className || '') || [...document.querySelectorAll('#movie_player .video-ads *')].some(shown),
    error: shown(error) ? error.textContent.trim().replace(/\s+/g, ' ') : null,
    autoplay: document.querySelector('.ytp-autonav-toggle-button')?.getAttribute('aria-checked'),
    note: note && !note.hidden ? note.textContent : '', clicks: (window.__clicks || []).slice(0, 5)};})()"""


class NotSeen(Exception):
    """YouTube's own player showed its error before the short video's end, or its ads outlasted ADS."""


class Clock:
    """A case's time: ADS for YouTube's ads while their time moves in the page, SECONDS for all else (a frozen ad
    too)."""

    def __init__(self):
        self.ads, self.left, self.last, self.time = ADS, SECONDS, time.monotonic(), None

    def spend(self, shown):
        now = time.monotonic()
        if shown['ad'] and shown['time'] != self.time:
            self.ads -= now - self.last
        else:
            self.left -= now - self.last
        self.last, self.time = now, shown['time']
        if self.ads <= 0:
            raise NotSeen(f'YouTube played ads in the page for more than {ADS} s: what follows was not seen')
        return self.left > 0


def watch(page, status, clock, done):
    """Reads the player and the page four times a second until `done(state, page)`; returns each change seen:
    [second, the player's video, its end, the page]. NotSeen where YouTube's player shows its error on the short
    video before its end; a run past the clock fails, listing the changes."""
    start, changes, before, ended = time.monotonic(), [], None, False
    while True:
        state, shown = status(), page.evaluate(PAGE)
        seen = [state.get('video'), state.get('end'), {key: value for key, value in shown.items() if key != 'time'}]
        if seen != before:
            changes.append([round(time.monotonic() - start), *seen])
            before = seen
        ended = ended or shown['video'] == SHORT and 'ended-mode' in shown['player']
        if shown['error'] and shown['video'] == SHORT and not ended:
            raise NotSeen(f"YouTube's player stopped the short video in the page: {shown['error']}")
        if done(state, shown):
            return changes
        if not clock.spend(shown):
            raise AssertionError('\n'.join(map(str, changes)))
        time.sleep(0.25)


def handed_off(page, status, url, clock):
    """The short video's page, its consent declined, muted, its own content playing (after any ad YouTube plays
    first), then handed to the player."""
    nav = page.call('Page.navigate', url=url, timeout=60)
    if 'errorText' in nav:
        raise NotSeen(f'YouTube watch page unavailable: {nav["errorText"]}')
    page.wait('document.readyState === "complete" && location.protocol === "https:"', 45)
    ready = switch_ready(page)
    if ready is not True:
        raise NotSeen(f'YouTube declined signed-out playback: {ready["unavailable"]}')
    page.evaluate(PLAY)
    watch(page, dict, clock, lambda _, shown: shown['video'] == SHORT and not shown['ad'] and not shown['paused']
          and shown['muted'] and (shown['time'] or 0) >= 1 and (shown['duration'] or 30) < 30)
    assert switch_ready(page) is True
    page.click(TOGGLE)
    page.wait("document.querySelector('.luxacris-toggle')?.getAttribute('aria-busy') === 'false'", 60)
    assert page.evaluate(CHECKED) == 'true', page.evaluate(PAGE)
    return until(status, lambda s: s.get('loaded') and not s.get('loading') and s.get('video') == SHORT, 95)


def checked(case, changes):
    """The order the case must show (the changes `watch` returns): the player's end, and the page on the short video
    until then; in autoplay YouTube's countdown on the short video; the next video handed over after the end and
    with no ad shown (autoplay-off: none); the page's lines only the hand-off's own before the end or once the page
    moved on, and the ad's once an ad showed; no click on YouTube's player."""
    end = next((i for i, (_, _, ended, _) in enumerate(changes) if ended == 'finished'), None)
    assert end is not None, 'the player did not reach the end'
    moved = next((i for i, (*_, page) in enumerate(changes) if page['video'] != SHORT), len(changes))
    assert moved >= end, "the page moved on before the player's end"
    if case == 'autoplay':
        assert any('countdown-running' in page['player'] for *_, page in changes[end:moved]), \
            "YouTube's countdown was not seen"
    handed = next((i for i, (_, video, _, _) in enumerate(changes) if video not in (SHORT, None, '')), None)
    if case == 'autoplay-off':
        assert handed is None, changes[handed]
        assert all(page['video'] == SHORT and 'countdown-running' not in page['player'] for *_, page in changes[end:]), \
            'YouTube moved on or counted down with its Autoplay off'
    else:
        assert handed is not None and handed > end, 'the next video was not handed over after the end'
        assert not changes[handed][3]['ad'], f'handed over during an ad: {changes[handed]}'
        if case == 'list':
            assert changes[handed][1] == LISTED, changes[handed]
    ads = False
    for i, (_, _, _, page) in enumerate(changes):
        ads = ads or page['ad']
        allowed = (HANDOFF if i < end or page['video'] != SHORT else set()) | ({AD_LINE} if ads else set())
        assert not page['note'] or page['note'] in allowed, changes[i]
    assert not changes[-1][3]['clicks'], changes[-1]


def run(name, extension, scratch, case, location):
    if not off_the_input_desktop():
        return 'Windows could not verify a desktop distinct from the input desktop'
    with hb.Browser(name, flags=(*hb.CPU_FLAGS, '--window-size=1280,800'), extension=extension,
                    scratch=Path(scratch)) as browser:
        with browser.page(browser.extension_url('popup.html')) as popup:
            for key in ('End', 'Home') if location == 'attached' else ('Home', 'End'):
                popup.press('#location', key)
            popup.wait(f'chrome.storage.session.get("preferredMode").then(r => r.preferredMode === "{location}")')
        worker = browser.worker()
        last = {}

        def status():
            """The player's state; a busy reply (the player late) repeats the last one, as the page asks again."""
            nonlocal last
            state = worker.evaluate('native({action:"status"})', timeout=20)
            if not state.get('busy'):
                assert state.get('ok') and not state.get('error'), state
                last = state
            return last

        ended = None

        def stays(state, shown):
            """The end and YouTube's end screen, then longer than YouTube's countdown."""
            nonlocal ended
            if ended is None and state.get('end') == 'finished' and 'ended-mode' in shown['player']:
                ended = time.monotonic()
            return ended is not None and time.monotonic() - ended >= 20

        def follows(state, shown):
            return shown['video'] != SHORT and state.get('video') == shown['video'] and state.get('loaded') \
                and not state.get('loading') and not state.get('paused')

        with browser.page('about:blank') as page:
            page.call('Page.addScriptToEvaluateOnNewDocument', source=CLICKS)
            clock = Clock()
            try:
                address = (f'watch_videos?video_ids={SHORT},{LISTED}' if case == 'list' else f'watch?v={SHORT}')
                handed_off(page, status, f'https://www.youtube.com/{address}&hl=en', clock)
                if case == 'autoplay-off':
                    page.evaluate(f"document.querySelector('{AUTOPLAY}').click()")
                    page.wait(f"document.querySelector('{AUTOPLAY}').getAttribute('aria-checked') === 'false'", 10)
                page.evaluate('window.__clicks.length = 0')
                changes = watch(page, status, clock, stays if case == 'autoplay-off' else follows)
            except NotSeen as stopped:
                return str(stopped)
            try:
                checked(case, changes)
            except AssertionError as failed:
                raise AssertionError('\n'.join(map(str, [failed, *changes]))) from None
            print(f'{case}, {location}:', *changes, sep='\n  ', flush=True)
            # Switched off: the released player closes once the browser has gone, and saves its settings.
            assert switch_ready(page) is True
            page.click(TOGGLE)
            try:
                page.wait(f'{CHECKED} === "false"', 30)
            except TimeoutError:
                raise AssertionError(f'the switch stayed on: {page.evaluate(PAGE)}') from None
    return None


if __name__ == '__main__':
    unavailable = run(*sys.argv[1:])
    if unavailable:
        print(unavailable)
        sys.exit(77)
