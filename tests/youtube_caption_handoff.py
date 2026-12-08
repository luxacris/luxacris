# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Child of test_extension_youtube, on the test's hidden desktop: the caption size chosen on YouTube at a handoff.

A public video with captions, signed out, muted, a throw-away profile. YouTube keeps no caption choice on a fresh
page, and a handoff from it leaves the player's own size (130 %, set in the player). Each Font size YouTube's own
caption options offer (Settings, Subtitles/CC, Options, Font size) is picked there: YouTube then keeps the choice,
with its step (which must be the one subtitle_size.YOUTUBE_SIZES gives that size) and the time it was made. 150 %
chosen opens the player at 150 %; the page loaded again keeps that choice as it was; 140 % set in the player stays
at the next handoff; 150 % chosen again on YouTube renews the choice's time and is taken; 300 % gives the player's
largest, 200 %; another video's page keeps the choice as it was."""
import json
from pathlib import Path
import sys

from browser_extension import until
import headless_browser as hb
from hidden_desktop import off_the_input_desktop
from youtube_audio_handoff import VIDEO as VIDEO_ELEMENT, opened

sys.path.insert(0, str(hb.ROOT))        # this tree's player, not one installed elsewhere
from luxacris import subtitle_size  # noqa: E402
from youtube_handoff import CHECKED, TOGGLE, switch_ready

VIDEO = 'aqz-KE-bpKQ'
NOTE = "document.querySelector('.luxacris-note')?.textContent || ''"
OTHER = '0e3GPea1Tyg'
KEPT = "localStorage.getItem('yt-player-caption-display-settings')"
# YouTube's settings menu opened on Font size, its items as [label, checked]; or why it could not be reached.
# `pick`: the label to click there, after which the menu closes.
FONT_SIZES = """(async pick => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const menu = () => document.querySelector('.ytp-settings-menu');
  const items = () => [...document.querySelectorAll('.ytp-settings-menu .ytp-menuitem')]
    .filter(e => e.getClientRects().length);
  const label = e => (e.querySelector('.ytp-menuitem-label')?.textContent || '').trim();
  const shown = () => items().map(label).join(' | ');
  const button = document.querySelector('.ytp-settings-button');
  if (menu() && getComputedStyle(menu()).display !== 'none') { button.click(); await sleep(500); }
  button.click(); await sleep(700);
  const open = async (test, what) => {
    const item = items().find(e => test(label(e)));
    if (!item) return `no ${what} in: ${shown()}`;
    item.click(); await sleep(700); return null;
  };
  let missing = await open(t => /^Subtitles\\/CC/.test(t), 'Subtitles/CC');
  if (missing) return missing;
  const options = [...document.querySelectorAll('.ytp-settings-menu .ytp-panel-options')]
    .find(e => e.getClientRects().length);
  if (!options) return `no Options beside: ${shown()}`;
  options.click(); await sleep(700);
  missing = await open(t => t === 'Font size', 'Font size');
  if (missing) return missing;
  const sizes = items().map(e => [label(e), e.getAttribute('aria-checked')]);
  if (pick) {
    const item = items().find(e => label(e) === pick);
    if (!item) return `no ${pick} in: ${shown()}`;
    item.click(); await sleep(700);
    if (menu() && getComputedStyle(menu()).display !== 'none') { button.click(); await sleep(500); }
  }
  return sizes;
})"""


def font_sizes(page, pick=''):
    sizes = page.evaluate(f'{FONT_SIZES}({json.dumps(pick)})', 30)
    assert isinstance(sizes, list), sizes
    return sizes


def kept(page):
    """YouTube's stored caption choice: (its step, when it was made), or None where it keeps none."""
    raw = page.evaluate(KEPT)
    if raw is None:
        return None
    entry = json.loads(raw)
    return json.loads(entry['data']).get('fontSizeIncrement'), entry['creation']


def handed_off(page, status):
    assert switch_ready(page) is True
    page.click(TOGGLE)
    page.wait("document.querySelector('.luxacris-toggle')?.getAttribute('aria-busy') === 'false'", 60)
    assert page.evaluate(CHECKED) == 'true', page.evaluate(NOTE)
    return until(status, lambda s: s.get('loaded') and not s.get('loading'), 120)


def returned(page):
    """Switched back: the page plays again (the return may load its player anew)."""
    assert switch_ready(page) is True
    page.click(TOGGLE)
    page.wait(f'{CHECKED} === "false"', 30)
    page.wait(f'!!{VIDEO_ELEMENT} && !{VIDEO_ELEMENT}.paused && {VIDEO_ELEMENT}.readyState >= 2', 90)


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

        def size():
            """The Subtitles page's Size and position row, as this extension's status carries it."""
            state = worker.evaluate('native({action:"status", page:null})', timeout=20)
            assert state.get('ok'), state
            return state['menuRows']['sub_style']['value']

        def sized(value):
            assert until(size, lambda now: now == value, 20) == value

        def step(name):
            reply = worker.evaluate(f'native({{action:"subtitleStyle", video:"{VIDEO}", value:"{name}"}})', timeout=20)
            assert reply.get('ok'), reply

        with browser.page('about:blank') as page:
            unavailable = opened(page, VIDEO)
            if unavailable:
                return unavailable
            assert kept(page) is None, kept(page)               # a fresh page: YouTube keeps no caption choice
            handed_off(page, status)
            sized('100 %')
            for _ in range(3):
                step('larger')
            sized('130 %')
            returned(page)
            handed_off(page, status)                            # no choice on YouTube: the player's own size stays
            sized('130 %')
            returned(page)
            offered = [label for label, _ in font_sizes(page)]
            read = {}
            for label in offered:
                font_sizes(page, label)
                read[label] = kept(page)[0]
            print('YouTube Font size -> step:', read, flush=True)
            want = {f'{round(scale * 100)}%': step for step, scale in subtitle_size.YOUTUBE_SIZES.items()}
            assert read == want, (read, want)
            font_sizes(page, '150%')
            first = kept(page)
            unavailable = opened(page, VIDEO)                   # the page loaded again
            if unavailable:
                return unavailable
            assert kept(page) == first, (kept(page), first)
            handed_off(page, status)
            sized('150 %')
            step('smaller')
            sized('140 %')
            returned(page)
            handed_off(page, status)                            # the same choice on YouTube: the player's 140 % stays
            sized('140 %')
            returned(page)
            font_sizes(page, '150%')                            # 150 % chosen again: its time renewed, taken
            again = kept(page)
            assert again[0] == first[0] and again[1] > first[1], (first, again)
            handed_off(page, status)
            sized('150 %')
            returned(page)
            font_sizes(page, '300%')
            third = kept(page)
            handed_off(page, status)
            sized('200 %')
            returned(page)
            # Another video's page: what YouTube keeps there, once its player is on the page (no playback needed).
            nav = page.call('Page.navigate', url=f'https://www.youtube.com/watch?v={OTHER}&hl=en', timeout=60)
            if 'errorText' in nav:
                return f'YouTube watch page unavailable: {nav["errorText"]}'
            page.wait('document.readyState === "complete" && !!document.getElementById("movie_player")', 45)
            assert kept(page) == third, (kept(page), third)
            print('choices kept:', first, again, third, flush=True)
    return None


if __name__ == '__main__':
    unavailable = run(*sys.argv[1:])
    if unavailable:
        print(unavailable)
        sys.exit(77)
