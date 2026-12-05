# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The signed Firefox add-on offered with a player release."""
from .app_ids import RELEASES


def filename(version):
    return f'LuxAcris-Firefox-{version}.xpi'


def download(version):
    return f'{RELEASES}/download/v{version}/{filename(version)}'


def select(published, version, protocol, digest=None):
    """The known releases, plus this build's signed file once supplied. Protocols must match exactly."""
    number = lambda value: tuple(map(int, value.split('.')))
    if any(number(entry['version']) > number(version) for entry in published):
        raise ValueError('The Firefox release history includes a version newer than this player.')
    entries = sorted(published, key=lambda entry: number(entry['version']))
    if digest and entries and entries[-1]['version'] == version:
        if digest != entries[-1]['sha256']:
            raise ValueError('A different signed Firefox file was already published for this version.')
    elif digest:
        entries.append(dict(version=version, protocol=protocol, sha256=digest))
    compatible = next((e['version'] for e in reversed(entries) if e['protocol'] == protocol), None)
    return {'releases': entries, 'compatible': compatible}


def notice(record):
    compatible = record.get('compatible')
    if compatible:
        return (f'Firefox add-on {compatible} works with this player. If you already have this add-on, keep it. '
                f'To install it, download {filename(compatible)} from {RELEASES}/tag/v{compatible}.')
    if record.get('releases'):
        return 'A compatible Firefox add-on for this player is not available yet.'
    return 'The Firefox add-on is not available yet. It needs Mozilla’s signature before you can install it.'
