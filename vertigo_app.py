"""The Vertigo Strategies launcher: a window that signs you in, opens the app's encrypted package (package.py), and runs
the app. Without the setup file or a key there's nothing to run: this repository holds only the launcher.

The first time on a computer, the owner's setup file opens the app, which makes a key and shows it once with a QR code.
From then on that key, with the authenticator's code, opens it. Neither is ever written down here.
"""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import Any

import package
import updates
from common import NAME, VERSION, data_dir, here


class Refused(Exception):
    """Said on the sign-in page as it is."""


WRONG = "That key isn't right"


def kept_for_key() -> str:
    """The setup code as the app keeps it here, sealed under the key made on this computer ("" when none was)."""
    db = data_dir() / "vertigo.db"
    if not db.exists():
        return ""
    try:
        con = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute("SELECT value FROM meta WHERE key='auth'").fetchone()
        finally:
            con.close()
        return str((json.loads(row[0]) or {}).get("opens") or "") if row else ""
    except (sqlite3.Error, ValueError, AttributeError):
        return ""


def owners() -> str:
    """The setup file, when it's inside this build: the owner's own copy, never one published here."""
    f = here() / "owner.txt"
    return f.read_text(encoding="utf-8") if f.exists() else ""


class Launcher:
    def __init__(self, app_port: int = 0):
        self.token = secrets.token_urlsafe(32)      # only the page this program served may ask it anything
        self.lock = threading.Lock()
        self.app_port = app_port
        self.core: Any = None                       # the app's launch module, once a key has opened it
        self.using = 0
        self.updater: updates.Updater | None = None
        self.close = None
        self.progress: float | None = None

    def sign_in(self, key: str, code: str = "", recovery: str = "") -> dict:
        """With the key made on this computer, and the authenticator's code."""
        key = "".join(str(key or "").split())
        if not key:
            raise Refused("Paste your key")
        if not key.startswith(package.KEY_PREFIX):
            raise Refused(f"A Vertigo key starts with {package.KEY_PREFIX}")
        kept = kept_for_key()
        if not kept:
            raise Refused("There's no key on this computer yet: choose your setup file")
        try:
            opens = package.setup_code(key, kept)
        except package.WrongKey:
            raise Refused(WRONG) from None
        with self.lock:
            self._open(opens)
            return self.core.open_app(key=key, code=str(code or ""), recovery=str(recovery or ""), opens=opens,
                                      updates=self.updater, port=self.app_port)

    def set_up(self, text: str) -> dict:
        """With the setup file: the app opens on a page that makes a key."""
        found = re.search(r"vertigo1\.[\w-]{43}(?![\w-])", str(text or ""))
        if not found:
            raise Refused("That isn't a Vertigo setup file")
        with self.lock:
            try:
                self._open(found[0])
            except Refused as e:
                raise Refused("That setup file isn't right") if str(e) == WRONG else e from None
            if not hasattr(self.core, "set_up"):
                raise Refused("A new version is on its way: try again in a few minutes")
            return self.core.set_up(opens=found[0], updates=self.updater, port=self.app_port)

    def _read(self, number: int, key: str) -> tuple[dict, dict]:
        try:
            about, files = package.opened((updates.app_folder() / f"{number}.vtg").read_bytes(), key)
        except package.WrongKey:
            raise Refused(WRONG) from None
        if int(about["number"]) != number:
            raise Refused("The app's file on this computer isn't the one named")
        return about, files

    def _newest(self, key: str) -> str:
        """The newest package, fetched if it isn't here. What went wrong, if that couldn't be done ("" when fine)."""
        have = (updates.kept() or [0])[0]
        try:
            said = updates.latest_app()
            if said["number"] <= have:
                return ""
            if said["launcher"] > updates.number():
                return f"This copy of {NAME} is too old: download the newest from github.com/{updates.REPO}"
            updates.fetch_app(said, key, lambda x: setattr(self, "progress", round(x, 3)))
            return ""
        except package.WrongKey:
            return WRONG
        except Exception as e:
            traceback.print_exc()
            return f"Couldn't download the app ({e}). Check your internet connection and try again"
        finally:
            self.progress = None

    def _open(self, key: str) -> None:
        """The app loaded, opened with the setup code `key` (which must open it even when it's loaded already)."""
        if self.core is not None:
            self._read(self.using, key)
            return
        trouble = self._newest(key)
        numbers = updates.kept()
        if not numbers:
            raise Refused(trouble or "There's no app to open yet")
        refused = None
        for number in numbers:                      # the newest, or the one before if it doesn't start
            try:
                about, files = self._read(number, key)
            except Refused as e:
                refused = refused or e
                continue
            try:
                self.core = self._load(number, files)
            except Exception:
                traceback.print_exc()
                continue
            self.using = number
            self.updater = updates.Updater(key, number, str(about["version"]))
            if self.close:
                self.core.on_quit(self.close)
            updates.tidy_app(number)
            print(f"App {about['version']} ({number}) opened")
            return
        raise refused or Refused("The app didn't start. The reason is in vertigo.log, in its data folder")

    def _load(self, number: int, files: dict[str, bytes]):
        for name in [n for n in sys.modules if n == "vertigo" or n.startswith("vertigo.")]:
            del sys.modules[name]
        where = updates.app_folder() / str(number)
        package.unpack(files, where)
        sys.path.insert(0, str(where))
        importlib.invalidate_caches()
        try:
            return importlib.import_module("vertigo.launch")
        except BaseException:
            sys.path.remove(str(where))
            raise

    def on_quit(self, close) -> None:
        self.close = close
        if self.core:
            self.core.on_quit(close)

    def quit(self) -> None:
        """The window has closed: the app stopped, then whatever update is ready put in place."""
        try:
            again = bool(self.core and self.core.close_app())
            if self.updater and self.updater.ready:
                self.updater.apply(relaunch=again)
        except Exception:
            traceback.print_exc()


class Server(ThreadingHTTPServer):
    """Without Python's look-up of this computer's network name when it starts: on a Mac that can take half a minute."""
    daemon_threads = True

    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def handler(launcher: Launcher):
    page = (here() / "launcher.html").read_text(encoding="utf-8")
    icon = (here() / "icon.png").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body: bytes, kind: str, status: int = 200):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, d: dict, status: int = 200):
            self._send(json.dumps(d).encode(), "application/json", status)

        def _here(self) -> bool:
            """Only this computer's own pages (another site can point its name at 127.0.0.1)."""
            host = self.headers.get("Host") or ""
            if re.sub(r":\d+$", "", host) in ("127.0.0.1", "localhost"):
                return True
            self._json({"error": "Forbidden"}, 403)
            return False

        def _own(self) -> str:
            """The owner's copy makes the first key by itself; once there is one, only the setup file replaces it."""
            return "" if kept_for_key() else owners()

        def do_GET(self):
            if not self._here():
                return
            if self.path == "/":
                about = {"token": launcher.token, "has_key": bool(kept_for_key()),
                         "owner": bool(owners()), "version": VERSION}
                self._send(page.replace("/*ABOUT*/{}", json.dumps(about)).encode(), "text/html; charset=utf-8")
            elif self.path == "/icon.png":
                self._send(icon, "image/png")
            elif self.path == "/about":
                self._json({"version": VERSION, "build": updates.stamp().get("number"), "app": launcher.using})
            elif self.path == "/progress":
                self._json({"progress": launcher.progress})
            else:
                self._json({"error": "Not found"}, 404)

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(size) if size < 65536 else b""
            if not self._here():
                return
            if not secrets.compare_digest(self.headers.get("X-Launcher") or "", launcher.token):
                return self._json({"error": "Forbidden"}, 403)
            if self.path not in ("/sign-in", "/set-up"):
                return self._json({"error": "Not found"}, 404)
            try:
                b = json.loads(raw or b"{}")
                got = (launcher.set_up(b.get("setup") or self._own()) if self.path == "/set-up" else
                       launcher.sign_in(b.get("key"), b.get("code"), b.get("recovery")))
                self._json(got, 200 if got.get("url") else 403)
            except Refused as e:
                self._json({"error": str(e)}, 403)
            except Exception as e:
                traceback.print_exc()
                self._json({"error": f"That didn't work: {e}"}, 500)

    return Handler


def self_test() -> int:
    """Every module the app's package may import is really in this build (it can't be seen when building)."""
    names = json.loads((here() / "modules.json").read_text()) if (here() / "modules.json").exists() else []
    missing = []
    for name in [*names, "certifi", "segno", "tzdata", "webview", "cryptography.hazmat.primitives.ciphers.aead"]:
        try:
            importlib.import_module(name)
        except Exception as e:
            missing.append(f"{name}: {e}")
    import segno
    from zoneinfo import ZoneInfo
    segno.make("x").png_data_uri()
    ZoneInfo("America/New_York")
    result = {"checked": len(names), "missing": missing, "vertigo": importlib.util.find_spec("vertigo") is not None}
    (data_dir() / "self-test.json").write_text(json.dumps(result), encoding="utf-8")
    print(result)
    return 1 if missing or result["vertigo"] or not names else 0


def main(argv: list[str] | None = None) -> int:
    if sys.stdout is None or sys.stderr is None:    # a windowed build has no console
        path = data_dir() / "vertigo.log"
        if path.exists() and path.stat().st_size > 5 << 20:
            shutil.move(path, path.with_suffix(".old.log"))
        log = open(path, "a", encoding="utf-8", buffering=1)
        sys.stdout, sys.stderr = sys.stdout or log, sys.stderr or log
    print(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {NAME} launcher {VERSION} {updates.stamp().get('number', '')}")
    ap = argparse.ArgumentParser(description=f"{NAME} {VERSION}")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--app-port", type=int, default=0)
    ap.add_argument("--serve", action="store_true", help="no window (tests)")
    ap.add_argument("--browser", action="store_true", help="the default browser instead of a window")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    sys.dont_write_bytecode = True

    launcher = Launcher(args.app_port)
    httpd = Server(("127.0.0.1", args.port), handler(launcher))
    threading.Thread(target=httpd.serve_forever, daemon=True, name="launcher").start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"

    if not args.serve and not args.browser:
        try:
            import webview
            webview.settings["ALLOW_DOWNLOADS"] = True
            window = webview.create_window(NAME, url, width=1400, height=900, min_size=(1000, 650), text_select=True)
            launcher.on_quit(window.destroy)
            webview.start()
            launcher.quit()
            return 0
        except Exception as e:                      # (no WebView2 on this computer)
            print(f"No app window ({e}); using the browser instead", file=sys.stderr)

    def quit_now():
        launcher.quit()
        os._exit(0)
    launcher.on_quit(quit_now)
    print(f"{NAME} at {url}", flush=True)
    if not args.serve:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        launcher.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
