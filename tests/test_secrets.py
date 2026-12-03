# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The secrets guard: no text file of this tree (tracked, or new and not ignored), no file name and no line a
commit added holds
- a private key: a PEM or PGP block of one, or the base64 of an RSA or EC private key without its header (a PEM
  body is found by its first line, the DER head every such key starts with);
- the extension's private key: any base64 that holds the modulus of the key in edge-extension/manifest.json
  (whose private half is kept outside every repository; this guard never reads it), but for that public key;
- an access token of a well-known form (GitHub, AWS, Google, Slack, Stripe, OpenAI, Anthropic, npm, PyPI,
  GitLab, Hugging Face);
- a credential in a URL (a user name and password before the host);
- a high-entropy value assigned to a name ending in key, token, secret, password or credentials, quoted or not
  (an environment file, YAML, a shell's KEY=value);
- a key or certificate store by its file name (.pem, .pfx, .p12, .key, .ppk, .jks, .keystore, .snk, .p8; an
  SSH key; .env, .netrc).
The old extension key, whose public half was once in the tree, is the old-names guard's (tests/test_old_names.py).
ALLOWED says where a match stays, and why. `scan_history` runs the same patterns over every commit
(scripts/publication_guards.py --history): the secrets only, as this tree's other guards read the tree as it is
(the published history starts from one fresh first commit of a tree they passed)."""
import base64
import collections
import json
import math
import os
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which('git') is None or not (ROOT / '.git').exists(),
                                reason='the guard reads the file list from git')

_PRIVATE = 'PRIVATE' + ' KEY'                       # never written whole here
PATTERNS = {
    'a private key block': re.compile(rf'-----BEGIN (?:[A-Z0-9]+ )*{_PRIVATE}(?: BLOCK)?-----|\b{_PRIVATE}\b'),
    # the DER of an RSA private key (PKCS#8 and PKCS#1, 1024 to 8192 bits) and an EC one (P-256, P-384, P-521;
    # SEC1 and PKCS#8), as base64
    'a private key in base64': re.compile(
        r'MII[A-Za-z0-9+/]{3}(?:' + 'IBADANBgkqhkiG9w0BAQEFAAS' + '|IBAAK[BC])'
        r'|\b(?:MHcCAQEE|MIGkAgEBBD|MIHcAgEBBE)[A-Za-z0-9+/]{20}'
        r'|\bMI[A-Za-z0-9+/]{2}AgEA' r'MB[AM]GByqGSM49AgEG'),
    'an access token': re.compile(
        r'\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}'      # GitHub
        r'|(?:AKIA|ASIA)[0-9A-Z]{16}'                                       # AWS access key IDs
        r'|AIza[0-9A-Za-z_-]{35}'                                           # Google API keys
        r'|xox[abposr]-[0-9A-Za-z-]{10,}'                                   # Slack
        r'|[rs]k_live_[0-9A-Za-z]{20,}'                                     # Stripe
        r'|sk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}'                            # OpenAI, Anthropic
        r'|npm_[A-Za-z0-9]{36}|pypi-AgE[A-Za-z0-9_-]{50,}'                  # npm, PyPI
        r'|gl(?:pat|dt|rt|ptt|ft|imt|oas|soat|cbt|agent|ffct|rtr|wt)-[0-9A-Za-z_-]{20,}'   # GitLab
        r'|(?:hf_|api_org_)[A-Za-z]{34})'),                                  # Hugging Face (user, organisation)
    'a credential in a URL': re.compile(r'\b[a-z][a-z0-9+.-]*://[^\s/:@\'"<>]+:[^\s/@\'"<>]{3,}@[\w.-]+'),
}
# a value of 20 or more token characters assigned (=, :, =>) to a name ending in one of these words, quoted (code,
# JSON) or not (an environment file, YAML, a shell's KEY=value); unquoted, the value ends the word and is no dotted
# name (`scan_key = ctypes.windll.user32.VkKeyScanExW`)
_ASSIGNED = re.compile(r'''(?i)([\w.-]*(?:key|token|secret|passw(?:or)?d|pwd|credentials?))["']?\s*(?::|=>?)\s*'''
                       r'''(?:[bfru]?["']([A-Za-z0-9+/=_.\-]{20,})["']|([A-Za-z0-9+/=_.\-]{20,})(?=$|[\s,;#]))''')
_DOTTED = re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+')


def _assigned_values(line):
    """The values `line` assigns to a key, token, secret or password name (an unquoted dotted name is not one)."""
    for m in _ASSIGNED.finditer(line):
        if m.group(2) is not None:
            yield m.group(2)
        elif not _DOTTED.fullmatch(m.group(3)):
            yield m.group(3)
_KEY_FILE = re.compile(r'(?i)(?:\.(?:pem|pfx|p12|key|ppk|jks|keystore|snk|p8)|(?:^|/)id_(?:rsa|dsa|ecdsa|ed25519)'
                       r'|(?:^|/)\.env(?:\.[\w-]+)?|(?:^|/)\.?netrc)$')


def entropy(text):
    """Shannon entropy of `text`, bits per character."""
    counts = collections.Counter(text)
    return -sum(n / len(text) * math.log2(n / len(text)) for n in counts.values())


def high_entropy(value):
    """A value that looks random: upper and lower case letters and digits, 4 bits a character or more; or 32 hex
    digits or more, letters and digits, 3 bits or more. (A name of words and numbers, all lower case, is not.)"""
    if re.fullmatch(r'[0-9a-fA-F]{32,}', value):
        return bool(re.search(r'[a-fA-F]', value) and re.search(r'\d', value)) and entropy(value) >= 3.0
    return all(re.search(p, value) for p in (r'[A-Z]', r'[a-z]', r'\d')) and entropy(value) >= 4.0


# --- the extension's key: its modulus, from the public half in the manifest

_B64_RUN = re.compile(r'[A-Za-z0-9+/](?:(?:\s|\\[nrt]?|")*[A-Za-z0-9+/=])*')
_B64_GAP = re.compile(r'\s|\\[nrt]?|"')


def _modulus(public_key):
    """The RSA modulus (its bytes, without the sign byte) of a base64 SubjectPublicKeyInfo."""
    der = base64.b64decode(public_key)
    at = der.index(b'\x02\x82', 20)                 # the modulus INTEGER, after the algorithm and the BIT STRING
    size = int.from_bytes(der[at + 2:at + 4], 'big')
    value = der[at + 4:at + 4 + size]
    return value.lstrip(b'\0')


def extension_modulus():
    manifest = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))
    return _modulus(manifest['key'])


def _pieces(modulus, size=24):
    return [modulus[a:a + size] for a in range(0, len(modulus) - size + 1, size)]


def holds_modulus(text, modulus):
    """The offsets in `text` of base64 runs whose bytes hold a 24-byte piece of `modulus` (at any alignment; across
    line breaks, escapes and the quotes of a string split in parts)."""
    pieces = _pieces(modulus)
    found = []
    for m in _B64_RUN.finditer(text):
        if m.end() - m.start() < 40:
            continue
        run = _B64_GAP.sub('', m.group()).rstrip('=')
        for shift in range(4):
            part = run[shift:]
            part = part[:len(part) - len(part) % 4]
            try:
                data = base64.b64decode(part)
            except ValueError:
                continue
            if any(piece in data for piece in pieces):
                found.append(m.start())
                break
    return found


# --- where a match stays: (what, path test, line test, why)

ALLOWED = [
    ('the extension key', lambda path: path == 'edge-extension/manifest.json',
     lambda line: line.lstrip().startswith('"key": "MIIB'),
     "the extension's public key, which fixes its ID; its private half is outside every repository"),
    ('a high-entropy assignment', lambda path: path == 'edge-extension/manifest.json',
     lambda line: line.lstrip().startswith('"key": "MIIB'), "the same public key"),
    ('a high-entropy assignment', lambda path: path == 'tests/data/old_names.json',
     lambda line: re.search(r'"[\w-]+": "[0-9a-f]{64}"', line),
     "the old-IDs guard's data: sha256 digests of the old IDs and key, not secrets (in the history)"),
]


def _allowed(what, path, line):
    return any(kind == what and in_path(path) and on_line(line) for kind, in_path, on_line, _ in ALLOWED)


def raw_line_hits(line):
    """What of the line patterns `line` holds, allowed or not."""
    found = [what for what, pattern in PATTERNS.items() if pattern.search(line)]
    return found + ['a high-entropy assignment' for value in _assigned_values(line) if high_entropy(value)][:1]


def line_hits(name, line):
    """What of the line patterns `line` of file `name` holds that no entry allows."""
    return [what for what in raw_line_hits(line) if not _allowed(what, name, line)]


def hits(name, text, modulus=None):
    """(line number, what) of each secret in a file's text, and of its name (line 0)."""
    found = [(0, 'a key or certificate file') for _ in [1] if _KEY_FILE.search(name)]
    lines = text.splitlines()
    for number, line in enumerate(lines, 1):
        found += [(number, what) for what in line_hits(name, line)]
    if modulus:
        for offset in holds_modulus(text, modulus):
            number = text.count('\n', 0, offset) + 1
            if not _allowed('the extension key', name, lines[number - 1]):
                found.append((number, 'the extension key'))
    return found


def text_files():
    """(path, text) of every tracked file and every new one git does not ignore, read as `as_text` says (a binary
    file: its name still checked)."""
    names = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                           capture_output=True, check=True).stdout.decode('utf-8').split('\0')
    for name in sorted(set(names)):
        path = ROOT / name
        if not name or not path.is_file():
            continue
        data = path.read_bytes()
        yield name, as_text(data)


def utf16_text(data):
    """A file with a NUL but no byte-order mark read as UTF-16 LE or BE, or None. A reading counts when it is
    strict UTF-16 in which at most one character in a hundred (one in a shorter file) is one that text does not
    hold (controls other than tab and line breaks, unassigned, private-use): binary data read so has far more (a
    text file may hold a stray form feed, escape or NUL). Of two such readings the one with more ASCII is taken
    (ASCII in LE read as BE gives CJK ideographs, which are valid characters)."""
    if len(data) % 2:
        return None
    readings = []
    for codec in ('utf-16-le', 'utf-16-be'):
        try:
            text = data.decode(codec)
        except UnicodeDecodeError:
            continue
        odd = sum(unicodedata.category(c) in ('Cc', 'Cn', 'Co', 'Cs') and c not in '\t\n\r' for c in text)
        if odd * 100 <= max(len(text), 100):
            readings.append((sum(c < '\x80' for c in text), text))
    return max(readings)[1] if readings else None


def as_text(data):
    """A file's text as the guard reads it: UTF-16 with a byte-order mark, or without one when it reads as text in
    UTF-16 LE or BE (utf16_text: any script, not only ASCII); '' for any other file with a NUL in its first 8 KiB
    (binary); else UTF-8."""
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16', 'replace')
    if b'\0' not in data[:8192]:
        return data.decode('utf-8', 'replace')
    text = utf16_text(data)
    return '' if text is None else text


def scan_tree():
    modulus = extension_modulus()
    return [f'{name}:{number}: {what}' for name, text in text_files() for number, what in hits(name, text, modulus)]


def scan_history(root=ROOT):
    """The same patterns over every commit of every branch: the lines each one added (a merge: against its first
    parent, so what a merge brought in or resolved is read too), the names of the files it added, copied or
    renamed (binary and empty files too, which have no added lines: added_names) and its message.
    (commit:path:what) of each hit; never the matched text."""
    modulus = extension_modulus()
    log = subprocess.run(['git', '-C', str(root), 'log', '--all', '-p', '--diff-merges=first-parent', '--no-color',
                          '--no-ext-diff', '--src-prefix=a/', '--dst-prefix=b/', '--format=%x00commit %H%n%B%x00'], capture_output=True, check=True).stdout
    found, commit, path, added = [], None, None, []

    def flush():
        if path and added:
            text = '\n'.join(added)
            found.extend(f'{commit[:10]}:{path}: {what}' for number, what in hits(path, text, modulus) if number)
        added.clear()

    for block in log.decode('utf-8', 'replace').split('\0'):
        if block.startswith('commit '):
            flush()
            path = None
            head, _, message = block.partition('\n')
            commit = head.split()[1]
            found.extend(f'{commit[:10]}:(message): {what}' for line in message.splitlines()
                         for what in line_hits('(message)', line))
            continue
        header = False
        for line in block.splitlines():
            if line.startswith('diff --git '):
                flush()
                path, header = None, True
            elif header and line.startswith('+++ '):
                path = None if line == '+++ /dev/null' else line[6:]
            elif line.startswith('@@'):
                header = False
            elif not header and line.startswith('+') and path:
                added.append(line[1:])
    flush()
    found += [f'{commit[:10]}:{name}: a key or certificate file' for commit, name in added_names(root)
              if _KEY_FILE.search(name)]
    return sorted(set(found))


def added_names(root=ROOT):
    """(commit, path) of every file a commit of any branch added, copied or renamed to (a merge: against its first
    parent), from git's list of names: a binary file, an empty one and a pure rename have no added line."""
    out = subprocess.run(['git', '-C', str(root), 'log', '--all', '--diff-merges=first-parent', '--name-status',
                          '--diff-filter=ACR', '--find-renames', '-z', '--format=%x01%H'],
                         capture_output=True, check=True).stdout.decode('utf-8', 'replace')
    names = []
    for chunk in out.split('\x01')[1:]:
        commit, _, rest = chunk.partition('\0')
        fields, at = rest.lstrip('\n').split('\0'), 0
        while at < len(fields) and fields[at]:
            paths = 2 if fields[at][:1] in 'RC' else 1        # a rename or copy: its old name, then its new one
            names.append((commit, fields[at + paths]))
            at += 1 + paths
    return names


# --- the tree


def test_no_secret_in_the_tree():
    found = scan_tree()
    assert not found, '\n'.join([f'{len(found)} secrets (tests/test_secrets.py):', *found[:100]])


def test_every_allowed_entry_still_allows_something():
    modulus = extension_modulus()
    text = (ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8')
    assert holds_modulus(text, modulus) and any(_ASSIGNED.search(line) for line in text.splitlines())
    assert not hits('edge-extension/manifest.json', text, modulus)
    # every entry: some line of a file it names would be a hit of its kind without it (an entry kept for the
    # history scan alone says "(in the history)": its lines are in earlier commits, not in the tree)
    files = dict(text_files())
    stale = [why for kind, in_path, on_line, why in ALLOWED if kind != 'the extension key'
             and '(in the history)' not in why and not any(
        on_line(line) and kind in raw_line_hits(line)
        for path, body in files.items() if in_path(path) for line in body.splitlines())]
    assert not stale, stale


# --- the guard sees what it is for

_B64 = 'Q2hhcnMgdGhhdCBsb29rIGxpa2UgYSBrZXkgYm9keSAwMTIzNDU2Nzg5'


@pytest.mark.parametrize('line, what', [
    (f'-----BEGIN RSA {_PRIVATE}-----', 'a private key block'),
    (f'-----BEGIN OPENSSH {_PRIVATE}-----', 'a private key block'),
    (f'-----BEGIN ENCRYPTED {_PRIVATE}-----', 'a private key block'),
    (f'-----BEGIN PGP {_PRIVATE} BLOCK-----', 'a private key block'),
    ('MIIEvg' + 'IBADANBgkqhkiG9w0BAQEFAASC' + _B64, 'a private key in base64'),
    ('MIIEpA' + 'IBAAKCAQEA' + _B64, 'a private key in base64'),
    ('MHcCAQEE' + _B64, 'a private key in base64'),
    ('MIICXQ' + 'IBAAKBgQ' + _B64, 'a private key in base64'),                  # RSA 1024, PKCS#1
    ('MIGkAgEB' + 'BDA' + _B64, 'a private key in base64'),                      # EC P-384, SEC1
    ('MIHcAgEB' + 'BEIB' + _B64, 'a private key in base64'),                     # EC P-521, SEC1
    ('MIG2AgEA' + 'MBAGByqGSM49AgEG' + _B64, 'a private key in base64'),         # EC P-384, PKCS#8
    ('token = "gh' + 'p_' + 'a1B2' * 9 + '"', 'an access token'),
    ('github' + '_pat_' + '11ABCDEFG0' * 3, 'an access token'),
    ('AWS_ACCESS_KEY_ID=AK' + 'IA' + 'ABCDEFGH23456789', 'an access token'),
    ('key=AI' + 'za' + 'Sy' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q', 'an access token'),
    ('sk-' + 'ant-' + 'api03-' + 'x1Y2z3' * 8, 'an access token'),
    ('GITLAB=' + 'gl' + 'pat-' + 'aB3dE6gH9jK2mN5pQ8sT', 'an access token'),
    ('deploy ' + 'gl' + 'dt-' + 'aB3dE6gH9jK2mN5pQ8sT', 'an access token'),
    ('runner ' + 'gl' + 'rt-' + 'aB3dE6gH9jK2mN5pQ8sT', 'an access token'),
    ('hf' + '_' + 'AbCdEfGhIjKlMnOpQrStUvWxYzAbCdEfGh', 'an access token'),
    ('api' + '_org_' + 'AbCdEfGhIjKlMnOpQrStUvWxYzAbCdEfGh', 'an access token'),
    ('git clone https://bot:' + 'hunter2x@example.com/r.git', 'a credential in a URL'),
    ('API_KEY = "' + 'Zq8xL2vN9pR4tY7wB3mK6sD1fG5hJ0cX' + '"', 'a high-entropy assignment'),
    ('"client_secret": "' + '9f86d081884c7d659a2feaa0c55ad015a3bf4f1b' + '"', 'a high-entropy assignment'),
    ("db_password: '" + "Tr0ub4dor3xKq9Lm2Np7Ws'", 'a high-entropy assignment'),
    ('GITHUB_TOKEN=' + 'Zq8xL2vN9pR4tY7wB3mK6sD1', 'a high-entropy assignment'),                # an environment file
    ('export AWS_SECRET_ACCESS_KEY=' + 'wJalrXUtnFEMI/K7MDENG/bPxRfiCY0K', 'a high-entropy assignment'),  # a shell
    ('  api_key: ' + 'Zq8xL2vN9pR4tY7wB3mK6sD1  # prod', 'a high-entropy assignment'),          # YAML
    ('set DEPLOY_PASSWORD=' + 'Tr0ub4dor3xKq9Lm2Np7Ws', 'a high-entropy assignment'),            # cmd
])
def test_the_guard_sees_each_form(line, what):
    assert what in line_hits('docs/x.md', line), line


@pytest.mark.parametrize('line', [
    '-----BEGIN PGP PUBLIC KEY BLOCK-----', '-----BEGIN PUBLIC KEY-----', 'the extension\'s private key is kept apart',
    'KEY_FINGERPRINT = "AC0CBBE6848D6A873464AF4E57CF65933B5A7581"', "PLAYED_KEY = 'userShadersPlayed'",
    "Subkey: 'Software\\Classes\\Applications\\LuxAcris.exe'", 'cache_key = "double-movie-1080p-to-2160p-fp16"',
    'https://github.com/luxacris/luxacris/security/advisories/new', 'mailto:someone@example.com',
    'sha256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"',
    '    scan_key = ctypes.windll.user32.VkKeyScanExW', 'cache_key = make_key(settings.Double2x, path)',
    'LUXACRIS_GPU_LOCK=C:/locks/gpu-bench.lock', 'token: double-movie-1080p-to-2160p-fp16',
])
def test_the_guard_leaves_the_rest(line):
    assert not line_hits('docs/x.md', line), line


@pytest.mark.parametrize('name', ['certs/server.pem', 'signing.pfx', 'a/b.p12', 'extension.key', '.ssh/id_ed25519',
                                  '.env', 'config/.env.local', 'putty.ppk'])
def test_key_files_are_found_by_name(name):
    assert (0, 'a key or certificate file') in hits(name, '')


@pytest.mark.parametrize('name', ['docs/keys.md', 'luxacris/hotkeys.py', 'tests/test_keyboard.py', 'a.keymap',
                                  'environment.yml'])
def test_other_names_are_not_key_files(name):
    assert not hits(name, '')


def test_utf16_text_is_read_and_a_binary_file_is_not():
    token = 'token = "gh' + 'p_' + 'a1B2' * 9 + '"\n'
    other = '\u041f\u0440\u0438\u0432\u0435\u0442 \u65e5\u672c\u8a9e ' * 20 + token   # not only ASCII
    for data in (token.encode('utf-16'), b'\xfe\xff' + token.encode('utf-16-be'), token.encode('utf-16-le'),
                 token.encode('utf-16-be'), other.encode('utf-16-le'), other.encode('utf-16-be')):
        assert (1, 'an access token') in hits('scripts/x.ps1', as_text(data))     # with a byte-order mark, without
    assert as_text(b'\x89PNG\r\n\x1a\n\0\0' + token.encode()) == ''
    assert as_text(bytes(range(256)) * 4) == ''                                  # binary, even length
    stray = ('# a script\x1b\n' + 'x = 1\n' * 20 + token).encode('utf-16-le')        # an escape in it
    assert (22, 'an access token') in hits('scripts/x.ps1', as_text(stray))
    assert (1, 'an access token') in hits('scripts/x.ps1', as_text((token + '\0').encode('utf-16-le')))
    assert as_text(bytes(range(32)) * 8) == ''                                   # controls throughout


def test_the_extension_key_is_found_in_any_base64_that_holds_it():
    """A private half holds the modulus too, at another alignment: found by its bytes, wrapped at 64 columns, or
    as a JSON string; a copy of the public key outside the manifest as well."""
    import textwrap
    modulus = extension_modulus()
    assert len(modulus) == 256
    for prefix in (b'\x30\x82\x04\xbd\x02\x01\x00\x02\x82\x01\x01\x00', b'\x00\x01', b'\x07'):
        body = base64.b64encode(prefix + modulus + b'\x02\x03\x01\x00\x01' + bytes(range(64))).decode()
        wrapped = '-----BEGIN-----\n' + '\n'.join(textwrap.wrap(body, 64)) + '\n-----END-----\n'
        assert (2, 'the extension key') in hits('x.txt', wrapped, modulus), prefix     # the PKCS#1 head: also its
        assert hits('x.json', json.dumps({'k': '\n'.join(textwrap.wrap(body, 64))}), modulus)
    half = base64.b64encode(b'\x00' * 7 + modulus[90:140]).decode()          # 50 bytes hold one aligned piece
    assert hits('x.txt', half, modulus)                                  # a piece of it too
    public = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))['key']
    assert hits('docs/x.md', f'key: {public}', modulus)
    assert not hits('x.txt', base64.b64encode(bytes(range(256)) * 2).decode(), modulus)


# A test repository's git: none of the user's or the system's configuration (signing, hooks, templates, aliases)
ISOLATED = ['-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false',
            '-c', 'tag.gpgsign=false', '-c', 'core.hooksPath=', '-c', 'init.defaultBranch=main']


@pytest.fixture
def own_git_config(monkeypatch):
    """git reads no user or system configuration: no signing, hooks or templates of the developer's."""
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')


def test_history_scan_reads_added_lines_names_and_messages(tmp_path, own_git_config):
    """scan_history over a small repository: a token in a message, a key file added, an added line, but not a
    removed one nor its text."""
    git = ['git', '-C', str(tmp_path), *ISOLATED]
    subprocess.run([*git, 'init', '-q'], check=True)
    (tmp_path / 'a.txt').write_text(f'-----BEGIN RSA {_PRIVATE}-----\n', encoding='utf-8')
    subprocess.run([*git, 'add', '.'], check=True)
    subprocess.run([*git, 'commit', '-q', '-m', 'add'], check=True)
    (tmp_path / 'a.txt').write_text('clean\n', encoding='utf-8')
    (tmp_path / 'b.pem').write_text('x\n', encoding='utf-8')
    subprocess.run([*git, 'add', '.'], check=True)
    subprocess.run([*git, 'commit', '-q', '-m', 'token AK' + 'IA' + 'ABCDEFGH23456789'], check=True)
    found = scan_history(tmp_path)
    assert sorted(f.split(':', 1)[1] for f in found) == [
        '(message): an access token', 'a.txt: a private key block', 'b.pem: a key or certificate file'], found
    assert not any('BEGIN' in f or 'AKIA' in f for f in found)


def test_history_scan_reads_what_a_merge_brings_in(tmp_path, own_git_config):
    """A line that only a merge commit adds (a conflict resolved, or an edit made while merging) is read too: the
    merge against its first parent."""
    git = ['git', '-C', str(tmp_path), *ISOLATED]
    subprocess.run([*git, 'init', '-q', '-b', 'main'], check=True)
    (tmp_path / 'a.txt').write_text('a\n', encoding='utf-8')
    subprocess.run([*git, 'add', '.'], check=True)
    subprocess.run([*git, 'commit', '-q', '-m', 'a'], check=True)
    subprocess.run([*git, 'checkout', '-q', '-b', 'side'], check=True)
    (tmp_path / 'b.txt').write_text('b\n', encoding='utf-8')
    subprocess.run([*git, 'add', '.'], check=True)
    subprocess.run([*git, 'commit', '-q', '-m', 'b'], check=True)
    subprocess.run([*git, 'checkout', '-q', 'main'], check=True)
    subprocess.run([*git, 'merge', '-q', '--no-ff', '--no-commit', 'side'], check=True)
    (tmp_path / 'c.txt').write_text('API_TOKEN=' + 'Zq8xL2vN9pR4tY7wB3mK6sD1\n', encoding='utf-8')
    subprocess.run([*git, 'add', '.'], check=True)
    subprocess.run([*git, 'commit', '-q', '-m', 'merge side'], check=True)
    assert [f.split(':', 1)[1] for f in scan_history(tmp_path)] == ['c.txt: a high-entropy assignment']


def test_history_scan_finds_key_files_without_added_lines(tmp_path, own_git_config):
    """A binary key store, an empty key file and a pure rename to a key's name add no line: their names are read
    from git's list of the files each commit added, copied or renamed."""
    git = ['git', '-C', str(tmp_path), *ISOLATED]
    subprocess.run([*git, 'init', '-q'], check=True)
    (tmp_path / 'store.pfx').write_bytes(b'0\x82\x05\x00\x00\x01binary')
    (tmp_path / 'empty.pem').write_bytes(b'')
    (tmp_path / 'notes.txt').write_text('plain\n', encoding='utf-8')
    subprocess.run([*git, 'add', '.'], check=True)
    subprocess.run([*git, 'commit', '-q', '-m', 'add'], check=True)
    subprocess.run([*git, 'mv', 'notes.txt', 'id_ed25519'], check=True)
    subprocess.run([*git, 'commit', '-q', '-m', 'rename'], check=True)
    found = sorted(f.split(':', 1)[1] for f in scan_history(tmp_path))
    assert found == ['empty.pem: a key or certificate file', 'id_ed25519: a key or certificate file',
                     'store.pfx: a key or certificate file'], found
