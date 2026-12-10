# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The committed extension files selected by the browser capabilities in shared.js."""
import json


def inventory(shared):
    marker = 'globalThis.LuxAcrisPackages = '
    start = shared.index(marker) + len(marker)
    return json.JSONDecoder().raw_decode(shared[start:])[0]


def files_for(browser, files):
    """Select from {extension-relative name: value}, also used by the source-only rebuild."""
    if browser == 'chromium':
        return files
    shared = files['shared.js']
    data = shared.read_bytes() if hasattr(shared, 'read_bytes') else shared[1]
    package = inventory(data.decode('utf-8'))
    if package['browsers'][browser]['processing']:
        return files
    picture = package['processing']
    excluded = {*picture['popup'], *picture['worker'], *picture['content'], *picture['pages'], *picture['stages'].values()}
    return {name: value for name, value in files.items() if name not in excluded}
