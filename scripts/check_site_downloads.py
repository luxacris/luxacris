# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Check that the site hands out files that are there, before it is published (docs/README.md, Website).

    python scripts/check_site_downloads.py

Each release file a page of site/ links must be there, the version the front page names must be the latest release,
and the Firefox add-on the one Firefox updates to. The Publish website workflow runs this with nothing installed, so
it needs the standard library only. Exit code 1 and one line for each problem.
"""
from http.client import HTTPException, HTTPSConnection
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
import urllib.request

RELEASES = 'https://github.com/luxacris/luxacris/releases/'
SITE = Path(__file__).resolve().parents[1] / 'site'


def ask(address):
    """Where GitHub sends a browser from there, for a file that is there and for the latest release alike; None where
    it sends it nowhere (404). The redirect is not followed: no byte of a file is asked for."""
    parts = urlsplit(address)
    connection = HTTPSConnection(parts.netloc, timeout=30)
    try:
        connection.request('HEAD', parts.path, headers={'User-Agent': 'LuxAcris-site-check'})
        return connection.getresponse().getheader('Location')
    finally:
        connection.close()


def newest_firefox():
    """The signed add-on that Firefox updates to, by the latest release's own update file."""
    with urllib.request.urlopen(RELEASES + 'latest/download/firefox-updates.json', timeout=30) as answer:
        add_on, = json.load(answer)['addons'].values()
    return add_on['updates'][-1]['update_link']


def handed_out(site):
    """Every release file the pages and the text index link, each once."""
    texts = [path.read_text(encoding='utf-8') for path in [*site.glob('*.html'), site / 'llms.txt']]
    return sorted({link for text in texts for link in re.findall(re.escape(RELEASES) + r'download/[^"\s)]+', text)})


def problems(site):
    front = (site / 'index.html').read_text(encoding='utf-8')
    data, = re.findall(r'<script type="application/ld\+json">(.*?)</script>', front, re.S)
    version = json.loads(data)['mainEntity']['softwareVersion']
    latest = ask(RELEASES + 'latest')
    files = handed_out(site)
    found = [f'{address} is not there' for address in files if not ask(address)]
    if latest != f'{RELEASES}tag/v{version}':
        found.append(f'the site names version {version}, the latest release is {latest}')
    newest = newest_firefox()
    found += [f'{address} is not the newest signed add-on, {newest}' for address in files
              if address.endswith('.xpi') and address != newest]
    return found


def main():
    try:
        found = problems(SITE)
    except (OSError, HTTPException) as error:
        found = [f'GitHub does not answer: {error}']
    print('\n'.join(found) or 'every file the site hands out is there')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
