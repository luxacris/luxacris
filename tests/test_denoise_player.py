# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Denoise in the real player (native mpv, GPU). Run with LUXACRIS_INTEGRATION=1 on Windows.
The window is shown off-screen without activation, so the desktop is not disturbed. The GPU output
against its reference: a reference check kept outside this repository (docs/plugins/denoise.md, Tests)."""
from array import array
import operator
import os
from pathlib import Path
import random
import re
import subprocess
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import golden_frames as G
from luxacris import browser_protocol, config, gpu_api
from luxacris.app import PlayerWindow
from luxacris.user_shaders import descriptions
from conftest import effects, gpu_rejects

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def still_dither(monkeypatch):
    """Screenshots here are compared for equality, and each dither the menu offers turns its pattern with every
    render (a screenshot is one): libplacebo's static blue noise, Compare's, is a choice again in these tests,
    and open_window saves it."""
    monkeypatch.setitem(config.DITHERS, "Blue noise · static", "static")
    monkeypatch.setitem(config.FOLDED_CHOICES, "dither", {})    # a saved static is read as itself
    monkeypatch.setitem(browser_protocol.PICTURE, "dither", tuple(config.DITHERS))      # and is a choice offered


def make_clip(path, w, h, bits, frames=72, *, twins=False):
    """4:2:0 Y4M: a grey ramp with fresh white noise (sigma about 3 8-bit codes) per frame.
    With twins the pictures at 0.5 and 1.5 s match and the pictures following them differ."""
    one = 1 << (bits - 8)
    rng = random.Random(7)
    code, tag = ("B", "C420jpeg") if bits == 8 else ("H", f"C420p{bits} XYSCSS=420P{bits}")
    ramp = [60 + (x * 120) // w for x in range(w)]
    chroma = array(code, [128 * one]).tobytes() * (w * h // 2)
    with path.open("wb") as f:
        f.write(f"YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 {tag}\n".encode())
        for frame in range(frames):
            noise = rng.randbytes(w * h)
            if frame == 12:
                earlier = noise
            elif twins and frame == 36:
                noise = earlier
            luma = array(code, [(ramp[i % w] + (noise[i] % 11) - 5) * one for i in range(w * h)])
            f.write(b"FRAME\n" + luma.tobytes() + chroma)


def open_window(app, clip, tmp_path, rescale=False):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    # Denoise alone by default: with Rescale on, this 640x360 clip runs Double → Upscale at 5x, and a
    # one-code difference between two pictures may come out as two
    settings.setValue("rescale", rescale)
    settings.setValue("dither", "static")       # still_dither
    window = PlayerWindow(str(clip), settings=settings)
    responses, errors, restarts = {}, [], []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m["request_id"]: m}) if "request_id" in m else None)
    window.backend.event.connect(lambda m: restarts.append(m) if m.get("event") == "playback-restart" else None)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    window.move(-20000, -20000)
    window.show()

    def wait(cond, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if cond():
                return
            time.sleep(0.02)
        raise AssertionError(f"Timed out: {errors or window.backend.last_log}")

    def query(prop):
        request = window.backend.command("get_property", prop)
        wait(lambda: request in responses, 90)   # mpv answers after a first-use compile
        return responses[request].get("data")

    def passes():
        return [p["desc"] for p in (query("vo-passes") or {}).get("fresh", [])]

    def shot(name):
        """The window's picture as mpv renders it now (a redraw)."""
        path = tmp_path / f"{name}.png"
        assert window.dither_method == "static", window.dither_status      # two renders, one pattern
        request = window.backend.command("screenshot-to-file", str(path), "window")
        wait(lambda: request in responses, 60)
        assert responses[request].get("error") == "success", responses[request]
        return QImage(str(path)).convertToFormat(QImage.Format.Format_RGBA8888)

    def seek_shown(*command):
        """Send a seek or a step back and wait until mpv has shown its frame (its playback-restart, sent once the
        video output rendered the frame). A seek is only queued: `seeking` can still read false before mpv starts
        it, and a seek to the frame shown leaves `time-pos` as it was, so neither says the frame is there."""
        count = len(restarts)
        window.backend.command(*command)
        wait(lambda: len(restarts) > count and query("seeking") is False, 30)

    return window, errors, wait, query, passes, shot, seek_shown


def denoise_files(query):
    return [s for s in query("glsl-shaders") if Path(s).name.startswith("denoise-")]


def every_pass(query, names):
    """Every pass of the Denoise file the player loaded is listed exactly once."""
    files = denoise_files(query)
    listed = sorted(d for d in names if d.startswith("luxacris denoise"))
    return len(files) == 1 and bool(listed) and listed == sorted(descriptions(files[0]))


@pytest.mark.parametrize("bits", [8, 10])
def test_denoise_runs_first_on_both_planes(tmp_path, bits):
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / f"noisy{bits}.y4m"
    make_clip(clip, 640, 360, bits, twins=bits == 8)
    window, errors, wait, query, passes, shot, seek_shown = open_window(app, clip, tmp_path)
    try:
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors))
        assert window.loaded, errors
        window.backend.set("loop-file", "inf")   # keep fresh frames coming through a first-use compile
        assert not window.denoise.isChecked() and window.denoise_status == "Noise reduction off"
        assert not denoise_files(query)
        window.set_picture({"denoise": True})
        first = Path(effects(query("glsl-shaders"))[0]).name
        assert first.startswith(f"denoise-640x360-{bits}bit-22-medium-"), first
        # every pass of its file runs
        wait(lambda: every_pass(query, passes()), 90)
        assert window.denoise_status.startswith("Denoise · keeps grain · 640×360")
        wait(lambda: window._hook_paths.get("denoise") in window._hook_seen or bool(window.hook_idle), 30)
        assert "denoise" not in window.hook_idle
        window.compare.click()
        assert not denoise_files(query)
        window.compare.click()
        assert denoise_files(query)
        if bits == 8:
            # The level that keeps grain with Temporal on, its shader loaded for the first time while paused:
            # it starts fresh on the paused frame (with the next frame, so not the level's picture without
            # Temporal), a redraw shows the same picture, and Temporal off and on again on the same frame shows
            # it again (docs/plugins/denoise.md, Temporal).
            window.backend.set("pause", True)
            wait(lambda: query("pause") is True)
            # Start early enough to play continuously before the three-second loop. Both twins give
            # the same picture without Temporal. After a fresh start only their next frames distinguish them.
            seek_shown("seek", 1.5, "absolute+exact")
            level = shot("keeps-grain-later")
            seek_shown("seek", 0.5, "absolute+exact")
            assert shot("keeps-grain") == level
            window.set_picture({"denoiseTemporal": True})
            assert Path(effects(query("glsl-shaders"))[0]).name.startswith("denoise-640x360-8bit-22-medium-temporal-")
            after = shot("temporal-after-load")
            assert after.size() == level.size() and after != level
            assert max(map(abs, map(operator.sub, bytes(level.constBits()), bytes(after.constBits())))) <= 8
            assert shot("temporal-after-load-2") == after
            window.set_picture({"denoiseTemporal": False})
            window.set_picture({"denoiseTemporal": True})
            assert shot("temporal-fresh-again") == after
            seek_shown("seek", 1.5, "absolute+exact")
            assert shot("next") != after    # same current picture, no history, different next frame
            # A paused redraw already lists every pass. Let several frames build history before pausing.
            window.backend.set("pause", False)
            wait(lambda: window.position >= 1.75 and every_pass(query, passes()), 90)
            assert window.denoise_status.startswith("Denoise · keeps grain · temporal · 640×360")
            # Paused after playing, both a redraw and switching Temporal off and on keep the picture.
            window.backend.set("pause", True)
            wait(lambda: query("pause") is True)

            def same_paused_picture(name):
                first = shot(name)
                assert shot(name + "-2") == first
                window.set_picture({"denoiseTemporal": False})
                window.set_picture({"denoiseTemporal": True})
                assert shot(name + "-again") == first
                return first

            same_paused_picture("temporal")

            def fresh(name):
                """A fresh start on the frame shown: an exact seek to it."""
                seek_shown("seek", query("time-pos"), "absolute+exact")
                return shot(name)

            # Isolate the previous frame at the end. There is no next frame to render ahead here.
            # Mid-playback, rendering ahead can leave a screenshot without the previous result.
            window.backend.set("loop-file", "no")
            window.backend.set("pause", False)
            wait(lambda: query("eof-reached") is True and query("pause") is True, 30)
            assert query("estimated-frame-number") == 71
            first = same_paused_picture("temporal-last")
            assert fresh("temporal-fresh") != first
            window.backend.set("loop-file", "inf")
            # A seek and a step back start fresh; a step forward follows the frame shown, so its picture is not
            # a fresh start's
            def go(*command):
                before = query("estimated-frame-number")
                window.backend.command(*command)
                wait(lambda: query("estimated-frame-number") != before and query("seeking") is False, 30)

            seek_shown("seek", 1.5, "absolute+exact")
            assert shot("seek") == fresh("seek-fresh")
            seek_shown("frame-back-step")
            assert shot("back") == fresh("back-fresh")
            go("frame-step")
            go("frame-step")
            assert shot("step") != fresh("step-fresh")
            window.backend.set("pause", False)
            # The level that removes grain with Temporal on: its own shader, all passes run, a paused redraw is
            # the same
            for label, mode in (("Denoise · removes grain", "strong-temporal"),):
                window.set_picture({"denoiser": label})
                name = Path(effects(query("glsl-shaders"))[0]).name
                assert name.startswith(f"denoise-640x360-8bit-22-{mode}-"), name
                wait(lambda: every_pass(query, passes()), 90)
                assert window.denoise_status.startswith(f"{label} · temporal · 640×360")
                window.backend.set("pause", True)
                wait(lambda: query("pause") is True)
                assert shot(f"{mode}-1") == shot(f"{mode}-2")
                window.backend.set("pause", False)
        # A GPU that rejects the shader turns only Denoise off, and says so.
        gpu_rejects(window, "[vo/gpu-next/libplacebo] Failed executing hook luxacris denoise Y 4",
                    denoise_files(query))
        assert window.denoise_failed and not window.rca_failed and not window.deband_failed
        assert not denoise_files(query)
        assert window.denoise_status == "Noise reduction off · Denoise failed on this GPU"
        assert not errors and "Failed compiling" not in window.backend.last_log
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize("api,ratio,stage,prefix", [("vulkan", 1.3, "On · Upscale", "luxacris upscale"),
                                                     ("d3d11", 1.3, "On · Upscale", "luxacris upscale"),
                                                     ("vulkan", 2.0, "On · Double", "DBL ")])
def test_denoise_runs_first_with_rescale_on(tmp_path, monkeypatch, api, ratio, stage, prefix):
    """Denoise with Rescale on (its default): video-zoom sets the 640x360 clip's enlargement (whatever the
    display's scale) to 1.3x, which the policy enlarges with Upscale, or 2x, Double (Vulkan: Direct3D 11
    prepares the doubler in the background, test_doubler_player.py). Every Denoise pass and the scaler's
    passes run, Denoise's first on each plane."""
    import math
    monkeypatch.setenv("LUXACRIS_GPU_API", api)
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / "noisy.y4m"
    make_clip(clip, 640, 360, 8)
    window, errors, wait, query, passes, shot, _ = open_window(app, clip, tmp_path, rescale=True)
    window.enable_rca_warmup(delay_ms=0)        # Direct3D 11 prepares Denoise in the background

    def row():
        return window.picture_values()["rescale"]

    try:
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors))
        assert window.loaded, errors
        window.backend.set("loop-file", "inf")
        assert window.render_api() == api
        wait(lambda: window.scale_state is not None and window.scale_state.source == (640, 360))
        fit = window.scale_state.shown[0] / 640
        window.backend.set("video-zoom", math.log2(ratio / fit))
        window.set_picture({"denoise": True})
        try:
            wait(lambda: row().startswith(stage) and "(" not in row(), 30)
        except AssertionError:
            raise AssertionError((row(), window.scale_state, fit)) from None

        names = []

        def both_run():
            # Auto Deband can still be preparing. Check order on the frame that shows all three stages.
            nonlocal names
            names = passes()
            return (every_pass(query, names) and any(d.startswith(prefix) for d in names)
                    and any(d.startswith("PMP Y") for d in names) and any(d.startswith("PMP C") for d in names))
        wait(both_run, 90)
        at = lambda start: [i for i, d in enumerate(names) if d.startswith(start)]
        # Each plane's Denoise passes come first on that plane: Double enlarges luma after Denoise's (and
        # Deband's) luma passes, before the chroma plane is processed; Upscale enlarges the whole picture
        # after every plane's.
        before = at("luxacris denoise Y") if prefix == "DBL " else at("luxacris denoise")
        assert max(before) < min(at(prefix)), " | ".join(names)
        assert max(at("luxacris denoise Y")) < min(at("PMP Y")) and max(at("luxacris denoise C")) < min(at("PMP C"))
        wait(lambda: window._hook_paths.get("denoise") in window._hook_seen or bool(window.hook_idle), 30)
        assert "denoise" not in window.hook_idle
        assert window.denoise_status.startswith("Denoise · keeps grain · 640×360")
        log = window.backend.last_log
        assert not errors and "Failed compiling" not in log and "Failed executing hook" not in log
    finally:
        window.close()
        app.processEvents()


def test_denoise_runs_on_vulkan_videos_padded_planes(tmp_path):
    """Vulkan Video hands the hooks H.264 1080p at its coded size, 1920x1088 in LUMA (luxacris.hook_gate):
    Denoise still runs, on the picture. With another decoder the planes are 1920x1080."""
    problem = gpu_api.probe_vulkan()[0]
    if problem or "vulkan" not in gpu_api.hwdec_option().split(","):
        pytest.skip(f"no Vulkan Video decoding here ({problem or gpu_api.hwdec_option()})")
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / "clip.mkv"
    mpv = os.environ.get("LUXACRIS_MPV") or str(Path(__file__).parents[1] / ".tools" / "mpv-patched" / "mpv.exe")
    subprocess.run([mpv, "--no-config", "--really-quiet",       # two seconds of noisy 1080p24, played in a loop
                    "av://lavfi:testsrc2=size=1920x1080:rate=24:duration=2,noise=alls=8:allf=t",
                    f"--o={clip}", "--ovc=libx264", "--ovcopts=preset=fast,crf=18", "--of=matroska"],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    window, errors, wait, query, passes, shot, _ = open_window(app, clip, tmp_path)
    try:
        wait(lambda: window.loaded and window.position > 0.2 or bool(errors), 30)
        assert window.loaded, errors
        window.backend.set("loop-file", "inf")
        if query("hwdec-current") != "vulkan":
            pytest.skip(f"not decoded by Vulkan Video here ({query('hwdec-current')})")
        window.set_picture({"denoise": True})
        wait(lambda: every_pass(query, passes()), 90)
        wait(lambda: window._hook_paths.get("denoise") in window._hook_seen or bool(window.hook_idle), 30)
        assert "denoise" not in window.hook_idle
        assert window.denoise_status.startswith("Denoise · keeps grain · 1920×1080")
        assert not errors and "Failed executing hook" not in window.backend.last_log
    finally:
        window.close()
        app.processEvents()


# 10- and 12-bit 4:2:0 files a GPU decoder here hands over as two planes (p010, p012): HEVC Main 10 and AV1
# Professional, encoded by the bundled mpv
GPU_FILES = {10: ("hevc", "libx265", "preset=ultrafast,crf=20,x265-params=pools=1:frame-threads=1:log-level=error:info=0"),
             12: ("av1", "libaom-av1", "cpu-used=8,crf=20,b=0,threads=1")}


def differing_rows(a, b, dims, height, last_row=True):
    """The window rows inside the picture (mpv's osd-dimensions: the window, the picture's margins) where two
    window shots, PNG files read at 16 bits a channel, differ, and the largest difference in the first eight of them:
    every row and column of the picture, or all but its last video row (the window shows a picture `height`
    rows tall enlarged) when `last_row` is false."""
    a, b = (QImage(str(path)).convertToFormat(QImage.Format.Format_RGBA64) for path in (a, b))
    assert a.size() == b.size() and (a.width(), a.height()) == (dims["w"], dims["h"]), (a.size(), dims)
    line, data_a, data_b = a.bytesPerLine(), bytes(a.constBits()), bytes(b.constBits())
    bottom = dims["h"] - dims["mb"] - (0 if last_row else round((dims["h"] - dims["mt"] - dims["mb"]) / height))
    rows, worst = [], 0
    for y in range(dims["mt"], bottom):
        start, end = y * line + dims["ml"] * 8, y * line + (dims["w"] - dims["mr"]) * 8
        if data_a[start:end] != data_b[start:end]:
            rows.append(y)
            if len(rows) <= 8:
                worst = max(worst, max(abs(p - q) for p, q in zip(array("H", data_a[start:end]),
                                                                    array("H", data_b[start:end]))))
    return rows, worst


@pytest.mark.parametrize("api", ["vulkan", "d3d11"])
@pytest.mark.parametrize("bits", [10, 12])
def test_denoise_on_a_gpu_decoders_10_and_12_bit_output_matches_software_decoding(tmp_path, monkeypatch, api,
                                                                                   bits):
    """A noisy 10-bit HEVC and 12-bit AV1 file with the player's own decoders: a GPU decoder hands them over as
    p010 and p012 (most significant bits first), Denoise runs every pass of its file for the bit depth, at the
    two levels with and without Temporal (a paused seek starts Temporal fresh), and its paused
    picture is the one software decoding gives (planar, least significant bits first), code for code at 16 bits
    over the whole picture: the same samples, read at the same scale. (Vulkan's own decoder hands over padded
    planes, and the picture's last row can differ there by up to two 8-bit codes, as Chroma's does.) A GPU
    without such a decoder skips."""
    monkeypatch.setenv("LUXACRIS_GPU_API", api)
    monkeypatch.delenv("LUXACRIS_HWDEC", raising=False)     # the player's own decoder list
    codec, ovc, opts = GPU_FILES[bits]
    source = tmp_path / f"noisy{bits}.y4m"
    make_clip(source, 640, 360, bits)
    clip = G.encode(source, tmp_path / f"noisy{bits}-{codec}.mkv", ovc, opts)
    app = QApplication.instance() or QApplication([])
    window, errors, wait, query, passes, shot, seek_shown = open_window(app, clip, tmp_path)
    try:
        wait(lambda: window.loaded and window.position > 0.2 or bool(errors), 30)
        assert window.loaded, errors
        window.backend.set("loop-file", "inf")
        params, current = query("video-params"), query("hwdec-current")
        layout = params.get("hw-pixelformat") or params.get("pixelformat")
        print(api, bits, codec, "decoded by", current, layout)
        if current in (None, "no"):
            pytest.skip(f"no GPU decoder for {bits}-bit {codec} here ({current}, {layout})")
        assert layout == f"p0{bits}", (api, bits, current, params)
        levels = {"medium": ({"denoiser": "Denoise · keeps grain", "denoiseTemporal": False},
                             "Denoise · keeps grain · 640×360"),
                  "strong": ({"denoiser": "Denoise · removes grain", "denoiseTemporal": False},
                             "Denoise · removes grain · 640×360"),
                  "medium-temporal": ({"denoiser": "Denoise · keeps grain", "denoiseTemporal": True},
                                      "Denoise · keeps grain · temporal · 640×360"),
                  "strong-temporal": ({"denoiser": "Denoise · removes grain", "denoiseTemporal": True},
                                      "Denoise · removes grain · temporal · 640×360")}
        window.set_picture({"denoise": True})
        gpu = {}
        for mode, (choice, status) in levels.items():
            window.set_picture(choice)
            window.backend.set("pause", False)
            name = Path(effects(query("glsl-shaders"))[0]).name
            assert re.fullmatch(rf"denoise-640x360-{bits}bit-22-{mode}-[0-9a-f]{{12}}(-pregrain\d*)?\.glsl", name), name
            wait(lambda: every_pass(query, passes()), 90)
            wait(lambda: window._hook_paths.get("denoise") in window._hook_seen or bool(window.hook_idle), 30)
            assert "denoise" not in window.hook_idle
            assert window.denoise_status.startswith(status), window.denoise_status
            window.backend.set("pause", True)
            wait(lambda: query("pause") is True)
            seek_shown("seek", 0.5, "absolute+exact")
            gpu[mode] = shot(f"{current}-{mode}")
        # The pictures compared are Denoise's: Compare's, without it, differs.
        window.compare.click()
        wait(lambda: not denoise_files(query))
        seek_shown("seek", 0.5, "absolute+exact")
        assert shot(f"{current}-compare") != gpu[mode]
        window.compare.click()
        wait(lambda: denoise_files(query))
        window.backend.set("hwdec", "no")            # mpv decodes the frame shown again, in software
        wait(lambda: query("hwdec-current") == "no", 30)
        for mode, (choice, status) in reversed(levels.items()):
            window.set_picture(choice)
            name = Path(effects(query("glsl-shaders"))[0]).name
            assert re.fullmatch(rf"denoise-640x360-{bits}bit-22-{mode}-[0-9a-f]{{12}}(-pregrain\d*)?\.glsl", name), name
            seek_shown("seek", 0.5, "absolute+exact")
            params = query("video-params")
            assert not params.get("hw-pixelformat") and params.get("pixelformat") == f"yuv420p{bits}", params
            assert every_pass(query, passes())
            shot(f"software-{mode}")
            rows, worst = differing_rows(tmp_path / f"{current}-{mode}.png", tmp_path / f"software-{mode}.png",
                                         query("osd-dimensions"), 360, last_row=current != "vulkan")
            print(api, bits, current, mode, "vs software decoding:", len(rows), "rows differ, worst", worst)
            assert not rows, (api, bits, current, mode, rows[:8], worst)
            if current == "vulkan":                  # its last row: up to two 8-bit codes (2 x 257 at 16 bits)
                rows, worst = differing_rows(tmp_path / f"{current}-{mode}.png", tmp_path / f"software-{mode}.png",
                                             query("osd-dimensions"), 360)
                print(api, bits, current, mode, "with the last row:", len(rows), "rows differ, worst", worst)
                assert len(rows) <= 8 and worst <= 2 * 257, (api, bits, current, mode, rows, worst)
        assert not errors and "Failed executing hook" not in window.backend.last_log
    finally:
        window.close()
        app.processEvents()
