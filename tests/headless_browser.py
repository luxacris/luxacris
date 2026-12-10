# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A headless Chrome or Edge with a throw-away profile, driven over the DevTools protocol, and a
headless Firefox driven over WebDriver BiDi (Firefox), with the same page calls.

Used by tests/test_browser_processing_gpu.py and tests/test_firefox_extension.py.
The browser never shows a window (`--headless=new` / `--headless`, CREATE_NO_WINDOW) and never uses
the user's profile. Audio is muted. The local HTTP server serves pages and media on
127.0.0.1 and supports HTTP Range so a video can seek.

    with Server({'/': folder, '/ext/': ROOT / 'edge-extension'}) as server, Browser('chrome') as b:
        value = b.evaluate(server.url('/page.html'), 'window.result()')
"""
from contextlib import ExitStack
import http.server
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    import firefox_copy
finally:
    del sys.path[0]

ROOT = Path(__file__).resolve().parents[1]
BROWSERS = {
    'chrome': [r'C:\Program Files\Google\Chrome\Application\chrome.exe',
               r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe'],
    'edge': [r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
             r'C:\Program Files\Microsoft\Edge\Application\msedge.exe'],
}
NO_WINDOW = 0x08000000
START_SECONDS = 20   # for the browser to open DevTools (it writes DevToolsActivePort)
# The real GPU through WebGPU, with unquantised timestamps (for timing measurements).
GPU_FLAGS = ('--enable-unsafe-webgpu', '--enable-webgpu-developer-features')
# WebGPU on SwiftShader (the CPU): WGSL compiles and runs without the GPU; requestAdapter needs
# forceFallbackAdapter (pages read `?adapter=fallback`).
CPU_FLAGS = ('--enable-unsafe-webgpu', '--use-webgpu-adapter=swiftshader')


def executable(name):
    """The browser's executable, or None when it is not installed. Firefox's is the tests' own copy (own_firefox),
    never a Firefox program given by its path."""
    if name == 'firefox':
        return own_firefox()
    for path in BROWSERS.get(name, [name]):
        if Path(path).is_file() and Path(path).name.lower() != 'firefox.exe':
            return path
    return None


def own_firefox():
    """The tests' Firefox: a copy of the installed one that cannot update itself (scripts/firefox_copy.py). None
    where Firefox is not installed."""
    return firefox_copy.own(ROOT)


class _Handler(http.server.SimpleHTTPRequestHandler):
    routes = {}

    def translate_path(self, path):
        path = urllib.parse.unquote(path.split('?', 1)[0])
        for prefix in sorted(self.routes, key=len, reverse=True):
            if path.startswith(prefix):
                target = Path(self.routes[prefix])
                if target.is_file():
                    return str(target)
                rest = path[len(prefix):].lstrip('/')
                full = (target / rest).resolve()
                if target.resolve() in full.parents or full == target.resolve():
                    return str(full)
        return str(Path(os.devnull))

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def do_GET(self):
        path = Path(self.translate_path(self.path))
        if not path.is_file():
            self.send_error(404)
            return
        size = path.stat().st_size
        ranged = self.headers.get('Range', '')
        start, end = 0, size - 1
        if ranged.startswith('bytes='):
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', ranged.split(',')[0].strip())
            first, last = match.groups() if match else ('', '')
            if first:
                start, end = int(first), int(last) if last else size - 1
            elif last:
                start = max(0, size - int(last))
            end = min(end, size - 1)
            if not (first or last) or start > end:
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.end_headers()
                return
        kind = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        if path.suffix == '.js':
            kind = 'text/javascript'
        self.send_response(206 if ranged else 200)
        self.send_header('Content-Type', kind)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(end - start + 1))
        if ranged:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        with open(path, 'rb') as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (ConnectionError, OSError):
                    return
                left -= len(chunk)

    def log_message(self, *args):
        pass


class Server:
    """Serve `routes` ({url prefix: folder or file}) on 127.0.0.1 in a thread."""

    def __init__(self, routes):
        handler = type('Handler', (_Handler,), {'routes': dict(routes)})
        self.http = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)

    def __enter__(self):
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        return self

    def url(self, path):
        return f'http://127.0.0.1:{self.http.server_port}{path}'

    def __exit__(self, *exc):
        self.http.shutdown()
        self.http.server_close()


class Browser:
    """A headless browser process with its own profile; `evaluate` opens a page in a new tab."""

    def __init__(self, name='chrome', flags=GPU_FLAGS, extension=None, scratch=None, incognito=False):
        """`incognito`: the extension also runs in private windows (as the viewer's switch in the browser allows)."""
        if name == 'firefox':
            raise ValueError('Browser drives Edge and Chrome; Firefox runs through Firefox, from the tests\' copy')
        self.path = executable(name)
        if not self.path:
            raise FileNotFoundError(f'{name} is not installed')
        self.flags = list(flags)
        self.extension = extension
        self.incognito = incognito
        self.extension_id = None
        self.scratch = scratch
        self.errors = []
        self.resources = ExitStack()
        self.sequence = 0
        self.process = None

    def __enter__(self):
        self.profile = Path(tempfile.mkdtemp(prefix='p-', dir=self.scratch))
        args = [self.path, '--headless=new', '--remote-debugging-port=0', f'--user-data-dir={self.profile}',
                '--no-first-run', '--no-default-browser-check', '--autoplay-policy=no-user-gesture-required',
                '--mute-audio', '--disable-background-networking', '--disable-sync', *self.flags]
        try:
            with ExitStack() as child_ends:
                startup = self._extension_pipe(args, child_ends) if self.extension else None
                # With a compatibility layer Edge restarts outside the process tree we own.
                env = {k: v for k, v in os.environ.items() if k.upper() != '__COMPAT_LAYER'}
                if self.scratch is not None:
                    env.update(TEMP=str(self.scratch), TMP=str(self.scratch), LOCALAPPDATA=str(self.scratch))
                    args.append('--disable-features=HardwareMediaKeyHandling')
                self.process = subprocess.Popen([*args, 'about:blank'], stdin=subprocess.DEVNULL,
                                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                creationflags=NO_WINDOW, startupinfo=startup, env=env)
            self.port = self._wait_for_port(self.profile / 'DevToolsActivePort', START_SECONDS)
            if self.extension:
                path = str(Path(self.extension).resolve())
                self.extension_id = self.pipe_call('Extensions.loadUnpacked', path=path,
                                                   **({'enableInIncognito': True} if self.incognito else {}))['id']
        except BaseException:
            # `with` calls __exit__ only after __enter__ returned: a failed start cleans up here,
            # so no browser keeps running and no profile stays behind.
            self.__exit__(None, None, None)
            raise
        return self

    def _extension_pipe(self, args, child_ends):
        """Windows Chrome accepts Extensions.loadUnpacked on the DevTools pipe."""
        import msvcrt
        handles = []
        for parent_reads in (False, True):
            reader, writer = os.pipe()
            parent, child = (reader, writer) if parent_reads else (writer, reader)
            child_ends.callback(os.close, child)
            self.resources.callback(os.close, parent)
            if parent_reads:
                self.pipe_reader = parent
            else:
                self.pipe_writer = parent
            handle = msvcrt.get_osfhandle(child)
            os.set_handle_inheritable(handle, True)
            handles.append(handle)
        args.extend(('--remote-debugging-pipe', '--enable-unsafe-extension-debugging',
                     f'--remote-debugging-io-pipes={handles[0]},{handles[1]}'))
        return subprocess.STARTUPINFO(lpAttributeList={'handle_list': handles})

    def pipe_call(self, method, **params):
        import _winapi
        import msvcrt
        self.sequence += 1
        message = {'id': self.sequence, 'method': method, 'params': params}
        os.write(self.pipe_writer, json.dumps(message).encode() + b'\0')
        handle = msvcrt.get_osfhandle(self.pipe_reader)
        deadline = time.monotonic() + START_SECONDS
        pending = b''
        while time.monotonic() < deadline:
            available, _ = _winapi.PeekNamedPipe(handle, 0)
            if not available:
                time.sleep(0.02)
                continue
            pending += os.read(self.pipe_reader, available)
            *messages, pending = pending.split(b'\0')
            for raw in messages:
                reply = json.loads(raw)
                if reply.get('id') == self.sequence:
                    if 'error' in reply:
                        raise RuntimeError(f"{method}: {reply['error']}")
                    return reply['result']
        raise TimeoutError(method)

    def extension_url(self, path):
        return f'chrome-extension://{self.extension_id}/{path}'

    def targets(self):
        with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/json/list', timeout=5) as response:
            return json.load(response)

    def _attach(self, kind, url, previous=()):
        deadline = time.monotonic() + START_SECONDS
        while time.monotonic() < deadline:
            for target in self.targets():
                if target['type'] == kind and target['url'] == url and target['id'] not in previous:
                    page = Page(self, target)
                    page.call('Runtime.enable')
                    return page
            time.sleep(0.1)
        raise TimeoutError(f'{kind} did not open: {url}')

    def worker(self):
        page = self._attach('service_worker', self.extension_url('background.js'))
        page.wait('!!globalThis.chrome?.runtime?.id', START_SECONDS)
        return page

    def popup(self, page):
        """Trigger the installed extension's toolbar action on this headless tab."""
        url = page.evaluate('location.href')
        tabs = self.pipe_call('Target.getTargets', filter=[{'type': 'tab'}])['targetInfos']
        tab, = [t for t in tabs if t['type'] == 'tab' and t['url'] == url]
        previous = {t['id'] for t in self.targets()}
        self.pipe_call('Target.activateTarget', targetId=page.target['id'])
        self.pipe_call('Extensions.triggerAction', id=self.extension_id, targetId=tab['targetId'])
        popup = self._attach('page', self.extension_url('popup.html'), previous)
        popup.call('Emulation.setFocusEmulationEnabled', enabled=True)
        url = json.dumps(self.extension_url('popup.html'))
        popup.wait(f'location.href === {url} && document.readyState === "complete"')
        return popup

    def _wait_for_port(self, port_file, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f'{Path(self.path).name} exited at start (code {self.process.returncode})')
            try:
                lines = port_file.read_text().splitlines() if port_file.is_file() else []
                if lines and lines[0].strip().isdigit():
                    return int(lines[0])
            except OSError:   # the browser is still writing it
                pass
            time.sleep(0.05)
        raise RuntimeError(f'{Path(self.path).name} did not open DevTools within {seconds} s')

    def __exit__(self, *exc):
        self.resources.close()
        if self.process and self.process.poll() is None:
            # The whole tree at once: the GPU and renderer processes too. Under load Windows can
            # take more than 10 s to finish a killed browser with GPU work in flight (seen once
            # in a full test run).
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(self.process.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            self.process.kill()
            self.process.wait(60)
        remove_profile(self.profile)

    def page(self, url, ready='document.readyState === "complete"', timeout=30):
        """Open `url` in a new tab (a Page; close it, or use it as a context manager)."""
        request = urllib.request.Request(f'http://127.0.0.1:{self.port}/json/new?about:blank', method='PUT')
        target = json.loads(urllib.request.urlopen(request, timeout=10).read())
        page = Page(self, target)
        try:
            page.call('Runtime.enable')
            page.call('Page.enable')
            page.call('Page.navigate', url=url)
            page.wait(ready, timeout)
        except Exception:
            page.close()
            raise
        return page

    def evaluate(self, url, expression, timeout=120, ready='document.readyState === "complete"'):
        """Open `url`, wait until `ready` is true, evaluate `expression` (awaiting a promise) and
        return its JSON value."""
        with self.page(url, ready) as page:
            return page.evaluate(expression, timeout)


class Page:
    """One tab, over a synchronous DevTools connection."""

    def __init__(self, browser, target):
        from websockets.sync.client import connect
        self.browser, self.target = browser, target
        self.ws = connect(target['webSocketDebuggerUrl'], max_size=None).__enter__()
        self.counter = 0
        self.console = []

    def call(self, method, timeout=60, **params):
        self.counter += 1
        number = self.counter
        self.ws.send(json.dumps({'id': number, 'method': method, 'params': params}))
        deadline = time.monotonic() + timeout
        while True:
            if time.monotonic() > deadline:     # a page that keeps sending events does not hold the reply's wait open
                raise TimeoutError(method)
            message = json.loads(self.ws.recv(timeout=max(0.1, deadline - time.monotonic())))
            if message.get('method') == 'Runtime.consoleAPICalled':
                self.console.append(' '.join(str(a.get('value', a.get('description', '')))
                                             for a in message['params'].get('args', [])))
                if message['params']['type'] in ('error', 'assert'):
                    self.browser.errors.append(self.console[-1])
            elif message.get('method') == 'Runtime.exceptionThrown':
                self.browser.errors.append(message['params']['exceptionDetails'])
            if message.get('id') == number:
                if 'error' in message:
                    raise RuntimeError(message['error'])
                return message['result']

    def evaluate(self, expression, timeout=120):
        """The JSON value of `expression` (a promise is awaited); RuntimeError with the page's
        exception and its last console lines."""
        result = self.call('Runtime.evaluate', timeout=timeout + 5, expression=expression, awaitPromise=True,
                           returnByValue=True)
        if 'exceptionDetails' in result:
            details = result['exceptionDetails']
            text = details.get('exception', {}).get('description') or details.get('text') or str(details)
            raise RuntimeError('\n'.join([text, *self.console[-20:]]))
        return result['result'].get('value')

    def wait(self, expression, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.evaluate(expression, timeout) is True:
                return
            time.sleep(0.1)
        raise TimeoutError(expression)

    def click(self, selector):
        center = self.evaluate(f'(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();'
                               ' return [r.x + r.width / 2, r.y + r.height / 2]; })()')
        for kind in ('mousePressed', 'mouseReleased'):
            self.call('Input.dispatchMouseEvent', type=kind, x=center[0], y=center[1], button='left', clickCount=1)

    def press(self, selector, key):
        self.evaluate(f'document.querySelector({json.dumps(selector)}).focus()')
        code = {'End': 35, 'Home': 36, 'ArrowDown': 40}[key]
        for kind in ('rawKeyDown', 'keyUp'):
            self.call('Input.dispatchKeyEvent', type=kind, key=key, code=key, windowsVirtualKeyCode=code,
                      nativeVirtualKeyCode=code)

    def screenshot(self, clip=None):
        """A PNG (bytes) of what the page shows: the compositor's output, overlays included.
        clip: {x, y, width, height} in CSS pixels."""
        import base64
        params = {'format': 'png'}
        if clip:
            params['clip'] = {**clip, 'scale': 1}
        return base64.b64decode(self.call('Page.captureScreenshot', **params)['data'])

    def close(self):
        try:
            self.ws.close()
        finally:
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{self.browser.port}/json/close/{self.target["id"]}',
                                       timeout=5)
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# The throw-away profile's preferences: no first-run pages, updates, telemetry or default-browser
# check (the remote agent's recommended preferences add more), autoplay allowed, sound muted, and the
# console's messages on stdout (manifest warnings among them).
FIREFOX_PREFS = {
    'browser.shell.checkDefaultBrowser': False, 'browser.aboutwelcome.enabled': False,
    'browser.startup.homepage_override.mstone': 'ignore', 'datareporting.policy.dataSubmissionEnabled': False,
    'toolkit.telemetry.reportingpolicy.firstRun': False, 'app.update.disabledForTesting': True,
    'media.autoplay.default': 0, 'media.volume_scale': '0.0', 'devtools.console.stdout.chrome': True,
    'devtools.console.stdout.content': True, 'extensions.update.enabled': False,
    # One device pixel per CSS pixel, as headless Chrome: screenshots and canvases in CSS pixels on any display.
    'layout.css.devPixelsPerPx': '1.0',
    # No disk cache: its files, still written while a killed Firefox's processes end, kept profiles from going.
    'browser.cache.disk.enable': False,
}


def remove_profile(folder, timeout=15):
    """Delete a browser profile folder, again while the ended browser's last processes still hold files."""
    deadline = time.monotonic() + timeout
    while True:
        shutil.rmtree(folder, ignore_errors=True)
        if not Path(folder).exists() or time.monotonic() > deadline:
            return not Path(folder).exists()
        time.sleep(0.2)


class Firefox:
    """A headless Firefox with its own profile, over WebDriver BiDi. `evaluate` and `page` as Browser's;
    `install(folder)` adds a temporary extension (webExtension.install), whose pages open at
    `extension_url(path)` (the moz-extension address is fixed by `extensions.webextensions.uuids`).

    BiDi may not navigate a tab to an extension page; `extension_page(path)` opens one from the browser's own
    window script, which needs `system=True` (MOZ_REMOTE_ALLOW_SYSTEM_ACCESS: the session may run script there)."""

    def __init__(self, prefs=None, extension_id=None, system=False, headless=True, program=None):
        self.path = program or own_firefox()
        if not self.path:
            raise FileNotFoundError('firefox is not installed')
        if not headless:
            # Headless Firefox has no GPU process, so no WebGPU: a test of the processing runs a windowed Firefox,
            # and only on a hidden desktop (tests/hidden_desktop.py), where its window never reaches the user.
            from hidden_desktop import off_the_input_desktop
            if not off_the_input_desktop():
                raise RuntimeError('a windowed Firefox runs only on a hidden desktop')
        self.headless = headless
        self.prefs = {**FIREFOX_PREFS, **(prefs or {})}
        self.extension_id = extension_id
        self.system = system
        self.uuid = '6c2b1c35-2a8e-4f2e-9a63-7d1b8b0e4a51'
        if extension_id:
            self.prefs['extensions.webextensions.uuids'] = json.dumps({extension_id: self.uuid})
        self.process = None
        self.ws = None
        self.counter = 0
        self.console = []
        self.output = []

    def __enter__(self):
        self.profile = Path(tempfile.mkdtemp(prefix='luxacris-firefox-'))
        (self.profile / 'user.js').write_text(''.join(f'user_pref({json.dumps(k)}, {json.dumps(v)});\n'
                                                      for k, v in self.prefs.items()), encoding='utf-8')
        env = {**os.environ, 'MOZ_CRASHREPORTER_DISABLE': '1'}
        for name in ('MOZ_HEADLESS', 'MOZ_REMOTE_ALLOW_SYSTEM_ACCESS'):
            env.pop(name, None)
        if self.headless:
            env['MOZ_HEADLESS'] = '1'
        if self.system:
            env['MOZ_REMOTE_ALLOW_SYSTEM_ACCESS'] = '1'
        args = [self.path, *(['--headless'] if self.headless else []), '--no-remote', '--profile',
                str(self.profile), '--remote-debugging-port', '0', 'about:blank']
        try:
            self.process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, creationflags=NO_WINDOW, env=env)
            listening = threading.Event()
            threading.Thread(target=self._read_output, args=(listening,), daemon=True).start()
            if not listening.wait(START_SECONDS):
                raise RuntimeError(f'Firefox did not open WebDriver BiDi within {START_SECONDS} s: '
                                   + ' | '.join(self.output[-5:]))
            from websockets.sync.client import connect
            self.ws = connect(f'{self.address}/session', max_size=None).__enter__()
            self.call('session.new', capabilities={'alwaysMatch': {'acceptInsecureCerts': True}})
            self.call('session.subscribe', events=['log.entryAdded'])
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _read_output(self, listening):
        for raw in self.process.stdout:
            line = raw.decode('utf-8', 'replace').rstrip()
            self.output.append(line)
            match = re.search(r'WebDriver BiDi listening on (ws://[\w.:\[\]-]+)', line)
            if match:
                self.address = match.group(1)
                listening.set()

    def call(self, method, timeout=60, **params):
        self.counter += 1
        number = self.counter
        self.ws.send(json.dumps({'id': number, 'method': method, 'params': params}))
        deadline = time.monotonic() + timeout
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError(method)
            message = json.loads(self.ws.recv(timeout=max(0.1, deadline - time.monotonic())))
            if message.get('type') == 'event':
                if message.get('method') == 'log.entryAdded':
                    self.console.append(str(message['params'].get('text', '')))
                continue
            if message.get('id') == number:
                if message.get('type') == 'error':
                    raise RuntimeError(f"{method}: {message.get('error')}: {message.get('message')}")
                return message.get('result', {})

    def install(self, folder):
        """Install `folder` as a temporary extension; its ID."""
        return self.call('webExtension.install', extensionData={'type': 'path', 'path': str(folder)})['extension']

    def extension_url(self, path=''):
        return f'moz-extension://{self.uuid}/{path}'

    def extension_page(self, path, ready='document.readyState === "complete"', timeout=30):
        """A tab with the installed extension's page `path` (popup.html), opened from the browser window's script
        (system=True): BiDi refuses to navigate to a moz-extension address."""
        if not self.system:
            raise RuntimeError('extension_page needs Firefox(system=True)')
        url = self.extension_url(path)
        before = {c['context'] for c in self.call('browsingContext.getTree')['contexts']}
        window = self.call('browsingContext.getTree', **{'moz:scope': 'chrome'})['contexts'][0]['context']
        self.call('script.evaluate', target={'context': window}, awaitPromise=False, expression=(
            f'gBrowser.selectedTab = gBrowser.addTab({json.dumps(url)}, '
            '{triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal()}); true'))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            new = [c['context'] for c in self.call('browsingContext.getTree')['contexts']
                   if c['context'] not in before and c['url'] == url]
            if new:
                page = FirefoxPage(self, new[0])
                try:
                    page.wait(ready, max(1, deadline - time.monotonic()))
                except Exception:
                    page.close()
                    raise
                return page
            time.sleep(0.1)
        raise TimeoutError(f'{url} did not open')

    def __exit__(self, *exc):
        try:
            if self.ws is not None:
                self.ws.close()
        finally:
            if self.process:
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(self.process.pid)], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
                self.process.kill()
                self.process.wait(60)
            remove_profile(self.profile)

    def page(self, url, ready='document.readyState === "complete"', timeout=30):
        context = self.call('browsingContext.create', type='tab')['context']
        page = FirefoxPage(self, context)
        try:
            self.call('browsingContext.navigate', timeout=timeout + 5, context=context, url=url, wait='complete')
            page.wait(ready, timeout)
        except Exception:
            page.close()
            raise
        return page

    def evaluate(self, url, expression, timeout=120, ready='document.readyState === "complete"'):
        with self.page(url, ready) as page:
            return page.evaluate(expression, timeout)


def plain(remote):
    """A WebDriver BiDi remote value as the plain data Chrome's returnByValue gives: objects and maps as dicts,
    arrays and sets as lists, numbers as numbers (NaN and the infinities as None, as JSON has them), dates as
    their text; what has no value (a node, a function) as None."""
    kind, value = remote.get('type'), remote.get('value')
    if kind in ('string', 'boolean'):
        return value
    if kind == 'number':
        return None if value in ('NaN', 'Infinity', '-Infinity') else 0 if value == '-0' else value
    if kind == 'bigint':
        return int(value)
    if kind in ('array', 'set'):
        return [plain(v) for v in value or []]
    if kind in ('object', 'map'):
        return {(k if isinstance(k, str) else str(plain(k))): plain(v) for k, v in value or []}
    if kind == 'date':
        return value
    return None


class FirefoxPage(Page):
    """One Firefox tab: Page's evaluate, wait, screenshot and close over the browser's BiDi session."""

    def __init__(self, browser, context):
        self.browser, self.context = browser, context

    @property
    def console(self):
        return self.browser.console

    def evaluate(self, expression, timeout=120):
        """As Page.evaluate: `expression` is a script (statements too), its last value awaited and returned as
        plain data."""
        result = self.browser.call('script.evaluate', timeout=timeout + 5, expression=expression,
                                   target={'context': self.context}, awaitPromise=True,
                                   serializationOptions={'maxObjectDepth': None})
        if result.get('type') == 'exception':
            details = result.get('exceptionDetails', {})
            raise RuntimeError('\n'.join([str(details.get('text') or details), *self.console[-20:]]))
        return plain(result.get('result', {}))

    def screenshot(self, clip=None):
        import base64
        params = {'context': self.context}
        if clip:
            params['clip'] = {'type': 'box', **clip}
        return base64.b64decode(self.browser.call('browsingContext.captureScreenshot', **params)['data'])

    def close(self):
        try:
            self.browser.call('browsingContext.close', timeout=10, context=self.context)
        except (RuntimeError, TimeoutError, OSError):
            pass


def ffmpeg():
    """FFmpeg: LUXACRIS_FFMPEG, the repository's .tools copy, or PATH (None when absent)."""
    for path in (os.environ.get('LUXACRIS_FFMPEG'), ROOT / '.tools' / 'ffmpeg' / 'bin' / 'ffmpeg.exe'):
        if path and Path(path).is_file():
            return str(path)
    return shutil.which('ffmpeg')


BT709 = 'colorprim=bt709:transfer=bt709:colormatrix=bt709:range=tv'
PQ = 'colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=tv'


def encode(source, target, *args, colours=BT709):
    """Encode `source` (a y4m) to an MP4 H.264 the browsers play, limited range, tagged with
    `colours` (x264's VUI: BT.709 by default, PQ for an HDR-tagged clip)."""
    subprocess.run([ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y', '-i', str(source), '-c:v', 'libx264',
                    '-pix_fmt', 'yuv420p', '-color_range', 'tv', '-x264-params', colours, *args,
                    '-movflags', '+faststart', str(target)],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True, creationflags=NO_WINDOW, timeout=300)
    return Path(target)
