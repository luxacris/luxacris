# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Child of test_extension_youtube, on the test's hidden desktop: the caption size chosen on YouTube at a handoff.

A public video with captions, signed out, muted, a throw-away profile. Each Font size YouTube's own caption options
offer (Settings, Subtitles/CC, Options, Font size) is picked there, and the step YouTube's player then keeps (what
the extension reads at a handoff) must be the one subtitle_size.YOUTUBE_SIZES gives that size. Then the switch at
150 % opens the player's subtitles at 150 %, and back on YouTube, at 300 % at the player's largest, 200 %."""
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
STEP = "document.getElementById('movie_player').getSubtitlesUserSettings().fontSizeIncrement"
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


def handed_off(page, status):
    assert switch_ready(page) is True
    page.click(TOGGLE)
    page.wait("document.querySelector('.luxacris-toggle')?.getAttribute('aria-busy') === 'false'", 60)
    assert page.evaluate(CHECKED) == 'true', page.evaluate(NOTE)
    return until(status, lambda s: s.get('loaded') and not s.get('loading'), 120)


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

        with browser.page('about:blank') as page:
            unavailable = opened(page, VIDEO)
            if unavailable:
                return unavailable
            offered = [label for label, _ in font_sizes(page)]
            read = {}
            for label in offered:
                font_sizes(page, label)
                read[label] = page.evaluate(STEP)
            print('YouTube Font size -> step:', read, flush=True)
            want = {f'{round(scale * 100)}%': step for step, scale in subtitle_size.YOUTUBE_SIZES.items()}
            assert read == want, (read, want)
            font_sizes(page, '150%')
            state = handed_off(page, status)
            assert until(lambda: size(), lambda value: value == '150 %', 20) == '150 %'
            # Playing on in the player before the switch goes back, as a viewer's handoff does.
            until(status, lambda s: not s.get('paused') and s['position'] >= state['position'] + 4, 30)
            assert switch_ready(page) is True
            page.click(TOGGLE)
            page.wait(f'{CHECKED} === "false"', 30)
            # The page plays again (the return may load its player anew)
            page.wait(f'!!{VIDEO_ELEMENT} && !{VIDEO_ELEMENT}.paused && {VIDEO_ELEMENT}.readyState >= 2', 90)
            font_sizes(page, '300%')
            handed_off(page, status)
            assert until(lambda: size(), lambda value: value == '200 %', 20) == '200 %'
            print('handoffs: YouTube 150% -> player 150 %, YouTube 300% -> player 200 %', flush=True)
    return None


if __name__ == '__main__':
    unavailable = run(*sys.argv[1:])
    if unavailable:
        print(unavailable)
        sys.exit(77)
