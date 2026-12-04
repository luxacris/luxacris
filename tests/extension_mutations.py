# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Single edits for checking the browser tests in a disposable copy of the checkout.

Each entry gives the test (before its browser parameter), file under edge-extension,
unique original text and replacement. Run the unmodified test first.
"""
PAGES = [
    ('test_installed_version_worker_and_toolbar', 'manifest.json',
     '"version": "', '"version": "9.'),
    ('test_site_permission_and_picture', 'processing/chain.js',
     'lv.saturation / 100', '1'),
    ('test_site_permission_and_picture', 'popup.js',
     'chrome.permissions.request({origins: [S.pattern(v.site)]})',
     'chrome.permissions.request({origins: [S.pattern(page)]})'),
    ('test_site_permission_and_picture', 'background.js',
     'if (result && await LuxAcrisSites.allowed(result))', 'if (result)'),
    ('test_later_grant_leaves_site_off', 'popup.js',
     "chrome.runtime.sendMessage({type: 'processing-open'}).catch(() => {});", ''),
    ('test_sign_in_switch_grants_and_removes_cookies', 'popup.js',
     'chrome.permissions.remove(COOKIES)', 'Promise.resolve(false)'),
]

YOUTUBE = ('test_youtube_hands_playback_to_player_and_back', 'background.js',
           'native({action: "release", video: ownerVideo || LuxAcris.videoId(pageUrl(sender))})',
           'native({action: "status"})')
