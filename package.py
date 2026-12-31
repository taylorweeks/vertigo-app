"""The app's package: one file sealed with AES-256-GCM that only a key opens. Its number and version can be read
without the key; anything changed, or sealed with another key, doesn't open.

What opens it is the setup code, in the owner's setup file. The app keeps it on each computer only sealed under the key
made there, so afterwards that key opens the app (setup_code)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import zipfile
from pathlib import Path, PurePosixPath

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"VTG1"
KEY_PREFIX = "vertigo1."


class WrongKey(Exception):
    """This key doesn't open this package (or the package was changed)."""


def sealing_key(key: str) -> bytes:
    return hmac.new("".join(key.split()).encode(), b"vertigo app package 1", hashlib.sha256).digest()


def opened(raw: bytes, key: str) -> tuple[dict, dict[str, bytes]]:
    """What the package says about itself, and its files."""
    size = int.from_bytes(raw[4:8], "big")
    if raw[:4] != MAGIC or size > 4096:
        raise WrongKey("not a package")
    head, nonce, sealed = raw[8:8 + size], raw[8 + size:20 + size], raw[20 + size:]
    try:
        plain = AESGCM(sealing_key(key)).decrypt(nonce, sealed, MAGIC + head)
    except (InvalidTag, ValueError):
        raise WrongKey("doesn't open") from None
    with zipfile.ZipFile(io.BytesIO(plain)) as z:
        return json.loads(head), {n: z.read(n) for n in z.namelist()}


def setup_code(key: str, kept: str) -> str:
    """The setup code, which the app keeps sealed under the key made on this computer."""
    raw = base64.b64decode(kept)
    under = hmac.new("".join(key.split()).encode(), b"vertigo own key 1", hashlib.sha256).digest()
    try:
        return AESGCM(under).decrypt(raw[:12], raw[12:], b"vertigo setup").decode()
    except (InvalidTag, ValueError):
        raise WrongKey("doesn't open") from None


def unpack(files: dict[str, bytes], folder: Path) -> None:
    """The files in `folder`, exactly: one that differs is put right, one that isn't the package's is removed."""
    for name in files:
        if PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts or "\\" in name or ":" in name:
            raise ValueError(f"unexpected name in the package: {name}")
    for there in folder.rglob("*") if folder.exists() else []:
        if there.is_file() and there.relative_to(folder).as_posix() not in files:
            there.unlink()
    for name, raw in files.items():
        to = folder / name
        if not to.is_file() or to.read_bytes() != raw:
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_bytes(raw)
