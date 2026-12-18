# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Output dithering in the real player (native mpv, GPU). Run with LUXACRIS_INTEGRATION=1 on Windows.
The window is shown off-screen without activation, so the desktop is not disturbed."""
import os
from pathlib import Path
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from luxacris import dither, shader_warmup
from luxacris.app import PlayerWindow
from luxacris.config import DITHERS, shown_choice
from conftest import gpu_rejects
from test_player import make_clip

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("sync_off", [True, False], ids=["sync-off", "sync-on"])
def test_dithering_follows_the_swapchain_and_runs_on_the_gpu(tmp_path, sync_off):
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / "gradient.y4m"
    make_clip(clip)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    if sync_off:        # dither runs at the video rate; at the default (on) at the display's
        settings.setValue("display/refresh_sync", "audio")
    window = PlayerWindow(str(clip), settings=settings)
    responses, errors = {}, []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m["request_id"]: m}) if "request_id" in m else None)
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
        wait(lambda: request in responses)
        return responses[request].get("data")

    def ours(shaders):
        return [s for s in shaders if Path(s).name.startswith("dither")]

    def passes():
        # a new frame's passes; under display sync the output stage runs at each refresh in libplacebo's frame
        # mixing, which mpv lists as `redraw` (without it, that list is a past render's)
        found = query("vo-passes") or {}
        return [p["desc"] for kind in (("fresh",) if sync_off else ("fresh", "redraw")) for p in found.get(kind, [])]

    try:
        # mpv's start to the first frames, the first compile among them: the limit the player gives one
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors), shader_warmup.TIMEOUT)
        assert window.loaded, errors
        # mpv reports the output format (video-target-params) once the first frame is rendered.
        wait(lambda: bool(window.swapchain_format), 10)
        depth = window.output_depth
        print(f"output format: {window.swapchain_format} -> {depth} bits")
        assert depth == dither.format_depth(window.swapchain_format)
        assert window.swapchain_format == query("video-target-params/pixelformat")
        assert window.dither.currentText() == "Auto"
        wait(lambda: window.video_fps is not None, 5)
        assert abs(window.video_fps - 24) < 0.01          # film rate: Auto keeps error diffusion on 8-bit
        if not sync_off:
            # display sync: mpv renders at the display's rate, and the dither Auto chose for it runs
            assert query("video-sync") == "display-resample" and window._display_synced()
            wait(lambda: any(("luxacris dither (error diffusion" if window.dither_method == "ed" else "dithering")
                             in d for d in passes()), 10)
        elif depth == 8:
            assert Path(query("glsl-shaders")[-1]).name.startswith("dither-ed-8bit")
            assert query("dither") in ("no", False) and str(query("dither-depth")) == "8"
        elif depth == 10 and window._output_float32_carried():
            # 10 bits on a build with 32-bit output stages: once a frame rendered on them without
            # a refusal, Auto runs error diffusion at 10 bits on them.
            wait(lambda: window.dither_status.startswith("Error diffusion · 10-bit"), 10)
            assert Path(query("glsl-shaders")[-1]).name.startswith("dither-ed-10bit")
            assert query("dither") in ("no", False) and str(query("dither-depth")) == "10"
            assert query("libplacebo-opts").get("output_fbos_float32") == "yes"     # mpv answers a dict
            assert "output stages stay in" not in window.backend.last_log
        else:
            assert ours(query("glsl-shaders")) == [] and query("dither") == "fruit"
            assert "dither_temporal" in str(query("libplacebo-opts"))
        assert "Dither: " in window.stats.text()

        # Error diffusion at the swapchain depth runs as a GPU pass without errors.
        bits = depth if depth in (8, 10) else 8
        window.set_picture({"dither": "Error diffusion"})
        assert Path(query("glsl-shaders")[-1]).name.startswith(f"dither-ed-{bits}bit")
        assert query("dither") in ("no", False) and str(query("dither-depth")) == str(bits)
        wait(lambda: any(d.startswith("luxacris dither (error diffusion") for d in passes()), 10)
        assert "luxacris dither calibration" in passes()
        assert not window.dither_failed and window.dither_status.startswith("Error diffusion")
        assert not any(m in window.backend.last_log.lower() for m in ("failed compiling", "failed executing hook"))

        # libplacebo's fused dither, a new pattern every frame.
        window.set_picture({"dither": "Blue noise"})
        assert ours(query("glsl-shaders")) == [] and query("dither") == "fruit"
        assert "dither_temporal" in str(query("libplacebo-opts"))

        # Compare shows mpv's default dither (static blue noise), then restores error diffusion.
        window.set_picture({"dither": "Error diffusion"})
        window.compare.click()
        assert ours(query("glsl-shaders")) == [] and query("dither") == "fruit"
        assert "dither_temporal" not in str(query("libplacebo-opts"))
        window.compare.click()
        assert len(ours(query("glsl-shaders"))) == 1

        # A GPU that cannot compile the shader keeps libplacebo's dither; PMP is unaffected.
        gpu_rejects(window, "[vo/gpu-next/libplacebo] Failed compiling compute shader: LUXACRIS_DITHER_CAL_raw "
                            "undeclared", ours(query("glsl-shaders")))
        assert window.dither_failed and "failed" in window.dither_status
        assert ours(query("glsl-shaders")) == [] and "dither_temporal" in str(query("libplacebo-opts"))
        assert not window.deband_failed
        assert not errors
    finally:
        window.close()
        app.processEvents()
    # saved by its stored key, which reads back as the label the menu shows
    assert settings.value("dither") == DITHERS["Error diffusion"] == "ed"
    assert shown_choice("dither", settings.value("dither")) == "Error diffusion"


@pytest.mark.parametrize("api", ["vulkan", "d3d11"])
def test_an_8_bit_desktop_is_named_and_dithered_to_8_bits(tmp_path, monkeypatch, api):
    """No 8-bit desktop can be made here without a display-mode change, so the one the
    player reads is simulated at its source: DXGI's BitsPerColor for every output reads 8
    (display_probe._dxgi_outputs). mpv itself is real and still picks its own swapchain
    (rgb10a2 off-screen on both APIs). The player plans for 8 bits: Auto runs error
    diffusion at 8 bits with dither-depth=8, and the Output line says 8-bit and names the
    swapchain. What this cannot show: what a real 8-bit link does to the 10-bit swapchain
    (mpv's own dither-depth=auto, the driver)."""
    from luxacris import display_probe, picture_status
    real = display_probe._dxgi_outputs

    def eight_bit():
        descs = real()
        for desc in descs:
            desc.BitsPerColor = 8
        return descs
    monkeypatch.setattr(display_probe, "_dxgi_outputs", eight_bit)
    monkeypatch.setenv("LUXACRIS_GPU_API", api)
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / "gradient.y4m"
    make_clip(clip)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = PlayerWindow(str(clip), settings=settings)
    responses, errors = {}, []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m["request_id"]: m}) if "request_id" in m else None)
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
        wait(lambda: request in responses)
        return responses[request].get("data")

    try:
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors), shader_warmup.TIMEOUT)   # as above
        assert window.loaded, errors
        assert window.display_bits() == 8      # probed when mpv starts (DisplayIntegration.arguments)
        wait(lambda: bool(window.swapchain_format) and bool(window.target_params), 10)
        swapchain = query("video-target-params/pixelformat")
        bits = dither.format_depth(swapchain)
        print(f"{api}: swapchain {swapchain}, display 8 bits (simulated) -> {window.output_depth}")
        assert swapchain == window.swapchain_format and bits in (8, 10), swapchain
        assert window.output_depth == 8
        # Auto's status names the picture rate it used (One picture rate, design 11.8)
        wait(lambda: window.picture_rate().settled and window.dither_status.endswith("fps video"), 5)
        assert window.dither_status == "Error diffusion · 8-bit output · 24 fps video"
        assert Path(query("glsl-shaders")[-1]).name.startswith("dither-ed-8bit")
        assert str(query("dither-depth")) == "8" and query("dither") in ("no", False)
        output = window.signal_lines()[0]
        label = "8-bit" if bits == 8 else f"8-bit ({bits}-bit swapchain)"
        assert f" · {label} · " in output or output.endswith(f" · {label}"), output
        assert picture_status.swapchain_label(swapchain) in output
        assert not errors
    finally:
        window.close()
        app.processEvents()
