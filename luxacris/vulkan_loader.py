# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Which Vulkan loader (vulkan-1.dll) the player's mpv uses: Windows' own, in System32, wherever there is one;
the one the player's mpv build carries only where Windows has none.

mpv.exe and libplacebo import vulkan-1.dll, so an mpv that finds no loader does not start at all, Direct3D 11
included, and neither does one whose loader lacks a function it imports or is built for another processor type.
For a DLL a program imports, Windows looks in the program's folder, then System32, the 16-bit System folder, the
Windows folder and the working folder (with SafeDllSearchMode off, a registry value: the working folder second), then
the folders on PATH, and loads the first it finds; it does not look further when that one lacks a function. The
build keeps its loader out of mpv.exe's folder, in `vulkan-loader\\` beside it (installer/mpv-patches/build-mpv.sh),
so Windows' own comes first. Where none of those folders has one, prepare() puts the build's folder first on this
process's PATH, which every mpv the player starts inherits (the QProcess of luxacris.backend, the probes, the update
check), and the Renderer line says so (note).

The loader Windows finds is checked against what the build imports from it (needed: the import and delay-load
import tables of mpv.exe and the DLLs beside it; exported: the loader's export table; machine: the processor type
of both; read from the files, nothing is loaded). An old or damaged
one cannot be passed over (no folder the player could add comes before System32), so mpv is not started: the player
says why and that a graphics driver update brings a current loader (problem).

A build without the folder (a stock mpv build, as LUXACRIS_MPV may name) is left as it is: kind 'none' where
Windows has no loader either."""
import os
import struct
from dataclasses import dataclass
from pathlib import Path

DLL = 'vulkan-1.dll'
FOLDER = 'vulkan-loader'      # beside mpv.exe in the player's mpv build
SESSION_MANAGER = r'SYSTEM\CurrentControlSet\Control\Session Manager'     # its SafeDllSearchMode (safe_search)


@dataclass(frozen=True)
class Loader:
    kind: str                 # 'system' (System32's), 'other' (a folder Windows searches before PATH: mpv.exe's own,
    #                           the Windows folder, the working folder), 'bundled' (the mpv build's), 'none', or
    #                           'unusable' (the one Windows finds lacks what mpv imports, or is damaged)
    path: str                 # the vulkan-1.dll mpv loads, '' for 'none'
    missing: tuple = ()       # 'unusable': the functions it lacks
    damage: str = ''          # 'unusable' without `missing`: 'is no readable DLL', 'is for another processor type'


def system_folder() -> Path | None:
    """Windows' System32 folder (GetSystemDirectoryW), None off Windows."""
    return _windows_path('GetSystemDirectoryW')


def windows_folder() -> Path | None:
    """The Windows folder (GetSystemWindowsDirectoryW), None off Windows."""
    return _windows_path('GetSystemWindowsDirectoryW')


def _windows_path(function) -> Path | None:
    if os.name != 'nt':
        return None
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    length = getattr(ctypes.windll.kernel32, function)(buffer, len(buffer))
    return Path(buffer.value) if 0 < length < len(buffer) else None


def safe_search() -> bool:
    """Whether Windows' SafeDllSearchMode is on (its default: the registry value missing or not 0), which puts the
    working folder after the Windows folders; off, it comes right after the program's folder."""
    if os.name != 'nt':
        return True
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SESSION_MANAGER) as key:     # read only
            return winreg.QueryValueEx(key, 'SafeDllSearchMode')[0] != 0
    except OSError:
        return True


def search_folders(mpv) -> list:
    """[(kind, folder)] where Windows looks for a DLL mpv.exe imports, in its order, before PATH: mpv.exe's folder,
    System32, the 16-bit System folder, the Windows folder, the working folder mpv inherits (this process's); the
    working folder second where SafeDllSearchMode is off (safe_search)."""
    folders = [('other', Path(mpv).parent)] if mpv else []
    working = ('other', Path.cwd())
    safe = safe_search()
    if not safe:
        folders.append(working)
    system = system_folder()
    if system is not None:
        folders += [('system', system), ('other', system.parent / 'System')]
    windows = windows_folder()
    if windows is not None:
        folders.append(('other', windows))
    if safe:
        folders.append(working)
    return folders


def bundled(mpv) -> Path | None:
    """The mpv build's own loader beside `mpv` (its vulkan-loader folder), None when it has none."""
    if not mpv:
        return None
    path = Path(mpv).parent / FOLDER / DLL
    return path if path.is_file() else None


# ------------------------------------------------------------------------- import and export tables

class _Image:
    """The parts of a PE file (an .exe or .dll) the tables are read from; ValueError when it is not one."""

    def __init__(self, file):
        self.file = file
        head = self._read(0, 64)
        if head[:2] != b'MZ':
            raise ValueError('not a PE file')
        nt = struct.unpack_from('<I', head, 0x3C)[0]
        header = self._read(nt, 24)
        if header[:4] != b'PE\0\0':
            raise ValueError('not a PE file')
        self.machine = struct.unpack_from('<H', header, 4)[0]     # the processor type: 0x8664 x64, 0x14C x86
        count, optional_size = struct.unpack_from('<H', header, 6)[0], struct.unpack_from('<H', header, 20)[0]
        optional = self._read(nt + 24, optional_size)
        magic = struct.unpack_from('<H', optional, 0)[0]
        if magic not in (0x10B, 0x20B):
            raise ValueError('not a PE file')
        self.wide = magic == 0x20B                            # PE32+: 64-bit thunks
        self.base = struct.unpack_from('<Q', optional, 24)[0] if self.wide else struct.unpack_from('<I', optional, 28)[0]
        at = 112 if self.wide else 96
        self.directories = [struct.unpack_from('<II', optional, at + 8 * i)
                            for i in range(min(struct.unpack_from('<I', optional, at - 4)[0], 16))
                            if at + 8 * i + 8 <= len(optional)]
        table = self._read(nt + 24 + optional_size, 40 * count)
        self.sections = [struct.unpack_from('<IIII', table, 40 * i + 8) for i in range(count)]

    def _read(self, offset, size):
        self.file.seek(offset)
        data = self.file.read(size)
        if len(data) < size:
            raise ValueError('truncated')
        return data

    def read(self, rva, size):
        for virtual_size, address, raw_size, raw in self.sections:
            if address <= rva < address + max(virtual_size, raw_size):
                return self._read(raw + rva - address, size)
        raise ValueError(f'RVA {rva:#x} is in no section')

    def name(self, rva):
        for virtual_size, address, raw_size, raw in self.sections:
            if address <= rva < address + max(virtual_size, raw_size):
                self.file.seek(raw + rva - address)
                data = self.file.read(512)
                if b'\0' not in data:
                    raise ValueError('a name without its end')
                return data[:data.index(b'\0')].decode('ascii', 'replace')
        raise ValueError(f'RVA {rva:#x} is in no section')

    def directory(self, index):
        return self.directories[index] if index < len(self.directories) else (0, 0)


def _names(image, thunks, base=0):
    """The names of an import name table (its by-ordinal entries left out); `base` is taken off entries that are
    addresses (an old-form delay-load table's)."""
    width, by_ordinal = (8, 1 << 63) if image.wide else (4, 1 << 31)
    names = set()
    for j in range(65536):
        value = int.from_bytes(image.read(thunks + width * j, width), 'little')
        if not value:
            return names
        if not value & by_ordinal:
            names.add(image.name(((value - base) & 0x7FFFFFFF) + 2))       # after the 2-byte hint
    raise ValueError('an import list without its end')


def imported(path, dll=DLL) -> set | None:
    """The functions the PE file `path` imports by name from `dll`: its import table, and its delay-load import
    table (loaded at the first call, from the same folders); None when it imports nothing of it. OSError,
    ValueError when the file cannot be read as one."""
    found = None
    with open(path, 'rb') as file:
        image = _Image(file)
        table = image.directory(1)[0]
        for i in range(4096 if table else 0):
            lookup, _, _, name, first = struct.unpack('<IIIII', image.read(table + 20 * i, 20))
            if not (lookup or name or first):
                break
            if image.name(name).lower() == dll.lower():
                found = (found or set()) | _names(image, lookup or first)
        else:
            if table:
                raise ValueError('an import table without its end')
        table = image.directory(13)[0]
        for i in range(4096 if table else 0):
            attributes, name, _, _, names = struct.unpack('<IIIII', image.read(table + 32 * i, 20))
            if not (name or names):
                break
            base = 0 if attributes & 1 else image.base        # the old form: addresses, not RVAs
            if image.name(name - base).lower() == dll.lower():
                found = (found or set()) | _names(image, names - base, base)
        else:
            if table:
                raise ValueError('a delay-load import table without its end')
    return found


def machine(path) -> int | None:
    """The processor type the PE file `path` is built for (its FILE_HEADER.Machine), None when it is no PE file."""
    try:
        with open(path, 'rb') as file:
            return _Image(file).machine
    except (OSError, ValueError):
        return None


def exported(path) -> set:
    """The names the PE file `path` exports (its export table). OSError, ValueError when it cannot be read."""
    with open(path, 'rb') as file:
        image = _Image(file)
        table = image.directory(0)[0]
        if not table:
            return set()
        header = image.read(table, 40)
        count, names = struct.unpack_from('<I', header, 24)[0], struct.unpack_from('<I', header, 32)[0]
        if count > 65536:
            raise ValueError('an export table too large')
        return {image.name(rva) for rva in struct.unpack(f'<{count}I', image.read(names, 4 * count))} if count \
            else set()


_NEEDED = {}                  # (mpv's folder, mpv.exe's time): the functions its build imports from the loader


def needed(mpv) -> frozenset:
    """The functions mpv.exe and the DLLs beside it import by name from vulkan-1.dll (their import tables); empty
    when they import none (a build that links its loader in) or mpv cannot be read."""
    if not mpv:
        return frozenset()
    mpv = Path(mpv)
    try:
        key = (os.path.normcase(str(mpv.resolve())), mpv.stat().st_mtime_ns)
    except OSError:
        return frozenset()
    if key not in _NEEDED:
        names = set()
        for file in [mpv, *sorted(mpv.parent.glob('*.dll'))]:
            try:
                names |= imported(file) or set()
            except (OSError, ValueError):
                continue          # not a readable PE file: Windows will not load it either
        _NEEDED[key] = frozenset(names)
    return _NEEDED[key]


def _missing(path, names) -> tuple | None:
    """The `names` the loader at `path` does not export (sorted), None when it is no readable DLL."""
    try:
        return tuple(sorted(set(names) - exported(path)))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------------- the choice

def choose(mpv, folders=None) -> Loader:
    """The loader `mpv` loads: the first that Windows finds before PATH (`folders`: [(kind, folder)], default
    search_folders(mpv); System32's is kind 'system'), 'unusable' when that one lacks a function the build imports,
    is no readable DLL or is built for another processor type than mpv.exe; else the build's own, else none."""
    needs = needed(mpv)
    for kind, folder in (search_folders(mpv) if folders is None else folders):
        path = Path(folder) / DLL
        if path.is_file():
            if not needs:
                return Loader(kind, str(path))
            missing = _missing(path, needs)
            if missing is None:
                return Loader('unusable', str(path), damage='is no readable DLL')
            if machine(path) != machine(mpv):
                return Loader('unusable', str(path), damage='is for another processor type')
            if missing:
                return Loader('unusable', str(path), missing)
            return Loader(kind, str(path))
    own = bundled(mpv)
    return Loader('bundled', str(own)) if own else Loader('none', '')


def path_value(loader: Loader, path: str) -> str:
    """PATH for an mpv that should load `loader`: `path` as it is, or with the bundled loader's folder first
    (once). The folders Windows searches before PATH have none (choose), so the folder is the first it finds."""
    if loader.kind != 'bundled':
        return path
    folder = str(Path(loader.path).parent)
    parts = [part for part in (path or '').split(os.pathsep) if part]
    rest = [part for part in parts if os.path.normcase(os.path.normpath(part)) != os.path.normcase(folder)]
    return os.pathsep.join([folder, *rest])


_CHOSEN = {}                  # mpv path: the Loader prepare() chose for it in this process
_LAST = []                    # [the Loader prepare() chose last], for this process's own Vulkan probes


def prepare(mpv, folders=None) -> Loader:
    """Choose `mpv`'s loader and, for the build's own, put its folder first on this process's PATH, so that the
    mpv processes the player starts find it (they inherit the environment). Returns the choice (chosen())."""
    loader = choose(mpv, folders)
    if loader.kind == 'bundled':
        os.environ['PATH'] = path_value(loader, os.environ.get('PATH', ''))
    if mpv:
        _CHOSEN[os.path.normcase(str(mpv))] = loader
    _LAST[:] = [loader]
    return loader


def chosen(mpv) -> Loader | None:
    """The loader prepare() chose for `mpv` in this process, None before."""
    return _CHOSEN.get(os.path.normcase(str(mpv))) if mpv else None


def problem(mpv) -> str:
    """Why `mpv` cannot start with the loader Windows gives it ('' when it can, or before prepare()): the user's
    message, which names the loader and the way to a current one."""
    loader = chosen(mpv)
    if loader is None or loader.kind != 'unusable':
        return ''
    if loader.missing:
        more = f' and {len(loader.missing) - 1} more' if len(loader.missing) > 1 else ''
        what = f'is too old: it lacks {loader.missing[0]}{more}'
    else:
        what = f'is damaged: it {loader.damage}'
    return (f"The Vulkan loader Windows gives the video renderer ({loader.path}) {what}, so the renderer cannot "
            "start. Update the graphics driver, then restart the player.")


def note(mpv) -> str:
    """What the Renderer line adds about the loader: when the build's own stands in for Windows', or another
    folder's comes before Windows' own ('' for Windows' own)."""
    loader = chosen(mpv)
    if loader is None:
        return ''
    if loader.kind == 'bundled':
        return "Vulkan loader: the player's own (Windows has none)"
    if loader.kind == 'other':
        return f"Vulkan loader: {loader.path} (not Windows' own)"
    return ''


def describe(mpv) -> str:
    """The loader for a report (diagnostics, the package check, Advanced stats): which one and where."""
    loader = chosen(mpv)
    if loader is None:
        return 'not chosen yet'
    if loader.kind == 'system':
        return f"Windows' own ({loader.path})"
    if loader.kind == 'other':
        return f"{loader.path} (Windows finds it before its own)"
    if loader.kind == 'bundled':
        return f"the player's own ({loader.path}; Windows has none)"
    if loader.kind == 'unusable':
        why = f"lacks {', '.join(loader.missing)}" if loader.missing else loader.damage
        return f"{loader.path}: unusable ({why})"
    return 'none'


def library() -> str:
    """The vulkan-1.dll a Vulkan probe of this process loads, the one mpv would: prepare()'s last choice, else the
    first Windows finds (choose(None)); '' when there is none."""
    loader = _LAST[0] if _LAST else choose(None)
    return loader.path


__all__ = ['DLL', 'FOLDER', 'Loader', 'bundled', 'choose', 'chosen', 'describe', 'exported', 'imported', 'library',
           'machine', 'needed', 'note', 'path_value', 'prepare', 'problem', 'safe_search', 'search_folders',
           'system_folder', 'windows_folder']
