# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Exercise actual Edge framing and local IPC through a separate Python host."""
import base64
import hashlib
import json
import os
import struct
import sys
import time

import pytest
from PySide6.QtCore import QProcess, QSettings
from PySide6.QtWidgets import QApplication

from luxacris.app import PlayerWindow
from luxacris.browser_bridge import BrowserBridge
from luxacris.config import ROOT

pytestmark = pytest.mark.skipif(os.environ.get("LUXACRIS_ONLINE") != "1", reason="Requires desktop and YouTube")


def test_real_native_host_and_player(tmp_path):
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "bridge.ini"), QSettings.Format.IniFormat)
    settings.setValue("height", 360)
    window = PlayerWindow(settings=settings)
    name = f'luxacris-native-test-{os.getpid()}'
    window.browser_bridge = BrowserBridge(window, name=name)
    assert window.browser_bridge.listening
    window.show()
    public = json.loads((ROOT / "edge-extension/manifest.json").read_text(encoding="utf-8"))["key"]
    digest = hashlib.sha256(base64.b64decode(public)).hexdigest()[:32]
    extension_id = "".join(chr(ord("a") + int(c, 16)) for c in digest)
    process = QProcess()
    output = bytearray()
    process.readyReadStandardOutput.connect(lambda: output.extend(bytes(process.readAllStandardOutput())))
    # Isolate the real framed host from any player the user already has open.
    bootstrap = ("from luxacris.browser_bridge import request; "
                 f"request.__defaults__=({name!r},2000); "
                 "from luxacris.native_host import main; import sys; sys.exit(main())")
    process.start(sys.executable, ["-c", bootstrap, f"chrome-extension://{extension_id}/"])
    assert process.waitForStarted(3000)

    def wait(condition, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        raise AssertionError(bytes(process.readAllStandardError()).decode(errors="replace") or window.backend.last_log)

    def send(message):
        output.clear()
        data = json.dumps(message).encode()
        process.write(struct.pack("<I", len(data)) + data)
        wait(lambda: len(output) >= 4 and len(output) >= 4 + struct.unpack("<I", output[:4])[0])
        return json.loads(output[4:])

    try:
        assert not send({"action": "open", "url": "file:///secret", "requestId": 1})["ok"]
        opened = send({"action": "open", "url": "https://youtu.be/aqz-KE-bpKQ",
                       "position": 30, "speed": 1.5, "paused": True, "mode": "attached", "requestId": 2})
        assert opened["ok"] and opened["requestId"] == 2
        wait(lambda: window.loaded and abs(window.position - 30) < .3, 45)
        state = send({"action": "status"})
        assert state["video"] == "aqz-KE-bpKQ"
        assert state["speed"] == 1.5
        assert state["paused"] is True and state["protocol"] == 7
        assert state['mode'] == 'attached'
        assert send({'action':'overlay','video':'aqz-KE-bpKQ','value':{'visible':False}})['mode'] == 'attached'
        detached = send({'action':'mode','video':'aqz-KE-bpKQ','value':'detached'})
        assert detached['mode'] == 'detached' and detached['loaded']
        assert abs(detached['position']-30) < .3 and detached['paused'] and detached['speed'] == 1.5
        assert send({"action": "pause", "video": "aqz-KE-bpKQ", "value": True})["ok"]
        wait(lambda: window.paused)
        assert not send({"action": "pause", "video": "Xy0_aB1-cD2", "value": True})["ok"]
        assert send({"action": "seek", "video": "aqz-KE-bpKQ", "value": 60})["ok"]
        wait(lambda: abs(window.position - 60) < 0.25)
        assert send({"action": "speed", "video": "aqz-KE-bpKQ", "value": 2})["ok"]
        assert window.speed.value() == 2
        picture = send({"action": "picture", "video": "aqz-KE-bpKQ", "value": {"rescale": False, "sharpen": True}})
        assert picture["picture"]["rescale"] is False and picture["picture"]["sharpen"] is True
        assert picture["picture"]["deband"] is True  # untouched settings keep their values
        assert not window.rescale.isChecked() and window.sharpen.isChecked()
        compared = send({"action": "compare", "video": "aqz-KE-bpKQ", "value": True})
        assert compared['compare'] and compared['picture']['rescale'] is False
        assert compared['pictureSummary'] == 'Original · comparison'
        # Changing an effect ends the comparison so the result is visible.
        assert not send({"action": "picture", "video": "aqz-KE-bpKQ", "value": {"rescale": True}})['compare']
        assert not send({"action": "picture", "video": "aqz-KE-bpKQ", "value": {"scaler": "bilinear"}})["ok"]
        assert not send({"action": "quality", "video": "aqz-KE-bpKQ", "value": 2160})["ok"]  # not offered by this source
        # Sign-in: the real framed host validates and forwards; the player writes
        # and removes its cookie file. The reload is stubbed so these fake
        # cookies never reach YouTube.
        reloads = []
        window.open_source = lambda *a, **k: reloads.append(k)
        cookies = [{"name": "SAPISID", "value": "fake", "domain": ".youtube.com", "path": "/",
                    "secure": True, "expires": 2000000000}]
        signed = send({"action": "signin", "video": "aqz-KE-bpKQ", "value": cookies})
        cookie_file = window.signin_file
        assert signed["signedIn"] and "SAPISID" in cookie_file.read_text()
        assert reloads == [{"resume": True}]
        # Another domain's cookie never reaches the file; with nothing left, signed out.
        foreign = send({"action": "signin", "video": "aqz-KE-bpKQ",
                        "value": [{**cookies[0], "domain": ".google.com"}]})
        assert foreign["ok"] and foreign["signedIn"] is False and not cookie_file.exists()
        send({"action": "signin", "video": "aqz-KE-bpKQ", "value": cookies})
        cookie_file = window.signin_file
        assert send({"action": "signin", "video": "aqz-KE-bpKQ", "value": None})["signedIn"] is False
        assert not cookie_file.exists() and window.signin_file is None
        del window.open_source
        assert send({"action": "fullscreen", "video": "aqz-KE-bpKQ", "value": True})['fullscreen']
        assert not send({"action": "fullscreen", "video": "aqz-KE-bpKQ", "value": False})['fullscreen']
        assert send({"action": "subtitle", "video": "aqz-KE-bpKQ", "value": "no"})["subtitle"] == "no"
        assert send({"action": "volume", "video": "aqz-KE-bpKQ", "value": 25})["volume"] == 25
        assert send({"action": "mute", "video": "aqz-KE-bpKQ", "value": True})["muted"] is True
        assert not send({"action": "subtitle", "video": "aqz-KE-bpKQ", "value": 9999})["ok"]
        returned = send({'action': 'release', 'video': 'aqz-KE-bpKQ'})
        assert returned['paused'] and abs(returned['position'] - 60) < .25
        assert not window.isVisible()
        assert not window.controls.isVisible()
        assert not window.settings_menu.isVisible()
        # A video whose original language is Russian, with English and German subtitles: named by
        # LUXACRIS_MULTILANG_VIDEO (a YouTube ID), else this part is skipped.
        multilang = os.environ.get('LUXACRIS_MULTILANG_VIDEO')
        if multilang:
            opened = send({'action':'open', 'url':f'https://youtu.be/{multilang}',
                           'language':'de-DE', 'paused':True, 'mode':'detached'})
            assert opened['ok']
            wait(lambda: window.loaded and window.original_language == 'ru', 45)
            state = send({'action':'status'})
            primary = state['subtitleMenu']['primary']
            assert [t['name'] for t in primary] == ['Off', 'Russian · Original', 'English', 'German · Account']
            assert all(t['id'] is not None for t in primary)
            assert state['subtitleMenu']['more']
            assert len(json.dumps(state).encode()) < 65536
            assert send({'action':'subtitle', 'video':multilang, 'value':primary[1]['id']})['subtitle'] == primary[1]['id']
            send({'action':'release', 'video':multilang})
            assert not window.isVisible()
    finally:
        process.closeWriteChannel()
        process.waitForFinished(2000)
        if process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
            process.waitForFinished(1000)
        window.close()
        app.processEvents()
