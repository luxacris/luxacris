# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A small OpenPGP check: is a detached signature over some bytes made by one of a few pinned
RSA keys (RFC 4880, version 4 keys and signatures)?

It is what yt-dlp's releases need and no more: yt-dlp signs its SHA2-256SUMS with one RSA key
(``gpg --detach-sign``), published as
its ``public.key``. The keys are pinned (the caller holds them in the repository), so there is no
web of trust, no key server and no expiry of the pinned key; the signature itself must be a
binary or text document signature (types 0x00, 0x01) by a pinned key, with SHA-256 or a stronger
hash, every critical subpacket of its signed (hashed) area understood, not expired, and created no
later than ``now`` (a day of clock skew allowed). Anything else is refused with a reason (``SignatureError``).

RSA PKCS#1 v1.5 itself is pycryptodomex's (``Cryptodome.Signature.pkcs1_15``), already in the
runtime for the mpv updater's Ed25519.
"""
import base64
import hashlib
import struct
import time

# Hash algorithms (RFC 4880 9.4) accepted on a signature: SHA-1 and MD5 are refused.
HASHES = {8: 'SHA256', 9: 'SHA384', 10: 'SHA512', 11: 'SHA224'}
RSA_ALGORITHMS = (1, 3)        # RSA (encrypt or sign), RSA sign-only
MIN_RSA_BITS = 2048
CLOCK_SKEW = 24 * 3600         # a signature "from the future" by up to a day still counts
# Hashed subpackets this check understands (others are fine unless marked critical).
CREATION, EXPIRATION, ISSUER, ISSUER_FINGERPRINT = 2, 3, 16, 33
KNOWN_SUBPACKETS = {CREATION, EXPIRATION, ISSUER, ISSUER_FINGERPRINT}


class SignatureError(ValueError):
    """The signature does not verify; the message says why."""


def crc24(data):
    crc = 0xB704CE
    for byte in data:
        crc ^= byte << 16
        for _ in range(8):
            crc <<= 1
            if crc & 0x1000000:
                crc ^= 0x1864CFB
    return crc & 0xFFFFFF


def dearmor(data, kind=None):
    """The binary packets of ASCII-armoured ``data`` (bytes or str); binary data as it is.
    The armour's checksum, when present, must match; ``kind`` (such as 'SIGNATURE'), when
    given, is the block type the armour must have. Armour that is not ASCII is refused."""
    if isinstance(data, str):
        try:
            data = data.encode('ascii', 'strict')
        except UnicodeEncodeError:
            raise SignatureError('The armoured block is not ASCII text') from None
    if not data.lstrip().startswith(b'-----BEGIN PGP '):
        return bytes(data)
    try:
        lines = data.decode('ascii').replace('\r', '').split('\n')
    except UnicodeDecodeError:
        raise SignatureError('The armoured block is not ASCII text') from None
    try:
        start = next(i for i, line in enumerate(lines) if line.startswith('-----BEGIN PGP '))
        end = next(i for i, line in enumerate(lines) if i > start and line.startswith('-----END PGP '))
    except StopIteration:
        raise SignatureError('The armoured block is not complete') from None
    block = lines[start].strip()[len('-----BEGIN PGP '):].removesuffix('-----')
    if lines[end].strip() != f'-----END PGP {block}-----':
        raise SignatureError('The armoured block does not end as it begins')
    if kind is not None and block != kind:
        raise SignatureError(f'The armoured block is a PGP {block}, not a PGP {kind}')
    body = lines[start + 1:end]
    # Armour headers (Version:, Comment:) end at the first empty line.
    if '' in body:
        body = body[body.index('') + 1:]
    checksum = None
    if body and body[-1].startswith('='):
        checksum, body = body[-1][1:], body[:-1]
    try:
        binary = base64.b64decode(''.join(line.strip() for line in body), validate=True)
    except ValueError:
        raise SignatureError('The armoured block is not valid base64') from None
    if checksum is not None:
        try:
            expected = int.from_bytes(base64.b64decode(checksum, validate=True), 'big')
        except ValueError:
            raise SignatureError('The armour checksum is not valid base64') from None
        if crc24(binary) != expected:
            raise SignatureError('The armour checksum does not match')
    return binary


def packets(data):
    """[(tag, body)] of binary OpenPGP data (old and new packet formats; indeterminate and
    partial lengths are refused: keys and detached signatures never need them)."""
    found, at = [], 0
    while at < len(data):
        header = data[at]
        if not header & 0x80:
            raise SignatureError('Not OpenPGP data')
        if header & 0x40:                       # new format
            tag = header & 0x3F
            first = _byte(data, at + 1)
            if first < 192:
                length, at = first, at + 2
            elif first < 224:
                length, at = ((first - 192) << 8) + _byte(data, at + 2) + 192, at + 3
            elif first == 255:
                length, at = struct.unpack('>I', _take(data, at + 2, 4))[0], at + 6
            else:
                raise SignatureError('Partial packet lengths are not supported')
        else:                                    # old format
            tag, kind = (header >> 2) & 0x0F, header & 0x03
            if kind == 3:
                raise SignatureError('Indeterminate packet lengths are not supported')
            size = 1 << kind
            length = int.from_bytes(_take(data, at + 1, size), 'big')
            at += 1 + size
        found.append((tag, _take(data, at, length)))
        at += length
    return found


def _byte(data, at):
    if at >= len(data):
        raise SignatureError('The OpenPGP data is cut short')
    return data[at]


def _take(data, at, size):
    if at + size > len(data):
        raise SignatureError('The OpenPGP data is cut short')
    return data[at:at + size]


def _mpi(data, at):
    """(integer, its bytes, next offset) of the multiprecision integer at ``at``."""
    bits = struct.unpack('>H', _take(data, at, 2))[0]
    size = (bits + 7) // 8
    raw = _take(data, at + 2, size)
    return int.from_bytes(raw, 'big'), raw, at + 2 + size


class PublicKey:
    """A version 4 RSA public key or subkey packet: ``fingerprint`` (40 hex digits, upper case),
    ``key_id`` (its last 16), ``n``, ``e``, ``bits``."""

    def __init__(self, body):
        if not body or body[0] != 4:
            raise SignatureError('Only version 4 keys are supported')
        self.created = struct.unpack('>I', _take(body, 1, 4))[0]
        self.algorithm = _byte(body, 5)
        if self.algorithm not in RSA_ALGORITHMS:
            raise SignatureError(f'Key algorithm {self.algorithm} is not RSA')
        self.n, _, at = _mpi(body, 6)
        self.e, _, at = _mpi(body, at)
        self.bits = self.n.bit_length()
        self.fingerprint = hashlib.sha1(b'\x99' + struct.pack('>H', len(body)) + body).hexdigest().upper()
        self.key_id = self.fingerprint[-16:]


def keys(data):
    """Every RSA key and subkey in an armoured or binary key block (other packets ignored;
    keys of other algorithms are skipped)."""
    found = []
    for tag, body in packets(dearmor(data)):
        if tag in (6, 14):
            try:
                found.append(PublicKey(body))
            except SignatureError:
                continue
    return found


class Signature:
    """A version 4 signature packet."""

    def __init__(self, body):
        if not body or body[0] != 4:
            raise SignatureError('Only version 4 signatures are supported')
        self.type, self.algorithm, self.hash_algorithm = _byte(body, 1), _byte(body, 2), _byte(body, 3)
        hashed_size = struct.unpack('>H', _take(body, 4, 2))[0]
        self.hashed_part = _take(body, 0, 6 + hashed_size)      # what the trailer hashes
        self.hashed = _subpackets(_take(body, 6, hashed_size))
        at = 6 + hashed_size
        unhashed_size = struct.unpack('>H', _take(body, at, 2))[0]
        self.unhashed = _subpackets(_take(body, at + 2, unhashed_size))
        at += 2 + unhashed_size
        self.left16 = _take(body, at, 2)
        self.value, self.raw, _ = _mpi(body, at + 2)

    def issuers(self):
        """The key ids and fingerprints the signature names (hashed or not: either only selects a
        key, the RSA check decides)."""
        names = set()
        for kind, _, data in self.hashed + self.unhashed:
            if kind == ISSUER and len(data) == 8:
                names.add(data.hex().upper())
            elif kind == ISSUER_FINGERPRINT and len(data) == 21 and data[0] == 4:
                names.add(data[1:].hex().upper())
        return names


def _subpackets(data):
    """[(type, critical, body)]."""
    found, at = [], 0
    while at < len(data):
        first = data[at]
        if first < 192:
            length, at = first, at + 1
        elif first < 255:
            length, at = ((first - 192) << 8) + _byte(data, at + 1) + 192, at + 2
        else:
            length, at = struct.unpack('>I', _take(data, at + 1, 4))[0], at + 5
        if length < 1:
            raise SignatureError('An empty signature subpacket')
        body = _take(data, at, length)
        found.append((body[0] & 0x7F, bool(body[0] & 0x80), body[1:]))
        at += length
    return found


def _canonical_text(data):
    return data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')


def verify(data, signature, pinned, now=None):
    """The pinned key (a PublicKey of ``pinned``) whose detached ``signature`` (armoured or
    binary) signs ``data``; SignatureError otherwise, saying why."""
    found = packets(dearmor(signature, 'SIGNATURE'))
    # A detached signature is one signature packet (tag 2) and nothing else.
    if len(found) != 1 or found[0][0] != 2:
        tags = ', '.join(str(tag) for tag, _ in found) or 'none'
        raise SignatureError(f'Expected one signature packet and nothing else, found packets {tags}')
    sig = Signature(found[0][1])
    if sig.type not in (0x00, 0x01):
        raise SignatureError('Not a signature over a document')
    return check(sig, _canonical_text(data) if sig.type == 0x01 else bytes(data), pinned, now)


def check(sig, payload, pinned, now=None):
    """The key of ``pinned`` that made Signature ``sig`` over ``payload`` (the bytes its type
    hashes before the signature's own fields: the document for 0x00, a key and user id for a
    certification); SignatureError otherwise."""
    from Cryptodome.Hash import SHA224, SHA256, SHA384, SHA512
    from Cryptodome.PublicKey import RSA
    from Cryptodome.Signature import pkcs1_15
    now = time.time() if now is None else now
    if sig.algorithm not in RSA_ALGORITHMS:
        raise SignatureError('Not an RSA signature')
    if sig.hash_algorithm not in HASHES:
        raise SignatureError('The signature uses a weak or unknown hash')
    created = expires = None
    for kind, critical, body in sig.hashed:
        if kind == CREATION and len(body) == 4:
            created = struct.unpack('>I', body)[0]
        elif kind == EXPIRATION and len(body) == 4:
            expires = struct.unpack('>I', body)[0]
        elif critical and kind not in KNOWN_SUBPACKETS:
            raise SignatureError(f'The signature has a critical subpacket {kind} this check does not know')
    if created is None:
        raise SignatureError('The signature has no creation time')
    if created > now + CLOCK_SKEW:
        raise SignatureError('The signature is dated in the future')
    if expires and created + expires < now:
        raise SignatureError('The signature has expired')
    names = sig.issuers()
    candidates = [key for key in pinned if key.key_id in names or key.fingerprint in names]
    if not candidates:
        raise SignatureError('Not signed by the pinned key')
    trailer = b'\x04\xff' + struct.pack('>I', len(sig.hashed_part))
    digest = {'SHA256': SHA256, 'SHA384': SHA384, 'SHA512': SHA512, 'SHA224': SHA224}[
        HASHES[sig.hash_algorithm]].new(bytes(payload) + sig.hashed_part + trailer)
    if digest.digest()[:2] != sig.left16:
        raise SignatureError('The signature does not match the data')
    candidates = [key for key in candidates if key.bits >= MIN_RSA_BITS]
    if not candidates:
        raise SignatureError(f'The signing key is shorter than {MIN_RSA_BITS} bits')
    for key in candidates:
        size = (key.bits + 7) // 8
        if len(sig.raw) > size:
            continue
        try:
            pkcs1_15.new(RSA.construct((key.n, key.e))).verify(digest, sig.raw.rjust(size, b'\0'))
            return key
        except (ValueError, TypeError):
            continue
    raise SignatureError('The signature does not match the data')
