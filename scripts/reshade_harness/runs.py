# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""The cases of hooked.py, run in the process ReShade was loaded into (no numpy: pixels are bytes).

Per case: a swapchain of the case's format on an off-screen window, the input written into the
back buffer, frames presented until ReShade's start-up banner has gone (`settle` seconds, 5 s in
ReShade 6.8.0), then the checks:
  equality  the presented frame against the add-on's passes run directly (standalone.Runner) on
            the same input with the same frame number: identical bytes expected
  off       the add-on switched off: the frame is presented unchanged
  timing    the add-on's own GPU time (its timestamp queries) and CPU time per frame, unpaced
            and paced at each of the case's `paces` (frames per second)
  latency   time from the Present call to the frame's GPU completion (Direct3D 11: an event
            query; 12: a fence), paced, add-on off/on interleaved A B B A
"""
import ctypes
import json
import struct
import time
import traceback
from pathlib import Path

from .hooked import COLOUR, FORMATS
from .com import HRError, release


def _diff(a, b, bpp):
    """Bytes that differ, and the largest difference of one byte (diagnostics only)."""
    n = sum(1 for x, y in zip(a, b) if x != y)
    m = max((abs(x - y) for x, y in zip(a, b) if x != y), default=0)
    return {'bytes_differing': n, 'largest_byte_difference': m, 'pixels': len(a) // bpp}


def _settle(present, upload, probe, seconds, pump):
    t_end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < t_end or n < 4:
        upload()
        present()
        pump()
        n += 1
    return n


class Reference:
    """The add-on's passes run directly (standalone.Runner) on a Direct3D 11 device: the
    test program's own (Direct3D 11 runs) or one of its own (Direct3D 12 runs)."""

    def __init__(self, plan, dev=None):
        self.plan, self.dev, self.own, self.runners = plan, dev, dev is None, {}

    def run(self, c, data, frame_no):
        from . import d3d11 as D
        from .standalone import Runner
        if self.dev is None:
            self.dev = D.Device()
        dev = self.dev
        fmt, bpp = FORMATS[c['format']]
        w, h = c['w'], c['h']
        key = (c['signal'], c.get('preset', 'quality'), c['store'])
        if key not in self.runners:
            self.runners[key] = Runner(dev, key[0], key[1], key[2], cache=self.plan.get('cache'))
        src = dev.texture(w, h, fmt, data=data, pitch=w * bpp)
        srv = dev.srv(src)
        dst = dev.texture(w, h, fmt, bind=D.BIND_UAV | D.BIND_SRV)
        uav = dev.uav(dst)
        try:
            self.runners[key].run(srv, uav, w, h, levels=c.get('levels', 255),
                                  dither=1 if c.get('dither', True) else 0, frame=frame_no)
            return dev.read(dst, w, h, fmt)
        finally:
            for p in (uav, dst, srv, src):
                release(p)

    def close(self):
        for rn in self.runners.values():
            rn.close()
        self.runners = {}
        if self.own and self.dev is not None:
            self.dev.close()
            self.dev = None


def _save(out, results):
    """Results so far (after every case: a stopped run keeps what it measured)."""
    (Path(out) / f'hooked-{results["api"]}.json').write_text(json.dumps(results, indent=1), encoding='utf-8')


def run(api, plan, probe, out):
    if api == 'd3d11':
        return _run_d3d11(plan, probe, Path(out))
    return _run_d3d12(plan, probe, Path(out))


def _cases(plan):
    for c in plan['cases']:
        yield c, Path(c['input']).read_bytes() if c.get('input') else None


def _probe_settings(probe, c):
    probe.set(0, 1)
    probe.set(1, {'quality': 0, 'compressed': 1}[c.get('preset', 'quality')])
    probe.set(2, 1 if c.get('dither', True) else 0)


class _Pace:
    """Presents at a fixed rate (fps), or as fast as possible (0)."""

    def __init__(self, fps):
        self.dt = 1.0 / fps if fps else 0.0
        self.next = time.perf_counter()

    def wait(self):
        if not self.dt:
            return
        self.next += self.dt
        now = time.perf_counter()
        if self.next < now:
            self.next = now               # late: restart the clock rather than catch up
            return
        if self.next - now > 0.002:
            time.sleep(self.next - now - 0.0015)
        while time.perf_counter() < self.next:
            pass


def _median(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


def _pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else None


def _latency(present, wait, probe, frames, fps, draw, rounds=('off', 'on', 'on', 'off')):
    """Per frame, paced at fps: time from the Present call to the frame's GPU completion (wait).
    Add-on off and on interleaved A B B A; medians and 90th percentiles. draw() writes the frame
    into the back buffer first, as a game does."""
    out = {'off': [], 'on': []}
    for r in rounds:
        probe.set(0, 1 if r == 'on' else 0)
        pace = _Pace(fps)
        for _ in range(10):
            pace.wait()
            draw()
            present()
            wait()
        for _ in range(frames):
            pace.wait()
            draw()
            t0 = time.perf_counter()
            present()
            t1 = time.perf_counter()
            wait()
            out[r].append(((t1 - t0) * 1e3, (time.perf_counter() - t0) * 1e3))
    probe.set(0, 1)
    res = {'fps': fps}
    for r, v in out.items():
        done = [x[1] for x in v]
        res[r] = {'present_call_ms': _median([x[0] for x in v]), 'to_gpu_done_ms': _median(done),
                  'to_gpu_done_p90_ms': _pct(done, 0.9), 'n': len(v)}
    res['added_ms'] = res['on']['to_gpu_done_ms'] - res['off']['to_gpu_done_ms']
    return res


def _timing(present, probe, frames, fps, draw):
    """The add-on's own GPU time (its timestamps) and CPU time per frame, paced at fps. draw() writes
    the frame into the back buffer before each Present, as a game does: without it the add-on's
    copy out is the frame's first write to the back buffer, and on Direct3D 11 that write waits on
    the GPU for the buffer to come back from the compositor, inside the add-on's timestamps
    (measured: 4-17 ms instead of 0.6-2 ms)."""
    probe.zero(12, 14, 16)
    s0 = probe.snapshot()
    pace = _Pace(fps)
    t0 = time.perf_counter()
    for _ in range(frames):
        pace.wait()
        draw()
        present()
    wall = time.perf_counter() - t0
    s = probe.snapshot()
    n = s['frames'] - s0['frames']
    return {'fps': fps, 'gpu_ms': s['gpu_ns_sum'] / max(1, s['gpu_samples']) / 1e6, 'gpu_samples': s['gpu_samples'],
            'cpu_ms': s['cpu_ns_sum'] / max(1, n) / 1e6, 'frames': n, 'wall_ms_per_frame': wall * 1e3 / frames}


# ---------------------------------------------------------------- Direct3D 11

# (xSSetShaderResources, xSGetShaderResources) slots of ID3D11DeviceContext
_SRV_SLOTS = {'VS': (25, 84), 'HS': (59, 97), 'DS': (63, 101), 'GS': (31, 87), 'PS': (8, 73), 'CS': (67, 105)}


def _bindings(D, dev, present, upload):
    """A game's Direct3D 11 bindings across one present with Deband on: views on every stage in
    slots 0, 5 and 127, compute UAV 5 and compute constant buffer 0. {binding: kept}."""
    from .com import call, vp
    U = ctypes.c_uint
    ctx = dev.ctx
    tex, utex = dev.texture(4, 4, D.R8G8B8A8_UNORM), dev.texture(4, 4, D.R8G8B8A8_UNORM, bind=D.BIND_UAV)
    srv, uav, cb = dev.srv(tex), dev.uav(utex), dev.buffer(16, D.BIND_CB)
    one = (vp * 1)()
    keep = (U * 1)(0xFFFFFFFF)

    def put(slot, start, view, uav_counts=False):
        one[0] = view.value
        if uav_counts:
            call(ctx, slot, None, (U, U, vp, vp), start, 1, ctypes.cast(one, vp), ctypes.cast(keep, vp))
        else:
            call(ctx, slot, None, (U, U, vp), start, 1, ctypes.cast(one, vp))

    def get(slot, start):
        call(ctx, slot, None, (U, U, vp), start, 1, ctypes.cast(one, vp))
        got = one[0]
        if got:
            release(got)
        return got

    for stage, (s, _) in _SRV_SLOTS.items():
        for slot in (0, 5, 127):
            put(s, slot, srv)
    put(68, 5, uav, uav_counts=True)
    put(71, 0, cb)
    upload()
    present()
    kept = {}
    for stage, (_, g) in _SRV_SLOTS.items():
        for slot in (0, 5, 127):
            kept[f'{stage} view {slot}'] = get(g, slot) == srv.value
    kept['CS UAV 5'] = get(106, 5) == uav.value
    kept['CS constant buffer 0'] = get(109, 0) == cb.value
    none = (vp * 128)()
    for stage, (s, _) in _SRV_SLOTS.items():
        call(ctx, s, None, (U, U, vp), 0, 128, ctypes.cast(none, vp))
    call(ctx, 68, None, (U, U, vp, vp), 0, 8, ctypes.cast(none, vp), None)
    call(ctx, 71, None, (U, U, vp), 0, 1, ctypes.cast(none, vp))
    for x in (srv, uav, cb, tex, utex):
        release(x)
    return kept


def _run_d3d11(plan, probe, out):
    from . import d3d11 as D
    from .hidden_window import OffscreenWindow
    results = {'api': 'd3d11', 'cases': []}
    dev = D.Device()
    win = OffscreenWindow(3840, 2160)
    ref = Reference(plan, dev)
    try:
        for c, data in _cases(plan):
            r = {'name': c['name'], 'format': c['format'], 'w': c['w'], 'h': c['h']}
            results['cases'].append(r)
            fmt, bpp = FORMATS[c['format']]
            w, h = c['w'], c['h']
            try:
                sc = D.swapchain(dev, win.hwnd, w, h, fmt, sequential=c.get('swap', 'flip') == 'flip',
                                 effect=c.get('effect'))
            except HRError as e:
                r['swapchain'] = f'refused: 0x{e.hr:08X}'
                continue
            r['swapchain'] = 'created'
            bb = None
            try:
                if c.get('colour'):
                    r['colour_space_set'] = D.set_color_space(sc, COLOUR[c['colour']])
                bb = D.back_buffer(sc, 0)
                pitch = w * bpp
                _probe_settings(probe, c)

                def upload():
                    if data is not None:
                        dev.update(bb, data, pitch)

                def present():
                    D.present(sc)
                t = time.perf_counter()
                r['settle_frames'] = _settle(present, upload, probe, plan.get('settle', 5.5), win.pump)
                r['settle_s'] = round(time.perf_counter() - t, 2)
                r['status'] = probe.snapshot()
                checks = c.get('checks', ())
                if 'equality' in checks and data is not None:
                    upload()
                    present()
                    frame_no = probe.i(20)
                    present()
                    got = dev.read(bb, w, h, fmt)
                    t = time.perf_counter()
                    expect = ref.run(c, data, frame_no)
                    r['reference_s'] = round(time.perf_counter() - t, 2)
                    r['frame_no'] = frame_no
                    r['equal_to_standalone'] = got == expect
                    r['changed_input'] = got != data
                    if got != expect:
                        r['difference'] = _diff(got, expect, bpp)
                    (out / f'{c["name"]}-addon-d3d11.bin').write_bytes(got)
                    (out / f'{c["name"]}-standalone-d3d11.bin').write_bytes(expect)
                if 'bindings' in checks:
                    r['bindings'] = _bindings(D, dev, present, upload)
                    r['bindings_status'] = probe.i(6)
                if 'off' in checks and data is not None:
                    probe.set(0, 0)
                    upload()
                    present()
                    present()
                    r['off_unchanged'] = dev.read(bb, w, h, fmt) == data
                    r['off_status'] = probe.i(6)
                    probe.set(0, 1)
                if 'timing' in checks:
                    r['timing'] = [_timing(present, probe, c.get('frames', 300), f, upload) for f in c.get('paces', (0,))]
                if 'latency' in checks:
                    q = dev.query(0)
                    try:
                        paces = c.get('latency_paces', c.get('paces', (60,)))
                        r['latency'] = [_latency(present, lambda: (dev.end(q), dev.data(q, 4)), probe,
                                                 c.get('latency_frames', 120), f, upload) for f in paces if f]
                    finally:
                        release(q)
                r['status_end'] = probe.snapshot()
            except Exception:
                r['error'] = traceback.format_exc()
                print(c['name'], r['error'], flush=True)
            finally:
                release(bb)
                release(sc)
                for _ in range(3):
                    win.pump()
                _save(out, results)
    finally:
        ref.close()
        win.close()
        dev.close()
    return results


# ---------------------------------------------------------------- Direct3D 12

def _run_d3d12(plan, probe, out):
    from . import d3d12 as D
    from .hidden_window import OffscreenWindow
    results = {'api': 'd3d12', 'cases': []}
    dev = D.Device()
    win = OffscreenWindow(3840, 2160)
    ref = Reference(plan)
    try:
        for c, data in _cases(plan):
            r = {'name': c['name'], 'format': c['format'], 'w': c['w'], 'h': c['h']}
            results['cases'].append(r)
            fmt, bpp = FORMATS[c['format']]
            w, h = c['w'], c['h']
            try:
                sc = dev.swapchain(win.hwnd, w, h, fmt)
            except HRError as e:
                r['swapchain'] = f'refused: 0x{e.hr:08X}'
                continue
            r['swapchain'] = 'created'
            try:
                if c.get('colour'):
                    r['colour_space_set'] = sc.set_color_space(COLOUR[c['colour']])
                _probe_settings(probe, c)
                if data is not None:
                    sc.load(data)

                def upload():
                    if data is not None:
                        sc.upload()

                t = time.perf_counter()
                r['settle_frames'] = _settle(sc.present, upload, probe, plan.get('settle', 5.5), win.pump)
                r['settle_s'] = round(time.perf_counter() - t, 2)
                r['status'] = probe.snapshot()
                checks = c.get('checks', ())
                if 'equality' in checks and data is not None:
                    upload()
                    sc.present()
                    frame_no = probe.i(20)
                    got = sc.read_presented()
                    t = time.perf_counter()
                    expect = ref.run(c, data, frame_no)
                    r['reference_s'] = round(time.perf_counter() - t, 2)
                    r['frame_no'] = frame_no
                    r['changed_input'] = got != data
                    r['equal_to_standalone'] = got == expect
                    if got != expect:
                        r['difference'] = _diff(got, expect, bpp)
                    (out / f'{c["name"]}-addon-d3d12.bin').write_bytes(got)
                    (out / f'{c["name"]}-standalone-d3d12.bin').write_bytes(expect)
                if 'off' in checks and data is not None:
                    probe.set(0, 0)
                    upload()
                    sc.present()
                    r['off_unchanged'] = sc.read_presented() == data
                    r['off_status'] = probe.i(6)
                    probe.set(0, 1)
                if 'timing' in checks:
                    r['timing'] = [_timing(sc.present, probe, c.get('frames', 300), f, upload) for f in c.get('paces', (0,))]
                if 'latency' in checks:
                    r['latency'] = [_latency(sc.present, sc.wait_idle, probe, c.get('latency_frames', 120), f, upload)
                                    for f in c.get('latency_paces', c.get('paces', (60,))) if f]
                r['status_end'] = probe.snapshot()
            except Exception:
                r['error'] = traceback.format_exc()
                print(c['name'], r['error'], flush=True)
            finally:
                sc.close()
                for _ in range(3):
                    win.pump()
                _save(out, results)
    finally:
        ref.close()
        win.close()
        dev.close()
    return results
