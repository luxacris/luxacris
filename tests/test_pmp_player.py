# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""PMP debander in the real player (native mpv, GPU). Run with LUXACRIS_INTEGRATION=1 on Windows.
The window is shown off-screen without activation, so the desktop is not disturbed."""
from array import array
import os
from pathlib import Path
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from conftest import effects
from luxacris.app import PlayerWindow
from luxacris.user_shaders import descriptions

pytestmark = pytest.mark.integration


def make_clip(path, w=1280, h=720, frames=36):
    """10-bit 4:2:0 Y4M with a shallow horizontal luma ramp (banding material)."""
    row = array("H", (256 + x * 64 // w for x in range(w))).tobytes()
    chroma = array("H", [512]).tobytes() * (w * h // 2)
    with path.open("wb") as f:
        f.write(f"YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 C420p10 XYSCSS=420P10\n".encode())
        for _ in range(frames):
            f.write(b"FRAME\n" + row * h + chroma)


def test_pmp_debander_auto_choice_and_off_means_off(tmp_path):
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / "ramp10.y4m"
    make_clip(clip)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    # Rescale off: the chain counted here is without its plugins (they have their own tests:
    # test_doubler_player.py, test_upscale.py, test_downscale.py)
    settings.setValue("rescale", False)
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

    def pmp_passes():
        return {p["desc"] for p in (query("vo-passes") or {}).get("fresh", []) if p["desc"].startswith("PMP")}

    try:
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors))
        assert window.loaded, errors
        assert (window.video_format.width, window.video_format.bits) == (1280, 10)
        wait(lambda: window.media_tracks)
        tracks = window.media_tracks

        def event(name, data):
            window._event({"event": "property-change", "name": name, "data": data})

        def off():
            return (query("deband") is False and effects(query("glsl-shaders")) == []
                    and not window.strength.isEnabled())

        # Auto is the default for a fresh profile. A raw clip has no usable
        # bitrate (the file rate is implausible): detail-preserving.
        assert window.debander.currentText() == "Auto"
        shaders = effects(query("glsl-shaders"))
        assert query("deband") is False
        assert len(shaders) == 1 and "pmp-1280x720-10bit-22-quality" in Path(shaders[0]).name
        assert "Deband detail-preserving · auto · bitrate unknown" in window.stats.text()
        wait(lambda: pmp_passes() == set(descriptions(shaders[0])), 10)     # every pass of its file
        assert not window.strength.isEnabled()
        # Auto: Dolby Vision profile 7 turns debanding off entirely, not to mpv's deband
        video = next(t for t in tracks if t["type"] == "video")
        event("track-list", [{**video, "dolby-vision-profile": 7}])
        assert off() and "Debanding off · auto · UHD Blu-ray" in window.stats.text()
        assert "Dolby Vision profile 7" in window.stats.text()
        # Auto: a streaming-grade bitrate picks the compressed preset
        event("track-list", tracks)
        window.stream_bitrate = 2e6
        event("file-size", 0)
        assert "compressed" in effects(query("glsl-shaders"))[0] and "streaming-grade" in window.stats.text()
        # An explicit choice holds whatever Auto would pick, Dolby Vision profile 7 included
        window.debander.setCurrentText("Deband · detail-preserving")
        assert "quality" in effects(query("glsl-shaders"))[0]
        event("track-list", [{**video, "dolby-vision-profile": 7}])
        assert "quality" in effects(query("glsl-shaders"))[0]
        event("track-list", tracks)
        window.debander.setCurrentText("Deband · compressed video")
        assert "compressed" in effects(query("glsl-shaders"))[0]
        window.compare.click()
        assert query("deband") is False and effects(query("glsl-shaders")) == []
        window.compare.click()
        # A format PMP does not handle leaves debanding off and says so
        event("video-params", {**window.video_params, "pixelformat": "yuv444p10"})
        assert off() and "Debanding off · pixel format yuv444p10" in window.stats.text()
        event("video-params", {**window.video_params, "pixelformat": "yuv420p10"})
        assert len(effects(query("glsl-shaders"))) == 1
        window.debander.setCurrentText("mpv built-in")
        assert query("deband") is True and effects(query("glsl-shaders")) == [] and window.strength.isEnabled()
        window.deband.setChecked(False)
        assert off() and "Debanding off" in window.stats.text()
        assert not errors
    finally:
        window.close()
        app.processEvents()
