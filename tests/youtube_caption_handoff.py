# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Child of test_extension_youtube, on the test's hidden desktop: the caption size chosen on YouTube at a handoff.

A public video with captions, signed out, muted, two throw-away profiles (A and B) of one browser. YouTube keeps no
caption options on a fresh page, and a handoff from it leaves the player's own size (130 %, set in the player).
Each Font size YouTube's own caption options offer (Settings, Subtitles/CC, Options, Font size) is picked there:
YouTube then keeps its step (which must be the one subtitle_size.YOUTUBE_SIZES gives that size) with when it last
saved its caption options. 150 % chosen opens the player at 150 %; the page loaded again keeps the record as it was.
140 % set in the player stays over a colour changed on YouTube since; 100 % chosen on YouTube after it is taken.
110 % set in the player stays over the same 100 % chosen again on YouTube; YouTube's Reset then gives 100 %, and
pressed again after 110 % set in the player, 100 % again; the same Reset handed off once more leaves 110 % set
since. 200 % chosen in profile A, then 120 % set in the player from profile B, which keeps no size: A's older 200 %
leaves the 120 %. 150 % chosen in B is taken; 160 % set in the player stays over a colour changed in A since. 300 % chosen in
A gives the player's largest, 200 %; another video's page keeps A's record as it was.

Then the captions YouTube shows go with the switch (page-audio.js): turned on with YouTube's captions button, the
player shows captions in the language and kind YouTube shows (its automatic captions where those show, the Subtitle
mode's row saying so); the page moved on to
a video with an English track of its own while the player plays, the video follows and the player keeps English,
that own track (YouTube's page may show other captions for it: it prints both); turned off on YouTube, the player
shows none."""

import json
from pathlib import Path
import sys

from browser_extension import until
import headless_browser as hb
from hidden_desktop import off_the_input_desktop
from youtube_audio_handoff import VIDEO as VIDEO_ELEMENT, opened

sys.path.insert(0, str(hb.ROOT))        # this tree's player, not one installed elsewhere
from luxacris import subtitle_size, subtitles  # noqa: E402
from youtube_handoff import CHECKED, TOGGLE, switch_ready

VIDEO = 'aqz-KE-bpKQ'
OTHER = '0e3GPea1Tyg'
TIMEOUT = 400    # the run's own limit (test_extension_youtube)
NOTE = "document.querySelector('.luxacris-note')?.textContent || ''"
KEPT = "localStorage.getItem('yt-player-caption-display-settings')"
# The kind of the track YouTube's player shows ('asr': its automatic captions; '' its own track).
KIND = "document.getElementById('movie_player')?.getOption?.('captions', 'track')?.kind ?? ''"
# The captions YouTube's player shows: its track's language ('' while it shows none), as page-audio.js reads it.
SHOWN = ("(() => { const t = document.getElementById('movie_player')?.getOption?.('captions', 'track');"
         " return t?.translationLanguage?.languageCode || t?.languageCode || ''; })()")
# YouTube's settings menu opened on Subtitles/CC, Options, then `option` (Font size, Font colour; Reset acts at
# once): the items there as [label, checked], or why they could not be reached. `pick`: the item clicked there,
# after which the menu closes.
OPTION = """(async (option, pick) => {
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
  missing = await open(t => t === option, option);
  if (missing) return missing;
  const listed = items().map(e => [label(e), e.getAttribute('aria-checked')]);
  if (pick) {
    const item = items().find(e => label(e) === pick);
    if (!item) return `no ${pick} in: ${shown()}`;
    item.click(); await sleep(700);
  }
  if (menu() && getComputedStyle(menu()).display !== 'none') { button.click(); await sleep(500); }
  return listed;
})"""


def option(page, name, pick=''):
    listed = page.evaluate(f'{OPTION}({json.dumps(name)}, {json.dumps(pick)})', 30)
    assert isinstance(listed, list), listed
    return listed


def kept(page):
    """YouTube's stored caption options: (the size's step or None, when YouTube last saved them), or None."""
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


def captions_turned(page, on):
    """YouTube's captions button pressed, as the viewer presses it, until its player shows captions (`on`) or none;
    the language it shows them in."""
    if bool(page.evaluate(SHOWN)) != on:
        box = page.evaluate("(() => { const r = document.querySelector('#movie_player').getBoundingClientRect();"
                            " return [r.x + r.width / 2, r.y + r.height / 2]; })()")
        page.call('Input.dispatchMouseEvent', type='mouseMoved', x=box[0], y=box[1])     # its controls show
        page.click('.ytp-subtitles-button')
        page.wait(f'!!{SHOWN} === {json.dumps(on)}', 20)
    return page.evaluate(SHOWN)


def names_of(state):
    return {t['id']: t['name'] for t in state['subtitleMenu']['primary'] + state['subtitleMenu']['more']}


def returned(page):
    """Switched back: the page plays again (the return may load its player anew)."""
    assert switch_ready(page) is True
    page.click(TOGGLE)
    page.wait(f'{CHECKED} === "false"', 30)
    page.wait(f'!!{VIDEO_ELEMENT} && !{VIDEO_ELEMENT}.paused && {VIDEO_ELEMENT}.readyState >= 2', 90)


class Profile:
    """One throw-away profile: its browser's worker asks the player."""

    def __init__(self, browser):
        with browser.page(browser.extension_url('popup.html')) as popup:
            popup.press('#location', 'End')
            popup.wait('chrome.storage.session.get("preferredMode").then(r => r.preferredMode === "detached")')
        self.worker = browser.worker()

    def status(self):
        state = self.worker.evaluate('native({action:"status"})', timeout=20)
        assert state.get('ok') and not state.get('error'), state
        return state

    def mode_row(self):
        """The Subtitle mode's row, as this extension's status carries it."""
        state = self.worker.evaluate('native({action:"status", page:null})', timeout=20)
        assert state.get('ok'), state
        return state['menuRows']['sub_mode']['value']

    def sized(self, value):
        """The Subtitles page's Size and position row, as this extension's status carries it, reaching `value`."""
        def size():
            state = self.worker.evaluate('native({action:"status", page:null})', timeout=20)
            assert state.get('ok'), state
            return state['menuRows']['sub_style']['value']
        assert until(size, lambda now: now == value, 20) == value

    def step(self, name, times=1):
        for _ in range(times):
            reply = self.worker.evaluate(f'native({{action:"subtitleStyle", video:"{VIDEO}", value:"{name}"}})',
                                         timeout=20)
            assert reply.get('ok'), reply


def run(name, extension, scratch):
    if not off_the_input_desktop():
        return 'Windows could not verify a desktop distinct from the input desktop'
    flags = (*hb.CPU_FLAGS, '--window-size=1280,800')
    with hb.Browser(name, flags=flags, extension=extension, scratch=Path(scratch)) as browser_a, \
            hb.Browser(name, flags=flags, extension=extension, scratch=Path(scratch)) as browser_b:
        a, b = Profile(browser_a), Profile(browser_b)
        with browser_a.page('about:blank') as page, browser_b.page('about:blank') as page_b:
            unavailable = opened(page, VIDEO)
            if unavailable:
                return unavailable
            assert kept(page) is None, kept(page)               # a fresh page: YouTube keeps no caption options
            handed_off(page, a.status)
            a.sized('100 %')
            a.step('larger', 3)
            a.sized('130 %')
            returned(page)
            handed_off(page, a.status)                          # no size on YouTube: the player's own stays
            a.sized('130 %')
            returned(page)
            read = {}
            for label, _ in option(page, 'Font size'):
                option(page, 'Font size', label)
                read[label] = kept(page)[0]
            print('YouTube Font size -> step:', read, flush=True)
            want = {f'{round(scale * 100)}%': step for step, scale in subtitle_size.YOUTUBE_SIZES.items()}
            assert read == want, (read, want)
            option(page, 'Font size', '150%')
            first = kept(page)
            unavailable = opened(page, VIDEO)                   # the page loaded again
            if unavailable:
                return unavailable
            assert kept(page) == first, (kept(page), first)
            handed_off(page, a.status)
            a.sized('150 %')
            a.step('smaller')
            a.sized('140 %')
            returned(page)
            option(page, 'Font colour', 'Yellow')               # another option: its record saved again
            colour = kept(page)
            assert colour[0] == first[0] and colour[1] > first[1], (first, colour)
            handed_off(page, a.status)
            a.sized('140 %')
            returned(page)
            option(page, 'Font size', '100%')                   # another size chosen on YouTube since
            handed_off(page, a.status)
            a.sized('100 %')
            a.step('larger')
            a.sized('110 %')
            returned(page)
            option(page, 'Font size', '100%')                   # the same size again: not told from a colour
            handed_off(page, a.status)
            a.sized('110 %')
            returned(page)
            option(page, 'Reset')                               # YouTube's Reset: an empty record, its 100 %
            reset = kept(page)
            assert reset == (None, reset[1]), reset
            handed_off(page, a.status)
            a.sized('100 %')
            a.step('larger')
            a.sized('110 %')
            returned(page)
            option(page, 'Reset')                               # pressed again: a newer empty record
            again = kept(page)
            assert again[0] is None and again[1] > reset[1], (reset, again)
            handed_off(page, a.status)
            a.sized('100 %')
            a.step('larger')
            a.sized('110 %')
            returned(page)
            handed_off(page, a.status)                          # the same Reset handed off once more
            a.sized('110 %')
            returned(page)
            option(page, 'Font size', '200%')                   # profile A chooses 200 %, not handed off yet
            unavailable = opened(page_b, VIDEO)
            if unavailable:
                return unavailable
            assert kept(page_b) is None, kept(page_b)           # profile B keeps no caption options
            handed_off(page_b, b.status)
            b.sized('110 %')
            b.step('larger')
            b.sized('120 %')
            returned(page_b)
            handed_off(page, a.status)                          # A's 200 % was chosen before the 120 % here
            a.sized('120 %')
            returned(page)
            option(page_b, 'Font size', '150%')                 # then a size in B, after the player's
            handed_off(page_b, b.status)
            b.sized('150 %')
            b.step('larger')
            b.sized('160 %')
            returned(page_b)
            option(page, 'Font colour', 'White')                # only A's colour changed since: its 200 % read
            handed_off(page, a.status)
            a.sized('160 %')
            returned(page)
            option(page, 'Font size', '300%')
            third = kept(page)
            handed_off(page, a.status)
            a.sized('200 %')
            returned(page)
            # Another video's page: what YouTube keeps there, once its player is on the page (no playback needed).
            nav = page.call('Page.navigate', url=f'https://www.youtube.com/watch?v={OTHER}&hl=en', timeout=60)
            if 'errorText' in nav:
                return f'YouTube watch page unavailable: {nav["errorText"]}'
            page.wait('document.readyState === "complete" && !!document.getElementById("movie_player")', 45)
            assert kept(page) == third, (kept(page), third)
            print('records:', first, colour, third, flush=True)
            unavailable = opened(page, VIDEO)
            if unavailable:
                return unavailable
            for on in (True, False):
                language, kind = captions_turned(page, on), page.evaluate(KIND)
                handed_off(page, a.status)
                # the player's pick follows its track list
                state = until(a.status, lambda s: len(s['subtitleMenu']['primary'] + s['subtitleMenu']['more']) > 2,
                              60)
                if not on:
                    assert state.get('subtitle') == 'no', state.get('subtitle')
                    returned(page)
                    continue
                state = until(a.status, lambda s: s.get('subtitle') not in (None, 'no'), 30)
                names = {t['id']: t['name'] for t in state['subtitleMenu']['primary'] + state['subtitleMenu']['more']}
                print('YouTube shows', language, kind, '; the player', names[state['subtitle']], flush=True)
                assert subtitles.language_name(language) in names[state['subtitle']], (language, names[state['subtitle']])
                # Its kind as well: the Subtitle mode's row says the player found the track by YouTube's code and kind
                # (the track's own metadata: yt-dlp's '-orig' for automatic captions), not by a menu label.
                assert a.mode_row().endswith('as on YouTube'), (kind, a.mode_row())
                # The page goes on to a video with an English track of its own while the player plays: the video
                # follows, and keeps the language, its own track before automatic captions.
                nav = page.call('Page.navigate', url=f'https://www.youtube.com/watch?v={OTHER}&hl=en', timeout=60)
                if 'errorText' in nav:
                    return f'YouTube watch page unavailable: {nav["errorText"]}'
                state = until(a.status, lambda s: s.get('video') == OTHER and s.get('loaded')
                              and s.get('subtitle') not in (None, 'no'), 120)
                own = {t['id']: t.get('lang') for t in state['subtitleMenu']['more']}
                page.wait(f'!!{SHOWN}', 30)
                print('the following video: YouTube shows', page.evaluate(SHOWN), page.evaluate(KIND), '; the player',
                      own.get(state['subtitle']) or names_of(state)[state['subtitle']], flush=True)
                assert own.get(state['subtitle']) == 'en', names_of(state)[state['subtitle']]
                returned(page)
                unavailable = opened(page, VIDEO)
                if unavailable:
                    return unavailable
    return None


if __name__ == '__main__':
    unavailable = run(*sys.argv[1:])
    if unavailable:
        print(unavailable)
        sys.exit(77)
