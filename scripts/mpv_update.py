# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Make the signing key, and sign an mpv security update (INSTALLER.md, "Sign and publish an mpv update").

    python scripts/mpv_update.py keygen --out <a folder outside the repo>/mpv-update.pem
        Make an Ed25519 key pair. The private key goes to --out, which must be outside every
        repository (it is refused inside one), encrypted with a passphrase it asks for
        (--no-passphrase: unencrypted). Prints only the public key: put that in
        luxacris/mpv_updates.py PUBLIC_KEYS.

    python scripts/mpv_update.py pack --build-folder .tools/mpv-patched --out dist/mpv-20261015.zip
        Pack the player's own mpv build (installer/mpv-patches/build-mpv.sh's folder) as the archive the
        players take: every file of the folder, as it lays them out. It stops on a folder that is not
        such a build (luxacris/mpv_build.py own_build: its SHA256SUMS, luxacris-install.json and every
        patch mark), and never overwrites.

    python scripts/mpv_update.py sign --key <a folder outside the repo>/mpv-update.pem --build 20261015 \\
            --archive dist/mpv-20261015.zip --url https://<the manifest's host>/mpv-20261015.zip \\
            [--url <mirror>] [--min-app 1.0.0] [--max-app 1.0.99] [--notice "..."] [--sequence N] [--days 30] \\
            [--previous <the manifest published now>] --out dist/mpv-update.json
        Read the archive the players will download, unpack the whole build, stop unless it is the
        player's own build `--build` (as pack checks), read the build's version from its mpv.exe, run
        the players' own smoke test on it (a real GPU job: run it under scripts/locked_run.py;
        --no-smoke skips it), and write the signed manifest. The
        archive's URLs must be on the trusted hosts (mpv_updates.trusted_archive). The sequence
        number (default: the current Unix time) must grow with every manifest: players refuse
        one older than the newest they have seen, so an old manifest cannot be replayed. The
        manifest is dated: `issued` is the signing time and `expires` --days later (UTC; default
        VALIDITY_DAYS, from MIN_DAYS to mpv_updates.VALIDITY_LIMIT). Players refuse it once it has
        expired, so the manifest is renewed (below) before then, or players stop
        updating. Sign on a PC whose clock is set from the network: players that took a manifest
        dated ahead refuse every correct one until real time passes its date. --previous names the
        manifest published now: signing stops, before the smoke test, unless the new issued date and
        sequence are later than its (a clock behind; a clock ahead cannot be seen offline).

    python scripts/mpv_update.py renew --key <a folder outside the repo>/mpv-update.pem \\
            --previous <the manifest published now> [--sequence N] [--days 30] --out dist/mpv-update.json
        Sign the published manifest's build again with new dates, before it expires (an expired one is
        renewed the same way): every other field as published (the build, its archive's URLs, size and
        digests, the app range, the notice), `issued` the signing time, `expires` --days later, the
        sequence the signing time (--sequence overrides it). No archive and no smoke test: the build is
        the one signed and tested before. It stops unless the published manifest carries a signature of
        this key or of the app's PUBLIC_KEYS, and unless the new issued date and sequence are later
        than its (as --previous above).

    python scripts/mpv_update.py verify dist/mpv-update.json [--public-key HEX] [--previous <published>]
        Check a signed manifest with the app's keys (or the one given) and its dates against this
        PC's clock as the players do (with --previous: and that its issued date and sequence are later
        than the published one's), and print it.

The private key is never read from or written into a repository, and nothing is uploaded.
"""
import argparse
import getpass
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from luxacris import mpv_build, mpv_updates  # noqa: E402

# How long a signed manifest stays valid by default: chosen, not measured. Players check weekly, so
# 30 days leave four checks between signings; an old manifest that the manifest's host, or a network in
# between, keeps serving stops being taken 30 days after it was signed. Each re-signing needs the offline key.
VALIDITY_DAYS = 30
MIN_DAYS = 1
PACKED_AT = (1980, 1, 1, 0, 0, 0)      # every archived file's time: zip's earliest, so a build packs the same


def inside_repository(path):
    """The repository `path` would be in (a folder with a .git entry above it), or None."""
    for folder in Path(path).resolve().parents:
        if (folder / '.git').exists():
            return folder
    return None


def keygen(out, passphrase):
    from Cryptodome.PublicKey import ECC
    out = Path(out)
    repository = inside_repository(out)
    if repository is not None:
        raise SystemExit(f'Refusing to write the private key inside the repository {repository}. '
                         'Keep it offline, outside every repository.')
    if out.exists():
        raise SystemExit(f'{out} exists; a key is never overwritten.')
    key = ECC.generate(curve='ed25519')
    options = dict(format='PEM')
    if passphrase:
        options.update(passphrase=passphrase, protection='PBKDF2WithHMAC-SHA512AndAES256-CBC')
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, 'x', encoding='ascii') as stream:
        stream.write(key.export_key(**options))
    return key.public_key().export_key(format='raw').hex()


def load_key(path, passphrase=None):
    from Cryptodome.PublicKey import ECC
    path = Path(path)
    repository = inside_repository(path)
    if repository is not None:
        raise SystemExit(f'The private key {path} is inside the repository {repository}; move it out first.')
    text = path.read_text(encoding='ascii')
    try:
        key = ECC.import_key(text, passphrase=passphrase)
    except (ValueError, TypeError):
        if passphrase is not None or 'ENCRYPTED' not in text:
            raise SystemExit(f'{path} is not an Ed25519 private key (or the passphrase is wrong).') from None
        key = ECC.import_key(text, passphrase=getpass.getpass('Key passphrase: '))
    if key.curve != 'Ed25519' or not key.has_private():
        raise SystemExit(f'{path} is not an Ed25519 private key.')
    return key


def mpv_version(mpv):
    output = subprocess.run([str(mpv), '--no-config', '--version'], capture_output=True, text=True, encoding='utf-8',
                            errors='replace', stdin=subprocess.DEVNULL, timeout=60,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
    words = (output.splitlines() or [''])[0].split()
    if words[:1] != ['mpv'] or len(words) < 2:
        raise SystemExit(f'{mpv} --version did not name its version')
    return words[1]


def validity(days):
    """--days as seconds, from MIN_DAYS to the players' VALIDITY_LIMIT; SystemExit for anything else."""
    if not (math.isfinite(days) and MIN_DAYS * 86400 <= round(days * 86400) <= mpv_updates.VALIDITY_LIMIT):
        raise SystemExit(f'--days must be a number from {MIN_DAYS} to {mpv_updates.VALIDITY_LIMIT // 86400}: '
                         'players refuse a manifest valid for longer.')
    return round(days * 86400)


def after_previous(issued, sequence, previous, keys):
    """Stop unless `issued` (a manifest date) and `sequence` are later than those of the signed manifest
    in the file `previous` (the one published now): players that took it refuse anything older. Returns that
    manifest."""
    try:
        old = mpv_updates.verified_manifest(Path(previous).read_bytes(), keys)
    except (OSError, ValueError) as error:
        raise SystemExit(f'{previous}: {mpv_updates.describe(error)}') from None
    if mpv_updates.moment(issued) <= mpv_updates.moment(old['issued']):
        raise SystemExit(f"The new manifest's issue date {issued} is not later than the published one's "
                         f"({old['issued']}): check this PC's clock. Players that took that one refuse this one.")
    if sequence <= old['sequence']:
        raise SystemExit(f"The new manifest's sequence {sequence} is not higher than the published one's "
                         f"({old['sequence']}). Players that took that one refuse this one.")
    return old


def renewed(previous, keys, sequence=None, days=VALIDITY_DAYS, now=None):
    """The manifest published in the file `previous` (signed with one of `keys`; expired or not), dated again:
    issued `now`, expiring `days` later, with `sequence` (default: `now`); every other field as published.
    SystemExit unless the new issue date and sequence are later than the published one's."""
    now = int(time.time() if now is None else now)
    sequence = now if sequence is None else sequence
    old = after_previous(mpv_updates.stamp(now), sequence, previous, keys)
    return mpv_updates.manifest_fields({**old, 'sequence': sequence, 'issued': mpv_updates.stamp(now),
                                        'expires': mpv_updates.stamp(now + validity(days))})


def own_build(folder, build):
    """{name: SHA-256} of the player's own mpv build `build` in `folder`; SystemExit for anything else."""
    files = mpv_build.build_files(folder)
    try:
        mpv_build.own_build(folder, files, build)
    except mpv_build.NotOwnBuild as error:
        raise SystemExit(f'{folder} is refused, as players would refuse it: {error}.') from None
    return files


def pack(folder, out):
    """Write the player's own mpv build in `folder` as the update archive `out` (a .zip); its release."""
    folder, out = Path(folder), Path(out)
    try:
        build = json.loads((folder / mpv_build.RECORD).read_text(encoding='utf-8'))['release']
    except (OSError, ValueError, KeyError, TypeError):
        raise SystemExit(f'{folder} has no readable {mpv_build.RECORD}: not the player\'s own mpv build.') from None
    files = own_build(folder, build)
    if out.exists():
        raise SystemExit(f'{out} exists; an archive is never overwritten.')
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, 'x', zipfile.ZIP_DEFLATED) as archive:
        for name in files:          # the same build gives the same archive, byte for byte (no file times)
            entry = zipfile.ZipInfo(name, date_time=PACKED_AT)
            entry.create_system, entry.external_attr = 3, 0o100644 << 16      # Unix, mode 644, on every platform
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, (folder / name).read_bytes())
    return build


def unpacked_build(archive, build, target):
    """Unpack the whole build from `archive` into `target` (its SHA256SUMS and luxacris-install.json, then
    every file the first lists) and check it as the players do; {name: SHA-256} of its files."""
    try:
        mpv_updates.unpack(archive, (mpv_build.SUMS, mpv_build.RECORD), target)
        listed = mpv_build.sums((target / mpv_build.SUMS).read_text(encoding='utf-8'))
        if not all(mpv_updates.safe_name(name) for name in listed):
            raise ValueError(f'{mpv_build.SUMS} names a file the players never extract')
        mpv_updates.unpack(archive, list(listed), target)
    except (OSError, ValueError) as error:
        raise SystemExit(f"{archive} is refused, as players would refuse it: it is not the player's own build "
                         f'({mpv_updates.describe(error)}).') from None
    return own_build(target, build)


def manifest_for(archive, build, urls, min_app=None, max_app=None, notice='', smoke=True,
                 sequence=None, days=VALIDITY_DAYS, now=None):
    now = int(time.time() if now is None else now)
    data = Path(archive).read_bytes()
    with tempfile.TemporaryDirectory(prefix='luxacris-mpv-sign-') as folder:
        target = Path(folder)
        digests = unpacked_build(archive, build, target)
        version = mpv_version(target / 'mpv.exe')
        if smoke:
            mpv_updates.smoke_test(target / 'mpv.exe', version)
    manifest = {'component': mpv_updates.COMPONENT, 'build': build, 'mpv_version': version, 'urls': list(urls),
                'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'files': digests,
                'sequence': now if sequence is None else sequence,
                'issued': mpv_updates.stamp(now), 'expires': mpv_updates.stamp(now + validity(days))}
    if min_app:
        manifest['min_app'] = min_app
    if max_app:
        manifest['max_app'] = max_app
    if notice:
        manifest['notice'] = notice
    return mpv_updates.manifest_fields(manifest)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    packing = commands.add_parser('pack', help="pack the player's own mpv build as an update archive")
    packing.add_argument('--build-folder', required=True, type=Path, help="build-mpv.sh's folder (.tools/mpv-patched)")
    packing.add_argument('--out', required=True, type=Path, help='the archive to write (.zip)')
    make = commands.add_parser('keygen', help='make the Ed25519 key pair')
    make.add_argument('--out', required=True, type=Path, help='private key file, outside every repository')
    make.add_argument('--no-passphrase', action='store_true', help='leave the private key unencrypted')
    sign = commands.add_parser('sign', help='sign an mpv build for the players')
    sign.add_argument('--key', required=True, type=Path, help='the private key file')
    sign.add_argument('--build', required=True, help="the build's date tag, YYYYMMDD")
    sign.add_argument('--archive', required=True, type=Path, help='a local copy of the archive the players download')
    sign.add_argument('--url', required=True, action='append', help='where the players download it (repeat for mirrors, tried in order)')
    sign.add_argument('--min-app', help='the oldest player version that may run it')
    sign.add_argument('--max-app', help='the newest player version that may run it')
    sign.add_argument('--notice', default='', help='one line: what the update fixes')
    sign.add_argument('--sequence', type=int, help='grows with every manifest (default: the current Unix time)')
    sign.add_argument('--days', type=float, default=VALIDITY_DAYS,
                      help=f'how long players take the manifest (default {VALIDITY_DAYS}, '
                           f'{MIN_DAYS} to {mpv_updates.VALIDITY_LIMIT // 86400})')
    sign.add_argument('--previous', type=Path, help='the manifest published now: the new one must be later')
    sign.add_argument('--no-smoke', action='store_true', help="skip the players' smoke test (no GPU here)")
    sign.add_argument('--out', required=True, type=Path)
    renew = commands.add_parser('renew', help="sign the published manifest's build again with new dates")
    renew.add_argument('--key', required=True, type=Path, help='the private key file')
    renew.add_argument('--previous', required=True, type=Path, help='the manifest published now')
    renew.add_argument('--sequence', type=int, help='higher than the published one (default: the current Unix time)')
    renew.add_argument('--days', type=float, default=VALIDITY_DAYS,
                       help=f'how long players take the manifest (default {VALIDITY_DAYS}, '
                            f'{MIN_DAYS} to {mpv_updates.VALIDITY_LIMIT // 86400})')
    renew.add_argument('--out', required=True, type=Path)
    check = commands.add_parser('verify', help='check a signed manifest')
    check.add_argument('manifest', type=Path)
    check.add_argument('--public-key', action='append', help='a public key (hex); default: the app\'s PUBLIC_KEYS')
    check.add_argument('--previous', type=Path, help='the manifest published before: this one must be later')
    args = parser.parse_args(argv)
    if args.command == 'pack':
        build = pack(args.build_folder, args.out)
        print(f'{args.out}: mpv build {build}, {args.out.stat().st_size} bytes')
        return 0
    if args.command == 'keygen':
        passphrase = None
        if not args.no_passphrase:
            passphrase = getpass.getpass('New key passphrase: ')
            if not passphrase or passphrase != getpass.getpass('Repeat it: '):
                raise SystemExit('The passphrases are empty or differ; no key was made.')
        print(keygen(args.out, passphrase))
        return 0
    if args.command in ('sign', 'renew'):
        validity(args.days)                 # these three before the passphrase and the smoke test
        if args.sequence is not None and not 0 < args.sequence <= mpv_updates.MAX_SEQUENCE:
            raise SystemExit(f'--sequence must be a whole number from 1 to {mpv_updates.MAX_SEQUENCE}.')
        if args.previous and (args.out.resolve() == args.previous.resolve() or (
                args.out.exists() and args.previous.exists() and os.path.samefile(args.out, args.previous))):
            raise SystemExit(f'{args.out} is the published manifest (--previous): write the new one to another '
                             f'file.')
        key = load_key(args.key)
        public = key.public_key().export_key(format='raw').hex()
        now = int(time.time())
        sequence = now if args.sequence is None else args.sequence
        keys = (public,) + tuple(mpv_updates.PUBLIC_KEYS)
        if args.command == 'renew':
            manifest = renewed(args.previous, keys, sequence, args.days, now)
        else:
            if args.previous:
                after_previous(mpv_updates.stamp(now), sequence, args.previous, keys)
            manifest = manifest_for(args.archive, args.build, args.url, args.min_app, args.max_app, args.notice,
                                    smoke=not args.no_smoke, sequence=sequence, days=args.days, now=now)
        envelope = mpv_updates.signed(manifest, key)
        mpv_updates.fresh(mpv_updates.verified_manifest(envelope, (public,)), time.time())
        if public not in mpv_updates.PUBLIC_KEYS:
            print(f'Warning: this key ({public}) is not in luxacris/mpv_updates.py PUBLIC_KEYS; '
                  'installed players will refuse the manifest.', file=sys.stderr)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(envelope)
        print(f"{args.out}: mpv build {manifest['build']} ({manifest['mpv_version']}), {manifest['size']} bytes, "
              f"signed by {public}, issued {manifest['issued']} (UTC: check it against real time), "
              f"expires {manifest['expires']}, sequence {manifest['sequence']}")
        return 0
    keys = tuple(args.public_key or mpv_updates.PUBLIC_KEYS)
    try:
        manifest = mpv_updates.verified_manifest(args.manifest.read_bytes(), keys)
        mpv_updates.fresh(manifest, time.time())
    except (OSError, ValueError) as error:
        raise SystemExit(f'{args.manifest}: players refuse it: {mpv_updates.describe(error)}') from None
    if args.previous:
        after_previous(manifest['issued'], manifest['sequence'], args.previous, keys)
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
