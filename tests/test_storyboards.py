# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import pytest

from luxacris.storyboards import storyboard


def item(**changes):
    return dict(protocol='mhtml', width=160, height=90, columns=5, rows=5, fps=.2,
                fragments=[dict(url='https://i.ytimg.com/sb/abc/storyboard.jpg')], **changes)


def test_storyboards_choose_preview_resolution_and_discard_untrusted_urls():
    small = item(); small['width'] = 48
    good = item()
    assert storyboard(dict(formats=[small, good]))['width'] == 160
    bad = item(); bad['fragments'] = [dict(url='https://evil.test/storyboard.jpg')]
    assert storyboard(dict(formats=[bad])) is None
    for patch in (dict(fps=float('nan')), dict(columns=0), dict(fragments=[]),
                  dict(fragments=[dict(url='https://i.ytimg.com/a')]*129)):
        broken = item(); broken.update(patch)
        assert storyboard(dict(formats=[broken])) is None
    assert storyboard({}) is None


@pytest.mark.parametrize('url', [
    'http://i.ytimg.com/sb/abc/storyboard.jpg',             # not HTTPS
    'https://user@i.ytimg.com/sb/abc/storyboard.jpg',       # user info
    'https://user:' + 'pass@i.ytimg.com/sb/abc/storyboard.jpg',   # (split: no credential-shaped URL in the tree)
    'https://i.ytimg.com:8443/sb/abc/storyboard.jpg',       # another port
    'https://evilytimg.com/sb/abc/storyboard.jpg',          # a look-alike suffix
    'https://i.ytimg.com.evil.test/sb/abc/storyboard.jpg',  # the host as a prefix
    'https://ytimg.com@evil.test/sb/abc/storyboard.jpg',    # the host as user info
    'https:///sb/abc/storyboard.jpg',                       # no host
    'https://i.ytimg.com/' + 'a' * 2048,                    # over-long
    'file:///C:/sb/storyboard.jpg', 'javascript:alert(1)'])
def test_a_storyboard_from_anywhere_but_ytimg_over_https_is_dropped(url):
    bad = item(); bad['fragments'] = [dict(url='https://i.ytimg.com/sb/abc/0.jpg'), dict(url=url)]
    assert storyboard(dict(formats=[bad])) is None


@pytest.mark.parametrize('url', ['https://i.ytimg.com/sb/abc/storyboard.jpg', 'https://i9.ytimg.com/sb/x/M0.jpg',
                                 'https://ytimg.com/sb/x.jpg', 'https://i.ytimg.com:443/sb/x.jpg'])
def test_a_storyboard_on_ytimg_over_https_is_kept(url):
    good = item(); good['fragments'] = [dict(url=url)]
    assert storyboard(dict(formats=[good]))['sheets'] == [url]


def test_preview_metadata_stays_under_the_native_message_budget():
    huge = item(); huge['fragments'] = [dict(url='https://i.ytimg.com/'+'a'*1000)]*30
    assert storyboard(dict(formats=[huge])) is None
