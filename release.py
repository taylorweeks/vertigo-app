"""What build.yml needs, as in Mirage's app:

    python release.py key                                 the signing key's public half ("" without one)
    python release.py version                             version_info.txt (Windows file properties); prints the version
    python release.py stamp NUMBER COMMIT KEY             build.json, built into the launcher
    python release.py publish TAG NUMBER COMMIT FILES...  a release of these files

The signing key is the optional secret VERTIGO_UPDATE_KEY: any 40 or more random characters. Without it builds update by
the SHA-256 in update.json. Once a build has gone out with a key, nothing is published without that same key: the apps
out there would refuse it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from common import NAME as TITLE, VERSION
from updates import MANIFEST, halves, sign, signed

ROOT = Path(__file__).resolve().parent
NOTES = ("Download Vertigo-Strategies-Setup.exe (Windows) or Vertigo-Strategies.dmg (Mac, Apple silicon) and open it. "
         "After that the app keeps itself up to date.")
KEEP = 3   # releases kept: the newest and a couple before it


def public(secret: str) -> str:
    if secret and len(secret) < 40:
        sys.exit("VERTIGO_UPDATE_KEY is too short: 40 random characters or more")
    return halves(secret)[2].hex() if secret else ""


def entry(number: int, commit: str, file: Path) -> dict:
    raw = file.read_bytes()
    return {"number": number, "version": VERSION, "commit": commit, "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest()}


def manifest(secret: str, tag: str, files: dict) -> str:
    text = json.dumps({"tag": tag, "version": VERSION, "files": files})
    return json.dumps({"manifest": text, "key": public(secret),
                       "signature": sign(secret, text.encode()).hex() if secret else ""}, indent=1)


def windows_properties() -> None:
    t = tuple([*map(int, re.findall(r"\d+", VERSION)[:3]), 0])
    (ROOT / "version_info.txt").write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{TITLE}'), StringStruct('FileDescription', '{TITLE}'),
      StringStruct('FileVersion', '{VERSION}'), StringStruct('ProductName', '{TITLE}'),
      StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""", encoding="utf-8")


def _gh(*args: str) -> str:
    done = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        print(done.stderr, file=sys.stderr)
        done.check_returncode()
    return done.stdout


def publish(secret: str, tag: str, number: int, commit: str, built: list[Path]) -> None:
    repo = os.environ["GH_REPO"]
    out = sorted((r for r in json.loads(_gh("api", f"repos/{repo}/releases?per_page=100")) if not r["draft"]),
                 key=lambda r: r["published_at"] or "", reverse=True)
    folder = Path("release")
    folder.mkdir(exist_ok=True)
    if out and MANIFEST in {a["name"] for a in out[0]["assets"]}:
        _gh("release", "download", out[0]["tag_name"], "--pattern", MANIFEST, "--dir", str(folder), "--clobber")
        now = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        if now.get("key"):
            if now["key"] != public(secret):
                sys.exit("What's out now is signed with another VERTIGO_UPDATE_KEY: its apps would refuse this")
            if not signed(bytes.fromhex(now["key"]), now["manifest"].encode(), bytes.fromhex(now["signature"])):
                sys.exit("What's out now isn't signed by its own key")
        for name, f in json.loads(now["manifest"])["files"].items():
            if any(p.name == name for p in built) and int(f["number"]) > number:
                sys.exit(f"The {name} out now is newer than this one")
    files = {p.name: entry(number, commit, p) for p in built}
    (folder / MANIFEST).write_text(manifest(secret, tag, files), encoding="utf-8")
    _gh("release", "create", tag, *map(str, built), str(folder / MANIFEST), "--title", f"{TITLE} {VERSION} "
        f"(build {number})", "--notes", NOTES, "--latest")
    print(f"{tag} is out: {', '.join(p.name for p in built)} of build {number}")
    for old in out[KEEP - 1:]:
        _gh("release", "delete", old["tag_name"], "--yes", "--cleanup-tag")


def main() -> None:
    secret = os.environ.get("VERTIGO_UPDATE_KEY", "").strip()
    match sys.argv[1:]:
        case ["key"]:
            print(public(secret))
        case ["version"]:
            windows_properties()
            print(VERSION)
        case ["stamp", number, commit, key]:
            (ROOT / "build.json").write_text(json.dumps(
                {"number": int(number), "version": VERSION, "commit": commit, "key": key}), encoding="utf-8")
        case ["publish", tag, number, commit, *names] if names:
            publish(secret, tag, int(number), commit, [Path(n) for n in names])
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    main()
