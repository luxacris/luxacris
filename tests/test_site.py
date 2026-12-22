# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The static site: every page's links, identity, search metadata and pictures, entirely offline."""
import datetime
from fnmatch import fnmatch
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import tomllib
from urllib.parse import urldefrag, urlsplit
from xml.etree import ElementTree

import pytest
from PySide6.QtGui import QImageReader

from luxacris import firefox_release

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / 'site'
HOME = 'https://luxacris.com/'
REPO = 'https://github.com/luxacris/luxacris'
RELEASE = REPO + '/releases/latest'
FILES = REPO + '/releases/download/'
BLOB = REPO + '/blob/main/'
RAW = 'https://raw.githubusercontent.com/luxacris/luxacris/main/'
API = 'https://api.github.com/repos/luxacris/luxacris/releases/latest'
NOT_FOUND = '404.html'
# The guides, as the front page and the Guides menu list them: a new one goes here, on the front page, in every
# page's Guides menu, in the sitemap and llms.txt.
GUIDES = ['hdr.html', 'banding.html', 'upscaling.html', 'artifacts.html', 'judder.html', 'youtube.html',
          'older-gpu.html', 'sound.html', 'shader-pack.html']
INSTALL = 'install.html'
INDEXED = ['index.html', INSTALL, *GUIDES]
PAGES = [*INDEXED, NOT_FOUND]
# Outside addresses a page may link to, besides the project's own: each one added on purpose.
OUTSIDE = {'https://mango.blender.org/', 'https://creativecommons.org/licenses/by/3.0/'}
FILM_CREDIT = 'Tears of Steel (CC) Blender Foundation'
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}


def release_files():
    """(version, {kind: address}) of the files the site hands out: those of the newest version whose CHANGELOG entry
    is dated, as a release's is. The Firefox add-on is the release's own where the front page says so (it is recorded
    only once it is out), else the newest one recorded."""
    from scripts.build_release import asset_names
    log = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    version = re.search(r'^## (\d+\.\d+\.\d+) \(\d{4}-\d\d-\d\d\)$', log, re.M)[1]
    number = lambda text: tuple(map(int, text.split('.')))
    signed = [entry['version'] for entry in json.loads((ROOT / 'installer/firefox-releases.json').read_bytes())]
    own = firefox_release.download(version) in (SITE / 'index.html').read_text(encoding='utf-8')
    add_on = version if own else max((v for v in signed if number(v) <= number(version)), key=number)
    names = asset_names(version)
    return version, {**{kind: f'{FILES}v{version}/{names[kind]}' for kind in ('installer', 'extension', 'shader_pack')},
                     'firefox': firefox_release.download(add_on)}


def checksums(files):
    return {files[kind] + '.sha256' for kind in ('installer', 'shader_pack')}


def address(name):
    return HOME if name == 'index.html' else HOME + name


class Page(HTMLParser):
    """A page's elements in order, and each piece of text with the elements it sits in."""

    def __init__(self, name):
        super().__init__()
        self.name = name
        self.tags, self.within, self.text, self.open = [], [], [], []
        self.feed((SITE / name).read_text(encoding='utf-8'))
        self.close()

    def handle_starttag(self, tag, attrs):
        self.handle_startendtag(tag, attrs)
        if tag not in VOID:
            self.open.append(self.tags[-1])

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self.within.append(tuple(self.open))

    def handle_endtag(self, tag):
        for i in range(len(self.open) - 1, -1, -1):
            if self.open[i][0] == tag:
                del self.open[i:]
                break

    def handle_data(self, data):
        if data.strip():
            self.text.append((tuple(self.open), ' '.join(data.split())))

    def attrs(self, element):
        return [attrs for tag, attrs in self.tags if tag == element]

    @staticmethod
    def inside(opened, element, match):
        return any(tag == element and match.items() <= attrs.items() for tag, attrs in opened)

    def content(self, element, **match):
        """The text inside every element of this tag (whose attributes include `match`), joined."""
        return ' '.join(text for opened, text in self.text if self.inside(opened, element, match)).strip()

    def elements(self, tag, element, **match):
        """Every element of `tag` inside an element of this tag (whose attributes include `match`)."""
        return [found for found, opened in zip(self.tags, self.within)
                if found[0] == tag and self.inside(opened, element, match)]

    def links(self, element, **match):
        """The address of every link inside every element of this tag (whose attributes include `match`)."""
        return [attrs['href'] for _, attrs in self.elements('a', element, **match)]

    def texts(self, element):
        """The pieces of text inside this one element, each with the elements it sits in."""
        return [(opened, text) for opened, text in self.text if any(e is element for e in opened)]

    def visible(self):
        return ' '.join(text for opened, text in self.text if not any(tag == 'head' for tag, _ in opened))

    def meta(self):
        return {tag.get('property', tag.get('name')): tag.get('content') for tag in self.attrs('meta')}

    def link(self, rel):
        return [a['href'] for a in self.attrs('link') if a.get('rel') == rel]

    def data(self):
        return [json.loads(self.content('script'))] if self.attrs('script') else []


@pytest.fixture(scope='module')
def pages():
    return {name: Page(name) for name in PAGES}


@pytest.fixture(scope='module')
def page(pages):
    return pages['index.html']


def local_target(page, ref):
    """(file, fragment) a link on the page leads to within the site, or None for another site's address."""
    parts = urlsplit(ref)
    if parts.scheme or parts.netloc:
        return None
    path = parts.path
    assert path.startswith('/') == (page.name == NOT_FOUND), (page.name, ref)   # 404 answers at any depth
    path = path.lstrip('/').removeprefix('./')
    return path or (page.name if ref.startswith('#') else 'index.html'), parts.fragment


def test_site_and_app_identify_the_same_player_and_download(page):
    meta, links = page.meta(), {a['rel']: a['href'] for a in page.attrs('link')}
    assert page.attrs('script') == [{'type': 'application/ld+json'}]
    site, = page.data()
    assert site['@context'] == 'https://schema.org'
    app = site['mainEntity']
    assert site['@type'] == 'WebSite' and app['@type'] == 'SoftwareApplication'
    assert site['name'] == app['name'] == meta['og:site_name'] == 'Lux Acris'
    assert site['url'] == app['url'] == meta['og:url'] == links['canonical'] == HOME
    assert page.content('title') == meta['og:title'] == 'Lux Acris – Free video player for Windows 10 and 11'
    assert app['applicationCategory'] == 'MultimediaApplication'
    assert links['alternate'] == REPO + '/releases.atom'
    assert 'video player' in page.content('h1') and 'Windows' in page.content('h1')
    description = meta['description']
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
    version, files = release_files()
    download, = [a['href'] for a in page.attrs('a') if a.get('class') == 'download']
    assert download == app['downloadUrl'] == app['offers']['url'] == files['installer']
    assert app['softwareVersion'] == version
    shots = [a['href'] for a in page.attrs('a') if a.get('class') == 'shot']
    assert app['screenshot'] == [HOME + shot for shot in shots] == [HOME + 'player.jpg', HOME + 'picture.jpg']


def test_the_site_is_its_pages_and_the_front_page_lists_every_problem_page(page):
    assert sorted(path.name for path in SITE.glob('*.html')) == sorted(PAGES)
    assert page.links('ul', **{'class': 'cards'}) == GUIDES


def test_every_page_carries_the_guides_menu_with_its_own_page_marked(pages):
    """The header's Guides menu: the front page's guides first, then each guide by its breadcrumb's name."""
    names = ['All guides', *(pages[name].content('span', **{'aria-current': 'page'}) for name in GUIDES)]
    targets = [('index.html', 'guides'), *((name, '') for name in GUIDES)]
    for page in pages.values():
        menu = {'class': 'guides'}
        assert [attrs for _, attrs in page.elements('details', 'nav', **{'aria-label': 'Main'})] == [menu], page.name
        assert page.attrs('details') == [menu] and page.content('summary') == 'Guides', page.name
        entries = page.elements('a', 'details', **menu)
        assert [local_target(page, attrs['href']) for _, attrs in entries] == targets, page.name
        assert [' '.join(text for _, text in page.texts(entry)) for entry in entries] == names, page.name
        marked = [local_target(page, attrs['href'])[0] for _, attrs in entries if attrs.get('aria-current') == 'page']
        assert marked == ([page.name] if page.name in GUIDES else []), page.name
        # The section's old name, replaced by Guides everywhere
        assert 'what it helps with' not in (SITE / page.name).read_text(encoding='utf-8').casefold(), page.name


def test_every_page_leads_to_the_install_page_with_the_page_itself_marked(pages):
    for page in pages.values():
        entries = [attrs for _, attrs in page.elements('a', 'nav', **{'aria-label': 'Main'})
                   if local_target(page, attrs['href']) == (INSTALL, '')]
        assert [entry.get('aria-current') for entry in entries] == ['page' if page.name == INSTALL else None], page.name


def test_every_download_is_a_file_of_the_newest_release(pages):
    """Pages, text index and README hand out one version's files, and say that version and the size beside them. A
    release moves them all; that the files are there: scripts/check_site_downloads.py, as the site is published."""
    version, files = release_files()
    texts = {name: (SITE / name).read_text(encoding='utf-8') for name in [*PAGES, 'llms.txt']}
    texts['README.md'] = (ROOT / 'README.md').read_text(encoding='utf-8')
    found = {name: set(re.findall(re.escape(FILES) + r'[^"\s)]+', text)) for name, text in texts.items()}
    assert set.union(*found.values()) == {*files.values(), *checksums(files)}
    assert found['index.html'] == found['llms.txt'] == set(files.values())
    assert found['README.md'] == {files['installer']}
    for name in [INSTALL, *GUIDES]:
        button, = [a['href'] for a in pages[name].attrs('a') if a.get('class') == 'download']
        assert button == files['shader_pack' if name == 'shader-pack.html' else 'installer'], name
    size = pages['index.html'].data()[0]['mainEntity']['fileSize']
    for name in ('index.html', INSTALL):
        assert f'Version {version} · about {size} · ' in pages[name].content('small'), name
    setups = {name for text in texts.values() for name in re.findall(r'LuxAcris-Setup-\d[\w.]*-x64\.exe', text)}
    assert setups == {files['installer'].rpartition('/')[2]}
    assert f'Download Setup {version}]' in texts['README.md']


def test_a_download_is_the_file_its_words_promise(pages):
    """Every link to a release's file, on the pages, in the text index and in README; a version in the words too."""
    _, files = release_files()
    links = [(page.name, link[1]['href'], ' '.join(text for _, text in page.texts(link)))
             for page in pages.values() for link in page.tags if link[0] == 'a']
    for name in ('site/llms.txt', 'README.md'):
        text = (ROOT / name).read_text(encoding='utf-8')
        links += [(name, ref, words) for words, ref in re.findall(r'\[([^][]+)\]\(([^)]+)\)', text)]
    links = [link for link in links if link[1].startswith(FILES)]
    assert len(links) > 20
    for name, ref, words in links:
        kind = next((kind for word, kind in (('Firefox', 'firefox'), ('Edge', 'extension'), ('hader', 'shader_pack'))
                     if word in words), 'shader_pack' if name == 'shader-pack.html' else 'installer')
        assert ref == files[kind] + ('.sha256' if 'checksum' in words else ''), (name, words)
        assert all(f'/v{number}/' in ref for number in re.findall(r'\d+\.\d+\.\d+', words)), (name, words)


def test_a_link_s_sign_says_where_it_leads(pages):
    """The arrow down: a file; the arrow out: another site; the chevron: a page of this one."""
    kinds = {'file': lambda page, ref: ref.startswith(FILES), 'on': local_target,
             'out': lambda page, ref: urlsplit(ref).scheme and not ref.startswith(FILES)}
    signed = [(page, a['class'], a['href']) for page in pages.values() for a in page.attrs('a') if a.get('class') in kinds]
    assert {sign for _, sign, _ in signed} == set(kinds)
    for page, sign, ref in signed:
        assert kinds[sign](page, ref), (page.name, sign, ref)


def test_every_tile_on_the_front_page_is_one_link_led_by_its_title_with_no_words_repeated(page):
    tiles = page.elements('a', 'ul', **{'class': 'cards'})
    assert len(page.elements('li', 'ul', **{'class': 'cards'})) == len(tiles) == len(GUIDES)
    assert all(page.inside(opened, 'a', {}) for opened, _ in page.text if page.inside(opened, 'ul', {'class': 'cards'}))
    pieces = [page.texts(tile) for tile in tiles]
    assert all(page.inside(texts[0][0], 'strong', {}) for texts in pieces), 'a tile its title does not lead'
    # Words every tile says are a cue in words: the title's sign says it
    assert not set.intersection(*({text for _, text in texts} for texts in pieces))


def stylesheet():
    """The site's stylesheet without its comments, and its rules as (selectors, declarations), those in @media too."""
    css = re.sub(r'/\*.*?\*/', '', (SITE / 'style.css').read_text(encoding='utf-8'), flags=re.S)
    return css, [([s.strip() for s in selectors.split(',')], body)
                 for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css)]


def test_one_chevron_signs_a_page_of_the_site_and_every_tile_s_title_carries_it():
    """One rule draws the chevron (the Guides menu turns it down), a tile's title among its users; it moves on hover
    only where motion is welcome. The stylesheet's rules, not the pixels."""
    css, rules = stylesheet()
    drawn = [selectors for selectors, body in rules if 'border-width: 0 2px 2px 0' in body]
    assert len(drawn) == 1 and {'.cards strong::after', '.on::after'} <= set(drawn[0]), drawn
    calm, = re.findall(r'@media \(prefers-reduced-motion: no-preference\) \{(.*?)\n\}', css, re.S)
    moves = re.compile(r'\btranslate\s*:')
    assert moves.search(calm) and not moves.search(css.replace(calm, ''))


def test_the_guides_list_opens_under_its_own_word():
    """Over the page, the list is placed against the menu itself, not the header's links, and from its left edge:
    it opens under the word Guides wherever the header puts the word. The stylesheet's rules, not the pixels."""
    _, rules = stylesheet()
    side = {edge: re.compile(rf'(?<![\w-]){edge}\s*:') for edge in ('left', 'right')}
    assert any(re.search(r'\bposition:\s*relative', body) for selectors, body in rules if selectors == ['.guides'])
    over, = [body for selectors, body in rules if selectors == ['.guides ul'] and 'position: absolute' in body]
    assert side['left'].search(over) and not side['right'].search(over)


def test_every_page_has_one_h1_and_a_title_and_description_of_its_own(pages):
    titles, descriptions = [], []
    for page in pages.values():
        assert page.attrs('html')[0]['lang'] == 'en', page.name
        assert page.meta()['viewport'] == 'width=device-width, initial-scale=1', page.name
        assert len(page.attrs('h1')) == 1 and page.content('h1'), page.name
        titles.append(page.content('title'))
        descriptions.append(page.meta().get('description') or '')
        assert titles[-1] and descriptions[-1], page.name
    assert len(set(titles)) == len(titles) and len(set(descriptions)) == len(descriptions)


def test_every_indexed_page_names_its_address_for_search_and_sharing(pages):
    for name in INDEXED:
        page, meta = pages[name], pages[name].meta()
        assert page.link('canonical') == [address(name)] and meta['og:url'] == address(name), name
        assert meta['og:title'] == page.content('title') and meta['og:description'] in meta['description'], name
        assert meta['og:site_name'] == 'Lux Acris' and meta['og:image'] == HOME + 'preview.jpg', name
        assert meta['og:image:alt'] and meta['twitter:card'] == 'summary_large_image', name
    assert pages[NOT_FOUND].link('canonical') == [] and 'og:url' not in pages[NOT_FOUND].meta()


def test_every_page_below_the_front_has_its_breadcrumb_trail_in_the_page_and_its_data(pages):
    for name in [INSTALL, *GUIDES]:
        page = pages[name]
        trail, = page.data()
        assert trail['@context'] == 'https://schema.org' and trail['@type'] == 'BreadcrumbList', name
        here = page.content('span', **{'aria-current': 'page'})
        assert trail['itemListElement'] == [
            {'@type': 'ListItem', 'position': 1, 'name': 'Home', 'item': HOME},
            {'@type': 'ListItem', 'position': 2, 'name': here, 'item': address(name)}], name
        crumbs = {'aria-label': 'Breadcrumb'}
        assert page.content('nav', **crumbs) == f'Home › {here}', name
        assert [local_target(page, ref) for ref in page.links('nav', **crumbs)] == [('index.html', '')], name


def test_every_page_is_in_the_sitemap_and_the_text_index(pages):
    ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
    urls = ElementTree.parse(SITE / 'sitemap.xml').findall('s:url', ns)
    locs = [url.findtext('s:loc', namespaces=ns) for url in urls]
    assert sorted(locs) == sorted(address(name) for name in INDEXED)
    tomorrow = datetime.datetime.now(datetime.timezone.utc).date() + datetime.timedelta(days=1)
    for url in urls:
        assert datetime.date.fromisoformat(url.findtext('s:lastmod', namespaces=ns)) <= tomorrow
    index = re.findall(r'\]\(([^)]+)\)', (SITE / 'llms.txt').read_text(encoding='utf-8'))
    assert {address(name) for name in INDEXED} <= set(index)
    assert address(NOT_FOUND) not in locs + index


def last_commit_day(rel):
    """The day of the last commit that changed a file, or None (not committed, or no git checkout)."""
    try:
        run = subprocess.run(['git', 'log', '-1', '--format=%cs', '--', rel], cwd=ROOT, capture_output=True,
                             text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except OSError:
        return None
    day = run.stdout.strip() if run.returncode == 0 else ''
    return datetime.date.fromisoformat(day) if day else None


def test_a_page_s_sitemap_date_is_not_older_than_its_last_change():
    """Bing and Google trust a lastmod that is right: a page committed after its date fails until it is moved."""
    ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
    dates = {url.findtext('s:loc', namespaces=ns): url.findtext('s:lastmod', namespaces=ns)
             for url in ElementTree.parse(SITE / 'sitemap.xml').findall('s:url', ns)}
    changed = {name: last_commit_day(f'site/{name}') for name in INDEXED}
    if not any(changed.values()):
        pytest.skip('no git history of the site here')
    stale = [name for name, day in changed.items()
             if day and datetime.date.fromisoformat(dates[address(name)]) < day]
    assert stale == [], f'move these pages\' lastmod in site/sitemap.xml to their last change: {stale}'


def test_every_internal_link_and_anchor_resolves(pages):
    for page in pages.values():
        refs = [a['href'] for a in page.attrs('a')] + [a['href'] for a in page.attrs('link')]
        refs += [image['src'] for image in page.attrs('img')]
        for ref in refs:
            target = local_target(page, ref)
            if target is None:
                continue
            name, fragment = target
            assert '/' not in name and (SITE / name).is_file(), (page.name, ref)
            if fragment:
                assert any(attrs.get('id') == fragment for _, attrs in pages[name].tags), (page.name, ref)


def test_every_link_out_points_at_a_real_doc_or_a_known_address(pages):
    from test_clean_text import heading_anchors

    index = (SITE / 'llms.txt').read_text(encoding='utf-8')
    _, files = release_files()
    known = {REPO, RELEASE, API, *OUTSIDE, *files.values(), *checksums(files), *map(address, INDEXED)}
    links = [(page.name, a['href']) for page in pages.values() for a in page.attrs('a')]
    links += [('llms.txt', ref) for ref in re.findall(r'\]\(([^)]+)\)', index)]
    for where, link in links:
        if link.startswith((RAW, BLOB)):
            name, fragment = urldefrag(link.removeprefix(RAW).removeprefix(BLOB))
            path = ROOT / name
            assert path.is_file() and path.resolve().relative_to(ROOT).as_posix() == name, (where, link)
            if fragment:
                assert fragment in heading_anchors(path.read_text(encoding='utf-8')), (where, link)
        elif urlsplit(link).scheme:
            assert link in known, (where, link)


def test_the_front_page_and_text_index_point_to_the_install_and_user_guides(page):
    links = [a['href'] for a in page.attrs('a')]
    assert {REPO, BLOB + 'PRIVACY.md', BLOB + 'docs/user-guide.md', BLOB + 'docs/user-guide.md#picture-settings',
            BLOB + 'COMPATIBILITY.md', INSTALL + '#youtube', INSTALL + '#warning'} <= set(links)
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


def test_no_page_asks_another_site_for_anything(pages):
    """No account or telemetry holds for the site too: no analytics, web fonts, CDN or embedded player."""
    for page in pages.values():
        assert all(attrs == {'type': 'application/ld+json'} for attrs in page.attrs('script')), page.name
        assert not page.attrs('style') and not any('style' in attrs for _, attrs in page.tags), page.name
        fetched = [value for tag, attrs in page.tags for key, value in attrs.items()
                   if key in ('src', 'srcset', 'data', 'poster', 'background')
                   or (tag == 'link' and key == 'href' and attrs.get('rel') not in ('canonical', 'alternate'))]
        assert fetched and all(local_target(page, ref) for ref in fetched), (page.name, fetched)
    css = (SITE / 'style.css').read_text(encoding='utf-8')
    assert '@import' not in css
    assert all(not urlsplit(ref.strip('\'" ')).scheme and not ref.strip('\'" ').startswith('//')
               for ref in re.findall(r'url\(([^)]*)\)', css))


def test_every_picture_has_its_advertised_size_and_a_description(pages):
    for page in pages.values():
        for image in page.attrs('img'):
            name, _ = local_target(page, image['src'])
            size, shown = QImageReader(str(SITE / name)).size(), (int(image['width']), int(image['height']))
            assert size.isValid(), (page.name, name)
            if name.endswith('.svg'):           # drawn at any size: its shape is what the page reserves
                assert abs(size.width() / size.height() - shown[0] / shown[1]) < 0.01, (page.name, name)
            else:
                assert (size.width(), size.height()) == shown, (page.name, name)
            assert image['alt'].strip(), (page.name, name)
    meta = pages['index.html'].meta()
    size = QImageReader(str(SITE / 'preview.jpg')).size()
    assert (size.width(), size.height()) == (int(meta['og:image:width']), int(meta['og:image:height']))
    assert (SITE / 'preview.jpg').stat().st_size < 1_000_000


def test_film_frames_carry_their_credit_wherever_they_show(pages):
    """The pictures REUSE.toml credits to Tears of Steel show only beside its credit and licence (CC BY 3.0)."""
    with open(ROOT / 'REUSE.toml', 'rb') as file:
        notes = tomllib.load(file)['annotations']
    film = [path for note in notes if 'Tears of Steel' in str(note['SPDX-FileCopyrightText'])
            for path in ([note['path']] if isinstance(note['path'], str) else note['path']) if path.startswith('site/')]
    shown = 0
    for page in pages.values():
        frames = [image for image in page.attrs('img') if any(fnmatch('site/' + image['src'], p) for p in film)]
        shown += len(frames)
        if frames:
            assert FILM_CREDIT in page.visible(), page.name
            assert 'https://creativecommons.org/licenses/by/3.0/' in [a['href'] for a in page.attrs('a')], page.name
    assert shown


def test_every_page_shows_the_original_brand_art_once(pages):
    for page in pages.values():
        # The lockup carries the name. The search title and structured data are outside the visible page.
        assert 'lux acris' not in page.visible().casefold(), page.name
        brand = [image for image in page.attrs('img') if image['alt'] == 'Lux Acris']
        assert len(brand) == 1 and local_target(page, brand[0]['src'])[0] == 'breakout-lockup-dark.svg', page.name
        icons = [a for a in page.attrs('link') if a['rel'] == 'icon']
        files = sorted(local_target(page, a['href'])[0] for a in icons)
        assert files == ['breakout-16.png', 'breakout-256.png', 'breakout-32.png'], page.name
        for icon, name in zip(icons, (local_target(page, a['href'])[0] for a in icons)):
            size = QImageReader(str(SITE / name)).size()
            assert size.isValid() and icon['sizes'] == f'{size.width()}x{size.height()}', (page.name, name)
    for name in ['breakout-16.png', 'breakout-256.png', 'breakout-32.png', 'breakout-lockup-dark.svg']:
        art = ROOT / 'docs' / 'brand' / Path(name).suffix[1:] / name
        assert (SITE / name).read_bytes() == art.read_bytes(), name


def test_search_crawlers_can_read_every_page():
    rules = (SITE / 'robots.txt').read_text(encoding='utf-8').splitlines()
    assert [line.strip() for line in rules if line.strip()] == [
        'User-agent: *', 'Allow: /', 'Sitemap: ' + HOME + 'sitemap.xml'
    ]
    for name in INDEXED:
        for meta in Page(name).attrs('meta'):
            if meta.get('name', '').lower() in {'robots', 'googlebot', 'bingbot'}:
                assert not {'noindex', 'none'} & set(re.split(r'[,\s]+', meta['content'].lower())), name
    assert (SITE / 'llms.txt').is_file() and (SITE / 'preview.jpg').is_file()


def test_website_is_published_manually_from_main_only():
    workflow = (ROOT / '.github/workflows/pages.yml').read_text(encoding='utf-8')
    # A normal push must not publish the site. Package the static files alone.
    assert re.findall('^on:.*$', workflow, re.M) == ['on: workflow_dispatch']
    package, deploy = workflow.split('\n  deploy:\n')
    assert re.findall('^ +if:.*$', workflow, re.M) == ["    if: github.ref == 'refs/heads/main'"]
    assert "\n  package:\n    if: github.ref == 'refs/heads/main'\n" in package
    assert '          persist-credentials: false\n          sparse-checkout: |\n            site\n            scripts\n' in package
    upload = re.search(r'^      - uses: actions/upload-pages-artifact@.+\n        with:\n          path: site$', package, re.M)
    # A site that hands out a file that is not there is not packaged: the step before stops the run.
    check = package.index('\n        run: python3 scripts/check_site_downloads.py\n')
    assert check < upload.start() and 'continue-on-error' not in package
    assert '    needs: package\n' in deploy
    assert '    permissions:\n      pages: write\n      id-token: write\n' in deploy
    assert re.search(r'^        uses: actions/deploy-pages@', deploy, re.M)
