# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""yt-dlp's signed checksums (design 11.30): the pinned release key, the OpenPGP check
(luxacris.openpgp) and the SHA2-256SUMS it verifies. Test keys are made here; yt-dlp's real key is
checked offline against its own fixed data (its fingerprint and its self-signature) and against a release's
published checksums and their signature."""
import base64
import hashlib
import struct

import pytest

from luxacris import component_updates as updates
from luxacris import openpgp
from openpgp_keys import armour, packet, signing_key, subpacket

SUMS = (b'4c5f3e5d0f2c3a1b9e8d7c6b5a4f3e2d1c0b9a8f7e6d5c4b3a2f1e0d9c8b7a69  yt-dlp\n'
        b'66674953fe251b89f4d08c5f0e35e0728679bd67ab3d7d05c0562af101dd3e7a  yt-dlp.exe\n')


def test_the_pinned_key_is_yt_dlps_release_key():
    # Fingerprint as GnuPG's --show-keys gives it for https://github.com/yt-dlp/yt-dlp/blob/master/public.key.
    (key,) = updates.pinned_keys()
    assert key.fingerprint == updates.KEY_FINGERPRINT == 'AC0CBBE6848D6A873464AF4E57CF65933B5A7581'
    assert key.key_id == '57CF65933B5A7581' and key.bits == 4096 and key.created == 1677455406   # 2023-02-26
    assert 'Simon Sawicki (yt-dlp signing key)' in str(openpgp.dearmor(updates.PUBLIC_KEY))


def test_the_pinned_keys_own_self_signature_verifies():
    """yt-dlp's key carries a certification its key made (SHA-512) over the key and its user id: real
    signed data of the real key, so the RSA, hash and trailer path is checked against GnuPG's output."""
    found = openpgp.packets(openpgp.dearmor(updates.PUBLIC_KEY))
    body = next(b for tag, b in found if tag == 6)
    uid = next(b for tag, b in found if tag == 13)
    (sig,) = [openpgp.Signature(b) for tag, b in found if tag == 2]
    assert sig.type == 0x13 and sig.hash_algorithm == 10
    payload = b'\x99' + struct.pack('>H', len(body)) + body + b'\xb4' + struct.pack('>I', len(uid)) + uid
    assert openpgp.check(sig, payload, updates.pinned_keys()).fingerprint == updates.KEY_FINGERPRINT
    with pytest.raises(openpgp.SignatureError, match='does not match'):
        openpgp.check(sig, payload + b'!', updates.pinned_keys())
    # The same check the installed copy's smoke check runs (luxacris.package_check).
    assert updates.pinned_key_self_check() == updates.KEY_FINGERPRINT


# yt-dlp release 2026.10.26's SHA2-256SUMS and SHA2-256SUMS.sig, byte for byte as published with the release
# (https://github.com/yt-dlp/yt-dlp/releases/tag/2026.10.26); GnuPG's --verify reports a good signature by the
# pinned key for them. When yt-dlp's release key is replaced (PUBLIC_KEY, KEY_FINGERPRINT), these files are
# replaced too, by a release that key signed.
REAL_SUMS = (
    b'e51e69e89489f199530f13d32a4342da3ddb2cf34842f364603a066db05afbf3  yt-dlp\n'
    b'f5389d3698ecde4ef06f4e6b1ce0294fe9ac1396228c8990b8d3416d6d177a7d  yt-dlp.exe\n'
    b'21f942d258d25cc4e60b4982a25c423460f0bebb835f38e6dfd1fcb140087f95  yt-dlp.tar.gz\n'
    b'0066dbac3c124028e2dcae2a197fccee33cd91f456313d24f7af89fd54590e98  yt-dlp_arm64.exe\n'
    b'767ba9dce7052aa196f8b12652f433d76de128ba168966fa84b6394d5e6c6795  yt-dlp_linux\n'
    b'f34053415136e55073dd64ba5326d161ecc23ce0e98c081d8752867b37809450  yt-dlp_linux.zip\n'
    b'e87e9533e89fe5889abaa21f5114dfe7756d6aa6219b83551add04d48b18e483  yt-dlp_linux_aarch64\n'
    b'74708e707e8fa8177c8347e58152337edf320149cd7b225defd453f7cde47822  yt-dlp_linux_aarch64.zip\n'
    b'ec828c26c6da7898b279da2cad3dca434ebec7f8f18ae7b6420027f3aa037bf2  yt-dlp_linux_armv7l.zip\n'
    b'0f922c15ccc0b83eefa1c8bc9104e434318c4bf16e408e1ee93b7745a6efe0aa  yt-dlp_macos\n'
    b'20d98fa608998eff87d1d35a6e9fb65e4b874639a6cc89addc19da3becde3ef1  yt-dlp_macos.zip\n'
    b'e97a4dd919221d233e7720e18fa3f66db60fbd1d8c0846bf6deb8e88e04475a8  yt-dlp_musllinux\n'
    b'c3a67f7c14d4cbf876e7801039237fc16b929a629c72f9c785ec3fdc8aa40748  yt-dlp_musllinux.zip\n'
    b'ea97b8564667f3cabc334c3216526de39bc684e99815ecf07b6642f4cba8af4d  yt-dlp_musllinux_aarch64\n'
    b'1648beeb7b0c78b471654262697066c016783d33813659367a5c274828ba3240  yt-dlp_musllinux_aarch64.zip\n'
    b'fd51b212cf8380c7a52ee08c0d6be7f3c59b2f2c832eaf7b45acfae6eab57419  yt-dlp_win.zip\n'
    b'5eaa4c61f3c09189f3a551bf1855c13aad61fb865cc33f06012a6c2dbe287a45  yt-dlp_win_arm64.zip\n'
    b'e2898afd51c029d23c58de60cd8446b110dd3aa121b3e4149bafcee3356c59c0  yt-dlp_win_x86.zip\n'
    b'c0407c66361f50a99e10949ae882ea2ad7de9086b75d226d8fd88da4f74828fa  yt-dlp_x86.exe\n')
REAL_SIGNATURE = base64.b64decode(
    'iQIzBAABCgAdFiEErAy75oSNaoc0ZK9OV89lkztadYEFAmrf0ykACgkQV89lkztadYFrgRAAi88f07ETAUGIzH/ifgZLMdYcQavM'
    'pBw5GsbCi4Os7K2+MJNZgJ1SpTYa/qQZ0GPS+RCsebOPcbByTAt9OSjnN7ZzJVPbl8B/FioDRWBond7Z3JvZojU28Xv6dd0YGv7s'
    'w0pNit1Rro+9qtxQ1ibiNlqZHyj8BHyANOvSNNRLJuVmDkXWirmQwAjHnTmnK3Qcg2dOmuQr5DX/XbeNqzxxcqphUO7upijylfOt'
    'VQyKoY91ze41k0XE4H1e+jdn8OuZEZhw2h/UEk9EX5ENn6jAqOPN3c0t33vUgZqYUliDnYogSC2ITb8tbsxdMRnQG5HouYLHVK56'
    'aPClkx5sm/891XpwYw2xF8RIqqDEt9yf+V0xbd2rJBOvjQmPMJ6iLUbaBI440VRaJDd5ZEkMAGd+O8xxMQ+xf/SvPpFM8ytAgxk+'
    'B76xTYv/2Z9FiMC08Au0iXkEaJ72ws/i0Ly55BvZ8bbON3yMrk64WG3JHoQo0xF+1K1YuWjpXxkesseLlj6fPcNlcAKjK2mzKV5E'
    'Qe+ZPdCzWy4+BM3tQybyrUkHYQkJnCUad1a2/ufpnZFy1sFm/SM+o71Sf3qLYFz/BP6RVSnChN5DvuxN+hPZfL4dqubxUIXZAAYx'
    't1dss2NhqBc7BdhbetJwmt/foI8NLAiKYp6D5Rhv1zhdajQta+BlF78=')


def test_a_real_releases_signed_checksums_verify():
    """A signature yt-dlp made for a release, not one made here: the pinned key verifies it and the sums
    give yt-dlp.exe's SHA-256; one changed byte in the sums or the signature is refused."""
    assert hashlib.sha256(REAL_SUMS).hexdigest() == '0d7ec4303a02bcbe66154d478852cdf2e07688d39dc4597316e4424ac4e74356'
    assert hashlib.sha256(REAL_SIGNATURE).hexdigest() == 'f05740ee44224bc5ccd5571ae2b526e91a5c22fdbb5335f1351ba9d928d877cb'
    signature = openpgp.Signature(openpgp.packets(REAL_SIGNATURE)[0][1])
    assert signature.type == 0 and signature.hash_algorithm == 10            # binary document, SHA-512
    assert openpgp.verify(REAL_SUMS, REAL_SIGNATURE, updates.pinned_keys()).fingerprint == updates.KEY_FINGERPRINT
    found = updates.verified_checksums(REAL_SUMS, REAL_SIGNATURE)
    assert len(found) == 19 and found['yt-dlp.exe'] == 'f5389d3698ecde4ef06f4e6b1ce0294fe9ac1396228c8990b8d3416d6d177a7d'
    for at in (0, len(REAL_SUMS) // 2, len(REAL_SUMS) - 2):
        changed = bytearray(REAL_SUMS)
        changed[at] ^= 1
        with pytest.raises(ValueError, match='does not match the data'):
            updates.verified_checksums(bytes(changed), REAL_SIGNATURE)
    changed = bytearray(REAL_SIGNATURE)
    changed[-40] ^= 1
    with pytest.raises(ValueError, match='does not match the data'):
        updates.verified_checksums(REAL_SUMS, bytes(changed))


def test_an_altered_pinned_key_is_refused(monkeypatch):
    monkeypatch.setattr(updates, 'KEY_FINGERPRINT', '0' * 40)
    with pytest.raises(ValueError, match='fingerprint'):
        updates.pinned_keys()


def test_yt_dlps_key_never_verifies_a_test_signature():
    with pytest.raises(ValueError, match="not signed by yt-dlp's release key: not signed by the pinned key"):
        updates.verified_checksums(SUMS, signing_key().sign(SUMS))


@pytest.mark.parametrize('armoured', [False, True])
def test_a_signature_by_the_pinned_key_verifies(armoured):
    key = signing_key()
    keys = openpgp.keys(key.public())
    assert [k.fingerprint for k in keys] == [key.fingerprint]
    assert openpgp.verify(SUMS, key.sign(SUMS, armoured=armoured), keys).fingerprint == key.fingerprint
    assert updates.verified_checksums(SUMS, key.sign(SUMS), keys=keys) == {
        'yt-dlp': '4c5f3e5d0f2c3a1b9e8d7c6b5a4f3e2d1c0b9a8f7e6d5c4b3a2f1e0d9c8b7a69',
        'yt-dlp.exe': '66674953fe251b89f4d08c5f0e35e0728679bd67ab3d7d05c0562af101dd3e7a'}


def test_a_text_signature_hashes_canonical_line_ends():
    key = signing_key()
    keys = openpgp.keys(key.public())
    signature = key.sign(SUMS, kind=0x01)
    assert openpgp.verify(SUMS.replace(b'\n', b'\r\n'), signature, keys)
    assert openpgp.verify(SUMS, signature, keys)


@pytest.mark.parametrize('case, reason', [
    ('data', 'does not match the data'),
    ('value', 'does not match the data'),
    ('other key', 'Not signed by the pinned key'),
    ('no issuer', 'Not signed by the pinned key'),
    ('sha1', 'weak or unknown hash'),
    ('critical', 'critical subpacket 99'),
    ('future', 'dated in the future'),
    ('expired', 'has expired'),
    ('certification', 'Not a signature over a document'),
    ('two', 'Expected one signature packet and nothing else, found packets 2, 2'),
    ('extra packet', 'Expected one signature packet and nothing else, found packets 2, 13'),
    ('key block', 'is a PGP PUBLIC KEY BLOCK, not a PGP SIGNATURE'),
    ('ends otherwise', 'does not end as it begins'),
    ('not ascii', 'not ASCII text'),
    ('not ascii bytes', 'not ASCII text'),
    ('armour', 'armour checksum does not match'),
    ('cut', 'cut short'),
    ('small key', 'shorter than 2048 bits'),
])
def test_anything_else_is_refused_with_a_reason(case, reason):
    key = signing_key()
    keys = openpgp.keys(key.public())
    data, signature, now = SUMS, key.sign(SUMS), 10 ** 9
    if case == 'data':
        data = SUMS.replace(b'yt-dlp.exe', b'yt-dlp.bat')
    elif case == 'value':
        signature = key.sign(SUMS, tamper=True)
    elif case == 'other key':
        signature = signing_key('other').sign(SUMS)
    elif case == 'no issuer':
        signature = key.sign(SUMS, issuer=False)
    elif case == 'sha1':
        signature = key.sign(SUMS, hash_algorithm=2)
    elif case == 'critical':
        signature = key.sign(SUMS, extra=subpacket(99, b'x', critical=True))
    elif case == 'future':
        signature = key.sign(SUMS, created=now + 2 * openpgp.CLOCK_SKEW)
    elif case == 'expired':
        signature = key.sign(SUMS, created=1000, extra=subpacket(3, struct.pack('>I', 60)))
    elif case == 'certification':
        signature = key.sign(SUMS, kind=0x13)
    elif case == 'two':
        signature = key.sign(SUMS) + key.sign(SUMS)
    elif case == 'extra packet':
        signature = key.sign(SUMS) + packet(13, b'x')
    elif case == 'key block':
        signature = armour(openpgp.dearmor(key.sign(SUMS, armoured=True)), 'PUBLIC KEY BLOCK')
    elif case == 'ends otherwise':
        signature = key.sign(SUMS, armoured=True).replace('END PGP SIGNATURE', 'END PGP MESSAGE')
    elif case == 'not ascii':
        signature = key.sign(SUMS, armoured=True).replace('Comment: a test', 'Comment: é')
    elif case == 'not ascii bytes':
        signature = key.sign(SUMS, armoured=True).replace('Comment: a test', 'Comment: é').encode('utf-8')
    elif case == 'armour':
        text = key.sign(SUMS, armoured=True).splitlines()
        checksum = next(i for i, line in enumerate(text) if line.startswith('='))
        text[checksum] = '=AAAA'
        signature = '\n'.join(text)
    elif case == 'cut':
        signature = key.sign(SUMS)[:-20]
    elif case == 'small key':
        small = signing_key('small', 1024)
        keys = openpgp.keys(small.public())
        signature = small.sign(SUMS)
    with pytest.raises(openpgp.SignatureError, match=reason):
        openpgp.verify(data, signature, keys, now=now)


def test_an_unknown_subpacket_that_is_not_critical_is_ignored():
    key = signing_key()
    assert openpgp.verify(SUMS, key.sign(SUMS, extra=subpacket(99, b'x')), openpgp.keys(key.public()))


def test_old_format_packets_and_armour_headers_are_read():
    key = signing_key()
    body = openpgp.packets(key.sign(SUMS))[0][1]
    old = bytes([0x80 | (2 << 2) | 2]) + struct.pack('>I', len(body)) + body      # old format, 4-byte length
    assert openpgp.verify(SUMS, old, openpgp.keys(key.public()))
    assert openpgp.packets(openpgp.dearmor(armour(packet(13, b'x'), 'MESSAGE', checksum=False))) == [(13, b'x')]


def test_checksums_list_only_well_formed_lines():
    key = signing_key()
    sums = SUMS + b'not a checksum line\n' + b'zz' * 32 + b'  bad.exe\n'
    found = updates.verified_checksums(sums, key.sign(sums), keys=openpgp.keys(key.public()))
    assert set(found) == {'yt-dlp', 'yt-dlp.exe'}
