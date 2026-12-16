# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Whether the GPU's matrix cores (Vulkan cooperative matrices) are used, and if not, why.

One decision for every generated shader with a matrix-core variant (Restore and
Double):

* Only under Vulkan: Direct3D 11 (FXC, SM5.0) and OpenGL have no cooperative matrices.
  Nothing is said there; the plain shaders are simply what those APIs run.
* Only on GPUs where the matrix path is known to be fast and stable (ALLOW):
  AMD RDNA 3 and RDNA 4 (WMMA), NVIDIA RTX / Turing and newer (tensor cores). RDNA 1 and 2
  expose VK_KHR_cooperative_matrix without matrix hardware (emulated, slow); Intel Arc
  is untested; GTX cards have no tensor cores.
  Those run the plain shaders, and the player says why.
* Only when the device offers the shape the generators emit: 16x16x16, fp16 A and B,
  fp32 accumulator and result, subgroup scope (vkGetPhysicalDeviceCooperativeMatrix-
  PropertiesKHR), as a compute-stage feature (the matrix passes are compute hooks).

Prefer the first discrete GPU, else the first integrated one. Surface support can
affect libplacebo's choice. For Denoise use limits common to the possible devices.
The probe runs once per session through the Vulkan loader in a child process
(probe_command, PROBE_TIMEOUT). Creating a Vulkan instance loads every implicit
layer (overlays, capture tools), and a crashing one must
not take the player down with it. prefetch() starts the probe in the background at
launch (not when the player is told to use Direct3D 11 or OpenGL), and a decision never
waits for it: while it runs, the DXGI adapter names decide, and prefetch's callback lets
the player apply the picture again once the probe has answered. If the probe finds
nothing (no loader, a crash, a timeout), the DXGI adapter names decide the allow-list
alone, and the device's shape is then left to the shader compile (a failing matrix
shader still falls back visibly). shutdown() ends a probe still running when the player
exits.

A GPU of the allow-list is also checked once per driver (luxacris.matrix_check: the matrix passes'
picture and time against the plain passes'); checked() takes its verdict, and decide() says no,
with the reason, for a GPU whose matrix cores failed it.
"""
from dataclasses import asdict, dataclass, field, replace
import atexit
import functools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading

from . import child_jobs
from .gpu_context import vulkan_context   # re-exported: decide() and its callers read it

AMD, NVIDIA, INTEL = 0x1002, 0x10DE, 0x8086
SHAPE = (16, 16, 16)
EXT = 'VK_KHR_cooperative_matrix'
PROBE_ARG = '--probe-matrix-cores'     # the frozen core's probe mode (scripts/frozen_entry.py)
LOADER_ARG = '--vulkan-loader'          # then the loader the child loads: the one mpv loads (luxacris.vulkan_loader)
PROBE_TIMEOUT = 15.0                   # seconds: instance creation takes well under 1 s
NO_WINDOW = 0x08000000                 # CREATE_NO_WINDOW
SUSPENDED = 0x00000004                 # CREATE_SUSPENDED: resumed once in the Job object (_contain)


@dataclass(frozen=True)
class Device:
    name: str
    vendor: int
    device_id: int = 0
    discrete: bool = True
    extension: bool | None = None    # offers VK_KHR_cooperative_matrix (None: unknown)
    shapes: tuple = field(default=())  # (M, N, K, A, B, C, Result, scope) of the device, if probed
    source: str = 'vulkan'           # 'vulkan' or 'dxgi'
    driver: int = 0                  # Vulkan's driverVersion (0: unknown, as from DXGI)
    shared_memory: int = 0           # maxComputeSharedMemorySize in bytes (0: unknown)
    workgroup_invocations: int = 0   # maxComputeWorkGroupInvocations
    workgroup_size: tuple = ()       # maxComputeWorkGroupSize (x, y, z)


# Allow-list by architecture, from the adapter name (Vulkan or DXGI description).
_AMD_OK = re.compile(r'\bRX\s*(7[3-9]\d\d|9[0-9]\d\d)|\bPRO\s*(W|V)7\d\d\d|\bPRO\s*W9\d\d\d|'
                     r'\bRadeon(?:\s*\(TM\)|\u2122)?\s*(7[4-9]0M|8[0-9]0M|8[0-9]{2}0S)\b|\bAI\s*PRO\s*R9\d\d\d', re.I)
_AMD_OLD = re.compile(r'\bRX\s*(5[0-9]\d\d|6[0-9]\d\d|Vega|[45]\d0)\b|\bRadeon\s*(6[0-9]0M|Vega|Graphics)\b|'
                      r'\bPRO\s*W[56]\d\d\d', re.I)
_NVIDIA_OK = re.compile(r'\bRTX\b|\bTITAN\s*(V|RTX)\b|\bTesla\s*[TVAH]|\b[AHL]\d{1,3}\b', re.I)


def allowed(device):
    """(True, '') where the matrix path is known to be fast and stable, else (False, why)."""
    if device is None:
        return False, 'GPU unknown'
    name = device.name or f'{device.vendor:04x}:{device.device_id:04x}'
    if device.vendor == AMD:
        if _AMD_OK.search(name):
            ok = True
        elif _AMD_OLD.search(name):
            return False, 'AMD before RDNA 3: no matrix cores'
        else:
            return False, f'{name}: untested'
    elif device.vendor == NVIDIA:
        if not _NVIDIA_OK.search(name):
            return False, f'{name}: no tensor cores'
        ok = True
    elif device.vendor == INTEL:
        return False, 'Intel: untested'
    else:
        return False, f'{name}: untested'
    if device.extension is False:
        return False, f'{name} does not offer {EXT}'
    if device.shapes and not any(s[:3] == SHAPE and s[3:7] == (0, 0, 1, 1) and s[7] == 3 for s in device.shapes):
        return False, f'{name} lacks 16x16x16 fp16 matrices'
    return ok, ''


def decide(gpu_context, plugin=''):
    """(use matrix cores, why not): ('', on other APIs: nothing to say there). Never waits
    for the probe: while it runs, the DXGI adapter names decide (prefetch's callback says
    when the probe's answer is there). `plugin` ('restore', 'double'): whose passes are asked
    about; where the self-check found that plugin's matrix passes slower than its plain ones,
    the plain ones run. Without it the GPU's own verdict alone: what a model with no plain
    passes (Double Max) goes by."""
    if not vulkan_context(gpu_context):
        return False, ''
    found = device()
    if found is PENDING:
        found = _dxgi_device()
    ok, why = allowed(found)
    if ok:
        verdict = check_of(found)
        if verdict is not None and not verdict[0]:
            ok, why = False, verdict[1]
        elif plugin in slower_of(found):
            ok, why = False, slower_of(found)[plugin]
    return ok, ('' if ok else f'not used on this GPU: {why}')


# (vendor, device id) -> (driver, ok, why, {plugin: why}): the self-check's verdict (luxacris.matrix_check)
_CHECKS = {}


def checked(vendor, device_id, driver, ok, why='', slower=None):
    """The self-check's verdict for a GPU with its driver (Vulkan's driverVersion): one per GPU, the latest.
    `slower` ({plugin: why}): the plugins whose matrix passes it found slower than their plain ones."""
    _CHECKS[(int(vendor), int(device_id))] = (int(driver), bool(ok), str(why), dict(slower or {}))


def unchecked():
    """No verdict is known any more (matrix_check.recall reads the stored ones afresh)."""
    _CHECKS.clear()


def check_of(device):
    """(ok, why) of the self-check for `device`, or None where it was not checked with this driver. A device
    whose driver is not known (DXGI's names, while the probe runs or where it found nothing) takes its GPU's
    verdict: matrix cores that failed the check do not run for the moment the probe takes."""
    found = _check(device)
    return None if found is None else (found[1], found[2])


def slower_of(device):
    """{plugin: why}: the plugins whose matrix passes the self-check found slower than their plain ones on
    `device` ({} where none, or where it was not checked with this driver; check_of's rule for a device whose
    driver is not known)."""
    found = _check(device)
    return {} if found is None else dict(found[3])


def _check(device):
    if device is None:
        return None
    found = _CHECKS.get((device.vendor, device.device_id))
    if found is None or (device.driver and found[0] != device.driver):
        return None
    return found


PENDING = Device('probe running', 0, source='pending')     # device() while prefetch's probe runs
_PROBE_LOCK = threading.Lock()
_PENDING = threading.Event()        # set while prefetch's probe runs
_LISTENERS = []                     # prefetch callbacks, called once the probe has answered
_CHILD = {}                         # 'proc': the probe's child process while it runs
_CHILD_LOCK = threading.Lock()      # started and recorded as one step (shutdown() never misses it)
_JOB = child_jobs.Job()             # the probe's children (Windows): ended with the player, or on a timeout


def device():
    """The likely Vulkan device with common compute limits (probed once per session), or None; PENDING
    while prefetch()'s probe runs (a caller never waits for it then)."""
    if _PENDING.is_set():
        return PENDING
    with _PROBE_LOCK:
        return _device()


def answered():
    """The probe's Device once it has answered (pick's, or the DXGI names' where it found no device), None
    where it has not run, PENDING while it runs: never starts the probe, never waits for it (Direct3D 11
    reads it for the GPU's type, quality_tiers.video_memory)."""
    if _PENDING.is_set():
        return PENDING
    return _device() if _device.cache_info().currsize else None     # a cache hit only: nothing clears _device here


@functools.lru_cache(maxsize=1)
def makers():
    """The makers (PCI vendor ids) of the PC's graphics adapters as DXGI lists them, software adapters left out:
    read once a session, at once (no Vulkan probe); empty where they cannot be read."""
    try:
        return frozenset(device.vendor for device in _dxgi_adapters())
    except Exception:       # noqa: BLE001 - no DXGI: none known
        return frozenset()


def probe_wanted():
    """The probe answers only for Vulkan: not when the player is told to use another API."""
    return sys.platform == 'win32' and os.environ.get('LUXACRIS_GPU_API', 'auto').lower() not in ('d3d11', 'opengl')


def prefetch(on_done=None):
    """Start the probe in the background (at launch). on_done() is called (on the probe's
    thread) once it has answered; a probe already done or not wanted calls nothing."""
    if on_done is not None:
        _LISTENERS.append(on_done)
    if not probe_wanted() or _PENDING.is_set() or _device.cache_info().currsize:
        return
    _PENDING.set()

    def run():
        try:
            with _PROBE_LOCK:
                _device()
        finally:
            _PENDING.clear()
            for listener in list(_LISTENERS):
                try:
                    listener()
                except Exception:       # noqa: BLE001 - a listener gone with its window
                    pass
    threading.Thread(target=run, name='matrix-cores-probe', daemon=True).start()


def forget(on_done):
    """Drop a prefetch callback (its window closes)."""
    if on_done in _LISTENERS:
        _LISTENERS.remove(on_done)


def shutdown():
    """End a probe child still running (a hung Vulkan layer) as the player exits. If the
    player dies without getting here (a crash), the Job object ends the child (_contain)."""
    with _CHILD_LOCK:
        proc = _CHILD.get('proc')
        if proc is not None and proc.poll() is None:
            _JOB.terminate()            # the probe and what it started
            try:
                proc.kill()
            except OSError:
                pass


def _contain(proc):
    """Put the probe child (started suspended) in a Job object that kills it when the
    player's last handle to the job closes, i.e. when the player exits for any reason, a
    crash included (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE); then let it run. Without a job
    (the calls fail), shutdown() alone ends it. A child that cannot be resumed is killed:
    the probe then finds nothing, and the DXGI names decide."""
    if os.name != 'nt':
        return
    import ctypes
    try:
        _assign(proc)
    except Exception:       # noqa: BLE001 - shutdown() still ends it
        pass
    try:
        ntdll = ctypes.WinDLL('ntdll')
        ntdll.NtResumeProcess.argtypes = (ctypes.c_void_p,)
        if ntdll.NtResumeProcess(ctypes.c_void_p(int(proc._handle))) != 0:
            raise OSError('NtResumeProcess failed')
    except Exception:       # noqa: BLE001
        proc.kill()


def _assign(proc):
    _JOB.assign(int(proc._handle))


atexit.register(shutdown)


@functools.lru_cache(maxsize=1)
def _dxgi_device():
    try:
        return pick(_dxgi_adapters())
    except Exception:       # noqa: BLE001 - no DXGI: unknown
        return None


@functools.lru_cache(maxsize=1)
def _device():
    if sys.platform != 'win32':
        return None
    found = probe_vulkan()      # no loader, no driver, a crash: decided by the adapter names
    if found:
        return _common_limits(pick(found), found)
    try:
        return pick(_dxgi_adapters())
    except Exception:
        return None


def _common_limits(device, devices):
    """The probe has no output surface. Preserve the adapter and its matrix capabilities,
    but require the Denoise workgroup to fit whichever device can present the picture."""
    return replace(device, shared_memory=min(d.shared_memory for d in devices),
                   workgroup_invocations=min(d.workgroup_invocations for d in devices),
                   workgroup_size=tuple(map(min, zip(*(d.workgroup_size for d in devices)))))


def pick(devices):
    """Prefer the first discrete GPU, else the first of the probed adapters."""
    return next((d for d in devices if d.discrete), devices[0] if devices else None)


# ----------------------------------------------------------------------------------- Vulkan
def probe_command():
    """The child process that probes the Vulkan devices: the frozen core's probe mode, or
    this module under the running Python (python.exe for pythonw.exe, so its output has
    somewhere to go), started from the package's parent folder."""
    exe = Path(sys.executable)
    if getattr(sys, 'frozen', False):
        return [str(exe), PROBE_ARG], str(exe.parent)
    if exe.name.lower() == 'pythonw.exe' and exe.with_name('python.exe').is_file():
        exe = exe.with_name('python.exe')
    return [str(exe), '-m', 'luxacris.matrix_cores'], str(Path(__file__).resolve().parent.parent)


def probe_vulkan():
    """The Vulkan devices, probed in a child process ([] when it fails, crashes or takes
    longer than PROBE_TIMEOUT)."""
    from .vulkan_loader import library
    cmd, cwd = probe_command()
    loader = library()          # this process's choice: the child chooses no mpv (config.executable) itself
    if loader:
        cmd += [LOADER_ARG, loader]
    try:
        with _CHILD_LOCK:
            # Started suspended and put in the Job object before it runs at all, so nothing it
            # starts (a venv's python.exe starts the real interpreter) escapes the job.
            proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE,
                                    creationflags=(NO_WINDOW | SUSPENDED) if os.name == 'nt' else 0)
            _contain(proc)
            _CHILD['proc'] = proc
        try:
            out, _ = proc.communicate(timeout=PROBE_TIMEOUT)
        except subprocess.TimeoutExpired:
            # The whole job: a venv's launcher passes its pipes to the interpreter it starts, which
            # would keep communicate() waiting after the launcher alone was killed.
            if not _JOB.terminate():
                proc.kill()
            proc.communicate()
            return []
        finally:
            _CHILD.pop('proc', None)
        if proc.returncode != 0:
            return []
        rows = json.loads(out.decode('utf-8', errors='replace').strip().splitlines()[-1])
        return [Device(r['name'], int(r['vendor']), int(r['device_id']), bool(r['discrete']), r['extension'],
                       tuple(tuple(int(x) for x in s) for s in r['shapes']), 'vulkan', int(r.get('driver') or 0),
                       int(r.get('shared_memory') or 0), int(r.get('workgroup_invocations') or 0),
                       tuple(int(v) for v in (r.get('workgroup_size') or ())))
                for r in rows]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError):
        return []


def probe_main(argv=None):
    """The child's side: the Vulkan devices as one line of JSON on stdout. `argv` (default sys.argv[1:]) names
    the loader to load after LOADER_ARG (probe_vulkan's: the one mpv loads)."""
    argv = sys.argv[1:] if argv is None else argv
    loader = argv[argv.index(LOADER_ARG) + 1] if LOADER_ARG in argv[:-1] else ''
    try:
        found = _vulkan_devices(loader)
    except Exception:          # noqa: BLE001 - no loader or driver: nothing found
        found = []
    sys.stdout.write(json.dumps([asdict(d) for d in found]) + '\n')
    sys.stdout.flush()
    return 0


def _device_properties(data):
    driver, vendor, device_id, kind = (int.from_bytes(data[o:o + 4], 'little') for o in (4, 8, 12, 16))
    if kind == 4:      # VK_PHYSICAL_DEVICE_TYPE_CPU, excluded by mpv with gpu-sw off
        return None
    name = data[20:276].split(b'\0', 1)[0].decode(errors='replace')
    # Offsets in limits on the 64-bit VkPhysicalDeviceProperties ABI.
    shared_memory, invocations, size = 0, 0, ()
    if sys.maxsize > 2**32:
        shared_memory = int.from_bytes(data[512:516], 'little')
        invocations = int.from_bytes(data[528:532], 'little')
        size = tuple(int.from_bytes(data[o:o + 4], 'little') for o in (532, 536, 540))
    return driver, vendor, device_id, kind, name, shared_memory, invocations, size


def _vulkan_devices(loader=''):
    import ctypes as C
    from .vulkan_loader import library
    vk = C.WinDLL(loader or library() or 'vulkan-1.dll')     # the loader mpv loads (luxacris.vulkan_loader)
    gipa = vk.vkGetInstanceProcAddr
    gipa.restype, gipa.argtypes = C.c_void_p, [C.c_void_p, C.c_char_p]

    class AppInfo(C.Structure):
        _fields_ = [('sType', C.c_uint32), ('pNext', C.c_void_p), ('pApplicationName', C.c_char_p),
                    ('applicationVersion', C.c_uint32), ('pEngineName', C.c_char_p), ('engineVersion', C.c_uint32),
                    ('apiVersion', C.c_uint32)]

    class InstanceInfo(C.Structure):
        _fields_ = [('sType', C.c_uint32), ('pNext', C.c_void_p), ('flags', C.c_uint32),
                    ('pApplicationInfo', C.POINTER(AppInfo)), ('enabledLayerCount', C.c_uint32),
                    ('ppEnabledLayerNames', C.c_void_p), ('enabledExtensionCount', C.c_uint32),
                    ('ppEnabledExtensionNames', C.c_void_p)]

    class MatrixProps(C.Structure):
        _fields_ = [('sType', C.c_uint32), ('pNext', C.c_void_p), ('M', C.c_uint32), ('N', C.c_uint32),
                    ('K', C.c_uint32), ('A', C.c_uint32), ('B', C.c_uint32), ('C', C.c_uint32), ('R', C.c_uint32),
                    ('saturating', C.c_uint32), ('scope', C.c_uint32)]

    app = AppInfo(0, None, b'luxacris-probe', 1, b'luxacris', 1, (1 << 22) | (1 << 12))      # Vulkan 1.1
    info = InstanceInfo(1, None, 0, C.pointer(app), 0, None, 0, None)
    create = C.WINFUNCTYPE(C.c_int32, C.POINTER(InstanceInfo), C.c_void_p, C.POINTER(C.c_void_p))(
        gipa(None, b'vkCreateInstance'))
    inst = C.c_void_p()
    if create(C.byref(info), None, C.byref(inst)) != 0:
        return []

    def fn(name, *args):
        addr = gipa(inst, name)
        return C.WINFUNCTYPE(C.c_int32, *args)(addr) if addr else None
    out, others = [], []
    try:
        enum = fn(b'vkEnumeratePhysicalDevices', C.c_void_p, C.POINTER(C.c_uint32), C.c_void_p)
        props_fn = fn(b'vkGetPhysicalDeviceProperties', C.c_void_p, C.c_void_p)
        exts_fn = fn(b'vkEnumerateDeviceExtensionProperties', C.c_void_p, C.c_char_p, C.POINTER(C.c_uint32), C.c_void_p)
        mat_fn = fn(b'vkGetPhysicalDeviceCooperativeMatrixPropertiesKHR', C.c_void_p, C.POINTER(C.c_uint32), C.c_void_p)
        n = C.c_uint32()
        if enum(inst, C.byref(n), None) != 0:
            return []
        devs = (C.c_void_p * n.value)()
        if enum(inst, C.byref(n), devs) != 0:
            return []                 # incomplete device list
        for pd in devs[:n.value]:
            raw = C.create_string_buffer(4096)              # VkPhysicalDeviceProperties (824 bytes)
            props_fn(pd, raw)
            properties = _device_properties(raw.raw)
            if properties is None:
                continue
            driver, vendor, dev_id, kind, name, shared_memory, invocations, size = properties
            if kind not in (1, 2):     # matrix checks use only integrated and discrete GPUs
                others.append(Device(name, vendor, shared_memory=shared_memory,
                                     workgroup_invocations=invocations, workgroup_size=size))
                continue
            m = C.c_uint32()
            exts_fn(pd, None, C.byref(m), None)
            ext = (C.c_char * (260 * m.value))()
            exts_fn(pd, None, C.byref(m), ext)
            names = {bytes(ext[i * 260:i * 260 + 256]).split(b'\0', 1)[0].decode() for i in range(m.value)}
            has = EXT in names
            shapes = ()
            if has and mat_fn:
                k = C.c_uint32()
                mat_fn(pd, C.byref(k), None)
                arr = (MatrixProps * k.value)()
                for p in arr:
                    p.sType = 1000506001                     # VK_STRUCTURE_TYPE_COOPERATIVE_MATRIX_PROPERTIES_KHR
                mat_fn(pd, C.byref(k), arr)
                shapes = tuple((p.M, p.N, p.K, p.A, p.B, p.C, p.R, p.scope) for p in arr[:k.value])
            out.append(Device(name, vendor, dev_id, kind == 2, has, shapes, 'vulkan', driver, shared_memory, invocations, size))
    finally:
        destroy = gipa(inst, b'vkDestroyInstance')
        if destroy:
            C.WINFUNCTYPE(None, C.c_void_p, C.c_void_p)(destroy)(inst, None)
    if others:
        return [_common_limits(d, [d, *others]) for d in out]
    return out


# ------------------------------------------------------------------------------------- DXGI
DISCRETE_MIN = 512 << 20    # bytes of dedicated memory


def discrete_by_memory(memories):
    """Which DXGI adapters count as discrete (DXGI does not say): at least DISCRETE_MIN of
    dedicated memory and the most of them all, as an integrated GPU may report a carve-out of
    512 MB as dedicated."""
    top = max(memories, default=0)
    return [memory >= DISCRETE_MIN and memory == top for memory in memories]


def _dxgi_adapters():
    import ctypes as C
    from ctypes import wintypes as W
    from .display_probe import GUID, _guid, _method, _release

    class Desc1(C.Structure):
        _fields_ = [('Description', W.WCHAR * 128), ('VendorId', W.UINT), ('DeviceId', W.UINT),
                    ('SubSysId', W.UINT), ('Revision', W.UINT), ('DedicatedVideoMemory', C.c_size_t),
                    ('DedicatedSystemMemory', C.c_size_t), ('SharedSystemMemory', C.c_size_t),
                    ('Luid', C.c_uint64), ('Flags', W.UINT)]
    factory = C.c_void_p()
    create = C.WinDLL('dxgi').CreateDXGIFactory1      # own DLL object: its argtypes stay here
    create.argtypes = [C.POINTER(GUID), C.POINTER(C.c_void_p)]
    if create(C.byref(_guid('770aae78-f26f-4dba-a829-253c83d1b387')), C.byref(factory)) < 0 or not factory:
        return []
    found = []
    try:
        enum1 = _method(factory, 12, C.c_long, C.c_uint, C.POINTER(C.c_void_p))
        for i in range(16):
            adapter = C.c_void_p()
            if enum1(factory, i, C.byref(adapter)) < 0 or not adapter:
                break
            try:
                desc = Desc1()
                if _method(adapter, 10, C.c_long, C.POINTER(Desc1))(adapter, C.byref(desc)) >= 0 and not desc.Flags & 2:
                    found.append((desc.Description, desc.VendorId, desc.DeviceId, desc.DedicatedVideoMemory))
            finally:
                _release(adapter)
    finally:
        _release(factory)
    discrete = discrete_by_memory([memory for *_, memory in found])
    return [Device(name, vendor, device, flag, None, (), 'dxgi')
            for (name, vendor, device, _), flag in zip(found, discrete)]


if __name__ == '__main__':
    sys.exit(probe_main())
