# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Register Lux Acris (a development checkout) for Edge, Chrome or Firefox; current user only, no browser policies.

Firefox takes the extension as a temporary add-on, built from edge-extension/ (scripts/build_firefox_extension.py):
a permanent install needs a package Mozilla has signed."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import os
import sys

try:
    from build_native_host import build
except ImportError:  # imported as scripts.register_browser
    from scripts.build_native_host import build

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from luxacris import atomic_file  # noqa: E402
from luxacris.app_ids import FIREFOX_ADDON_ID  # noqa: E402
from luxacris.brand import HOST_DESCRIPTION  # noqa: E402
NAME = "com.luxacris.player"
KEYS = {"edge": rf"Software\Microsoft\Edge\NativeMessagingHosts\{NAME}",
        "chrome": rf"Software\Google\Chrome\NativeMessagingHosts\{NAME}",
        "firefox": rf"Software\Mozilla\NativeMessagingHosts\{NAME}"}


def same_path(value, path):
    # A foreign or damaged value (not a string, not a path) is never ours.
    try:
        return isinstance(value, str) and Path(value).resolve() == Path(path).resolve()
    except (OSError, ValueError):
        return False


def extension_id(root=ROOT):
    # Chrome requires UTF-8 manifests; never decode with the ANSI code page.
    extension = json.loads((root / "edge-extension/manifest.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256(base64.b64decode(extension["key"])).hexdigest()[:32]
    return "".join(chr(ord("a") + int(char, 16)) for char in digest)


def host_manifest(root=ROOT, browser="edge"):
    """The host's manifest: Edge and Chrome allow our extension by its origin, Firefox our add-on by its ID."""
    allowed = ({"allowed_extensions": [FIREFOX_ADDON_ID]} if browser == "firefox"
               else {"allowed_origins": [f"chrome-extension://{extension_id(root)}/"]})
    return {"name": NAME, "description": HOST_DESCRIPTION,
            "path": str(root / ".tools/native-host.exe"), "type": "stdio", **allowed}


def manifest_path(browser, root=ROOT):
    return root / f".tools/{browser}-native-host.json"


def register(key_name, path, manifest, builder=build):
    """Write the manifest and point the browser at it; return what it replaced."""
    import winreg
    path.parent.mkdir(exist_ok=True)
    builder()
    # Replace atomically: a browser may read the manifest at any moment.
    atomic_file.write_text(path, json.dumps(manifest, indent=2))
    previous = None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name) as key:
            previous = winreg.QueryValueEx(key, "")[0]
    except OSError:
        pass
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_name) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(path))
    return None if previous is None or same_path(previous, path) else previous


def unregister(key_name, manifest_path):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name, 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            current = winreg.QueryValueEx(key, '')[0]
            if not same_path(current, manifest_path):
                return False
            winreg.DeleteValue(key, '')
            subkeys, values, _ = winreg.QueryInfoKey(key)
        if subkeys == 0 and values == 0:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_name)
    except FileNotFoundError:
        return False
    Path(manifest_path).unlink(missing_ok=True)
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--browser", choices=KEYS, default="edge")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    key_name = KEYS[args.browser]
    if os.name != "nt" and not args.dry_run:
        parser.error("This installer supports Windows only; see COMPATIBILITY.md.")
    path = manifest_path(args.browser)
    if args.uninstall and not args.dry_run:
        removed = unregister(key_name, path)
        print(f"Removed this checkout's {args.browser} connection." if removed else
              f"No {args.browser} connection belonging to this checkout was removed.")
        return
    manifest = host_manifest(browser=args.browser)
    if args.dry_run:
        print(json.dumps({"registry": "HKCU\\" + key_name, "manifest_path": str(path),
                          "manifest": manifest, "uninstall": args.uninstall}, indent=2))
        return
    if args.browser == "firefox":
        # The add-on first: a build it refuses leaves the registration as it was.
        try:
            from build_firefox_extension import build as build_firefox
        except ImportError:  # imported as scripts.register_browser
            from scripts.build_firefox_extension import build as build_firefox
        try:
            folder, _ = build_firefox()
        except ValueError as error:
            sys.exit(f"The Firefox add-on was not built, and nothing was registered: {error}")
    replaced = register(key_name, path, manifest)
    print(f"Native host registered for {args.browser} (current user only).")
    if replaced:
        print("This replaced the connection to:", replaced)
        print("To restore it later, rerun that copy's browser setup.")
    if args.browser == "firefox":
        print("Add-on ID:", FIREFOX_ADDON_ID)
        print("In Firefox: about:debugging -> This Firefox -> Load Temporary Add-on...")
        print("Select:", folder / "manifest.json")
        print("Firefox removes a temporary add-on when it closes: load it again after a restart.")
        print("Refresh YouTube and turn on the switch next to the gear.")
        return
    print("Extension ID:", manifest["allowed_origins"][0].split("/")[2])
    print(f"In {args.browser}: {args.browser}://extensions -> Developer mode -> Load unpacked")
    print("Select:", ROOT / "edge-extension")
    print("Refresh YouTube and turn on the switch next to the gear.")


if __name__ == "__main__":
    main()
