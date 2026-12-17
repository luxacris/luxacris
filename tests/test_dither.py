# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
from array import array
import re

import pytest
from PySide6.QtWidgets import QApplication

from luxacris import dither
from luxacris.backend import MpvBackend
from luxacris.browser_protocol import validate_picture
from luxacris.config import DEFAULT_DITHER, DITHERS, picture_properties, with_dither, with_sharpener

@pytest.mark.parametrize("name, depth", [
    ("rgba8", 8), ("bgra8", 8), ("RGBA8", 8), ("rgb10a2", 10), ("bgr10a2", 10), ("rgba16", 16),
    ("rgba16hf", None), ("rgba32f", None), ("fbo", None), ("", None), (None, None), ("mystery", None)])
def test_format_depth(name, depth):
    # mpv reports libplacebo's name for the swapchain format; OpenGL reports "fbo".
    assert dither.format_depth(name) == depth


def test_auto_uses_error_diffusion_only_on_8_bit_output():
    assert dither.plan("auto", 8)[:2] == ("ed", 8)
    assert dither.plan("auto", 10)[:2] == ("temporal", None)
    method, _, status = dither.plan("auto", None)
    assert method == "temporal" and "unknown" in status
    assert dither.plan("ed", 10)[:2] == ("ed", 10)
    method, bits, status = dither.plan("ed", None)
    assert (method, bits) == ("ed", 8) and "unknown" in status    # 8 bits never breaks a deeper swapchain
    # a depth error diffusion is not made for (a 6-bit panel): libplacebo's dither, and why
    assert dither.plan("ed", 6) == ("temporal", None, "libplacebo temporal blue noise · "
                                    "error diffusion not made for 6-bit output")
    assert dither.plan("temporal", 8)[:2] == ("temporal", None)
    assert dither.plan("static", 8)[:2] == ("static", None)
    method, _, status = dither.plan("auto", 8, failed=True)
    assert method == "temporal" and "failed" in status


def test_auto_runs_error_diffusion_at_10_bits_only_on_32_bit_output_stages():
    """At 10 bits the hook's input must be the picture libplacebo would dither: Auto's error diffusion runs only on
    the output stages in 32-bit float once they are in effect; before that, without them (a stock mpv) or where
    libplacebo refused them, libplacebo's dither runs and the status says why, never the error diffusion on the
    16-bit input."""
    assert dither.plan("auto", 10, fps=23.976, stages=dither.EXACT) == (
        "ed", 10, "Error diffusion · 10-bit output · 24 fps video")
    for stages, why in ((None, "this mpv's build lacks 32-bit output stages"),
                        (dither.CHECKING, "checking the 32-bit output stages"),
                        (dither.REFUSED, "no 32-bit output stages on this GPU")):
        assert dither.plan("auto", 10, fps=24, stages=stages) == (
            "temporal", None, f"libplacebo temporal blue noise · 10-bit output · {why}")
    # faster video: the rate, as at 8 bits
    assert dither.plan("auto", 10, fps=59.94, stages=dither.EXACT) == (
        "temporal", None, "libplacebo temporal blue noise · 59.9 fps video")
    # a chosen error diffusion runs at 10 bits with or without them (on the 16-bit input without)
    for stages in (None, dither.CHECKING, dither.EXACT, dither.REFUSED):
        assert dither.plan("ed", 10, stages=stages) == ("ed", 10, "Error diffusion · 10-bit")
    assert dither.plan("auto", 8, fps=24, stages=None)[:2] == ("ed", 8)      # 8 bits need none


def test_auto_at_10_bits_follows_the_renders_a_second():
    """Above ED10_RENDERS pictures a second the error diffusion at 10 bits is paid at every one, and on a PQ
    output libplacebo's pattern turning at each is lower on colour (measured): there Auto keeps libplacebo's dither,
    said, on every output; a 60.002 Hz display counts as 60 Hz (RENDERS_MARGIN)."""
    exact = dict(fps=23.976, stages=dither.EXACT)
    assert dither.plan("auto", 10, renders=None, **exact)[:2] == ("ed", 10)       # not known
    assert dither.plan("auto", 10, renders=24, **exact)[:2] == ("ed", 10)         # the audio clock
    assert dither.plan("auto", 10, renders=dither.ED10_RENDERS, synced=True, **exact)[:2] == ("ed", 10)
    assert dither.plan("auto", 10, renders=60.002, synced=True, **exact)[:2] == ("ed", 10)
    assert dither.plan("auto", 10, renders=120, synced=True, **exact) == (
        "temporal", None, "libplacebo temporal blue noise · 10-bit output · display sync at 120 Hz")
    # the audio clock at a playback speed: the video's rate times the speed
    assert dither.plan("auto", 10, renders=75, **exact) == (
        "temporal", None, "libplacebo temporal blue noise · 10-bit output · 75 pictures a second")
    assert dither.plan("auto", 8, renders=120, **exact)[:2] == ("ed", 8)     # 8 bits: as before
    assert dither.plan("ed", 10, renders=120, **exact)[:2] == ("ed", 10)    # a choice stands


def test_the_32_bit_output_stages_option_joins_libplacebo_opts():
    from luxacris.config import (OUTPUT_FLOAT32_OPTION, with_output_float32, with_output_float32_arguments)
    assert OUTPUT_FLOAT32_OPTION == "output_fbos_float32=yes"
    props = with_dither(picture_properties(), "temporal")
    assert with_output_float32(props, True)["libplacebo-opts"] == "dither_temporal=yes,output_fbos_float32=yes"
    assert with_output_float32({"libplacebo-opts": ""}, True)["libplacebo-opts"] == "output_fbos_float32=yes"
    once = with_output_float32(props, True)
    assert with_output_float32(once, True) == once
    assert with_output_float32_arguments(["--libplacebo-opts=compact_hook_fbos=yes"], True) == [
        "--libplacebo-opts=compact_hook_fbos=yes,output_fbos_float32=yes"]
    assert with_output_float32_arguments(["--x"], False) == ["--x"]


def test_the_player_turns_off_32_bit_stages_after_the_depth_check(player):
    assert stages_on(player.props)
    frame(player, "rgba8")
    assert "output_fbos_float32=no" in player.props["libplacebo-opts"].split(",")


def test_the_player_omits_the_32_bit_switch_on_a_build_without_it(player):
    player.carried = False
    frame(player)
    assert "output_fbos_float32" not in player.props["libplacebo-opts"]


def test_auto_leaves_fast_video_to_temporal_blue_noise():
    assert dither.plan("auto", 8, fps=23.976)[:2] == ("ed", 8)
    assert dither.plan("auto", 8, fps=30)[:2] == ("ed", 8)
    method, _, status = dither.plan("auto", 8, fps=59.94)
    assert method == "temporal" and "59.9 fps" in status
    assert dither.plan("auto", 8, fps=None)[:2] == ("ed", 8)     # unknown rate: film default
    assert dither.plan("ed", 8, fps=120)[:2] == ("ed", 8)         # a forced choice ignores the rate


def test_properties_per_method():
    """mpv's options, and Dither's part of libplacebo-opts (the temporal blue noise), which it shares with others."""
    assert dither.properties("ed", 8) == {"dither": "no", "dither-depth": 8}
    assert dither.properties("temporal") == dither.properties("static") == {"dither": "fruit", "dither-depth": "auto"}
    assert dither.placebo_options("temporal") == {"dither_temporal": "yes"}
    assert dither.placebo_options("ed") == dither.placebo_options("static") == {"dither_temporal": None}


def test_libplacebos_dither_takes_a_given_depth():
    """The depth reaching the display, where mpv's auto would take another (Vulkan); error diffusion keeps
    its own bits."""
    assert dither.properties("temporal", depth=8)["dither-depth"] == 8
    assert dither.properties("static", None, 10)["dither-depth"] == 10
    assert dither.properties("static", None, None)["dither-depth"] == "auto"
    assert dither.properties("ed", 10, 8)["dither-depth"] == 10
    assert with_dither(picture_properties(), "temporal", depth=8)["dither-depth"] == 8


def test_with_dither_puts_error_diffusion_last_and_never_substitutes(tmp_path):
    shader = tmp_path / "ed.glsl"
    props = with_dither(with_sharpener(picture_properties(), "sharpen.glsl"), "ed", 8, shader)
    assert props["glsl-shaders"][-1] == str(shader) and len(props["glsl-shaders"]) == 2
    assert props["dither"] == "no" and props["dither-depth"] == 8
    with pytest.raises(ValueError):   # the plan says what runs instead (player_shaders._with_dither)
        with_dither(picture_properties(), "ed", 8, None)
    compare = with_dither(picture_properties(bypass=True), "static")
    assert compare["glsl-shaders"] == [] and compare.get("libplacebo-opts", "") == ""


def test_mask_is_a_128x128_rank_mask():
    data = array("H")
    data.frombytes(dither.MASK.read_bytes())
    assert len(data) == 128 * 128
    assert len(set(data)) == 128 * 128                       # every threshold rank once
    assert 0 < min(data) and max(data) < 65535


@pytest.mark.parametrize("bits, top", [(8, "255.0"), (10, "1023.0")])
def test_generated_shader(bits, top):
    text = dither.generate(bits)
    assert text.count("//!HOOK OUTPUT") == 2                 # calibration + error diffusion
    assert "//!SAVE LUXACRIS_DITHER_CAL" in text and "//!BIND LUXACRIS_DITHER_CAL" in text
    # stored as the picture it corrects is (four components): with compact_hook_fbos a hook gets the format
    # of the components it declares
    assert "//!COMPONENTS 4\n//!DESC luxacris dither calibration" in text
    assert f"const float TOP = {top}" in text
    assert "//!COMPUTE 248 56 64 1" in text
    assert "@" not in text.split("//!TEXTURE")[0]            # every template token substituted
    texture = text.split("//!BORDER REPEAT\n")[1].strip()
    assert texture == dither.MASK.read_bytes().hex()
    assert text == dither.generate(bits)                     # deterministic


def test_only_8_and_10_bit_output():
    with pytest.raises(ValueError):
        dither.generate(12)


def test_the_pattern_turns_with_libplacebos_frame_unless_a_phase_fixes_it(tmp_path):
    """As shipped the orientation is read from `frame`, which advances twice a render (the file's two passes), so
    it takes the next of the 8 with every render; a phase (the golden frames') puts one orientation in its place
    and changes nothing else."""
    shipped, fixed = dither.generate(8), dither.generate(8, phase=6)
    code = [line.split("//")[0] for line in fixed.splitlines()]
    assert "int k = (frame >> 1) & 7;" in shipped and not any(re.search(r"\bframe\b", line) for line in code)
    assert fixed == shipped.replace("int k = (frame >> 1) & 7;", "int k = 6;")
    assert dither.shader_file(8, tmp_path, phase=6).read_text(encoding="utf-8") == fixed
    for wrong in (-1, 8, 2.5):
        with pytest.raises(ValueError):
            dither.generate(8, phase=wrong)


def test_shader_file_is_written_once_and_named_by_content(tmp_path):
    path = dither.shader_file(8, tmp_path)
    assert path.name.startswith("dither-ed-8bit-") and path.read_text(encoding="utf-8") == dither.generate(8)
    stamp = path.stat().st_mtime_ns
    assert dither.shader_file(8, tmp_path) == path and path.stat().st_mtime_ns == stamp
    assert dither.shader_file(10, tmp_path) != path


def test_browser_can_choose_only_known_dithers():
    assert DEFAULT_DITHER in DITHERS
    for name in DITHERS:
        assert validate_picture({"dither": name}) == {"dither": name}
    for bad in ("error-diffusion", "", True, "--glsl-shaders=x"):
        with pytest.raises(ValueError):
            validate_picture({"dither": bad})


def test_backend_observes_the_output_format():
    QApplication.instance() or QApplication([])
    backend = MpvBackend()
    sent = []
    backend.command = lambda *args: sent.append(args)
    backend._connected()
    observed = [args[2] for args in sent if args[0] == "observe_property"]
    assert "video-target-params/pixelformat" in observed and "video-target-params" in observed


def test_floating_point_output_never_gets_8_bit_error_diffusion():
    from luxacris import dither
    assert dither.float_format('rgba16hf') and dither.float_format('rgba32f')
    assert not dither.float_format('rgba8') and not dither.float_format('fbo') and not dither.float_format(None)
    for mode in ('ed', 'auto'):
        method, bits, status = dither.plan(mode, None, float_output=True)
        assert method == 'temporal' and bits is None and 'floating-point' in status
    assert dither.plan('ed', None)[:2] == ('ed', 8)       # unknown (not float): the explicit choice stands


def test_output_depth_is_the_swapchain_capped_by_the_display():
    # Both APIs pick rgb10a2 for SDR too; mpv's dither-depth=auto quantises to the
    # display's DXGI BitsPerColor when that is lower (measured).
    assert dither.output_depth('rgb10a2', 8) == 8
    assert dither.output_depth('rgb10a2', 10) == 10 and dither.output_depth('rgb10a2', 12) == 10
    assert dither.output_depth('rgba8', 10) == 8
    assert dither.output_depth('rgb10a2', None) == 10 and dither.output_depth('rgb10a2', 0) == 10
    assert dither.output_depth('rgb10a2', True) == 10                   # not a depth
    assert dither.output_depth('rgba16hf', 8) is None and dither.output_depth('', 8) is None
@pytest.fixture
def player(tmp_path, monkeypatch):
    """A player whose mpv never starts, on a 10-bit display, its picture properties recorded; its mpv build has
    the 32-bit output stages (`window.carried`)."""
    from PySide6.QtCore import QSettings
    from luxacris import display_probe
    from luxacris.app import PlayerWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, "start", lambda *_: None)
    monkeypatch.setattr(display_probe, "display_info", lambda target=None: None)
    settings = QSettings(str(tmp_path / "player.ini"), QSettings.Format.IniFormat)
    settings.setValue("display/refresh_sync", "audio")    # dither runs at the video rate
    window = PlayerWindow(settings=settings)
    props, notes = {}, []
    monkeypatch.setattr(window.backend, "set", lambda key, value: props.__setitem__(key, value))
    monkeypatch.setattr(window.backend, "command", lambda *args: None)
    monkeypatch.setattr(window, "_player_note", notes.append)
    window.carried = True
    monkeypatch.setattr(PlayerWindow, "_output_float32_carried", lambda self: getattr(self, "carried", False))
    window.props, window.notes = props, notes
    window._event({"event": "property-change", "name": "container-fps", "data": 23.976})
    window._event({"event": "property-change", "name": "video-params",
                   "data": {"w": 3840, "h": 2160, "dw": 3840, "dh": 2160, "pixelformat": "yuv420p10",
                            "gamma": "bt.1886"}})
    yield window
    window.close()


def stages_on(props):
    return "output_fbos_float32=yes" in (props.get("libplacebo-opts") or "").split(",")


def frame(window, swapchain="rgb10a2"):
    window._event({"event": "property-change", "name": "video-target-params/pixelformat", "data": swapchain})


def shown(window, frames=1):
    """mpv shows new frames (their positions)."""
    for _ in range(frames):
        window._event({"event": "property-change", "name": "time-pos", "data": (window.position or 0) + 0.042})


def checked(window):
    """The first frame reported and the next shown: the 32-bit stages' check waits STAGES_SETTLE_MS; it passes."""
    frame(window)
    for _ in range(window.STAGES_FRAMES):
        if window._stages_state == "armed":
            shown(window)
    assert window._stages_state == "settling"
    window._stages_settled(window._stages_token)


REFUSED = {"event": "log-message", "prefix": "vo/gpu-next/libplacebo", "level": "warn",
           "text": "Found no 32-bit float format with the capabilities of rgba16f, output stages stay in rgba16f\n"}


def test_the_player_runs_10_bit_error_diffusion_once_a_frame_rendered_on_the_32_bit_stages(player):
    """The first frame renders with the stages asked for (the output depth is not known yet); once it rendered and
    libplacebo has not refused them for STAGES_SETTLE_MS, Auto runs the error diffusion at 10 bits on them."""
    assert player.dither_status == "libplacebo temporal blue noise · output depth unknown"
    assert stages_on(player.props) and player.props["dither"] == "fruit"
    frame(player)
    assert player.output_depth == 10 and player._stages_state == "armed"      # that frame may predate the option
    shown(player)
    assert player._stages_state == "settling"
    assert player.dither_status == "libplacebo temporal blue noise · 10-bit output · checking the 32-bit output stages"
    assert stages_on(player.props) and not any("dither-ed" in s for s in player.props["glsl-shaders"])
    player._stages_settled(player._stages_token)
    assert player.dither_status == "Error diffusion · 10-bit output · 23.976 fps video"
    assert player.props["glsl-shaders"][-1].split("\\")[-1].startswith("dither-ed-10bit")
    assert player.props["dither"] == "no" and player.props["dither-depth"] == 10 and stages_on(player.props)
    # libplacebo's warning later on (each render repeats it): the stages are not in effect, so libplacebo's dither
    player._event(REFUSED)
    assert player.dither_status == "libplacebo temporal blue noise · 10-bit output · no 32-bit output stages on this GPU"
    assert player.props["dither"] == "fruit" and not stages_on(player.props)
    assert not any("dither-ed" in s for s in player.props["glsl-shaders"])
    assert any("no 32-bit output stages on this GPU" in note for note in player.notes)
    player._event(REFUSED)
    assert len([n for n in player.notes if "32-bit output stages" in n]) == 1        # said once


def test_the_check_counts_only_frames_rendered_after_the_option_was_sent(player):
    """The 300 ms wait starts from the frames mpv renders after the 32-bit stages were asked for, never from when
    the picture's properties were built (a slow compile, a hidden window: no frame, no check)."""
    frame(player, "rgba8")                      # 8 bits: the option is no longer asked for
    assert not stages_on(player.props) and player._stages_state == "armed"
    shown(player, 5)                            # frames without the option: not counted
    assert player._stages_state == "armed"
    frame(player)                               # 10 bits: Auto asks for them now; this frame was rendered before
    assert stages_on(player.props) and player._stages_state == "armed" and player._stages_frames == 0
    player.apply_picture()                      # built again: no frame yet, no wait
    assert player._stages_state == "armed" and player._stages_token is None
    shown(player)
    assert player._stages_state == "armed"
    shown(player)
    assert player._stages_state == "settling"
    player._stages_settled(player._stages_token)
    assert player.dither_status.startswith("Error diffusion · 10-bit output")


def test_a_new_position_counts_as_a_render_only_while_the_window_is_drawn(player, monkeypatch):
    """mpv reports no render as such: a minimised window's time-pos moves on with no render, so it is not
    counted; the output target reported is."""
    frame(player)
    monkeypatch.setattr(type(player), "isMinimized", lambda self: True)
    shown(player, 5)
    assert player._stages_state == "armed" and player._stages_frames == 1
    monkeypatch.setattr(type(player), "isMinimized", lambda self: False)
    shown(player)
    assert player._stages_state == "settling"


def test_a_refusal_before_the_check_settles_never_runs_the_diffusion_on_the_16_bit_input(player):
    frame(player)
    shown(player)
    token = player._stages_token
    player._event(REFUSED)
    player._stages_settled(token)               # the timer fires after the warning: nothing changes
    assert player._stages_state == "refused" and player.dither_method == "temporal"
    assert player.dither_status.endswith("no 32-bit output stages on this GPU") and not stages_on(player.props)
    # a new mpv checks again
    player._ready()
    player.apply_picture()
    assert stages_on(player.props)


def test_a_stock_mpv_keeps_libplacebos_dither_at_10_bits_and_says_why(player):
    player.carried = False
    player.apply_picture()
    assert not stages_on(player.props)
    frame(player)
    assert not stages_on(player.props)
    assert player.dither_status == ("libplacebo temporal blue noise · 10-bit output · "
                                    "this mpv's build lacks 32-bit output stages")
    # a chosen error diffusion runs, on the 16-bit input, without the option
    player.set_picture({"dither": "Error diffusion"})
    assert player.dither_method == "ed" and player.props["dither-depth"] == 10 and not stages_on(player.props)


def test_the_stages_are_asked_for_only_where_the_10_bit_diffusion_may_run(player):
    frame(player, "rgba8")      # an 8-bit output: error diffusion at 8 bits needs none
    assert player.dither_status.startswith("Error diffusion · 8-bit") and not stages_on(player.props)
    checked(player)
    assert player.dither_method == "ed" and stages_on(player.props)
    player.set_picture({"dither": "Blue noise · temporal"})
    assert not stages_on(player.props)
    player.set_picture({"dither": "Auto"})
    player._event({"event": "property-change", "name": "container-fps", "data": 59.94})
    assert player.dither_status == "libplacebo temporal blue noise · 59.94 fps video" and not stages_on(player.props)
    player._event({"event": "property-change", "name": "container-fps", "data": 25.0})
    assert player.dither_status.startswith("Error diffusion · 10-bit output") and stages_on(player.props)


def test_compare_turns_the_32_bit_stages_off_and_restores_them(player):
    checked(player)
    assert stages_on(player.props)
    player.compare.click()
    assert "output_fbos_float32=no" in player.props["libplacebo-opts"].split(",")
    player.compare.click()
    assert stages_on(player.props)


def test_auto_at_10_bits_under_display_sync_follows_the_display_rate(player, monkeypatch):
    checked(player)
    player._event({"event": "property-change", "name": "video-target-params",
                   "data": {"gamma": "pq", "primaries": "bt.2020", "colorlevels": "full"}})
    assert player.dither_status.startswith("Error diffusion · 10-bit output")       # the audio clock: 24 a second
    player._event({"event": "property-change", "name": "display-fps", "data": 120.0})
    assert player.dither_method == "ed"
    monkeypatch.setattr(type(player), "video_sync_choice", lambda self: "display-resample")
    monkeypatch.setattr(type(player.backend), "connected", property(lambda self: True))
    player.apply_video_sync()
    assert player.dither_status == "libplacebo temporal blue noise · 10-bit output · display sync at 120 Hz"
    assert not stages_on(player.props)
    player._event({"event": "property-change", "name": "display-fps", "data": 60.002})
    assert player.dither_status.startswith("Error diffusion · 10-bit output") and stages_on(player.props)
    # SDR on a 10-bit output: the same limit (the cost at every render)
    player._event({"event": "property-change", "name": "video-target-params",
                   "data": {"gamma": "bt.1886", "primaries": "bt.709", "colorlevels": "full"}})
    player._event({"event": "property-change", "name": "display-fps", "data": 144.0})
    assert player.dither_status == "libplacebo temporal blue noise · 10-bit output · display sync at 144 Hz"


def test_auto_at_10_bits_with_the_audio_clock_counts_the_playback_speed(player):
    """With the audio clock mpv renders the video's frames times the speed (at most the display's rate)."""
    checked(player)
    player._event({"event": "property-change", "name": "container-fps", "data": 30.0})
    player._event({"event": "property-change", "name": "display-fps", "data": 120.0})
    assert player.dither_status.startswith("Error diffusion · 10-bit output")
    player.speed.setValue(2.5)                  # 75 pictures a second
    QApplication.processEvents()
    assert player.dither_status == "libplacebo temporal blue noise · 10-bit output · 75 pictures a second"
    player.speed.setValue(2.0)                  # 60
    QApplication.processEvents()
    assert player.dither_status.startswith("Error diffusion · 10-bit output")
    player.speed.setValue(4.0)                  # 120, the display's rate
    QApplication.processEvents()
    assert player.dither_status == "libplacebo temporal blue noise · 10-bit output · 120 pictures a second"

def test_auto_at_10_bits_runs_the_error_diffusion_on_every_output_transfer(player):
    """Measured lower or within 0.0005 of libplacebo's dither on SDR, PQ and HLG outputs up to 60 renders a
    second: Auto runs the 10-bit error diffusion on each, and a change of the output's transfer keeps it."""
    checked(player)
    for gamma, primaries, trc in (("hlg", "bt.2020", "hlg"), ("pq", "bt.2020", "pq"), ("bt.1886", "bt.709", "sdr"),
                                  ("hlg", "bt.2020", "hlg")):
        player._event({"event": "property-change", "name": "video-target-params",
                       "data": {"gamma": gamma, "primaries": primaries, "colorlevels": "full"}})
        assert player.stage_trc() == trc
        assert player.dither_status == "Error diffusion · 10-bit output · 23.976 fps video", gamma
        assert player.props["glsl-shaders"][-1].split("\\")[-1].startswith("dither-ed-10bit") and stages_on(player.props)


def test_fit_to_this_gpus_first_step_gives_the_10_bit_error_diffusion_up_and_says_so(player):
    checked(player)
    assert player.dither_method == "ed" and stages_on(player.props)
    # read even where no other stage Fit can step runs
    active, player.active_shaders = player.active_shaders, {"dither"}
    assert player._tier_tracked()
    player.active_shaders = active
    player.tier_steps = ("dither10",)
    player.apply_picture()
    assert player.dither_method == "temporal" and player.dither_stepped and not stages_on(player.props)
    assert player.dither_status == "libplacebo temporal blue noise · error diffusion too slow on this GPU"
    frame(player, "rgba8")                      # at 8 bits the step does nothing (the candidate step is another)
    assert player.dither_method == "ed" and not player.dither_stepped
