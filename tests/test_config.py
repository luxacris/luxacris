# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
from pathlib import Path
import pytest
from yt_dlp import YoutubeDL

from luxacris.config import format_selector, media_source, picture_properties, clock_text, qualities, PREMIUM
from luxacris.config import renderer_arguments, with_debander, with_dither, with_downscaler, with_sharpener, DEBANDERS
from luxacris.config import PIPELINE, ShaderChain, with_denoiser, with_doubler, with_motion, with_restorer, with_stage
from luxacris.config import with_chroma, with_upscaler
from luxacris.pmp_deband import PRESETS as PMP_PRESETS


def test_resolution_limit_selects_separate_audio_without_exceeding_height():
    info = {"id": "test", "title": "test", "extractor": "test", "formats": [
        {"format_id": "audio", "url": "https://example.com/audio", "vcodec": "none", "acodec": "aac", "ext": "m4a"},
        *[{"format_id": str(h), "height": h, "url": f"https://example.com/{h}",
           "vcodec": "h264", "acodec": "none", "ext": "mp4"} for h in (360, 720, 1080, 2160)]]}
    with YoutubeDL({"format": format_selector(1080), "quiet": True}) as ydl:
        result = ydl.process_ie_result(info, download=False)
    assert result["format_id"] == "1080+audio"


def youtube_formats(*items):
    return {"id": "test", "title": "test", "extractor": "test", "formats": [
        {"format_id": "audio", "url": "https://example.com/audio", "vcodec": "none", "acodec": "opus", "ext": "webm"},
        {"format_id": "sb0", "url": "https://i.ytimg.com/sb", "vcodec": "none", "protocol": "mhtml", "format_note": "storyboard"},
        *[{"format_id": fid, "url": f"https://example.com/{fid}", "vcodec": "vp9", "acodec": "none", "ext": "webm",
           "width": w, "height": h, "format_note": note} for fid, w, h, note in items]]}


def pick(selector, info):
    with YoutubeDL({"format": selector, "quiet": True}) as ydl:
        return ydl.process_ie_result(info, download=False)["format_id"]


def test_quality_lists_only_the_source_resolutions_and_premium():
    info = youtube_formats(("616", 1920, 1080, "1080p Premium"), ("248", 1920, 1080, "1080p"),
                           ("247", 1280, 720, "720p"), ("243", 640, 360, "360p"))
    choices, limits = qualities(info)
    assert [c["label"] for c in choices] == ["Auto", "1080p Premium", "1080p", "720p", "360p"]
    assert [c["value"] for c in choices] == [0, PREMIUM, 1080, 720, 360]
    # No 2160p on a 1080p source; Premium is a separate, explicit choice.
    assert pick(format_selector(PREMIUM, limits), info) == "616+audio"
    assert pick(format_selector(1080, limits), info) == "248+audio"
    assert pick(format_selector(720, limits), info) == "247+audio"


def test_quality_labels_vertical_and_letterboxed_video_like_youtube():
    vertical = youtube_formats(("1", 1080, 1920, "1080p60"), ("2", 720, 1280, "720p60"))
    choices, limits = qualities(vertical)
    assert [c["label"] for c in choices] == ["Auto", "1080p", "720p"]
    assert pick(format_selector(1080, limits), vertical) == "1+audio"
    film = youtube_formats(("3", 1920, 800, ""), ("4", 3840, 1600, "2160p"))
    assert [c["label"] for c in qualities(film)[0]] == ["Auto", "2160p", "800p"]
    assert qualities({})[0] == [{"value": 0, "label": "Auto"}]
    with pytest.raises(ValueError):
        format_selector(-1)


def listing(name):
    """A real listing of tests/data/youtube_audio, each format with an address (the fixture keeps none)."""
    import json
    info = json.loads((Path(__file__).parent / "data" / "youtube_audio" / name).read_text(encoding="utf-8"))
    return {"id": "test", "title": "test", "extractor": "test",
            "formats": [{**f, "url": f"https://example.com/{f['format_id']}"} for f in info["formats"]]}


def test_yt_dlp_plays_the_audio_track_asked_then_youtubes_default_then_the_original():
    """The YouTube player's audio part (youtube_audio.selector) in each Quality's choice, as yt-dlp reads it, on
    a real listing of 24 languages (English the original and YouTube's default)."""
    from luxacris.youtube_audio import selector
    info = listing("several_tracks.json")
    for quality in (0, 1080, PREMIUM):
        assert pick(format_selector(quality, audio=selector("de")), info).endswith("+251-2")      # German
        assert pick(format_selector(quality, audio=selector("pt-BR")), info).endswith("+251-23")  # not offered
        assert pick(format_selector(quality, audio=selector()), info).endswith("+251-23")
    # Where YouTube plays a dub by default (yt-dlp's language preference 5), that dub before the original.
    dubbed = {**info, "formats": [{**f, "language_preference": 5} if f.get("language") == "de" else f
                                  for f in info["formats"]]}
    assert pick(format_selector(720, audio=selector()), dubbed).endswith("+251-2")
    assert pick(format_selector(720, audio=selector("fr")), dubbed).endswith("+251-4")
    # The local player's addresses keep yt-dlp's best audio.
    assert pick(format_selector(720), dubbed).endswith("+251-23")
    # Premium asked where the video has none; a vertical video's own rule (no source list yet).
    standard = {**info, "formats": [f for f in info["formats"] if "Premium" not in (f.get("format_note") or "")]}
    assert pick(format_selector(PREMIUM, audio=selector("de")), standard).endswith("+251-2")
    vertical = youtube_formats(("1", 1080, 1920, "1080p"))
    vertical["formats"][0].update(language="en", language_preference=10)     # the original, yt-dlp's best
    vertical["formats"].append({"format_id": "de", "url": "https://example.com/de", "vcodec": "none", "acodec": "opus",
                                "ext": "webm", "language": "de"})
    assert pick(format_selector(1080, audio=selector("de")), vertical) == "1+de"
    # A descriptive track is a track of its own: asked, it plays; the original otherwise.
    described = listing("descriptive_track.json")
    assert pick(format_selector(0, audio=selector("en-desc")), described).endswith("+251-0")
    assert pick(format_selector(0, audio=selector("en")), described).endswith("+251-1")
    assert pick(format_selector(0, audio=selector()), described).endswith("+251-1")


def test_a_saved_height_picks_vertical_video_by_width_before_the_source_list_arrives():
    # A fresh open has no quality limits yet; 1080 means the 1080-wide stream of a Short.
    vertical = youtube_formats(("1", 1080, 1920, "1080p"), ("2", 720, 1280, "720p"), ("3", 480, 854, "480p"))
    assert pick(format_selector(1080), vertical) == "1+audio"
    assert pick(format_selector(720), vertical) == "2+audio"
    landscape = youtube_formats(("4", 3840, 2160, "2160p"), ("5", 1920, 1080, "1080p"), ("6", 1280, 720, "720p"))
    assert pick(format_selector(1080), landscape) == "5+audio"
    # A format without a width is never taken for a vertical one.
    unknown = youtube_formats(("7", None, 2160, "2160p"), ("5", 1920, 1080, "1080p"))
    assert pick(format_selector(1080), unknown) == "5+audio"


def test_streams_without_a_resolution_note_share_the_label_of_the_same_picture_size():
    # Premium's HLS stream says only "Premium"; a 1920x800 film is still 1080p.
    film = youtube_formats(("248", 1920, 800, "1080p"), ("616", 1920, 800, "Premium"), ("247", 1280, 534, "720p"))
    assert [c["label"] for c in qualities(film)[0]] == ["Auto", "1080p Premium", "1080p", "720p"]


def test_bypass_removes_shaders_and_debanding():
    assert picture_properties()["glsl-shaders"] == []
    bypass = picture_properties(bypass=True)
    assert not bypass["deband"]
    assert bypass["glsl-shaders"] == []
    assert bypass["scale"] == "bilinear" == picture_properties(scaler=None)["scale"]
    assert picture_properties(strength="Strong")["deband-iterations"] == 3


def test_pmp_debander_replaces_builtin_deband_only_when_debanding():
    shader = Path("pmp.glsl")
    props = with_debander(with_sharpener(picture_properties(), "sharpen.glsl"), shader)
    assert props["deband"] is False
    assert props["glsl-shaders"][0] == str(shader) and len(props["glsl-shaders"]) == 2
    off = picture_properties(deband=False)
    assert with_debander(off, shader) == off
    compare = picture_properties(bypass=True)
    assert with_debander(compare, shader) == compare
    assert with_debander(picture_properties(), "builtin") == picture_properties()
    # off means off: no PMP shader never means mpv's deband instead
    none = with_debander(with_sharpener(picture_properties(), "sharpen.glsl"), None)
    assert none["deband"] is False and none["glsl-shaders"] == with_sharpener(picture_properties(), "sharpen.glsl")["glsl-shaders"]
    assert list(DEBANDERS)[0] == "Auto" and DEBANDERS["mpv built-in"] == "builtin"
    assert set(DEBANDERS.values()) - {"auto", "builtin"} <= set(PMP_PRESETS)


def test_input_validation(tmp_path):
    import os
    source = tmp_path / "a video.mp4"
    source.touch()
    assert media_source(str(source)) == os.path.abspath(source)
    assert media_source("https://youtu.be/test?t=10") == "https://youtu.be/test?t=10"
    for invalid in ("", "--script=bad.lua", "file://remote/file", "javascript:alert(1)"):
        with pytest.raises(ValueError):
            media_source(invalid)


def test_a_file_on_a_share_is_opened_as_named_and_not_looked_at(monkeypatch):
    """The source box's path on a network share or a mapped drive: no stat on the GUI thread (a
    sleeping share holds it for its timeout), and the path stays as the user named it (a mapped
    drive is not turned into its server's name). mpv opens it, or says why not."""
    import os
    from luxacris import local_library
    monkeypatch.setattr(local_library, 'drive_type', lambda root: local_library.DRIVE_REMOTE
                        if root.upper() == 'Z:\\' else 3)

    def no_stat(path):
        raise AssertionError(f'stat of {path}')
    monkeypatch.setattr(os.path, 'isfile', no_stat)
    assert media_source(r'Z:\Films\a.mkv') == r'Z:\Films\a.mkv'
    assert media_source(r'\\nas\films\a.mkv') == r'\\nas\films\a.mkv'
    assert media_source('"//nas/films/b.mkv"') == os.path.abspath('//nas/films/b.mkv')


def test_the_command_line_takes_a_file_named_like_an_option(tmp_path, monkeypatch):
    """A relative file whose name starts with '-' is the source, and an unknown option is left out:
    argparse would end the player with its message on the console pythonw does not have."""
    from luxacris.app import parse_arguments
    monkeypatch.chdir(tmp_path)
    (tmp_path / '-clip.mkv').touch()
    assert parse_arguments(['-clip.mkv']).source == '-clip.mkv'
    args = parse_arguments(['--browser', '--something'])
    assert args.browser and args.source == ''
    assert parse_arguments(['https://youtu.be/test']).source == 'https://youtu.be/test'


def test_clock():
    assert clock_text(None) == "0:00"
    assert clock_text(3661.5) == "1:01:01"


def test_renderer_arguments_are_the_gpu_apis():
    """The cases are in tests/test_gpu_api.py; config only hands them on."""
    from luxacris import gpu_api
    for environ in ({}, {'LUXACRIS_GPU_API': 'd3d11', 'LUXACRIS_HWDEC': 'no'}):
        assert renderer_arguments(environ) == gpu_api.arguments(environ)


def test_sharpener_hooks_output_after_the_downscaler_and_before_error_diffusion():
    props = with_downscaler(with_debander(picture_properties(), "pmp.glsl"), "downscale.glsl")
    props = with_dither(with_sharpener(props, "sharpen.glsl"), "ed", 8, "ed.glsl")
    assert props["glsl-shaders"] == ["pmp.glsl", "downscale.glsl", "sharpen.glsl", "ed.glsl"]
    # off means off: no shader, nothing else in its place
    assert with_sharpener(picture_properties(), None) == picture_properties()


def test_deband_again_after_sharpening_is_retired_and_has_no_stage():
    """The test option is retired: no stage after Sharpen."""
    assert "deband_again" not in PIPELINE
    with pytest.raises(ValueError):
        with_stage(picture_properties(), "deband_again", "again.glsl")


def test_pipeline_order_is_pinned_and_independent_of_the_call_order():
    # The measured order: changing it needs a new measurement (Denoise's place: docs/plugins/denoise.md;
    # Chroma's before Double: tests/test_chroma_gpu.py).
    # Your shaders' placements (design 11.32): Source ("custom"), a doubler in Double's place right after it,
    # After scaling after Downscale, Output after Sharpen and before Dither. Room (the HDR page) works on the
    # finished picture: after them all, before Dither only (tests/test_room.py).
    assert PIPELINE == ("denoise", "restore", "deband", "custom", "chroma", "double", "custom_double", "upscale",
                        "downscale", "custom_scaled", "levels", "motion", "sharpen", "custom_output", "room", "dither")
    steps = [lambda p: with_dither(p, "ed", 8, "ed.glsl"),
             lambda p: with_sharpener(p, "sharpen.glsl"),
             lambda p: with_motion(p, "motion.glsl"),
             lambda p: with_downscaler(p, "downscale.glsl"),
             lambda p: with_upscaler(p, "upscale.glsl"),
             lambda p: with_doubler(p, "double.glsl"),
             lambda p: with_chroma(p, "chroma.glsl"),
             lambda p: with_stage(p, "custom", "mine-1.glsl", "mine-2.glsl"),
             lambda p: with_stage(p, "custom_output", "mine-out.glsl"),
             lambda p: with_stage(p, "custom_scaled", "mine-scaled.glsl"),
             lambda p: with_stage(p, "custom_double", "mine-double.glsl"),
             lambda p: with_debander(p, "pmp.glsl"),
             lambda p: with_restorer(p, "rca.glsl"),
             lambda p: with_denoiser(p, "denoise.glsl")]
    expected = ["denoise.glsl", "rca.glsl", "pmp.glsl", "mine-1.glsl", "mine-2.glsl", "chroma.glsl", "double.glsl",
                "mine-double.glsl", "upscale.glsl", "downscale.glsl", "mine-scaled.glsl", "motion.glsl", "sharpen.glsl",
                "mine-out.glsl", "ed.glsl"]
    for order in (steps, steps[::-1], steps[3:] + steps[:3]):
        props = picture_properties()
        for step in order:
            props = step(props)
        assert props["glsl-shaders"] == expected
        assert props["glsl-shaders"].stages == ["denoise", "restore", "deband", "custom", "custom", "chroma", "double",
                                                "custom_double", "upscale", "downscale", "custom_scaled", "motion",
                                                "sharpen", "custom_output", "dither"]
    # a plain list (props built elsewhere) counts as the user's shaders
    assert with_stage({"glsl-shaders": ["mine.glsl"]}, "restore", "rca.glsl")["glsl-shaders"] == ["rca.glsl", "mine.glsl"]
    with pytest.raises(ValueError):
        with_stage(picture_properties(), "no-such-stage", "x.glsl")


def test_a_shader_chain_is_never_changed_without_its_stage():
    # A plain props["glsl-shaders"] += paths would add paths with no stage; every in-place change refuses instead.
    import copy
    import json
    chain = with_restorer(with_stage(picture_properties(), "custom", "mine.glsl"), "rca.glsl")["glsl-shaders"]
    for change in (lambda c: c.__iadd__(["x.glsl"]), lambda c: c.append("x.glsl"), lambda c: c.extend(["x"]),
                   lambda c: c.insert(0, "x"), lambda c: c.__setitem__(0, "x"), lambda c: c.__delitem__(0),
                   lambda c: c.remove("rca.glsl"), lambda c: c.pop(), lambda c: c.clear(), lambda c: c.sort(),
                   lambda c: c.reverse(), lambda c: c + ["x"], lambda c: ["x"] + c, lambda c: c * 2):
        with pytest.raises(TypeError, match="add"):
            change(chain)
    with pytest.raises(TypeError):
        chain += ["x.glsl"]
    assert chain == ["rca.glsl", "mine.glsl"] and chain.stages == ["restore", "custom"]
    assert chain.paths_of("restore") == ["rca.glsl"] and chain.paths_of("double") == []
    chain.stages.append("dither")     # a copy: the chain's own stages cannot drift
    assert chain.stages == ["restore", "custom"]
    # mpv gets exactly the list it got before; a copy keeps its stages
    assert json.dumps({"v": chain}) == json.dumps({"v": ["rca.glsl", "mine.glsl"]})
    assert copy.deepcopy(chain).stages == chain.stages and copy.deepcopy(chain) == chain
    with pytest.raises(ValueError):
        ShaderChain(["a.glsl"], ["enlarge"])


def test_a_switch_naming_a_missing_program_stops_and_names_the_switch(tmp_path, monkeypatch):
    """Off means off: LUXACRIS_MPV naming no file is an error naming the switch, never the checkout's
    .tools copy or PATH's in its place; the player's backend reports it and starts no mpv."""
    from PySide6.QtWidgets import QApplication
    from luxacris.backend import MpvBackend
    from luxacris.config import MissingOverride, executable
    missing = tmp_path / 'nowhere' / 'mpv.exe'
    monkeypatch.setenv('LUXACRIS_MPV', str(missing))
    with pytest.raises(MissingOverride, match=r'^LUXACRIS_MPV names .*mpv\.exe, which is not a file\. Correct '
                                              r'LUXACRIS_MPV or unset it'):
        executable('mpv')
    with pytest.raises(FileNotFoundError):          # an OSError, for callers that read a path's file
        executable('mpv')
    monkeypatch.setenv('LUXACRIS_FFMPEG', str(tmp_path / 'ffmpeg.exe'))
    with pytest.raises(MissingOverride, match='^LUXACRIS_FFMPEG names '):
        executable('ffmpeg')
    real = tmp_path / 'mpv.exe'
    real.write_bytes(b'')
    monkeypatch.setenv('LUXACRIS_MPV', str(real))
    assert executable('mpv') == str(real.resolve())
    # the backend: failed, with the switch's reason, and no process
    monkeypatch.setenv('LUXACRIS_MPV', str(missing))
    app = QApplication.instance() or QApplication([])  # noqa: F841
    backend = MpvBackend()
    errors = []
    backend.error.connect(errors.append)
    backend.start(0)
    assert backend.failed and len(errors) == 1 and errors[0].startswith('LUXACRIS_MPV names ')
    assert backend.process.processId() == 0


def test_libplacebo_opts_is_made_of_what_each_owner_sets_whatever_their_order():
    """mpv keeps libplacebo-opts whole: each owner sets its own options in it (with_libplacebo), alone or with the
    others in any order, and none takes away another's; an owner's option set to None leaves the value."""
    from itertools import permutations
    from luxacris.config import (with_hook_formats, with_output_float32, with_peak_on_gpu, with_subtitles_as_on_sdr,
                                 with_surround)
    owners = {'dither': (lambda p: with_dither(p, 'temporal'), {'dither_temporal=yes'}),
              'stages': (lambda p: with_output_float32(p, True), {'output_fbos_float32=yes'}),
              'hooks': (lambda p: with_hook_formats(p, True), {'compact_hook_fbos=yes'}),
              'peak': (lambda p: with_peak_on_gpu(p, True), {'peak_gpu_smoothing=yes'}),
              'subtitles': (lambda p: with_subtitles_as_on_sdr(p, False), {'overlays_sdr_blend=no'}),
              'room': (lambda p: with_surround(p, 0.9, 1000), {'surround_power=0.9', 'surround_peak=1000'})}
    for name, (owner, options) in owners.items():
        assert set(owner(picture_properties())['libplacebo-opts'].split(',')) == options, name
    every = set().union(*(options for _, options in owners.values()))
    for order in permutations(owners):
        props = picture_properties()
        for name in order:
            props = owners[name][0](props)
        assert set(props['libplacebo-opts'].split(',')) == every, order
    props = with_surround(with_dither(picture_properties(), 'temporal'), 0.9, 1000)
    assert with_dither(props, 'static')['libplacebo-opts'] == 'surround_power=0.9,surround_peak=1000'


def test_an_option_for_mpvs_arguments_takes_its_place_in_the_last_libplacebo_opts():
    """mpv keeps the last --libplacebo-opts whole: an option given for the arguments replaces its own value there, in
    its place, and the others stay as they are (with_libplacebo_option_arguments)."""
    from luxacris.config import with_libplacebo_option_arguments
    args = ['--libplacebo-opts=peak_gpu_smoothing=no,dither_temporal=yes', '--x']
    assert with_libplacebo_option_arguments(args, 'peak_gpu_smoothing=yes') == [
        '--libplacebo-opts=peak_gpu_smoothing=yes,dither_temporal=yes', '--x']


def test_rooms_part_is_its_power_and_peak_and_power_0_where_it_does_not_run_in_the_colour_mapping():
    """Room's options in libplacebo-opts: its power and the peak where it runs in the colour mapping; power 0 where
    it does not, sent (libplacebo keeps a value left out); none on a build without them."""
    from luxacris.config import with_surround
    on = with_surround({'libplacebo-opts': 'dither_temporal=yes'}, 0.8918, 1000)
    assert on['libplacebo-opts'] == 'dither_temporal=yes,surround_power=0.8918,surround_peak=1000'
    assert with_surround(on, 0)['libplacebo-opts'] == 'dither_temporal=yes,surround_power=0'
    assert with_surround(on, None)['libplacebo-opts'] == 'dither_temporal=yes'
    assert with_surround({}, None) == {}
