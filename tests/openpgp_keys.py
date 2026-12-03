# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""OpenPGP test keys and signatures (RFC 4880 version 4, RSA), made here for the tests of
luxacris.openpgp and of yt-dlp's signed checksums: never yt-dlp's key, which only verifies."""
import base64
from functools import lru_cache
import hashlib
import struct

from luxacris.openpgp import crc24


def packet(tag, body):
    """A new-format packet (five-byte length)."""
    return bytes([0xC0 | tag, 0xFF]) + struct.pack('>I', len(body)) + body


def mpi(value):
    bits = value.bit_length()
    return struct.pack('>H', bits) + value.to_bytes((bits + 7) // 8, 'big')


def subpacket(kind, body, critical=False):
    data = bytes([kind | (0x80 if critical else 0)]) + body
    return bytes([len(data)]) + data


def armour(data, kind='SIGNATURE', checksum=True):
    text = base64.b64encode(data).decode()
    lines = [f'-----BEGIN PGP {kind}-----', 'Comment: a test', '']
    lines += [text[i:i + 64] for i in range(0, len(text), 64)]
    if checksum:
        lines.append('=' + base64.b64encode(crc24(data).to_bytes(3, 'big')).decode())
    lines.append(f'-----END PGP {kind}-----')
    return '\n'.join(lines) + '\n'


class TestKey:
    """An RSA key pair: ``public()`` its armoured key block, ``sign(data)`` a detached signature."""
    __test__ = False

    def __init__(self, bits=2048, created=0):
        from Cryptodome.PublicKey import RSA
        self.rsa = RSA.generate(bits)
        self.body = b'\x04' + struct.pack('>I', created) + b'\x01' + mpi(self.rsa.n) + mpi(self.rsa.e)
        self.fingerprint = hashlib.sha1(b'\x99' + struct.pack('>H', len(self.body)) + self.body).hexdigest().upper()

    def public(self, armoured=True):
        data = packet(6, self.body) + packet(13, b'Test signer <test@example.invalid>')
        return armour(data, 'PUBLIC KEY BLOCK') if armoured else data

    def sign(self, data, created=0, hash_algorithm=8, kind=0x00, extra=b'', armoured=False, issuer=True,
             tamper=False):
        from Cryptodome.Hash import SHA1, SHA256, SHA512
        from Cryptodome.Signature import pkcs1_15
        hashed = subpacket(2, struct.pack('>I', created)) + extra
        if issuer:
            hashed += subpacket(33, b'\x04' + bytes.fromhex(self.fingerprint))
        part = bytes([4, kind, 1, hash_algorithm]) + struct.pack('>H', len(hashed)) + hashed
        payload = bytes(data)
        if kind == 0x01:
            payload = payload.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        algorithm = {2: SHA1, 8: SHA256, 10: SHA512}[hash_algorithm]
        digest = algorithm.new(payload + part + b'\x04\xff' + struct.pack('>I', len(part)))
        value = pkcs1_15.new(self.rsa).sign(digest)
        if tamper:
            value = bytes([value[0] ^ 1]) + value[1:]
        unhashed = subpacket(16, bytes.fromhex(self.fingerprint[-16:])) if issuer else b''
        body = part + struct.pack('>H', len(unhashed)) + unhashed + digest.digest()[:2] + \
            mpi(int.from_bytes(value, 'big'))
        signature = packet(2, body)
        return armour(signature) if armoured else signature


@lru_cache(maxsize=4)
def signing_key(name='release', bits=2048):
    """One key per name for the session (RSA generation takes a moment)."""
    return TestKey(bits)
