# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The clean-text guards: no text file of this tree (tracked, or new and not ignored), and no file name, holds
- a private path: a user's profile folder under a real name;
- a developer's identity, here a machine name (the copyright and the marks are held by "The Lux Acris
  authors");
- an internal citation: a note cited by its date or item number rather than said in place (a link with its
  date, a document's item, "(item 4)", someone's decision by its date);
- a relative link that does not resolve, or names a file in another case than the tree's: a Markdown link
  (inline, with a title, or a reference definition; its #anchor into a Markdown file too), an HTML href or src;
- an internal run ID as the shipped weights' version name.
Each line is read, and each file's text with its lines joined (comment markers and indentation dropped), so a
citation wrapped across lines is found too.
Every pattern here is generic (forms, not the text it finds); ALLOWED says where a match stays, and why."""
import bisect
import os
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Without git (a tree from the source zip) the guards walk the tree, leaving out what .gitignore leaves out.
_UNTRACKED_TOP = {'.git', '.venv', '.tools', 'node_modules', 'out', 'private'}
_UNTRACKED_ANY = {'.cache', '__pycache__', '.pytest_cache', 'build', 'dist'}

# --- the classes: name -> pattern

def _alternatives(parts):
    """One pattern of `parts`; a part starting (?i) is case-insensitive on its own."""
    return re.compile('|'.join(f'(?i:{p[4:]})' if p.startswith('(?i)') else f'(?:{p})' for p in parts))


# A profile folder's placeholder names in examples and tests: not anybody's.
_PLACEHOLDER = (r'(?:somebody|someone\d*|someuser|user(?:name)?|u|x|me|you|john smith|johnsm~1|a, b|public|default'
                r'|<[^>]*>|%[^%]*%|\{[^}]*\}|\$\w+|\.\.\.)(?![\w.~-])')
PRIVATE_PATHS = _alternatives([
    rf'(?i)\b[a-z]:[\\/]{{1,2}}users[\\/]{{1,2}}(?!{_PLACEHOLDER})[\w.~-]',      # C:\Users\<a real name>\
    rf'(?i)(?<![\w.])/[a-z]/users/(?!{_PLACEHOLDER})[\w.~-]',                    # the same, as MSYS2 writes it
])
IDENTITY = _alternatives([
    r'\bDESKTOP-[A-Z0-9]{7}\b',                     # a Windows machine name
])
CITATIONS = _alternatives([
    r'\]\([^)\s]*\),? \(?20\d\d-\d\d-\d\d',                    # a link cited with its date
    r'(?i)\b[\w-]+\.md,? items? \d', r'(?i)\((?:[^()]*\W)?items? \d+[a-z]?\)',      # "(item 17)"
    r"(?i)\bthe user(?:'s(?: [\w-]+){0,3})?,? \(?20\d\d-\d\d",     # a decision cited by who and when
])
WEIGHTS_RUN = re.compile(r'(?:double|restore)-[a-z]+-\d{4}-\d{2}-\d{2}')
CLASSES = {'private path': PRIVATE_PATHS, 'identity': IDENTITY, 'internal citation': CITATIONS}

# --- where a match stays: (class, path test, line test, why)

ALLOWED = [
    *((what, lambda path: path == 'tests/test_clean_text.py', lambda line: True, 'this guard') for what in CLASSES),
    ('private path', lambda path: path == 'tests/test_signin.py', lambda line: '\u0418\u0432\u0430\u043d' in line,
     'a made-up name in Cyrillic, for a profile path that is not ASCII'),
]


def _allowed(what, path, line):
    return any(kind == what and in_path(path) and on_line(line) for kind, in_path, on_line, _ in ALLOWED)


def _is_repository(gitdir):
    """git's test for a repository folder (setup.c, is_git_directory): a HEAD naming a ref or an object, and
    objects/ and refs/ in its common folder (the one its `commondir` names: a linked worktree's)."""
    try:
        head = Path(gitdir, 'HEAD').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return False
    if not (head.startswith('ref:') and head[4:].lstrip().startswith('refs/') or re.match(r'[0-9a-fA-F]{40}', head)):
        return False
    common = Path(gitdir)
    try:
        common = common / Path(gitdir, 'commondir').read_text(encoding='utf-8').rstrip('\r\n')
    except OSError:
        pass
    return os.path.isdir(common / 'objects') and os.path.isdir(common / 'refs')


def _holds_a_checkout(folder):
    """Whether git leaves `folder` out as a checkout of its own (dir.c, is_nonbare_repository_dir): its `.git` is a
    repository, or a file whose `gitdir:` names one; a `.git` file that cannot be read counts too."""
    dot_git = os.path.join(folder, '.git')
    if os.path.isdir(dot_git):
        return _is_repository(dot_git)
    if not os.path.isfile(dot_git):
        return False
    try:
        with open(dot_git, 'rb') as f:
            text = f.read().decode('utf-8', 'replace')
    except OSError:
        return True
    target = text[len('gitdir: '):].rstrip('\r\n') if text.startswith('gitdir: ') else ''
    return bool(target) and _is_repository(os.path.join(folder, target))


def _tree_names(root=ROOT):
    """Every file under `root` that .gitignore does not leave out, as git would name it. Like git, it lists no
    `.git` (in any case, as git on Windows) and does not go into a folder holding a repository or worktree of its
    own. Unlike git, which reads its index, it does not go into such a folder that also holds tracked files (a
    repository made inside a tracked folder); the release's source tree has no index and no nested `.git`."""
    for top, dirs, files in os.walk(root):
        here = Path(top)
        dirs[:] = [d for d in dirs if d not in _UNTRACKED_ANY and os.path.normcase(d) != '.git'
                   and not d.endswith('.egg-info')
                   and not (here == root and d in _UNTRACKED_TOP) and not _holds_a_checkout(here / d)]
        yield from ((here / f).relative_to(root).as_posix() for f in files
                    if not f.endswith('.log') and os.path.normcase(f) != '.git'
                    and not (here == root and f in _UNTRACKED_TOP))


HAS_GIT = shutil.which('git') is not None and (ROOT / '.git').exists()


def _git_names(root=ROOT, checkout_excludes=True):
    """Every tracked file and every new one git does not ignore. `checkout_excludes`: also what this checkout
    alone leaves out (.git/info/exclude, the user's core.excludesFile); without, the repository's .gitignore
    files only, the rules _tree_names follows."""
    rules = '--exclude-standard' if checkout_excludes else '--exclude-per-directory=.gitignore'
    names = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others', rules],
                           capture_output=True, check=True).stdout.decode('utf-8').split('\0')
    return {name for name in names if name and (root / name).is_file()}


def text_files():
    """(path, text) of every tracked file and every new one git does not ignore (a NUL in the first 8 KiB: binary,
    its text empty: only its name is read)."""
    for name in sorted(_git_names() if HAS_GIT else set(_tree_names())):
        data = (ROOT / name).read_bytes()
        yield name, '' if b'\0' in data[:8192] else data.decode('utf-8', 'replace')


@pytest.fixture(scope='module')
def files():
    return list(text_files())


@pytest.mark.skipif(not HAS_GIT, reason='compares with git')
def test_the_tree_walk_finds_the_files_git_lists():
    """Under the repository's .gitignore files: a folder only this checkout leaves out (another tool's worktrees
    under .git/info/exclude) is the walk's to skip as git does, not a difference."""
    assert set(_tree_names()) == _git_names(checkout_excludes=False)


@pytest.fixture
def own_git(monkeypatch):
    """git here takes no repository from the environment (GIT_DIR and the like, set when the tests run from a
    git hook) and reads no user or system configuration (templates, hooks, excludes)."""
    for name in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_OBJECT_DIRECTORY',
                 'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE', 'GIT_CEILING_DIRECTORIES'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')


def _git(*args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                   capture_output=True, check=True)


@pytest.mark.skipif(shutil.which('git') is None, reason='compares with git')
@pytest.mark.parametrize('nested', ['worktree', 'separate git folder', 'repository', 'stale worktree', 'empty .git',
                                    'bad HEAD'])
def test_the_tree_walk_leaves_out_a_nested_checkout_as_git_does(nested, tmp_path, own_git):
    """A checkout inside the tree, excluded by this checkout alone, whose `.git` is a file naming a repository
    elsewhere (a linked worktree's, or one made with a separate git folder) or a repository folder: git lists
    none of its files, nor does the walk; the files around it are listed by both. A `.git` that holds no
    repository (a worktree's file left naming nothing, an empty folder, one whose HEAD names nothing) makes no checkout:
    both list the folder's files, and nothing in or of the `.git`."""
    tree = tmp_path / 'tree'
    _git('init', '-q', str(tree))
    (tree / 'kept.txt').write_text('kept\n', encoding='utf-8')
    inner = tree / 'local' / 'worktrees' / 'one'
    if nested == 'worktree':
        _git('init', '-q', str(tmp_path / 'main'))
        _git('-C', str(tmp_path / 'main'), 'commit', '-q', '--allow-empty', '-m', 'start')
        _git('-C', str(tmp_path / 'main'), 'worktree', 'add', '-q', str(inner))
    elif nested == 'separate git folder':
        _git('init', '-q', '--separate-git-dir', str(tmp_path / 'one.git'), str(inner))
    elif nested == 'repository':
        _git('init', '-q', str(inner))
    else:
        inner.mkdir(parents=True)
        if nested == 'stale worktree':
            (inner / '.git').write_text(f'gitdir: {tmp_path / "gone" / "worktrees" / "one"}\n', encoding='utf-8')
        else:
            (inner / '.git').mkdir()
            if nested == 'bad HEAD':
                (inner / '.git' / 'objects').mkdir()
                (inner / '.git' / 'refs').mkdir()
                (inner / '.git' / 'HEAD').write_text('one\n', encoding='utf-8')
    assert (inner / '.git').is_file() == (nested in ('worktree', 'separate git folder', 'stale worktree'))
    (inner / 'src').mkdir()
    (inner / 'src' / 'code.py').write_text('x = 1\n', encoding='utf-8')
    (tree / 'local' / 'notes.txt').write_text('notes\n', encoding='utf-8')
    (tree / '.git' / 'info').mkdir(exist_ok=True)
    (tree / '.git' / 'info' / 'exclude').write_text('/local/\n', encoding='utf-8')
    inside = {'local/worktrees/one/src/code.py'} if nested in ('stale worktree', 'empty .git', 'bad HEAD') else set()
    assert set(_tree_names(tree)) == _git_names(tree, checkout_excludes=False) == {'kept.txt', 'local/notes.txt'} | inside
    assert _git_names(tree) == {'kept.txt'}


# A line's lead that joining drops: indentation and a comment marker (#, //, /*, *, --, ;, rem, >, a list's "- ")
_LEAD = re.compile(r'^[ \t]*(?:(?:#+|//+|/\*+|\*+|--|;+|rem\b|>+|-(?= ))[ \t]*)?', re.I)


def joined(text):
    """(text, starts): the lines joined by one space each, their leads dropped, and where each line starts."""
    parts, starts, at = [], [], 0
    for line in text.splitlines():
        part = _LEAD.sub('', line, count=1).rstrip()
        starts.append(at)
        parts.append(part)
        at += len(part) + 1
    return ' '.join(parts), starts


def line_hits(name, text, what, pattern):
    """[(line number, text)] of each match in a file: its path is line 0; a match on one line gives that line,
    one wrapped across lines the joined text around it (from the line it starts on)."""
    found = []
    lines = [name, *text.splitlines()]
    for number, line in enumerate(lines):
        if pattern.search(line) and not _allowed(what, name, line):
            found.append((number, line.strip()))
    seen = {number for number, _ in found}
    flat, starts = joined(text)
    for m in pattern.finditer(flat):
        first, last = bisect.bisect_right(starts, m.start()), bisect.bisect_right(starts, m.end() - 1)
        context = flat[max(0, m.start() - 40):m.end() + 40]
        if first != last and first not in seen and not _allowed(what, name, context):
            found.append((first, context))
    return found


def private_text(line):
    """The classes of `line` that are not allowed in any file (for a single text, such as a file name)."""
    return [what for what, pattern in CLASSES.items() if pattern.search(line) and not _allowed(what, 'x.md', line)]


@pytest.mark.parametrize('what', CLASSES)
def test_no_private_text(files, what):
    found = [f'{name}:{number}: {line[:160]}' for name, text in files
             for number, line in line_hits(name, text, what, CLASSES[what])]
    assert not found, '\n'.join([f'{len(found)} lines with {what} (tests/test_clean_text.py):', *found[:100]])


def heading_anchors(text):
    """The anchors of a Markdown text's headings as GitHub makes them (lower case, punctuation but - and _ dropped,
    spaces to -, a repeat numbered -1, -2 ...), and its <a name|id> anchors; code blocks are skipped."""
    text = re.sub(r'^```.*?^```', '', text, flags=re.M | re.S)
    seen, anchors = {}, set(re.findall(r'<a (?:name|id)="([^"]+)"', text))
    for m in re.finditer(r'^#{1,6}\s+(.+?)\s*#*\s*$', text, re.M):
        title = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', re.sub(r'<[^>]+>', '', m.group(1)))
        slug = re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
        anchors.add(f'{slug}-{seen[slug]}' if slug in seen else slug)
        seen[slug] = seen.get(slug, 0) + 1
    return anchors


def in_tree(path, names):
    """Whether `path` is a file of the tree or a folder holding one, spelled as the tree spells it (Windows finds
    a file in any case; a published link must match)."""
    try:
        rel = Path(os.path.normpath(path)).relative_to(ROOT).as_posix()
    except ValueError:
        return False
    return rel in names or any(name.startswith(rel.rstrip('/') + '/') for name in names) or rel == '.'


# A Markdown link: inline, with an optional <...> target and "title"; a reference definition at a line's start
MD_LINK = re.compile(r'''\]\(<?([^)\s#>]*)(?:#([^)\s>]*))?>?(?:\s+(?:"[^"]*"|'[^']*'|\([^)]*\)))?\)''')
MD_REFERENCE = re.compile(r'^\s{0,3}\[[^\]]+\]:\s*<?([^\s#>]*)(?:#([^\s>]*))?>?(?:\s|$)')


def markdown_links(line):
    """(target, anchor) of each link in a Markdown line."""
    return MD_LINK.findall(line) + MD_REFERENCE.findall(line)


def test_the_markdown_link_reader():
    assert ('docs/a.md', '') in markdown_links('see [a](docs/a.md "the title")')
    assert ('b.md', 'x') in markdown_links('[b](<b.md#x>)')
    assert markdown_links('[ref]: docs/guide.md#start "Guide"') == [('docs/guide.md', 'start')]
    names = {'docs/Guide.md', 'docs/plugins/deband.md'}
    assert in_tree(ROOT / 'docs/Guide.md', names) and in_tree(ROOT / 'docs/plugins', names)
    assert not in_tree(ROOT / 'docs/guide.md', names) and not in_tree(ROOT.parent / 'x.md', names)


def test_every_relative_markdown_link_resolves(files):
    """Each relative link of a Markdown file (inline, with a title too, or a reference definition) names a file or
    folder of the tree, spelled as the tree spells it, and its #anchor, into a Markdown file (the same one too), one
    of that file's headings."""
    texts = dict(files)
    broken = []
    for name, text in files:
        if not name.endswith('.md'):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for target, anchor in markdown_links(line):
                if re.match(r'[a-z][a-z0-9+.-]*:', target) or not (target or anchor):
                    continue
                path = (ROOT / name).parent / target if target else ROOT / name
                if not path.exists() or not in_tree(path, texts):
                    broken.append(f'{name}:{n}: {target}')
                elif anchor and path.suffix == '.md':
                    other = path.resolve().relative_to(ROOT.resolve()).as_posix()
                    if anchor not in heading_anchors(texts.get(other) or path.read_text(encoding='utf-8')):
                        broken.append(f'{name}:{n}: {target}#{anchor}')
    assert not broken, '\n'.join(broken)


# A page served from a root: its root-relative links by the server's routes (the tests' server,
# tests/headless_browser.py; the website, published at its address's root)
HTML_ROUTES = {'tests/data/browser/': {'/ext/': 'edge-extension/', '/': 'tests/data/browser/'},
               'site/': {'/': 'site/'}}


def test_every_relative_html_link_resolves(files):
    """Each href and src of an HTML file that is not a URL, a data: URI or an anchor names a file of the tree,
    spelled as the tree spells it."""
    texts = dict(files)
    attribute = re.compile(r'''\b(?:href|src)\s*=\s*["']([^"'#?]+)[^"']*["']''')
    broken = []
    for name, text in files:
        if not name.endswith(('.html', '.htm')):
            continue
        routes = next((r for folder, r in HTML_ROUTES.items() if name.startswith(folder)), {})
        for n, line in enumerate(text.splitlines(), 1):
            for target in attribute.findall(line):
                if re.match(r'[a-z][a-z0-9+.-]*:|//|\$\{|\{\{', target):
                    continue
                if target.startswith('/'):
                    prefix = max((p for p in routes if target.startswith(p)), key=len, default=None)
                    path = ROOT / (routes[prefix] + target[len(prefix):]) if prefix else None
                else:
                    path = (ROOT / name).parent / target
                if path is None or not path.exists() or not in_tree(path, texts):
                    broken.append(f'{name}:{n}: {target}')
    assert not broken, '\n'.join(broken)


def test_heading_anchors_are_githubs():
    assert heading_anchors('# Old switch names\n## A, b & `c`\n## A, b & `c`\n```\n# not a heading\n```\n') == {
        'old-switch-names', 'a-b--c', 'a-b--c-1'}
    assert 'the-locks' in heading_anchors('### The locks\n')


# --- the shipped weights' version names


def test_the_shipped_weights_carry_a_version_name_not_a_run_id():
    """"run" of each shipped weights file: the plugin, the model and the date it was exported."""
    for path in (*sorted((ROOT / 'luxacris/doubler/weights').glob('*.json')),
                 *sorted((ROOT / 'luxacris/rca/weights').glob('*.json'))):
        run = json.loads(path.read_text(encoding='utf-8'))['run']
        assert WEIGHTS_RUN.fullmatch(run), (path.name, run)


# --- the guards see what they are for


@pytest.mark.parametrize('what, line', [
    ('private path', r'read from C:\Users\Jane\Videos\a.mkv'),
    ('private path', 'cd /c/Users/jane/src'),
    ('identity', 'measured on DESKTOP-AB12CD3'),
    ('internal citation', '([the record](../record.md), 2026-10-09)'),
    ('internal citation', 'see [notes](notes.md) (2026-10-09)'),
    ('internal citation', 'see the design.md item 2'),
    ('internal citation', 'turned off at the end (item 17)'),
    ('internal citation', 'as asked (see list, item 4b)'),
    ('internal citation', 'opt-in only (the user, 2020-01-02)'),
    ('internal citation', "on by default (the user's own pick, 2020-01-03)"),
    ('internal citation', 'The user (2020-01-04): the default is B'),
])
def test_the_guards_see_each_form(what, line):
    assert CLASSES[what].search(line) and not _allowed(what, 'docs/x.md', line), line


@pytest.mark.parametrize('line', [
    'Copyright 2026 The Lux Acris authors', r'C:\Users\Somebody\AppData\Local\LuxAcris\locks',
    r'C:\Users\someone\Updates\state.json', r'C:\Users\JOHNSM~1\AppData', 'C:/Users/x/AppData/Local',
    '%LOCALAPPDATA%\\LuxAcris\\locks', r'C:\Users\<you>\Videos', 'docs/dev/testing.md#the-locks',
    'docs/plugins/double.md', '.cache/test-media.json', 'a lockup of the brand', 'tests/test_licence.py',
    'the copy the user asked for', "the user's own Deno on PATH", 'the default since 2026-10-15',
    'a menu item 3 rows down', 'the items 2 and 3 of the list', 'Set it before a release',
    '[the guide](guide.md), the 2026 part', 'version 1.0.0 (2026-10-21)',
])
def test_the_guards_leave_the_rest(line):
    assert not private_text(line), line


def test_a_citation_wrapped_across_lines_is_found():
    text = ('x = 1\n'
            '# chosen so (the user,\n'
            '# 2020-01-05): the default\n'
            'y = 2\n'
            '"""The tests run on the hidden desktop (see\n'
            '    item 17) only."""\n'
            '- a list item of [the notes](notes.md),\n'
            '  2026-10-01\n')
    hits = line_hits('docs/x.py', text, 'internal citation', CITATIONS)
    assert [number for number, _ in hits] == [2, 5, 7], hits
    assert not line_hits('docs/x.md', 'the default of the\n2026 part\n', 'internal citation', CITATIONS)


def test_a_binary_file_is_read_by_its_name(tmp_path):
    """A binary file's text is empty, so its name is read alone (line 0)."""
    assert line_hits('docs/notes (item 4).png', '', 'internal citation', CITATIONS) == [
        (0, 'docs/notes (item 4).png')]
