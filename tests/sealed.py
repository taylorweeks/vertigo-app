"""A small stand-in for the app's package, sealed as the real one is, with a key of its own made for the tests."""
import hashlib
import io
import json
import secrets
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import package

KEY = "vertigo1." + "t" * 43
APP = {"vertigo/__init__.py": b"", "vertigo/launch.py": b"""
VERSION = %r
quit = None
def open_app(key, code="", recovery="", updates=None, port=0):
    if code != "123456":
        return {"error": "Type the code from your authenticator app", "needs_code": True}
    return {"url": "http://127.0.0.1:1/#session=" + VERSION}
def on_quit(f):
    pass
def close_app():
    return False
"""}


def seal(files: dict, about: dict, key: str = KEY) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, raw in files.items():
            z.writestr(name, raw)
    head, nonce = json.dumps(about).encode(), secrets.token_bytes(12)
    return (package.MAGIC + len(head).to_bytes(4, "big") + head + nonce
            + AESGCM(package.sealing_key(key)).encrypt(nonce, buf.getvalue(), package.MAGIC + head))


def put(folder: Path, number: int, version: str = "1.0.0", key: str = KEY, launcher: int = 0, launch: bytes | None = None):
    folder.mkdir(parents=True, exist_ok=True)
    files = {**APP, "vertigo/launch.py": launch if launch is not None else APP["vertigo/launch.py"].replace(b"%r", repr(version).encode())}
    about = {"number": number, "version": version, "launcher": launcher}
    raw = seal(files, about, key)
    (folder / f"{number}.vtg").write_bytes(raw)
    (folder / "latest.json").write_text(json.dumps(
        {**about, "file": f"{number}.vtg", "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}))
