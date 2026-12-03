# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""RCA's matrix-core variant in the real player (native mpv, GPU). Run with LUXACRIS_INTEGRATION=1.

On Vulkan the player runs the matrix-core shader and says so; on Direct3D 11 it runs the
plain shader and says nothing about matrix cores. The matrix-core picture matches the plain
one (same nets, fp16 against fp32 rounding). The window stays off-screen and never activates."""
import os
import time

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from luxacris.app import PlayerWindow
import luxacris.backend
from test_rca_player import make_clip

pytestmark = pytest.mark.integration


def pixels(path):
    """8-bit RGB rows of a screenshot."""
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    stride, w, h = image.bytesPerLine(), image.width(), image.height()
    data = bytes(image.constBits())[:stride * h]
    return w, h, [data[y * stride:y * stride + 3 * w] for y in range(h)]


def difference(a, b):
    """(max, mean) absolute difference of two screenshots of the same size."""
    assert a[:2] == b[:2]
    worst, total, n = 0, 0, 0
    for ra, rb in zip(a[2], b[2]):
        for x, y in zip(ra, rb):
            d = abs(x - y)
            worst, total, n = max(worst, d), total + d, n + 1
    return worst, total / n


@pytest.mark.parametrize("api", ["vulkan", "d3d11"])
def test_matrix_cores_on_vulkan_plain_on_direct3d_11_same_picture(tmp_path, monkeypatch, api):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, "GPU_SHADER_CACHE", tmp_path / "gpu")
    monkeypatch.setenv("LUXACRIS_GPU_API", api)
    monkeypatch.setenv("LUXACRIS_HWDEC", "no")
    clip = tmp_path / "blocks.y4m"
    make_clip(clip, 1280, 720, 8)
    settings = QSettings(str(tmp_path / "p.ini"), QSettings.Format.IniFormat)
    settings.setValue("rescale", False)     # Restore alone: no warm-up here, Double would compile in the player
    # Screenshots are compared: Dither's error diffusion turns its pattern with every render (a screenshot is
    # one), so the picture gets libplacebo's static blue noise
    settings.setValue("dither", "static")
    window = PlayerWindow(str(clip), settings=settings)
    responses, errors = {}, []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m["request_id"]: m}) if "request_id" in m else None)
    window.resize(1280, 800)
    window.show()

    def wait(cond, timeout=30):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        raise AssertionError(f"Timed out: {errors or window.backend.last_log[-2000:]}")

    def query(*command):
        request = window.backend.command(*command)
        wait(lambda: request in responses, 120)     # first use compiles (FXC: about 30 s)
        return responses[request]

    def rca_passes():
        fresh = (query("get_property", "vo-passes").get("data") or {}).get("fresh", [])
        return [p["desc"] for p in fresh if p["desc"].startswith("RCA")]

    def shot(name):
        path = tmp_path / f"{name}.png"
        reply = query("screenshot-to-file", str(path), "video")
        assert reply.get("error") == "success", reply
        return pixels(path)

    try:
        wait(lambda: window.loaded or bool(errors))
        assert window.loaded, errors
        window.backend.set("loop-file", "inf")
        wait(lambda: window.gpu_context != "")
        window.set_picture({"restorer": "Restore · compressed video"})
        wait(lambda: len(rca_passes()) == 11, 120)       # 5 luma, the guide copy, 5 chroma
        rca = next(s for s in query("get_property", "glsl-shaders")["data"] if "rca-" in s)
        vulkan = api == "vulkan"
        assert window.rca_mma == vulkan and ("-mma-" in rca) == vulkan, (window.gpu_context, rca)
        assert ("· matrix cores ·" in window.artifact_status) == vulkan, window.artifact_status
        assert not window.rca_mma_failed and not window.rca_failed
        assert any(line.startswith("Artifact removal: Restore compressed video")
                   and ("matrix cores" in line) == vulkan for line in window.processing_lines())
        window.backend.set("pause", True)
        first = shot("first")
        if vulkan:
            # The plain shader on the same API: the same picture up to fp16 rounding
            window._rca_mma_lost("test")
            window.apply_picture()
            rca = next(s for s in query("get_property", "glsl-shaders")["data"] if "rca-" in s)
            assert "-mma-" not in rca and "without matrix cores (test)" in window.artifact_status
            wait(lambda: len(rca_passes()) == 11, 120)
            plain = shot("plain")
            worst, mean = difference(first, plain)
            print(f"matrix cores against plain on Vulkan: max {worst}, mean {mean:.5f} (8-bit RGB)")
            assert worst <= 1 and mean < 0.01, (worst, mean)
        window.set_picture({"artifacts": False})
        wait(lambda: not any("rca-" in s for s in query("get_property", "glsl-shaders")["data"]))
        off = shot("off")
        worst, mean = difference(first, off)
        assert worst >= 4 and mean > 0.2, (worst, mean)       # RCA really changed the blocky picture
        assert not errors
    finally:
        window.close()
        app.processEvents()


@pytest.mark.serial                     # counts seconds between two shader failures
def test_both_variants_failing_on_the_gpu_turn_artifact_removal_off_with_the_reason(tmp_path, monkeypatch):
    """A GPU that rejects both variants for real (a pass that does not compile): the matrix-core
    shader gives way to the plain one, visibly, and the plain one's own failure turns
    artifact removal off within a few seconds, whether libplacebo repeats a failure every
    frame or reports it once (the variants' pass names tell their failures apart)."""
    import re
    import luxacris.app
    from luxacris import rca
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, "GPU_SHADER_CACHE", tmp_path / "gpu")
    monkeypatch.setattr("luxacris.player_shaders.SHADER_CACHE", tmp_path / "shaders")
    monkeypatch.setenv("LUXACRIS_GPU_API", "vulkan")
    monkeypatch.setenv("LUXACRIS_HWDEC", "no")
    generate = rca.generate

    def broken(*args, **kwargs):        # luma's second pass of either variant does not compile
        text = generate(*args, **kwargs)
        out = re.sub(r"(//!DESC RCA Y L1(?: mma)?\n(?:[^\n]+\n)*\n)", r"\1#error forced failure (test)\n", text, count=1)
        assert out != text
        return out
    monkeypatch.setattr(rca, "generate", broken)
    clip = tmp_path / "blocks.y4m"
    make_clip(clip, 1280, 720, 8)
    settings = QSettings(str(tmp_path / "p.ini"), QSettings.Format.IniFormat)
    settings.setValue("rescale", False)     # Restore alone: no warm-up here, Double would compile in the player
    window = PlayerWindow(str(clip), settings=settings)
    errors, log = [], []
    window.backend.error.connect(errors.append)
    diagnostic = window._diagnostic
    window._diagnostic = lambda m: (log.append(m), diagnostic(m))
    window.resize(1280, 800)
    window.show()

    def wait(cond, timeout=30):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        raise AssertionError(f"Timed out: {window.artifact_status} | {log[-6:]}")

    try:
        wait(lambda: window.loaded or bool(errors))
        assert window.loaded, errors
        window.backend.set("loop-file", "inf")
        wait(lambda: window.gpu_context != "")
        window.set_picture({"restorer": "Restore · compressed video"})
        wait(lambda: window.rca_mma or window.rca_mma_failed or window.rca_failed, 60)  # once mpv knows the video
        wait(lambda: window.rca_mma_failed or window.rca_failed, 120)      # first use compiles
        assert window.rca_mma_failed == "its shader failed" and not window.rca_mma
        lost = time.monotonic()
        wait(lambda: window.rca_failed, 10)
        print(f"plain variant's failure counted {time.monotonic() - lost:.2f} s after the fallback")
        assert time.monotonic() - lost < 6
        assert window.artifact_status == "Artifact removal off · Restore shader failed on this GPU"
        assert any("matrix cores unavailable (its shader failed)" in m for m in log)
        assert not window.deband_failed
    finally:
        window.close()
        app.processEvents()
