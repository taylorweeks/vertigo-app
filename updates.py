"""Keeping current, as Mirage does. Two things update, both from the public repository taylorweeks/vertigo-app:

- the launcher (this program): each release carries the installers and update.json, which names every installer's
  build number, size and SHA-256 (signed when the build has a key). A newer one is downloaded while the app is open
  and put in place when it closes, or straight away with "Restart to update".
- the app itself: app/latest.json names the newest encrypted package (package.py). It's downloaded, opened with the
  key you signed in with, and used the next time the app opens. One the key doesn't open is never used.

Your data is never touched: it lives in the app's data folder, apart from both.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

import package
from common import data_dir, get_json, here, open_url

REPO = "taylorweeks/vertigo-app"
LATEST = f"https://github.com/{REPO}/releases/latest/download"
TAGGED = f"https://github.com/{REPO}/releases/download"
MANIFEST = "update.json"
DOWNLOADS = {"win32": "Vertigo-Strategies-Setup.exe", "darwin": "Vertigo-Strategies.dmg"}
MAC_APP = "Vertigo Strategies.app"
APP = f"https://raw.githubusercontent.com/{REPO}/main/app"
EVERY_SECONDS = 3 * 3600.0
LARGEST, LARGEST_APP = 1 << 30, 64 << 20
PLATFORM = sys.platform   # (a test stands in another system here)


# --- the signature (Ed25519, RFC 8032; the same code as Mirage's: only public values, so nothing to hide) ---------

P = 2**255 - 19
ORDER = 2**252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, -1, P) % P
Point = tuple[int, int, int, int]


def _add(a: Point, b: Point) -> Point:
    m, n = (a[1] - a[0]) * (b[1] - b[0]) % P, (a[1] + a[0]) * (b[1] + b[0]) % P
    c, d = 2 * a[3] * b[3] * D % P, 2 * a[2] * b[2] % P
    e, f, g, h = n - m, d - c, d + c, n + m
    return e * f % P, g * h % P, f * g % P, e * h % P


def times(k: int, point: Point) -> Point:
    out: Point = (0, 1, 1, 0)
    while k:
        if k & 1:
            out = _add(out, point)
        point, k = _add(point, point), k >> 1
    return out


def packed(point: Point) -> bytes:
    z = pow(point[2], -1, P)
    x, y = point[0] * z % P, point[1] * z % P
    return (y | (x & 1) << 255).to_bytes(32, "little")


def unpacked(raw: bytes) -> Point:
    whole = int.from_bytes(raw, "little")
    y, odd = whole & (2**255 - 1), whole >> 255
    square = (y * y - 1) * pow(D * y * y + 1, -1, P) % P
    x = pow(square, (P + 3) // 8, P)
    if (x * x - square) % P:
        x = x * pow(2, (P - 1) // 4, P) % P
    if len(raw) != 32 or y >= P or (x * x - square) % P or (not x and odd):
        raise ValueError("not a point")
    x = P - x if x & 1 != odd else x
    return x, y, 1, x * y % P


BASE = unpacked((4 * pow(5, -1, P) % P).to_bytes(32, "little"))


def challenge(*parts: bytes) -> int:
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little") % ORDER


def signed(public: bytes, message: bytes, signature: bytes) -> bool:
    try:
        s = int.from_bytes(signature[32:], "little")
        key, r = unpacked(public), unpacked(signature[:32])
    except ValueError:
        return False
    k = challenge(signature[:32], public, message)
    return len(signature) == 64 and s < ORDER and packed(times(s, BASE)) == packed(_add(r, times(k, key)))


def halves(secret: str) -> tuple[int, bytes, bytes]:
    whole = hashlib.sha512(hashlib.sha256(secret.encode()).digest()).digest()
    scalar = int.from_bytes(whole[:32], "little") & ((1 << 254) - 8) | (1 << 254)
    return scalar, whole[32:], packed(times(scalar, BASE))


def sign(secret: str, message: bytes) -> bytes:
    scalar, prefix, key = halves(secret)
    r = challenge(prefix, message)
    point = packed(times(r, BASE))
    return point + ((r + challenge(point, key, message) * scalar) % ORDER).to_bytes(32, "little")


# --- this build -----------------------------------------------------------------------------------------------------

def stamp() -> dict[str, Any]:
    """This build's stamp ({} when run from source: it never updates)."""
    try:
        return json.loads((here() / "build.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def number() -> int:
    """This launcher's build number (from source: the newest there could be)."""
    return int(stamp().get("number") or 1 << 30)


def folder() -> Path:
    return data_dir() / "updates"


def app_folder() -> Path:
    return data_dir() / "app"


def mac_bundle() -> Path | None:
    """The .app this is running as, when it can be replaced in place."""
    exe = Path(sys.executable).resolve()
    app = next((p for p in exe.parents if p.suffix == ".app"), None)
    if app is None or "AppTranslocation" in str(app) or str(app).startswith("/Volumes/"):
        return None
    return app if os.access(app.parent, os.W_OK) else None


def where_it_cant() -> str | None:
    """Why this copy can't put an update in place by itself, if it can't."""
    if PLATFORM == "darwin" and mac_bundle() is None:
        return "Move Vertigo Strategies into your Applications folder to get updates automatically."
    if PLATFORM not in DOWNLOADS:
        return "Updates are only for the Windows and Mac apps."
    return None


# --- looking, downloading -------------------------------------------------------------------------------------------

def read_manifest(said: dict, key: str) -> dict:
    """update.json's contents, refused when the build has a key and update.json isn't signed by it."""
    text = str(said["manifest"])
    if key and not signed(bytes.fromhex(key), text.encode(), bytes.fromhex(said.get("signature") or "")):
        raise ValueError("The update isn't signed by Vertigo Strategies' key, so it wasn't used")
    return json.loads(text)


def fetch(url: str, dest: Path, size: int, digest: str, progress=None) -> None:
    """`url` saved to `dest` when it's exactly the file expected, else nothing."""
    part, sha = dest.with_name(dest.name + ".part"), hashlib.sha256()
    try:
        with open_url(url, 60) as r, part.open("wb") as f:
            while f.tell() <= size and (piece := r.read(1 << 18)):
                f.write(piece)
                sha.update(piece)
                if progress:
                    progress(f.tell() / size if size else 0)
            whole = f.tell() == size and sha.hexdigest() == digest
            f.flush()
            os.fsync(f.fileno())
        if not whole:
            raise ValueError("The download wasn't the file expected, so it wasn't used")
        part.replace(dest)
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)


def _run(*args: str) -> None:
    subprocess.run(args, check=True, capture_output=True, timeout=300)


def _hdiutil(*args: str) -> None:
    for left in reversed(range(3)):   # it's now and then "busy"
        try:
            return _run("/usr/bin/hdiutil", *args)
        except subprocess.SubprocessError:
            if not left:
                raise
            time.sleep(2)


def unpack_mac(dmg: Path, app: Path) -> None:
    """The Mac app out of its .dmg, whole or not at all."""
    part = app.with_name("part.app")
    shutil.rmtree(part, ignore_errors=True)
    with tempfile.TemporaryDirectory() as at:
        _hdiutil("attach", str(dmg), "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", at)
        try:
            _run("/usr/bin/ditto", str(Path(at) / MAC_APP), str(part))
        finally:
            _hdiutil("detach", at, "-force")
    _run("/usr/bin/codesign", "--verify", "--deep", str(part))
    part.rename(app)
    dmg.unlink(missing_ok=True)


# --- the app's package --------------------------------------------------------------------------------------------------

def kept() -> list[int]:
    """The packages kept here, newest first."""
    return sorted((int(p.stem) for p in app_folder().glob("*.vtg") if p.stem.isdigit()), reverse=True)


def latest_app(timeout: float = 8) -> dict:
    base = os.environ.get("VERTIGO_APP_BASE") or APP
    said = get_json(f"{base}/latest.json?{int(time.time())}", timeout)
    return {"number": int(said["number"]), "version": str(said["version"]), "launcher": int(said.get("launcher") or 0),
            "url": f"{base}/{Path(str(said['file'])).name}", "size": int(said["size"]), "sha256": str(said["sha256"])}


def fetch_app(said: dict, key: str, progress=None) -> int:
    """The newest package, kept only when `key` opens it and it's the one it says it is."""
    if said["size"] > LARGEST_APP:
        raise ValueError("The app's file is larger than expected, so it wasn't used")
    app_folder().mkdir(parents=True, exist_ok=True)
    new = app_folder() / "new.part"
    try:
        fetch(said["url"], new, said["size"], said["sha256"], progress)
        about, _ = package.opened(new.read_bytes(), key)
        if int(about["number"]) != said["number"]:
            raise ValueError("The app's file isn't the one named, so it wasn't used")
        new.replace(app_folder() / f"{said['number']}.vtg")
    finally:
        new.unlink(missing_ok=True)
    return said["number"]


def tidy_app(using: int) -> None:
    """The one in use, a newer one and the one before it are kept (to go back to if a new one doesn't start)."""
    keep = [n for n in kept() if n >= using] + [n for n in kept() if n < using][:1]
    for n in kept():
        if n not in keep:
            (app_folder() / f"{n}.vtg").unlink(missing_ok=True)
    for old in app_folder().iterdir():
        if old.is_dir() and old.name != str(using):
            shutil.rmtree(old, ignore_errors=True)


class Updater:
    """What the app's Settings page shows and asks: `state`, `ready`, check(), apply(relaunch), loop(stop)."""

    def __init__(self, key: str, using: int, version: str):
        self.key, self.using = key, using
        self.build = stamp()
        self.lock = threading.Lock()
        self.ready: Path | None = None        # something to put in place: a launcher, or the app's newer package
        self.launcher: Path | None = None     # (the launcher, when that's what is ready)
        self.state: dict[str, Any] = {
            "version": version, "number": using, "launcher": self.build.get("number"), "status": "idle",
            "latest": None, "error": None, "checked_at": None, "progress": None,
            "can_install": where_it_cant() is None, "repo": f"https://github.com/{REPO}/releases/latest"}

    def check(self) -> dict:
        if not self.lock.acquire(blocking=False):
            return self.state
        try:
            self.state.update(status="checking", error=None, progress=None)
            found = None
            launcher = self._launcher()
            said = latest_app(20)
            if said["number"] > self.using and said["launcher"] <= number():
                file = app_folder() / f"{said['number']}.vtg"
                if not file.exists():
                    self.state["status"] = "downloading"
                    fetch_app(said, self.key, self._progress)
                found = {"number": said["number"], "version": said["version"]}
                self.ready = file
            if launcher:
                found = found or launcher
                self.ready = self.launcher or self.ready
            self.state.update(checked_at=_now(), progress=None, latest=found,
                              status="ready" if self.ready else "available" if found else "up to date",
                              error=where_it_cant() if found and not self.ready else None)
        except Exception as e:
            traceback.print_exc()
            self.state.update(status="ready" if self.ready else "error", error=str(e), progress=None)
        finally:
            self.lock.release()
        return self.state

    def _progress(self, x: float) -> None:
        self.state["progress"] = round(x, 3)

    def _launcher(self) -> dict | None:
        """A newer launcher, downloaded when this copy can put it in place itself; None when there isn't one."""
        if not self.build:
            return None
        base, name = os.environ.get("VERTIGO_UPDATE_BASE") or LATEST, DOWNLOADS.get(PLATFORM)
        try:
            said = get_json(f"{base}/{MANIFEST}", 20)
        except Exception as e:
            if "404" in str(e):
                return None
            raise
        m = read_manifest(said, str(self.build.get("key") or ""))
        f = (m.get("files") or {}).get(name)
        if not f or int(f["number"]) <= int(self.build.get("number") or 0) or int(f["size"]) > LARGEST:
            self._tidy(keep=None)
            return None
        n = int(f["number"])
        found = {"number": n, "version": f.get("version")}
        if where_it_cant():
            return found
        there = folder() / str(n)
        self._tidy(keep=there.name)
        target = there / (MAC_APP if PLATFORM == "darwin" else name)
        if not target.exists():
            there.mkdir(parents=True, exist_ok=True)
            self.state["status"] = "downloading"
            if not os.environ.get("VERTIGO_UPDATE_BASE") and m.get("tag"):
                base = f"{TAGGED}/{m['tag']}"
            fetch(f"{base}/{name}", there / name, int(f["size"]), str(f["sha256"]), self._progress)
            if PLATFORM == "darwin":
                unpack_mac(there / name, target)
        self.launcher = target
        return found

    def _tidy(self, keep: str | None) -> None:
        if folder().exists():
            for old in folder().iterdir():
                if old.is_dir() and old.name != keep:
                    shutil.rmtree(old, ignore_errors=True)

    def apply(self, relaunch: bool) -> bool:
        """Once this has quit: the newer launcher put in place, and the app opened again when `relaunch`. (A newer
        package needs nothing more: the next opening uses it.)"""
        try:
            if self.launcher and self.launcher.exists():
                if PLATFORM == "win32":
                    log = folder() / "install.log"
                    _detached([str(self.launcher), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                               "/CLOSEAPPLICATIONS", f"/RELAUNCH={1 if relaunch else 0}", f"/LOG={log}"])
                    return True
                app = mac_bundle()
                if PLATFORM == "darwin" and app is not None:
                    return swap_mac(self.launcher, app, os.getpid(), relaunch)
            if relaunch:
                return open_again()
        except Exception:
            traceback.print_exc()
        return False

    def loop(self, stop: threading.Event, first_wait: float = 20) -> None:
        stop.wait(first_wait)
        while not stop.is_set():
            self.check()
            stop.wait(EVERY_SECONDS)


def _detached(args: list[str]) -> None:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}   # (a new start, not a child of this one)
    subprocess.Popen(args, creationflags=flags, close_fds=True, env=env, start_new_session=PLATFORM != "win32",
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_again() -> bool:
    if not getattr(sys, "frozen", False):
        return False
    app = mac_bundle()
    if PLATFORM == "darwin" and app is not None:
        _detached(["/bin/sh", "-c", 'while kill -0 "$1" 2>/dev/null; do sleep 0.3; done; /usr/bin/open "$2"', "again",
                   str(os.getpid()), str(app)])
    else:
        _detached([sys.executable])
    return True


SWAP = """#!/bin/sh
# Puts the new Vertigo Strategies in place once the old one has quit (written by the app's updater).
pid="$1"; new="$2"; app="$3"; relaunch="$4"
i=0
while kill -0 "$pid" 2>/dev/null; do sleep 0.5; i=$((i+1)); [ "$i" -gt 240 ] && exit 1; done
old="$app.old-$$"
mv "$app" "$old" || exit 1
if mv "$new" "$app"; then rm -rf "$old"; else mv "$old" "$app"; exit 1; fi
[ "$relaunch" = 1 ] && /usr/bin/open "$app"
exit 0
"""


def swap_mac(new: Path, app: Path, pid: int, relaunch: bool) -> bool:
    script = folder() / "swap.sh"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(SWAP, encoding="utf-8")
    subprocess.Popen(["/bin/sh", str(script), str(pid), str(new), str(app), "1" if relaunch else "0"],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)
    return True


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
