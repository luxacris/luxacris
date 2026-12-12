# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Real native mpv integration. Run with LUXACRIS_INTEGRATION=1 on Windows."""
import os
from pathlib import Path
import time

import pytest
from PySide6.QtCore import QSettings, Qt, QPoint
from PySide6.QtWidgets import QApplication, QPushButton
from PySide6.QtTest import QTest

from luxacris.app import PlayerWindow
from luxacris.browser_bridge import BrowserBridge
from conftest import FOREGROUND, effects, styled_app

pytestmark = pytest.mark.integration


def wait_until(app, condition, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for player state")


def make_clip(path):
    width, height = 320, 180
    luma = bytes(16 + (x // 16) * 10 for y in range(height) for x in range(width))
    frame = luma + bytes([128]) * (width * height // 2)
    with path.open("wb") as output:
        output.write(f"YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420jpeg\n".encode())
        for _ in range(24 * 12):
            output.write(b"FRAME\n" + frame)


def test_native_playback_controls_and_gpu_presets(tmp_path):
    app = styled_app()
    clip = tmp_path / "gradient.y4m"
    make_clip(clip)
    subs = tmp_path / "captions.srt"
    subs.write_text("1\n00:00:00,000 --> 00:00:11,000\nGPU playback test\n", encoding="utf-8")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    # Rescale off: the chain counted here is without its plugins (they have their own tests:
    # test_doubler_player.py, test_upscale.py, test_downscale.py)
    settings.setValue("rescale", False)
    window = PlayerWindow(str(clip), settings=settings)
    errors = []
    responses = {}
    window.backend.error.connect(errors.append)
    # the player's own queries may fail (a property mpv cannot give yet): log-only there, as in the product
    window.backend.command_error.connect(
        lambda m: None if any(mark in m for mark in PlayerWindow.LOG_ONLY_REQUESTS) else errors.append(m))
    window.backend.event.connect(lambda m: responses.update({m["request_id"]: m}) if "request_id" in m else None)
    window.show()

    def query(prop):
        request = window.backend.command("get_property", prop)
        wait_until(app, lambda: request in responses)
        return responses[request].get("data")

    try:
        wait_until(app, lambda: window.loaded or bool(errors))
        assert window.loaded, errors or window.backend.last_log
        wait_until(app, lambda: window.position > 0)
        assert query("current-vo") == "gpu-next"
        window.backend.set("pause", True)
        wait_until(app, lambda: window.paused)
        window.speed.setValue(1.75)
        assert query("speed") == 1.75
        window.backend.command("seek", 5, "absolute+exact")
        wait_until(app, lambda: abs(window.position - 5) < 0.2)
        window.backend.command("sub-add", str(subs), "select")
        window.external_subtitles.append(str(subs))
        wait_until(app, lambda: window.subtitles.count() == 2)
        window.sub_delay.setValue(0.5)
        assert query("sub-delay") == 0.5
        window.subtitles.setCurrentIndex(0)
        assert query("sid") in (False, "no")
        window.subtitles.setCurrentIndex(1)
        assert query("sid") == 1
        # Auto debanding (PMP here, replacing mpv's deband, the default); Rescale off (above): plain scaling.
        assert window.video_format.supported
        sharpens = [s for s in query("glsl-shaders") if "sharpen" in s]      # Auto: by the file's class (below)
        assert query("deband") is False and len(effects(query("glsl-shaders"))) == 1 + len(sharpens)
        assert query("scale") == "bilinear" and query("cscale") == "bilinear"
        assert window.deband_status.startswith('Deband ') and 'auto · ' in window.deband_status
        assert not window.strength.isEnabled() and not window.grain.isEnabled()
        window.set_picture({"debander": "mpv built-in", "debandStrength": "Strong"})
        assert query("deband") is True and query("deband-iterations") == 3 and effects(query("glsl-shaders")) == []
        assert window.strength.isEnabled()
        window.set_picture({"deband": False, "debander": "Deband · compressed video"})
        assert query("deband") is False and effects(query("glsl-shaders")) == []
        # Auto sharpening takes this local file's class (sharpen.auto_local) and says so; Medium adds the OUTPUT
        # sharpener after the scalers.
        assert bool(sharpens) == bool(window.sharpen_strength) and "auto · " in window.sharpen_status
        window.set_picture({"deband": True, "sharpen": True, "sharpener": "Medium"})
        window.compare.click()
        assert query("deband") is False
        assert effects(query("glsl-shaders")) == []
        window.compare.click()
        assert query("deband") is False
        assert len(effects(query("glsl-shaders"))) == 2
        assert "sharpen-medium-" in effects(query("glsl-shaders"))[-1]
        # Rescale on: its plugins come after the source-size effects and before the OUTPUT sharpener (the
        # dither, an OUTPUT hook that Auto adds only on an 8-bit swapchain, comes after it)
        window.set_picture({"rescale": True})
        downscaler = str(window._downscale_shader())
        assert "downscale" in downscaler and effects(query("glsl-shaders"))[-2] == downscaler
        assert any("upscale-" in s for s in effects(query("glsl-shaders")))
        assert query("scale") == "ewa_lanczossharp" and query("cscale") == "spline36"
        window.set_picture({"rescale": False})
        assert len(effects(query("glsl-shaders"))) == 2 and downscaler not in query("glsl-shaders")
        assert "Downscale" not in window.picture_summary() and window.picture_state()["rescale"] is False
        # The browser's allowlisted controls drive the real GPU/native window.
        window.browser_bridge = BrowserBridge(window, name=f'luxacris-test-{os.getpid()}')
        assert window.browser_bridge.listening
        local_source = window.source
        window.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
        window.browser_bridge.page_video = 'aqz-KE-bpKQ'  # as a page's hand-over of it, whose open records it
        metadata = {'video': 'aqz-KE-bpKQ', 'chapters': [{'start': 0, 'end': 12, 'title': 'Gradient'}]}
        window._event({'event': 'property-change', 'name': 'storyboard', 'data': metadata})
        assert window.browser_bridge.state()['chapters'] == metadata['chapters']
        window._event({'event': 'property-change', 'name': 'storyboard', 'data': {'video': 'Ab3_dE5-gH7', 'chapters': []}})
        assert window.browser_bridge.state()['chapters'] == metadata['chapters']
        # Large existing metadata leaves less room for optional chapter lists.
        import json
        from luxacris.browser_protocol import MAX_MESSAGE
        window.chapters = [{'start': i, 'end': i + 1, 'title': 'Chapter ' + 'x' * 150} for i in range(128)]
        window.storyboard = {'sheets': ['x' * 48000]}
        bounded = window.browser_bridge.state()
        assert 0 < len(bounded['chapters']) < 128
        assert len(json.dumps(bounded).encode()) < MAX_MESSAGE - 1
        window.storyboard = None
        window.chapters = metadata['chapters']
        def browser(action, value):
            return window.browser_bridge.handle({'action': action, 'video': 'aqz-KE-bpKQ', 'value': value})
        browser('picture', {'rescale': False})
        assert browser('compare', True)['picture']['sharpen'] is True
        assert window.browser_bridge.state()['picture']['rescale'] is False
        assert effects(query('glsl-shaders')) == []
        assert query('scale') == 'bilinear'
        browser('compare', False)
        assert query('scale') == 'bilinear'
        assert len(effects(query('glsl-shaders'))) == 2
        if FOREGROUND:
            window.showMaximized()
            assert browser('fullscreen', True)['fullscreen'] is True
            browser('fullscreen', False)
            assert window.isMaximized()
            window.showNormal()
        returned = browser('release', None)
        assert returned['paused'] is True
        window.source = local_source
        # Exercise the actual settings navigation, not just its hidden models.
        window.settings_menu.toggle()
        app.processEvents()
        def click_row(text):
            button = next(b for b in window.settings_menu.findChildren(QPushButton)
                          if b.isVisible() and b.accessibleName().startswith(text))
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            app.processEvents()
        click_row("Post-processing")
        click_row("Rescale off")
        assert query("scale") == "ewa_lanczossharp" and window.rescale.isChecked()
        assert window.settings_menu.page == "post"
        click_row("Debanding options")
        click_row("mpv built-in")
        assert query("deband") is True
        # The Artifact removal options page opens (and Left returns) without
        # changing the choice. Auto leaves this raw clip alone, so RCA never
        # starts its first-use compile here.
        before = (window.artifacts.isChecked(), window.restorer.currentText())
        click_row("Artifact removal options")
        assert window.settings_menu.page == "artifacts"
        assert (window.artifacts.isChecked(), window.restorer.currentText()) == before == (True, "Auto")
        assert not any(Path(s).name.startswith("rca-") for s in query("glsl-shaders"))
        assert any(b.isVisible() and b.accessibleName().startswith("Restore · detail-preserving")
                   for b in window.settings_menu.findChildren(QPushButton))
        QTest.keyClick(window.settings_menu.focusWidget() or window.settings_menu, Qt.Key.Key_Left)
        assert window.settings_menu.page == "post"
        click_row("Rescale on")
        assert not window.rescale.isChecked() and window.settings_menu.page == "post"
        assert not any("downscale" in s for s in query("glsl-shaders"))
        click_row("Rescale off")
        assert window.rescale.isChecked()
        QTest.keyClick(window.settings_menu.focusWidget() or window.settings_menu, Qt.Key.Key_Left)
        assert window.settings_menu.page == "main"
        click_row("Playback speed")
        field = window.settings_menu.speed_control.field      # the local player's speed control: a typed value
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, "1.625")
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert query("speed") == 1.625
        window.settings_menu.grab().save(str(tmp_path / "settings-menu.png"))
        window.settings_menu.hide()
        window.show_source()
        app.processEvents()
        window.url.setFocus()
        window.url.selectAll()
        QTest.keyClicks(window.url, "before playback")
        assert window.url.text() == "before playback"
        window.url.setText(str(clip))
        # Preserve position/pause on the same load path used by quality switching.
        window.open_source(resume=True)
        wait_until(app, lambda: window.loaded)
        wait_until(app, lambda: abs(window.position - 5) < 0.2)
        assert window.paused
        assert query("speed") == 1.625
        wait_until(app, lambda: window.subtitles.count() == 2)
        assert query("sid") == 1
        if FOREGROUND:
            window.toggle_fullscreen()
            assert window.isFullScreen()
            window.exit_fullscreen()
            assert not window.isFullScreen()
        artifacts = tmp_path                # per test: never a shared folder (parallel workers)
        # mpv screenshot includes GPU processing, proving the shader compiled.
        request = window.backend.command("screenshot-to-file", str((artifacts / "processed.png").resolve()), "window")
        wait_until(app, lambda: request in responses)
        assert responses[request]["error"] == "success"
        app.processEvents()
        if FOREGROUND:
            app.primaryScreen().grabWindow(int(window.winId())).save(str(artifacts / "player.png"))
        assert not errors, errors
        assert "failed" not in window.backend.last_log.lower(), window.backend.last_log
    finally:
        window.close()
        app.processEvents()
    assert window.backend.process.state().name == "NotRunning"


def test_cancel_pending_handoff_and_restore_window_geometry(tmp_path):
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / 'lifecycle.ini'), QSettings.Format.IniFormat)
    window = PlayerWindow(settings=settings)
    window.browser_bridge = BrowserBridge(window, name=f'luxacris-pending-{os.getpid()}')
    bridge = window.browser_bridge
    try:
        opened = bridge.handle({'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ',
                                'position': 84, 'speed': 1.75, 'paused': True})
        assert opened['loading'] and opened['position'] == 84 and opened['paused']
        returned = bridge.handle({'action': 'release', 'video': 'aqz-KE-bpKQ'})
        assert returned['position'] == 84 and returned['speed'] == 1.75
        assert bridge.pending_open is None
        window.show()
        window.resize(900, 540)
        wait_until(app, lambda: window.backend.connected)
        assert not window.loaded and not window.loading
        # The delayed backend-ready callback must not reopen the released URL.
        assert not bridge.pending_open
        size = window.size()
    finally:
        window.close()
        app.processEvents()
    restored = PlayerWindow(settings=settings)
    try:
        assert restored.size() == size
    finally:
        restored.close()
        app.processEvents()
        assert restored.backend.process.state().name == 'NotRunning'


@pytest.mark.skipif(os.environ.get("LUXACRIS_ONLINE") != "1", reason="Opt-in network playback test: set LUXACRIS_ONLINE=1")
def test_youtube_stream_and_resolution_reload(tmp_path):
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "online.ini"), QSettings.Format.IniFormat)
    settings.setValue("height", 720)
    window = PlayerWindow("https://www.youtube.com/watch?v=aqz-KE-bpKQ", settings=settings)
    errors = []
    responses = {}
    window.backend.error.connect(errors.append)
    # the player's own queries may fail (a property mpv cannot give yet): log-only there, as in the product
    window.backend.command_error.connect(
        lambda m: None if any(mark in m for mark in PlayerWindow.LOG_ONLY_REQUESTS) else errors.append(m))
    window.backend.event.connect(lambda m: responses.update({m["request_id"]: m}) if "request_id" in m else None)
    window.show()

    def query(prop):
        request = window.backend.command("get_property", prop)
        wait_until(app, lambda: request in responses)
        return responses[request].get("data")

    try:
        wait_until(app, lambda: window.loaded or bool(errors), 60)
        assert window.loaded, errors or window.backend.last_log
        wait_until(app, lambda: window.position > 1, 30)
        assert query("video-params")["h"] == 720
        assert any(t["type"] == "audio" for t in query("track-list"))
        window.backend.set("pause", True)
        wait_until(app, lambda: window.paused)
        position = window.position
        window.quality.setCurrentIndex(window.quality.findData(360))
        wait_until(app, lambda: window.loaded or bool(errors), 60)
        assert window.loaded, errors or window.backend.last_log
        assert query("video-params")["h"] == 360
        wait_until(app, lambda: abs(window.position - position) < 0.3)
        assert query("pause") is True
        print("YouTube verified: 720p with audio -> 360p, preserving position and pause")
        window.backend.set("pause", False)
        wait_until(app, lambda: window.position > position + 1, 30)
        print("Hardware decoder:", query("hwdec-current"))
        # Subtitle tracks: a video with English subtitles, named by LUXACRIS_MULTILANG_VIDEO (a YouTube ID), else
        # this part is skipped.
        subtitled = os.environ.get("LUXACRIS_MULTILANG_VIDEO")
        if subtitled:
            window.url.setText(f"https://www.youtube.com/watch?v={subtitled}")
            window.open_source()
            wait_until(app, lambda: window.loaded or bool(errors), 60)
            assert window.loaded, errors or window.backend.last_log
            wait_until(app, lambda: window.subtitles.count() > 1, 30)
            tracks = query("track-list")
            english = next(t for t in tracks if t["type"] == "sub" and t.get("lang") == "en")
            window.subtitles.setCurrentIndex(window.subtitles.findData(english["id"]))
            assert query("sid") == english["id"]
            captions = []
            window.backend.event.connect(lambda m: captions.append(m.get("data"))
                                         if m.get("name") == "sub-text" and m.get("data") else None)
            window.backend.command("observe_property", 1000, "sub-text")
            window.backend.command("seek", 60, "absolute+exact")
            wait_until(app, lambda: window.position >= 61 and bool(captions), 30)
            request = window.backend.command("screenshot-to-file", str(tmp_path / "youtube.png"), "window")
            wait_until(app, lambda: request in responses)
            assert responses[request]["error"] == "success"
            print("YouTube subtitles verified:", window.subtitles.count() - 1, "tracks; English text rendered")
        assert not errors, errors
    finally:
        window.close()


@pytest.mark.skipif(os.environ.get("LUXACRIS_ONLINE") != "1", reason="Opt-in network playback test: set LUXACRIS_ONLINE=1")
def test_youtube_av1_at_auto_quality_is_not_green(tmp_path):
    """The YouTube player once showed a green picture with sound. Auto
    picks YouTube's AV1, which is tiled, and Vulkan Video decoded it wrong (a
    green picture). The guard keeps Vulkan Video off for AV1 and the renderer line says so."""
    from PySide6.QtGui import QImage
    from luxacris import gpu_api
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "online.ini"), QSettings.Format.IniFormat)
    window = PlayerWindow("https://www.youtube.com/watch?v=aqz-KE-bpKQ", settings=settings)
    errors, responses = [], {}
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m["request_id"]: m}) if "request_id" in m else None)
    window.show()

    def query(*command):
        request = window.backend.command(*command)
        wait_until(app, lambda: request in responses, 30)
        return responses[request]

    try:
        wait_until(app, lambda: window.loaded or bool(errors), 60)
        assert window.loaded, errors or window.backend.last_log
        window.backend.command("seek", 30, "absolute")
        wait_until(app, lambda: window.position > 31 and window.hwdec, 60)
        codec = query("get_property", "current-tracks/video/codec").get("data")
        shot = tmp_path / "frame.png"
        assert query("screenshot-to-file", str(shot), "video")["error"] == "success"
        image = QImage(str(shot)).scaled(64, 36)
        pixels = [image.pixelColor(x, y) for x in range(64) for y in range(36)]
        red, green, blue = (sum(getattr(p, c)() for p in pixels) / len(pixels) for c in ("red", "green", "blue"))
        assert not (green > 40 and red < 15 and blue < 15), (codec, window.hwdec, red, green, blue)
        if codec == "av1" and window.gpu_context == "winvk":
            assert window.hwdec not in gpu_api.VULKAN_VIDEO
            assert window.renderer_line().endswith(gpu_api.VULKAN_VIDEO_OFF["av1"])
        print("YouTube Auto quality:", codec, window.hwdec, (round(red), round(green), round(blue)))
    finally:
        window.close()


def test_browser_video_identity_in_the_player_logs(tmp_path, monkeypatch):
    """Keep the real hand-off and mpv. Only the media source passed over IPC is local."""
    folder = tmp_path / 'logs'
    monkeypatch.setenv('LUXACRIS_LOG_DIR', str(folder))
    monkeypatch.delenv('LUXACRIS_OVERLAY_LOG')
    app = styled_app()
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    settings.setValue('rescale', False)
    media = {
        'pRiVaTe_123': 'Quiet amber shapes',
        'oRdNaRy_123': 'Ordinary blue shapes',
        'oLdTaBs_123': 'Missing green shapes',
        'oRdFaIl_123': 'Missing ordinary shapes',
    }
    for video, title in media.items():
        if not title.startswith('Missing'):
            make_clip(tmp_path / f'{title} {video}.y4m')
    window = PlayerWindow(settings=settings)
    window.browser_bridge = bridge = BrowserBridge(window, name=f'luxacris-log-{os.getpid()}')
    command = window.backend.command
    output = []
    framed = set()

    def observe(message):
        if message.get('event') == 'playback-restart':
            framed.add(window.backend.current_entry)
        elif message.get('event') == 'log-message':
            output.append(message.get('text', ''))

    window.backend.event.connect(observe)
    monkeypatch.setattr(window, 'log_messages_level', lambda: 'debug')

    def local_media(*args):
        if args[0] == 'loadfile':
            url = args[1]
            video = url.rsplit('=', 1)[-1]
            title = media[video]
            args = ('loadfile', str(tmp_path / f'{title} {video}.y4m'), *args[2:-1],
                    {**args[-1], 'force-media-title': title, 'referrer': url})
        return command(*args)

    monkeypatch.setattr(window.backend, 'command', local_media)
    arguments = window.mpv_arguments
    monkeypatch.setattr(window, 'mpv_arguments', lambda: [*arguments(), '--ytdl=no', '--msg-level=cplayer=debug'])
    saved = folder / 'saved.txt'
    monkeypatch.setattr(window.log_window, 'ask_path', lambda: str(saved))

    def check_files():
        files = {f.name: f.read_text(encoding='utf-8') for f in folder.rglob('*') if f.is_file()}
        assert {'youtube.log', 'overlay.log', 'saved.txt'} <= files.keys()
        for text in [*files.values(), window.log_window.text()]:
            for video in ('pRiVaTe_123', 'oLdTaBs_123'):
                assert not any(s in text for s in (video, media[video], 'https://www.youtube.com/watch?v=' + video))
        return files

    try:
        # Replace a playing private file with an ordinary one, then exercise both failures.
        for video, history in zip(media, [{'history': 'off'}, {'history': 'page'}, {}, {'history': 'auto'}]):
            url = 'https://www.youtube.com/watch?v=' + video
            bridge.handle({'action': 'open', 'url': url, 'muted': True, **history})
            if media[video].startswith('Missing'):
                wait_until(app, lambda: bool(bridge.last_error))
            else:
                wait_until(app, lambda: window.loaded and window.position > 0 and window.backend.load_entry in framed)
                assert window.title.text() == media[video]
            bridge.overlay.trace('hidden: player loading')
            if history == {'history': 'off'}:
                # The actual Open box's submit signal reopens the prefilled private source.
                window.url.returnPressed.emit()
                wait_until(app, lambda: window.loaded)
                window._quality_changed()
                wait_until(app, lambda: window.loaded and window.position > 0 and window.backend.load_entry in framed)
                assert window.youtube_resume.video is None
            window.log_window.save()
            files = check_files()
            if history == {'history': 'page'}:
                assert video not in files['youtube.log']
                assert f'── <youtube {video}> ──' in files['saved.txt']
                assert 'hidden: player loading' in files['overlay.log']
                assert all(url not in text for text in files.values())
            elif video == 'oRdFaIl_123':
                # The ordinary extractor/renderer failure keeps its identifying warning.
                wait_until(app, lambda: media[video] in window.log_window.text())
                window.log_window.save()
                files = check_files()
                assert all(media[video] in files[name] for name in ('youtube.log', 'saved.txt'))
            elif not history:
                assert all('could not open' in files[name] for name in ('youtube.log', 'saved.txt'))
            else:
                assert 'YouTube video <hidden>' in files['saved.txt']
                assert any(video in line and media[video] in line for line in output)
        # Replace a failing private open before its warnings are delivered. mpv can
        # send those warnings after start-file for the ordinary video.
        bridge.handle({'action': 'open', 'url': 'https://youtu.be/oLdTaBs_123', 'history': 'off', 'muted': True})
        bridge.handle({'action': 'open', 'url': 'https://youtu.be/oRdNaRy_123', 'history': 'auto', 'muted': True})
        wait_until(app, lambda: window.loaded and window.position > 0)
        bridge.handle({'action': 'release', 'video': 'oRdNaRy_123'})
    finally:
        window.close()
        app.processEvents()
    window.log_window.save()
    check_files()
