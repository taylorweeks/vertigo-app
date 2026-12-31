"""Signing in: only the key opens the app, and what isn't the app it sealed never runs."""
import json
import sys
import threading
import urllib.error
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

import package
import updates
import vertigo_app
from sealed import APP, KEY, MINE, key_made, put, seal


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


@pytest.fixture
def out(tmp_path, monkeypatch):
    """The download page's app folder, and an empty data folder."""
    path, modules = list(sys.path), set(sys.modules)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(tmp_path / "site")))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("VERTIGO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VERTIGO_APP_BASE", f"http://127.0.0.1:{httpd.server_address[1]}")
    yield tmp_path / "site"
    httpd.shutdown()
    sys.path[:] = path
    for name in set(sys.modules) - modules:
        if name.startswith("vertigo") and name != "vertigo_app":
            del sys.modules[name]


def test_the_setup_file_opens_the_page_that_makes_a_key(out):
    put(out, 1)
    a = vertigo_app.Launcher()
    with pytest.raises(vertigo_app.Refused, match="setup file"):      # no key was made here yet
        a.sign_in(MINE, "123456")
    for text in ["", "hello", KEY[:-1], KEY + "x"]:
        with pytest.raises(vertigo_app.Refused, match="isn't a Vertigo setup file"):
            a.set_up(text)
    with pytest.raises(vertigo_app.Refused, match="isn't right"):
        a.set_up("vertigo1." + "x" * 43)
    assert a.core is None and updates.kept() == []
    assert a.set_up(f"\ufeffVertigo\r\n{KEY}\r\n")["url"].endswith("#setup=1.0.0")


def test_the_key_made_here_opens_the_app(out, tmp_path):
    put(out, 1)
    key_made(tmp_path / "data")
    a = vertigo_app.Launcher()
    for key in ["", "hello", KEY, "vertigo1." + "x" * 43]:
        with pytest.raises(vertigo_app.Refused):
            a.sign_in(key, "123456")
    assert a.core is None
    assert a.sign_in(MINE)["needs_code"]
    assert a.sign_in(f"  {MINE[:20]}\n{MINE[20:]} ", "123456")["url"].endswith("#session=1.0.0")   # (with a line break)
    with pytest.raises(vertigo_app.Refused, match="isn't right"):     # nor another once the app is open
        a.sign_in("vertigo1." + "x" * 43, "123456")


def test_the_owners_copy_makes_the_first_key_by_itself_and_no_other(out, tmp_path, monkeypatch):
    put(out, 1)
    (tmp_path / "built").mkdir()
    for name in ("launcher.html", "icon.png"):
        (tmp_path / "built" / name).write_bytes((vertigo_app.here() / name).read_bytes())
    (tmp_path / "built" / "owner.txt").write_text(KEY)
    monkeypatch.setattr(vertigo_app, "here", lambda: tmp_path / "built")
    a = vertigo_app.Launcher()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), vertigo_app.handler(a))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def set_up():
        r = urllib.request.Request(base + "/set-up", b"{}", {"X-Launcher": a.token})
        try:
            return json.load(urllib.request.urlopen(r))
        except urllib.error.HTTPError as e:
            return json.load(e)
    page = urllib.request.urlopen(base + "/").read().decode()
    assert '"owner": true' in page and KEY not in page
    assert "#setup=" in set_up()["url"]
    key_made(tmp_path / "data")
    assert "isn't a Vertigo setup file" in set_up()["error"]
    httpd.shutdown()


def test_offline_it_opens_the_one_kept(out, tmp_path, monkeypatch):
    put(out, 1)
    vertigo_app.Launcher().set_up(KEY)
    key_made(tmp_path / "data")
    monkeypatch.setenv("VERTIGO_APP_BASE", "http://127.0.0.1:9")
    assert vertigo_app.Launcher().sign_in(MINE, "123456")["url"]


def test_offline_with_none_kept_it_says_so(out, monkeypatch):
    monkeypatch.setenv("VERTIGO_APP_BASE", "http://127.0.0.1:9")
    with pytest.raises(vertigo_app.Refused, match="internet"):
        vertigo_app.Launcher().set_up(KEY)


def test_one_that_doesnt_start_gives_way_to_the_one_before(out):
    put(out, 1, "1.0.0")
    vertigo_app.Launcher().set_up(KEY)
    put(out, 2, "1.1.0", launch=b"raise RuntimeError('broken')")
    a = vertigo_app.Launcher()
    assert a.set_up(KEY)["url"].endswith("1.0.0") and a.using == 1
    put(out, 3, "1.2.0")
    assert vertigo_app.Launcher().set_up(KEY)["url"].endswith("1.2.0")


def test_an_older_one_is_never_taken(out):
    put(out, 5, "1.5.0")
    vertigo_app.Launcher().set_up(KEY)
    put(out, 4, "1.4.0")
    assert vertigo_app.Launcher().set_up(KEY)["url"].endswith("1.5.0")


def test_a_changed_package_doesnt_open():
    raw = seal(APP, {"number": 1})
    assert package.opened(raw, KEY)[0] == {"number": 1}
    relabelled = raw.replace(b'"number": 1', b'"number": 9', 1)
    for bad in (raw[:-1] + bytes([raw[-1] ^ 1]), relabelled, raw[:40], b"", b"VTG1" + b"\xff" * 60):
        with pytest.raises(package.WrongKey):
            package.opened(bad, KEY)


def test_nothing_is_written_outside_the_apps_folder(tmp_path):
    for name in ("../x.py", "/x.py", "a/../../x.py", "C:/x.py", "..\\x.py"):
        with pytest.raises(ValueError):
            package.unpack({name: b""}, tmp_path / "app")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "planted.py").write_text("")
    package.unpack({"vertigo/a.py": b"1"}, tmp_path / "app")
    assert [p.name for p in (tmp_path / "app").rglob("*.py")] == ["a.py"]


def test_only_the_page_it_served_may_ask(out):
    put(out, 1)
    a = vertigo_app.Launcher()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), vertigo_app.handler(a))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def ask(path, body=None, **headers):
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, body and json.dumps(body).encode(), headers)) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    assert a.token in ask("/")[1]
    assert ask("/set-up", {"setup": KEY})[0] == 403
    assert ask("/set-up", {"setup": KEY}, **{"X-Launcher": a.token, "Host": "localhost.evil.com"})[0] == 403
    assert ask("/", Host="127.0.0.1.evil.com")[0] == 403
    status, said = ask("/set-up", {"setup": KEY}, **{"X-Launcher": a.token})
    assert status == 200 and json.loads(said)["url"]
    httpd.shutdown()
