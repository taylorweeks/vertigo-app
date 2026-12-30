"""The launcher and the app's package keeping current."""
import hashlib
import json
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import updates
from sealed import KEY, put

SECRET = "x" * 48


@pytest.fixture
def release(tmp_path):
    """A stand-in for the public repo's latest release, served over http from a folder."""
    root = tmp_path / "release"
    root.mkdir()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(root)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def publish(root: Path, number: int, payload: bytes, secret: str = "", sha: str | None = None):
    name = updates.DOWNLOADS["win32"]
    (root / name).write_bytes(payload)
    files = {name: {"number": number, "version": "9.9.9", "size": len(payload),
                    "sha256": sha or hashlib.sha256(payload).hexdigest()}}
    text = json.dumps({"tag": f"build-{number}", "version": "9.9.9", "files": files})
    key = updates.halves(secret)[2].hex() if secret else ""
    sig = updates.sign(secret, text.encode()).hex() if secret else ""
    (root / updates.MANIFEST).write_text(json.dumps({"manifest": text, "key": key, "signature": sig}))


@pytest.fixture
def updater(tmp_path, monkeypatch, release):
    root, base = release
    monkeypatch.setenv("VERTIGO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VERTIGO_UPDATE_BASE", base)
    monkeypatch.setenv("VERTIGO_APP_BASE", base + "/app")
    put(root / "app", 1)
    monkeypatch.setattr(updates, "PLATFORM", "win32")

    def make(number=5, key=""):
        monkeypatch.setattr(updates, "stamp", lambda: {"number": number, "version": "0.5.0", "key": key})
        return updates.Updater(KEY, 1, "1.0.0")
    return make, root


def test_signature_round_trip():
    key = updates.halves(SECRET)[2]
    sig = updates.sign(SECRET, b"hello")
    assert updates.signed(key, b"hello", sig)
    assert not updates.signed(key, b"hellO", sig)
    assert not updates.signed(updates.halves("y" * 48)[2], b"hello", sig)


def test_newer_build_is_downloaded_and_verified(updater):
    make, root = updater
    publish(root, 7, b"new installer bytes")
    u = make(5)
    st = u.check()
    assert st["status"] == "ready", st
    assert st["latest"]["number"] == 7
    assert u.ready.read_bytes() == b"new installer bytes"


def test_same_or_older_build_is_left_alone(updater):
    make, root = updater
    publish(root, 5, b"same")
    assert make(5).check()["status"] == "up to date"
    publish(root, 3, b"older")
    assert make(5).check()["status"] == "up to date"


def test_download_that_isnt_the_file_named_is_refused(updater):
    make, root = updater
    publish(root, 7, b"tampered", sha="0" * 64)
    u = make(5)
    st = u.check()
    assert st["status"] == "error" and u.ready is None
    assert not list((updates.folder() / "7").glob("*.exe"))


def test_signed_builds_take_only_signed_updates(updater):
    make, root = updater
    key = updates.halves(SECRET)[2].hex()
    publish(root, 7, b"signed one", secret=SECRET)
    assert make(5, key).check()["status"] == "ready"
    publish(root, 8, b"unsigned one")
    st = make(5, key).check()
    assert st["status"] == "error" and "signed" in st["error"]
    publish(root, 9, b"other key", secret="z" * 48)
    assert make(5, key).check()["status"] == "error"


def test_no_release_yet_is_up_to_date(updater):
    make, root = updater
    assert make(5).check()["status"] == "up to date"


def test_windows_install_runs_the_installer_silently(updater, monkeypatch):
    make, root = updater
    publish(root, 7, b"exe")
    u = make(5)
    u.check()
    seen = {}
    monkeypatch.setattr(updates.subprocess, "Popen", lambda args, **kw: seen.setdefault("args", args))
    assert u.apply(relaunch=True)
    assert seen["args"][0] == str(u.ready)
    assert "/VERYSILENT" in seen["args"] and "/RELAUNCH=1" in seen["args"]


def test_a_newer_app_is_fetched_opened_and_ready(updater):
    make, root = updater
    put(root / "app", 2, version="1.1.0")
    u = make(5)
    st = u.check()
    assert st["status"] == "ready" and st["latest"] == {"number": 2, "version": "1.1.0"}
    assert updates.kept() == [2] and u.launcher is None


def test_an_app_this_key_doesnt_open_is_never_used(updater):
    make, root = updater
    put(root / "app", 2, key="vertigo1." + "z" * 43)
    u = make(5)
    assert u.check()["status"] == "error" and u.ready is None and updates.kept() == []


def test_an_app_that_needs_a_newer_launcher_waits_for_it(updater):
    make, root = updater
    put(root / "app", 2, launcher=6)
    assert make(5).check()["status"] == "up to date"
    assert make(6).check()["status"] == "ready"


@pytest.mark.skipif(sys.platform == "win32", reason="the Mac swap script is a shell script")
def test_mac_swap_waits_for_the_app_to_quit(tmp_path, monkeypatch):
    monkeypatch.setenv("VERTIGO_DATA_DIR", str(tmp_path / "data"))
    app, new = tmp_path / "Apps" / "Vertigo Strategies.app", tmp_path / "data" / "updates" / "7" / "new.app"
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "old").write_text("old")
    (new / "Contents").mkdir(parents=True)
    (new / "Contents" / "new").write_text("new")
    running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"])
    assert updates.swap_mac(new, app, running.pid, relaunch=False)
    time.sleep(0.5)
    assert (app / "Contents" / "old").exists()          # still running: nothing moved yet
    running.wait()
    for _ in range(80):   # swapped, and the old copy cleared away
        if (app / "Contents" / "new").exists() and not list(app.parent.glob("*.old-*")):
            break
        time.sleep(0.25)
    assert (app / "Contents" / "new").exists() and not (app / "Contents" / "old").exists()
    assert not new.exists() and not list(app.parent.glob("*.old-*"))
