"""The update key: make it once, sign every release zip with it (tools/build.ps1 does that).

    python tools/sign_update.py new-key                 makes the key and prints its public half
    python tools/sign_update.py sign <zip> <version>    writes <zip>.sig next to the zip

The key is a file outside the project, in a folder of its own in your user folder (or where
GLOWSTAGE_SIGNING_KEY points). Keep a copy somewhere safe, off this PC: without it no new version
can be signed, and Glowstage only installs signed updates. Anyone who has it can sign one.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from glowstage import signing  # noqa: E402

KEY_HEADER = "glowstage-update-key"


def key_path() -> Path:
    custom = os.environ.get("GLOWSTAGE_SIGNING_KEY")
    return Path(custom) if custom else Path.home() / ".glowstage-signing" / "update-signing.key"


def read_key(path: Path) -> bytes:
    lines = path.read_text(encoding="ascii").split()
    if len(lines) != 2 or lines[0] != KEY_HEADER:
        raise SystemExit(f"{path} isn't a Glowstage update key")
    return bytes.fromhex(lines[1])


def new_key(path: Path) -> None:
    if path.exists():
        raise SystemExit(f"{path} exists already: a new key would make every Glowstage refuse your next update")
    path.parent.mkdir(parents=True, exist_ok=True)
    seed = secrets.token_bytes(32)
    with open(path, "x", encoding="ascii") as f:      # (never over an existing key)
        f.write(f"{KEY_HEADER}\n{seed.hex()}\n")
    print(f"Made {path}")
    print(f"Public key (goes into glowstage/signing.py, UPDATE_KEYS): {signing.public_key(seed).hex()}")


def sign_zip(zip_path: Path, version: str, path: Path) -> Path:
    seed = read_key(path)
    if signing.public_key(seed) not in signing.UPDATE_KEYS:
        raise SystemExit("this key isn't one Glowstage trusts (UPDATE_KEYS in glowstage/signing.py)")
    sha = hashlib.sha256()
    with open(zip_path, "rb") as f:
        while chunk := f.read(1 << 20):
            sha.update(chunk)
    size = zip_path.stat().st_size
    text = signing.signature_file(seed, version, zip_path.name, size, sha.hexdigest())
    signed = signing.check(text)        # (what the app will do with it)
    assert signed == {"version": version, "file": zip_path.name, "size": size, "sha256": sha.hexdigest()}
    out = zip_path.with_name(zip_path.name + ".sig")
    out.write_text(text, encoding="ascii", newline="\n")
    print(f"Signed {zip_path.name} -> {out.name}")
    return out


def main(argv: list[str]) -> None:
    if argv[:1] == ["new-key"] and len(argv) == 1:
        new_key(key_path())
    elif argv[:1] == ["sign"] and len(argv) == 3:
        sign_zip(Path(argv[1]), argv[2], key_path())
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
