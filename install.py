#!/usr/bin/env python3
"""Install the Codex sidebar organizer skill for the current desktop user."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

SLUG = "codex-sidebar-organizer"
FILES = (
    "SKILL.md",
    "bin/sidebar_setup.py",
    "bin/sidebar_refresh.py",
    "bin/scheduled_ledger.py",
    "bin/sidebar_memory.py",
    "bin/sidebar_queue.py",
    "bin/sidebar_inbox.py",
)
RECEIPT = ".organizer-install.json"


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def install(codex_home):
    if sys.version_info < (3, 11):
        raise ValueError("Install Python 3.11 or later.")
    source = Path(__file__).resolve().parent / "plugins" / SLUG / "skills" / SLUG
    target = codex_home.expanduser().absolute() / "skills" / SLUG
    if target.is_symlink():
        raise ValueError("The destination is a symbolic link. Choose a Codex home with a regular skills directory.")
    for name in FILES:
        if not (source / name).is_file() or (source / name).is_symlink():
            raise ValueError(f"The release is missing a regular file: {name}")
    current = {name: checksum(source / name) for name in FILES}
    known = {"skill": SLUG, "files": current}
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Stage only the distribution files. Local state and repository metadata stay outside the package.
    with tempfile.TemporaryDirectory(prefix=".sidebar-install-", dir=target.parent) as tmp:
        stage = Path(tmp) / SLUG
        (stage / "bin").mkdir(parents=True, mode=0o700)
        for name in FILES:
            shutil.copyfile(source / name, stage / name)
        (stage / RECEIPT).write_text(json.dumps(known, indent=2) + "\n", encoding="utf-8")
        if not target.exists():
            try:
                stage.rename(target)
                return {"result": "installed", "skill": str(target)}
            except OSError:
                if not target.is_dir():
                    raise
        # A second install preserves other skills and local edits to this skill.
        receipt = target / RECEIPT
        if not target.is_dir() or target.is_symlink() or receipt.is_symlink() or not receipt.is_file():
            raise ValueError("The skill directory already exists without an installer receipt. Keep it or choose another Codex home.")
        if (target / "bin").is_symlink() or not (target / "bin").is_dir():
            raise ValueError("The installed bin directory changed. Inspect it before updating.")
        old = json.loads(receipt.read_text(encoding="utf-8"))
        if old.get("skill") != SLUG or not isinstance(old.get("files"), dict):
            raise ValueError("The existing skill has an incompatible installation receipt.")
        changed = []
        for name in FILES:
            file = target / name
            if file.is_symlink() or not file.is_file():
                raise ValueError(f"An installed file is missing or redirected: {name}")
            actual = checksum(file)
            if actual not in (old["files"].get(name), current[name]):
                raise ValueError(f"An installed file has local edits. Preserve those edits before updating: {name}")
            if actual != current[name]:
                changed.append(name)
        for name in changed:
            os.replace(stage / name, target / name)
        if old != known:
            os.replace(stage / RECEIPT, receipt)
        return {"result": "updated" if changed else "already installed", "skill": str(target)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-home", type=Path, default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"),
                        help="Codex home that contains skills (default: CODEX_HOME or ~/.codex).")
    result = install(parser.parse_args().codex_home)
    print(json.dumps(result, indent=2))
    print("Open a new local Codex chat and ask it to use $codex-sidebar-organizer.")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"Installation failed: {error}")
