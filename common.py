"""What the launcher's parts share: where data lives, and HTTPS (with certifi's certificates: a Mac app has none)."""
from __future__ import annotations

import json
import os
import ssl
import sys
import urllib.request
from pathlib import Path
from typing import Any

import certifi

NAME = "Vertigo Strategies"
VERSION = "1.0.0"
TLS = ssl.create_default_context(cafile=certifi.where())


def here() -> Path:
    """The launcher's own files (built, or from source)."""
    return Path(getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent)


def data_dir() -> Path:
    """This computer's data folder: the database, backups, and the app's encrypted package."""
    override = os.environ.get("VERTIGO_DATA_DIR")
    if override:
        p = Path(override)
    elif sys.platform == "win32":
        p = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / NAME
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / NAME
    else:
        p = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "vertigo-strategies"
    p.mkdir(parents=True, exist_ok=True)
    return p


def open_url(url: str, timeout: float = 20):
    ask = urllib.request.Request(url, headers={"User-Agent": f"{NAME} launcher {VERSION}"})
    return urllib.request.urlopen(ask, timeout=timeout, context=TLS if url.startswith("https:") else None)


def get_json(url: str, timeout: float = 20) -> Any:
    with open_url(url, timeout) as r:
        return json.loads(r.read(1 << 20).decode("utf-8"))
