# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The static site's links, identity and crawler instructions, entirely offline."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urldefrag
from xml.etree import ElementTree

import pytest
from PySide6.QtGui import QImageReader

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / 'site'
HOME = 'https://luxacris.com/'
REPO = 'https://github.com/luxacris/luxacris'
RELEASE = REPO + '/releases/latest'
BLOB = REPO + '/blob/main/'
RAW = 'https://raw.githubusercontent.com/luxacris/luxacris/main/'
API = 'https://api.github.com/repos/luxacris/luxacris/releases/latest'


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.text = []
        self.feed((SITE / 'index.html').read_text(encoding='utf-8'))
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        if data.strip():
            self.text.append((self.lasttag, data))

    def attrs(self, element):
        return [attrs for tag, attrs in self.tags if tag == element]

    def content(self, element):
        return ' '.join(text.strip() for tag, text in self.text if tag == element).strip()


@pytest.fixture(scope='module')
def page():
    return Page()


def test_site_and_app_identify_the_same_player_and_download(page):
    meta = {tag['property']: tag['content'] for tag in page.attrs('meta') if 'property' in tag}
    links = {a['rel']: a['href'] for a in page.attrs('link')}
    assert page.attrs('script') == [{'type': 'application/ld+json'}]
    site = json.loads(page.content('script'))
    assert site['@context'] == 'https://schema.org'
    app = site['mainEntity']
    assert site['@type'] == 'WebSite' and app['@type'] == 'SoftwareApplication'
    assert site['name'] == app['name'] == meta['og:site_name'] == 'Lux Acris'
    assert site['url'] == app['url'] == meta['og:url'] == links['canonical'] == HOME
    assert page.content('title') == meta['og:title'] == 'Lux Acris – Free video player for Windows 10 and 11'
    assert app['applicationCategory'] == 'MultimediaApplication'
    assert links['alternate'] == REPO + '/releases.atom'
    assert 'video player' in page.content('h1') and 'Windows' in page.content('h1')
    description, = [a['content'] for a in page.attrs('meta') if a.get('name') == 'description']
    assert 'Lux Acris' in description and 'video player' in description
    assert app['description'] == meta['og:description'] and app['description'] in description
    assert app['description'] in page.content('p')
    assert all(term in app['description'] for term in ('local files', 'YouTube', 'upscaling', 'debanding', 'HDR'))
    assert app['sameAs'] == REPO
    assert app['softwareHelp']['url'] == BLOB + 'docs/user-guide.md'
    assert app['operatingSystem'] == ['Windows 10 (x64)', 'Windows 11 (x64)']
    assert app['softwareRequirements'] == 'Graphics card and driver with Vulkan or Direct3D 11 support'
    assert 'graphics card and driver that support Vulkan or Direct3D 11' in page.content('p')
    assert app['offers']['price'] == 0 and app['isAccessibleForFree'] is True
    download, = [a['href'] for a in page.attrs('a') if a.get('class') == 'download']
    assert download == app['offers']['url'] == RELEASE


def test_both_screenshots_and_the_social_preview_are_the_advertised_size(page):
    meta = {tag['property']: tag['content'] for tag in page.attrs('meta') if 'property' in tag}
    shots = json.loads(page.content('script'))['mainEntity']['screenshot']
    images = [i for i in page.attrs('img') if i['src'].endswith('.jpg')]
    assert len(images) == 2 and shots == [HOME + image['src'] for image in images]
    assert [a['href'] for a in page.attrs('a') if a.get('class') == 'shot'] == [i['src'] for i in images]
    assert all(i['alt'].strip() for i in images)
    assert meta['og:image'] == HOME + 'preview.jpg'
    assert (SITE / 'preview.jpg').stat().st_size < 1_000_000
    for image in images + [dict(src='preview.jpg', width=meta['og:image:width'], height=meta['og:image:height'])]:
        size = QImageReader(str(SITE / image['src'])).size()
        assert size.isValid() and (size.width(), size.height()) == (int(image['width']), int(image['height']))


def test_page_uses_the_mobile_viewport_and_the_original_brand_art_once(page):
    assert page.attrs('html')[0]['lang'] == 'en'
    viewport, = [a['content'] for a in page.attrs('meta') if a.get('name') == 'viewport']
    assert viewport == 'width=device-width, initial-scale=1'
    # The lockup carries the name. The search title and structured data are outside the visible page.
    body = ' '.join(text for tag, text in page.text if tag not in ('title', 'script'))
    assert 'lux acris' not in ' '.join(body.casefold().split())
    icons = [a for a in page.attrs('link') if a['rel'] == 'icon']
    for icon in icons:
        size = QImageReader(str(SITE / icon['href'])).size()
        assert size.isValid() and icon['sizes'] == f'{size.width()}x{size.height()}'
    files = [a['href'] for a in icons]
    files += [i['src'] for i in page.attrs('img') if i['alt'] == 'Lux Acris']
    assert sorted(files) == ['breakout-16.png', 'breakout-256.png', 'breakout-32.png', 'breakout-lockup-dark.svg']
    for name in files:
        art = ROOT / 'docs' / 'brand' / Path(name).suffix[1:] / name
        assert (SITE / name).read_bytes() == art.read_bytes(), name


def test_search_crawlers_can_read_the_page_and_its_assets(page):
    rules = (SITE / 'robots.txt').read_text(encoding='utf-8').splitlines()
    assert [line.strip() for line in rules if line.strip()] == [
        'User-agent: *', 'Allow: /', 'Sitemap: ' + HOME + 'sitemap.xml'
    ]
    urls = ElementTree.parse(SITE / 'sitemap.xml')
    ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
    assert [node.text for node in urls.findall('s:url/s:loc', ns)] == [HOME]
    assets = [i['src'] for i in page.attrs('img')]
    assets += [a['href'] for a in page.attrs('link') if a['rel'] in {'stylesheet', 'icon', 'describedby'}]
    assert 'style.css' in assets and 'llms.txt' in assets
    for name in ['', 'sitemap.xml', 'preview.jpg', *assets]:
        assert (SITE / (name or 'index.html')).is_file(), name
    for meta in page.attrs('meta'):
        if meta.get('name', '').lower() in {'robots', 'googlebot', 'bingbot'}:
            assert not {'noindex', 'none'} & set(re.split(r'[,\s]+', meta['content'].lower()))


def test_page_and_text_index_point_to_real_documentation(page):
    from test_clean_text import heading_anchors

    links = [a['href'] for a in page.attrs('a')]
    assert {REPO, BLOB + 'PRIVACY.md', BLOB + 'docs/user-guide.md',
            BLOB + 'docs/user-guide.md#picture-settings', BLOB + 'docs/user-guide.md#hdr-and-tone-mapping',
            BLOB + 'docs/user-guide/install.md#add-the-browser-extension', BLOB + 'COMPATIBILITY.md'} <= set(links)
    index = (SITE / 'llms.txt').read_text(encoding='utf-8')
    assert index.startswith('# Lux Acris\n')
    # The short guide must stand alone if the reader cannot open GitHub.
    summary = index.split('##', 1)[0].split('\n\n', 2)[2]
    assert all(term in summary for term in ('Vulkan', 'Firefox', 'yt-dlp'))
    visible = ' '.join(page.content('p').split())
    for line in summary.splitlines():
        assert line in visible, line
    docs = re.findall(r'\]\(([^)]+)\)', index)
    assert {HOME, REPO, RELEASE, API} <= set(docs)
    for guide in ('docs/user-guide/install.md', 'COMPATIBILITY.md', 'PRIVACY.md'):
        assert {BLOB + guide, RAW + guide} <= set(docs)
    for link in links + docs:
        if link.startswith('#'):
            assert any(attrs.get('id') == link[1:] for _, attrs in page.tags), link
        elif link.startswith((RAW, BLOB)):
            name, fragment = urldefrag(link.removeprefix(RAW).removeprefix(BLOB))
            path = ROOT / name
            assert path.is_file() and path.resolve().relative_to(ROOT).as_posix() == name
            if fragment:
                assert fragment in heading_anchors(path.read_text(encoding='utf-8')), link
        else:
            assert link in {HOME, REPO, RELEASE, API, 'picture.jpg', 'player.jpg'}, link


def test_website_is_published_manually_from_main_only():
    workflow = (ROOT / '.github/workflows/pages.yml').read_text(encoding='utf-8')
    # A normal push must not publish the site. Package the static files alone.
    assert re.findall('^on:.*$', workflow, re.M) == ['on: workflow_dispatch']
    package, deploy = workflow.split('\n  deploy:\n')
    assert re.findall('^ +if:.*$', workflow, re.M) == ["    if: github.ref == 'refs/heads/main'"]
    assert "\n  package:\n    if: github.ref == 'refs/heads/main'\n" in package
    assert '          persist-credentials: false\n' in package
    assert re.search(r'^      - uses: actions/upload-pages-artifact@.+\n        with:\n          path: site$', package, re.M)
    assert '    needs: package\n' in deploy
    assert '    permissions:\n      pages: write\n      id-token: write\n' in deploy
    assert re.search(r'^        uses: actions/deploy-pages@', deploy, re.M)
