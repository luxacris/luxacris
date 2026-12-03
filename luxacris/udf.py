# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Files inside a Blu-ray disc image (a UDF file system, ECMA-167 / OSTA UDF up to 2.60), read
without mounting it: a directory's names and a file's first bytes.

A UHD Blu-ray's Dolby Vision enhancement layer comes on a transport stream of its own that only
its clip's header names (media_colour, design 11.18); mpv plays the image through libbluray and
says nothing of it. This reader follows the anchor at sector 256, the main volume descriptor
sequence (partitions and the logical volume with its partition maps, a UDF 2.50 metadata
partition included), the file set and the directories down to the file. It reads only what it
needs and never raises: anything it does not follow is None.
"""
import struct

SECTOR = 2048
MAX_DESCRIPTORS = 64          # descriptors of a volume descriptor sequence read
MAX_DIRECTORY = 1 << 20       # bytes of a directory read
MAX_EXTENTS = 4096            # allocation descriptors followed per file


class Image:
    """A UDF image opened for reading (a binary file object), or ValueError."""

    def __init__(self, f):
        self.f, self._dirs = f, {}
        anchor = self._sector(256)
        if _tag(anchor) != 2:
            raise ValueError('no UDF anchor')
        length, location = struct.unpack_from('<II', anchor, 16)
        self.partitions, maps, fsd = {}, [], None
        for n in range(min(length // SECTOR, MAX_DESCRIPTORS)):
            d = self._sector(location + n)
            kind = _tag(d)
            if kind == 5:                                   # partition descriptor
                number, = struct.unpack_from('<H', d, 22)
                self.partitions[number] = struct.unpack_from('<I', d, 188)[0]
            elif kind == 6:                                 # logical volume descriptor
                if struct.unpack_from('<I', d, 212)[0] != SECTOR:
                    raise ValueError('logical block size')
                fsd = struct.unpack_from('<IIH', d, 248)    # long_ad: length, block, partition ref
                count, = struct.unpack_from('<I', d, 268)
                at = 440
                for _ in range(min(count, 8)):
                    kind_, size = d[at], d[at + 1]
                    if kind_ == 1:
                        maps.append(('physical', struct.unpack_from('<H', d, at + 4)[0], None))
                    elif kind_ == 2 and d[at + 5:at + 28].startswith(b'*UDF Metadata Partition'):
                        number, file_at = struct.unpack_from('<HI', d, at + 38)
                        maps.append(('metadata', number, file_at))
                    else:
                        maps.append(('other', None, None))
                    at += size or 6
            elif kind == 8:                                 # terminating descriptor
                break
        if fsd is None or not maps:
            raise ValueError('no logical volume')
        self.maps = maps
        self.metadata = {}
        for ref, (kind, number, file_at) in enumerate(maps):
            if kind == 'metadata':                          # the metadata file's extents, in its partition
                entry = self._block(self._physical(number, file_at))
                self.metadata[ref] = [(length, block) for length, block, _ in self._extents(entry, ref_of=None,
                                                                                         physical=number)]
        root = self._read_block(fsd[2], fsd[1])
        if _tag(root) != 256:
            raise ValueError('no file set')
        self.root = struct.unpack_from('<IIH', root, 400)

    def _sector(self, n):
        self.f.seek(n * SECTOR)
        data = self.f.read(SECTOR)
        if len(data) != SECTOR:
            raise ValueError('short read')
        return data

    def _block(self, sector):
        return self._sector(sector)

    def _physical(self, number, block):
        if number not in self.partitions:
            raise ValueError('partition')
        return self.partitions[number] + block

    def _address(self, ref, block):
        """The image sector of logical block `block` in partition reference `ref`."""
        kind, number, _ = self.maps[ref]
        if kind == 'physical':
            return self._physical(number, block)
        if kind == 'metadata':
            at = block
            for length, start in self.metadata[ref]:
                blocks = (length + SECTOR - 1) // SECTOR
                if at < blocks:
                    return self._physical(number, start + at)
                at -= blocks
        raise ValueError('block')

    def _read_block(self, ref, block):
        return self._sector(self._address(ref, block))

    def _extents(self, entry, ref_of, physical=None):
        """[(length, block, partition ref)] of a (extended) file entry's allocation descriptors; an
        embedded file is [(length, -1, data)]. Short descriptors are in the entry's own partition
        (`ref_of`, or the physical partition `physical` for the metadata file)."""
        kind = _tag(entry)
        if kind == 261:
            ea, ad, at = struct.unpack_from('<I', entry, 168)[0], struct.unpack_from('<I', entry, 172)[0], 176
        elif kind == 266:
            ea, ad, at = struct.unpack_from('<I', entry, 208)[0], struct.unpack_from('<I', entry, 212)[0], 216
        else:
            raise ValueError('not a file entry')
        flags = struct.unpack_from('<H', entry, 34)[0] & 7
        size = struct.unpack_from('<Q', entry, 56)[0]
        data = entry[at + ea:at + ea + ad]
        if flags == 3:
            return [(size, -1, data)]
        out, step = [], 8 if flags == 0 else 16 if flags == 1 else None
        if step is None:
            raise ValueError('allocation descriptors')
        for i in range(0, min(len(data), step * MAX_EXTENTS) - step + 1, step):
            length, block = struct.unpack_from('<II', data, i)
            if length & 0x3FFFFFFF == 0:
                break
            if length >> 30:                                # not recorded: no data here
                continue
            ref = struct.unpack_from('<H', data, i + 8)[0] if step == 16 else ref_of
            out.append((length & 0x3FFFFFFF, block, ref))
        if physical is not None:
            return [(length, block, physical) for length, block, _ in out]
        return out

    def _entry(self, icb):
        length, block, ref = icb
        entry = self._read_block(ref, block)
        if _tag(entry) not in (261, 266):
            raise ValueError('not a file entry')
        return entry, ref

    def _read(self, icb, limit):
        entry, ref = self._entry(icb)
        size = struct.unpack_from('<Q', entry, 56)[0]
        want, out = min(size, limit), bytearray()
        for length, block, where in self._extents(entry, ref):
            if block == -1:
                return bytes(where[:want])
            sector = self._address(where, block)
            self.f.seek(sector * SECTOR)
            out += self.f.read(min(length, want - len(out)))
            if len(out) >= want:
                break
        return bytes(out[:want])

    def _children(self, icb):
        """{name: (icb, is directory)} of a directory (read once per image)."""
        if icb in self._dirs:
            return self._dirs[icb]
        data = self._read(icb, MAX_DIRECTORY)
        out, at = {}, 0
        while at + 38 <= len(data):
            if struct.unpack_from('<H', data, at)[0] != 257:
                break
            flags, name_len = data[at + 18], data[at + 19]
            child = struct.unpack_from('<IIH', data, at + 20)
            use_len, = struct.unpack_from('<H', data, at + 36)
            raw = data[at + 38 + use_len:at + 38 + use_len + name_len]
            if not flags & 12 and raw:                      # not the parent entry, not deleted
                out[_name(raw)] = (child, bool(flags & 2))
            at += (38 + use_len + name_len + 3) & ~3
        self._dirs[icb] = out
        return out

    def find(self, path):
        """(icb, is directory) of `path` ('BDMV/STREAM/00001.m2ts'), names compared without case."""
        icb, folder = self.root, True
        for part in [p for p in path.replace('\\', '/').split('/') if p]:
            if not folder:
                raise ValueError('not a directory')
            children = {k.upper(): v for k, v in self._children(icb).items()}
            if part.upper() not in children:
                raise ValueError('not found')
            icb, folder = children[part.upper()]
        return icb, folder

    def listdir(self, path):
        icb, folder = self.find(path)
        if not folder:
            raise ValueError('not a directory')
        return sorted(self._children(icb))

    def read(self, path, limit):
        icb, folder = self.find(path)
        if folder:
            raise ValueError('a directory')
        return self._read(icb, limit)


def _tag(data):
    return struct.unpack_from('<H', data, 0)[0] if len(data) >= 16 else None


def _name(raw):
    if raw[0] == 16:
        return raw[1:len(raw) - (len(raw) - 1) % 2].decode('utf-16-be', 'replace')
    return raw[1:].decode('latin-1')


def listdir(image, path):
    """The names in a directory of the disc image file `image`, or None."""
    try:
        with open(image, 'rb') as f:
            return Image(f).listdir(path)
    except (OSError, ValueError, struct.error, IndexError, KeyError):
        return None


def read(image, path, limit):
    """At most `limit` first bytes of a file inside the disc image file `image`, or None."""
    try:
        with open(image, 'rb') as f:
            return Image(f).read(path, limit)
    except (OSError, ValueError, struct.error, IndexError, KeyError):
        return None
