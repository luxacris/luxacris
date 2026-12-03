# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""RCA artifact remover in the real player (native mpv, GPU). Run with LUXACRIS_INTEGRATION=1 on Windows.
The window is shown off-screen without activation, so the desktop is not disturbed."""
from array import array
import os
from pathlib import Path
import subprocess
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from luxacris import enhancement_layer, matrix_cores, rca, shader_forms
from luxacris.app import PlayerWindow
from luxacris.pixel_formats import EL_AFTER, EL_FEL_D3D11_REASON
from luxacris.user_shaders import descriptions
from conftest import effects, gpu_rejects

pytestmark = pytest.mark.integration


def make_clip(path, w, h, bits, frames=36):
    """4:2:0 Y4M with 8x8 blocks of alternating level (blocking material)."""
    one = 1 << (bits - 8)
    row0 = [(100 + 12 * ((x // 8) % 2)) * one for x in range(w)]
    row1 = [(100 + 12 * ((x // 8 + 1) % 2)) * one for x in range(w)]
    code, tag = ("B", "C420jpeg") if bits == 8 else ("H", f"C420p{bits} XYSCSS=420P{bits}")
    luma = b"".join(array(code, row0 if (y // 8) % 2 == 0 else row1).tobytes() for y in range(h))
    chroma = array(code, [128 * one]).tobytes() * (w * h // 2)
    with path.open("wb") as f:
        f.write(f"YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 {tag}\n".encode())
        for _ in range(frames):
            f.write(b"FRAME\n" + luma + chroma)


@pytest.mark.parametrize("bits", [8, 10])
def test_rca_runs_first_and_falls_back(tmp_path, bits):
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / f"blocks{bits}.y4m"
    make_clip(clip, 1280, 720, bits)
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
        wait(lambda: request in responses, 90)   # mpv answers after a first-use compile
        return responses[request].get("data")

    def passes(prefix):
        return {p["desc"] for p in (query("vo-passes") or {}).get("fresh", []) if p["desc"].startswith(prefix)}

    try:
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors))
        assert window.loaded, errors
        window.backend.set("loop-file", "inf")   # keep fresh frames coming through a first-use compile
        # On with Auto for a fresh profile
        assert window.artifacts.isChecked() and window.restorer.isEnabled()
        # Auto (the default) reads codec, bitrate, frame rate and size from mpv; a
        # Y4M is raw video, so there is nothing to restore
        assert window.restorer.currentText() == "Auto"
        wait(lambda: window.rca_estimate.measured and window.video_fps == 24 and window.file_size)
        assert window.video_codec == "rawvideo" and window.rca_choice.preset is None and window.rca_final
        assert "lossless" in window.artifact_status
        # Source effects in order (the output dither, display dependent, is left out).
        def kinds():
            return [Path(s).name.split("-")[0] for s in effects(query("glsl-shaders"))]
        assert kinds() == ["pmp"]
        window.set_picture({"restorer": "Restore · compressed video"})
        assert kinds() == ["rca", "pmp"]
        assert Path(query("glsl-shaders")[0]).name.startswith(f"rca-1280x720-{bits}bit-22-sdr-compressed-")
        wait(lambda: len(passes("RCA")) == 11, 90)   # 5 luma, the luma guide copy, 5 chroma; first use compiles (FXC: ~30 s)
        # on Vulkan the path follows the name ("· matrix cores ·", luxacris.rca.mma)
        assert window.artifact_status.replace("matrix cores · ", "").startswith("Restore compressed video · 1280×720")
        # mpv reports the variant in the pass names: the matrix-core one's end in " mma"
        assert all(p.endswith(" mma") == window.rca_mma for p in passes("RCA")), passes("RCA")
        window.set_picture({"restorer": "Restore · detail-preserving"})
        assert "-detail-" in query("glsl-shaders")[0]
        window.compare.click()
        assert effects(query("glsl-shaders")) == []
        window.compare.click()
        # Dolby Vision profile 7 follows the enhancement layer (restore.md Formats):
        # frames without an RPU, as these, have nothing added after the hooks, so it runs ...
        window._tracks([{"type": "video", "id": 1, "selected": True, "dolby-vision-profile": 7}])
        assert window.display.enhancement_layer() == enhancement_layer.BASE
        assert Path(query("glsl-shaders")[0]).name.startswith("rca-")
        # ... and a rendered frame that shows a full layer (FEL) added after them moves it after the layer
        # where this mpv has the stage there and renders with Vulkan (libplacebo-0019), else turns it off; said
        assert window._layer_passes(["color decoding, reshaping, enhancement layer"])
        assert window.display.enhancement_layer() == enhancement_layer.COMPOSED
        stage = window._after_layer_stage()
        if stage == "run":
            assert f"{shader_forms.AFTER_LAYER_SUFFIX}-" in Path(query("glsl-shaders")[0]).name
            assert window.artifact_status.endswith(EL_AFTER)
            assert f"Restore runs {EL_AFTER} (FEL)" in window.backend.last_log
        else:
            why = EL_FEL_D3D11_REASON if stage == "d3d11" else enhancement_layer.FEL_REASON
            assert not any(Path(s).name.startswith("rca-") for s in query("glsl-shaders"))
            assert window.artifact_status == f"Artifact removal off · {why}"
            assert f"Restore off: {why}" in window.backend.last_log
        window.display.el_composed = False      # what a frame showed holds for the file: undone for the rest
        window._tracks([{"type": "video", "id": 1, "selected": True}])
        assert Path(query("glsl-shaders")[0]).name.startswith("rca-")
        # A GPU that rejects the shader turns only the remover off; on Vulkan the
        # matrix-core shader first gives way to the plain one, visibly (luxacris.rca.mma)
        if window.rca_mma:
            mma = query("glsl-shaders")[:1]
            gpu_rejects(window, "[vo/gpu-next/libplacebo] Failed executing hook RCA Y L1 mma", mma)
            assert window.rca_mma_failed and not window.rca_failed and not window.rca_mma
            assert "-mma-" not in query("glsl-shaders")[0] and "without matrix cores" in window.artifact_status
            # the matrix variant's failure repeated for queued frames names its tagged passes:
            # no verdict on the plain shader (player_failures._other_variant; with mpv's list, the matrix
            # shader it names is no longer in the chain)
            gpu_rejects(window, "[vo/gpu-next/libplacebo] Failed executing hook RCA Y L1 mma", mma)
            assert not window.rca_failed
        gpu_rejects(window, "[vo/gpu-next/libplacebo] Failed executing hook RCA Y L0", query("glsl-shaders")[:1])
        assert window.rca_failed and not window.deband_failed
        assert kinds() == ["pmp"]
        window.set_picture({"artifacts": False})
        assert window.artifact_status == "Artifact removal off"
        assert not errors
    finally:
        window.close()
        app.processEvents()

def encode_h264(src, dest, crf):
    """Compress a clip with the player's own mpv (encoding mode opens no window)."""
    mpv = os.environ.get("LUXACRIS_MPV") or str(Path(__file__).parents[1] / ".tools" / "mpv-patched" / "mpv.exe")
    subprocess.run([mpv, "--no-config", str(src), f"--o={dest}", "--ovc=libx264",
                    f"--ovcopts=crf={crf},preset=veryfast,g=12", "--of=matroska"],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                   creationflags=subprocess.CREATE_NO_WINDOW)


@pytest.mark.parametrize("name,noise,crf,expected", [
    ("clip.mkv", False, 40, {"compressed"}),                   # a starved stream
    ("clip.mkv", True, 4, {None}),                             # a high-quality source
    ("Film.2020.1080p.BDRemux.mkv", False, 40, {None}),       # a remux is left alone at any rate
])
def test_auto_picks_the_preset_from_the_bitrate(tmp_path, name, noise, crf, expected):
    app = QApplication.instance() or QApplication([])
    raw = tmp_path / "src.y4m"
    make_clip(raw, 640, 360, 8, frames=96)
    if noise:   # incompressible texture: a high bitrate at any quality
        data = raw.read_bytes()
        head = data.index(b"FRAME\n")
        frames = data[head:].split(b"FRAME\n")[1:]
        raw.write_bytes(data[:head] + b"".join(b"FRAME\n" + os.urandom(640 * 360) + f[640 * 360:] for f in frames))
    clip = tmp_path / name
    encode_h264(raw, clip, crf)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("rescale", False)     # no warm-up here: Double would compile in the player
    window = PlayerWindow(str(clip), settings=settings)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    window.move(-20000, -20000)
    window.show()
    try:
        window.backend.set("loop-file", "inf")
        deadline = time.monotonic() + 60
        while not window.rca_final and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        state = (window.artifact_status, window.video_codec, window.video_fps, window.file_size, window.duration,
                 window.rca_estimate.samples, window.rca_estimate.declared, window.rca_format)
        assert window.rca_final and window.video_codec == "h264", state
        assert window.rca_choice.preset in expected, window.artifact_status
        shader = window._rca_shader()
        if window.rca_choice.preset:
            assert f"-{window.rca_choice.preset}-" in shader.name
            label = {"detail": "detail-preserving", "compressed": "compressed video"}[window.rca_choice.preset]
            assert window.artifact_status.replace("matrix cores · ", "").startswith(f"Restore {label} · auto · ")
            assert "Mb/s H.264" in window.artifact_status
        else:
            assert shader is None and window.artifact_status.startswith("Artifact removal off · auto · ")
            assert ("Blu-ray remux" if "Remux" in name else "high quality source") in window.artifact_status
    finally:
        window.close()
        app.processEvents()


def test_rca_and_pmp_run_on_vulkan_videos_padded_planes(tmp_path):
    """Vulkan Video (the default decoder on Vulkan) hands the hooks H.264 1080p at its
    coded size, 1920x1088 in LUMA (luxacris.hook_gate): RCA and PMP still run, on the
    picture. With another decoder the planes are 1920x1080 and this checks nothing new."""
    app = QApplication.instance() or QApplication([])
    raw, clip = tmp_path / "blocks.y4m", tmp_path / "clip.mkv"
    make_clip(raw, 1920, 1080, 8, frames=48)
    encode_h264(raw, clip, 30)
    window = PlayerWindow(str(clip), settings=QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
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
        wait(lambda: request in responses, 90)
        return responses[request].get("data")

    def passes(prefix):
        return {p["desc"] for p in (query("vo-passes") or {}).get("fresh", []) if p["desc"].startswith(prefix)}

    def deband_ran():
        """Every pass of the Deband file the player loaded is listed."""
        files = [s for s in effects(query("glsl-shaders")) if Path(s).name.startswith("pmp-")]
        return len(files) == 1 and passes("PMP") == set(descriptions(files[0]))

    try:
        wait(lambda: window.loaded and window.position > 0.2 or bool(errors), 30)
        assert window.loaded, errors
        window.backend.set("loop-file", "inf")
        if query("hwdec-current") != "vulkan":
            pytest.skip(f"not decoded by Vulkan Video here ({query('hwdec-current')})")
        assert (query("video-params")["w"], query("video-params")["h"]) == (1920, 1080)
        window.set_picture({"restorer": "Restore · compressed video", "debander": "Deband · compressed video"})
        wait(lambda: len(passes("RCA")) == 11 and deband_ran(), 90)
        assert window.artifact_status.replace("matrix cores · ", "").startswith("Restore compressed video · 1920×1080")
        assert window.rca_mma == (window.render_api() == "vulkan" and matrix_cores.decide(window.gpu_context)[0])
        # The player's own check (vo-passes after a second of playback) sees both running. It checks
        # every stage of the chain (Chroma; Double, Upscale and Downscale where this
        # size runs them), so it is done once none is left to see.
        wait(lambda: not window._hook_pending() or bool(window.hook_idle), 30)
        assert window.hook_idle == set()
        assert {window._hook_paths["rca"], window._hook_paths["pmp"]} <= window._hook_seen
        assert not errors and "Failed executing hook" not in window.backend.last_log
    finally:
        window.close()
        app.processEvents()
