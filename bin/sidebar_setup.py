#!/usr/bin/env python3
"""Set up a private, preview-first Codex sidebar organizer."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile

SLUG = "codex-sidebar-organizer"
BUILTIN = {"pinned", "chats", "threads"}
DEFAULTS = [
    {"key": "writing", "name": "Writing", "criterion": "The chat develops or edits a written work."},
    {"key": "software", "name": "Software", "criterion": "The chat builds, tests, or maintains software."},
    {"key": "learning", "name": "Learning", "criterion": "The chat teaches a subject or practices a skill."},
]


def state_path():
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    if not root.is_absolute():
        raise ValueError("Set XDG_STATE_HOME to an absolute directory.")
    return root / SLUG


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def private(path, directory=False):
    if path.is_symlink() or (not path.is_dir() if directory else not path.is_file()):
        raise ValueError("Use a private organizer directory and regular files.")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError(f"Restrict access to {path.name} to the current user.")


def require_state(path):
    state = state_path()
    if Path(path).expanduser().absolute() != state or not state.is_dir():
        raise ValueError("Run sidebar_setup.py init and use its state directory.")
    private(state, directory=True)
    file = state / "settings.json"
    private(file)
    settings = load(file)
    if settings.get("product") != SLUG or settings.get("version") != 1 or settings.get("automaticArchiving") is not False:
        raise ValueError("The organizer settings are incompatible. Keep the existing data for review.")
    return settings


def check_db(path, name="memory.sqlite3"):
    state = state_path()
    if Path(path).expanduser().absolute() != state / name:
        raise ValueError("Use the database in the organizer state directory.")
    conf = require_state(state)
    for suffix in ("", "-journal", "-wal", "-shm"):
        item = state / (name + suffix)
        if item.exists() or item.is_symlink():
            private(item)
    return conf


@contextmanager
def settings_lock(state):
    lock = state / "settings.lock"
    if lock.is_symlink():
        raise ValueError("Use a regular settings lock.")
    with lock.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            if stream.seek(0, 2) == 0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def write_config(state, settings):
    scratch = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=state, encoding="utf-8", delete=False) as out:
            scratch = Path(out.name)
            json.dump(settings, out, indent=2, ensure_ascii=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(scratch, state / "settings.json")
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)


def plain(value, label, limit):
    if not isinstance(value, str) or not value.strip() or value != value.strip() or not value.isprintable() or len(value) > limit:
        raise ValueError(f"Supply a short, single-line {label}.")
    return value


def categories(document):
    rows = document.get("sections") if isinstance(document, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("Supply at least one category in a sections array.")
    seen_keys, seen_names = set(), set()
    for item in rows:
        if not isinstance(item, dict) or set(item) != {"key", "name", "criterion"}:
            raise ValueError("Each category needs key, name, and criterion.")
        key = plain(item["key"], "category key", 80)
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", key) or key in seen_keys:
            raise ValueError("Use unique lowercase category keys with letters, numbers, underscores, or hyphens.")
        name = plain(item["name"], "section name", 120).casefold()
        if name in seen_names:
            raise ValueError("Give each category a different section name.")
        plain(item["criterion"], "category criterion", 600)
        seen_keys.add(key)
        seen_names.add(name)
    return rows


def bind(settings, provided, snapshot):
    if not isinstance(provided, dict) or set(provided) != {"sections"}:
        raise ValueError("Supply a sections object that maps category keys to app section IDs.")
    bindings = provided["sections"]
    if not isinstance(bindings, dict) or not bindings:
        raise ValueError("Select at least one category and an existing section.")
    if not isinstance(snapshot, dict) or snapshot.get("historyComplete") is not True or snapshot.get("pages", 0) < 1:
        raise ValueError("Supply a fresh snapshot of the complete local history.")
    if not isinstance(snapshot.get("projects"), list) or not isinstance(snapshot.get("threads"), list):
        raise ValueError("Supply the local project and chat lists in the snapshot.")
    stamp = datetime.fromisoformat(snapshot["capturedAt"].replace("Z", "+00:00"))
    if stamp.tzinfo is None or not -60 <= (datetime.now(timezone.utc) - stamp).total_seconds() <= 900:
        raise ValueError("Use an app snapshot from the last fifteen minutes.")
    native = snapshot["sections"]
    if not isinstance(native, list) or not BUILTIN.issubset({s["sectionId"] for s in native}):
        raise ValueError("Include the built-in sidebar sections from the app.")
    choices = {s["key"]: s["name"] for s in settings["sections"]}
    seen = set()
    for key, section in bindings.items():
        plain(section, "section ID", 200)
        if key not in choices or section in BUILTIN or section in seen:
            raise ValueError("Bind each selected category to a different custom section.")
        matches = [s for s in native if s["sectionId"] == section]
        same_name = [s for s in native if s["sectionId"] not in BUILTIN and s.get("name") == choices[key]]
        if len(matches) != 1 or same_name != matches:
            raise ValueError("Use the exact ID and unique category name from the live section list.")
        seen.add(section)
    return bindings


def run(args):
    state = state_path()
    paths = {"skill": str(Path(__file__).resolve().parents[1]), "state": str(state),
             "settings": str(state / "settings.json"), "memory": str(state / "memory.sqlite3")}
    if args.command == "paths":
        return paths
    if args.command == "status":
        return require_state(state)
    if args.command == "init":
        who = plain(args.organizer_thread_id, "organizer chat ID", 160)
        rules = categories(load(args.categories)) if args.categories else DEFAULTS
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not state.is_dir():
        raise ValueError("Initialize the organizer first.")
    private(state, directory=True)
    with settings_lock(state):
        file = state / "settings.json"
        if args.command == "init" and not file.exists():
            if file.is_symlink() or any(p.name != "settings.lock" for p in state.iterdir()):
                raise ValueError("This state directory contains other files. Resolve the name conflict before setup.")
            settings = {"product": SLUG, "version": 1, "organizerThreadId": who, "sections": rules,
                        "bindings": {}, "automaticGrouping": False, "automaticArchiving": False}
        else:
            settings = require_state(state)
            if args.command == "init":
                if settings["organizerThreadId"] != who or (args.categories and settings["sections"] != rules):
                    raise ValueError("This organizer already has an owner and categories. Use its existing chat or update the categories.")
                return settings
            if args.command == "categories":
                settings.update(sections=categories(load(args.file)), bindings={}, automaticGrouping=False)
            elif args.command == "enable-grouping":
                settings.update(bindings=bind(settings, load(args.bindings), load(args.snapshot)), automaticGrouping=True)
            elif args.command == "disable-grouping":
                settings.update(bindings={}, automaticGrouping=False)
        write_config(state, settings)
        return settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("paths", help="Show the installed skill and private state paths.")
    commands.add_parser("status", help="Read the current policy and section bindings.")
    init = commands.add_parser("init", help="Start in preview mode. Repeat to read matching settings.")
    init.add_argument("--organizer-thread-id", required=True, help="Local Codex chat that runs the organizer.")
    init.add_argument("--categories", type=Path, help="JSON file with a sections array of key, name, and criterion.")
    rules = commands.add_parser("categories", help="Replace the category list and return to previews.")
    rules.add_argument("file", type=Path)
    enable = commands.add_parser("enable-grouping", help="Allow future moves to the specified live custom sections.")
    enable.add_argument("--bindings", required=True, type=Path, help="JSON file with a sections object mapping keys to app section IDs.")
    enable.add_argument("--snapshot", required=True, type=Path, help="Complete, fresh local Codex inventory.")
    commands.add_parser("disable-grouping", help="Clear standing section approvals and return to previews.")
    print(json.dumps(run(parser.parse_args()), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, KeyError, ValueError, TypeError) as error:
        sys.exit(f"Setup failed: {error}")
