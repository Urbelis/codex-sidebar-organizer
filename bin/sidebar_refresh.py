#!/usr/bin/env python3
"""Build a grouping plan and archive review inventory from a fresh local Codex listing."""

import argparse
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import sqlite3
import sys
import tomllib

from sidebar_memory import placement_history
from sidebar_setup import check_db, require_state, state_path
from sidebar_queue import seconds


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def protected_ids(settings, policy):
    ids = {policy["organizerThreadId"]}
    for path in (settings / "automations").glob("*/automation.toml"):
        with path.open("rb") as stream:
            target = tomllib.load(stream).get("target_thread_id")
        if target:
            ids.add(target)
    return ids


def saved_assignments(settings):
    database = settings / ".codex-global-state.sqlite"
    keys = ("thread-project-assignments", "thread-project-membership-host-ids")
    if database.exists():
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            data = {k: json.loads(v) for k, v in db.execute(
                "SELECT key,value FROM settings WHERE scope='global' AND key IN (?,?)", keys)}
    else:
        legacy = settings / ".codex-global-state.json"
        data = load(legacy) if legacy.exists() else {}
    assignments = data.get(keys[0], {})
    hosts = data.get(keys[1], {})
    if not isinstance(assignments, dict) or not isinstance(hosts, dict):
        raise ValueError("The saved project assignment format changed. Review the current app before grouping.")
    return {chat for chat, entry in assignments.items()
            if entry and hosts.get(chat, "local") == "local"}


def correction_ids(state):
    # The public skill reads only corrections made in its own state directory.
    path = state / "corrections.json"
    if not path.exists():
        return set()
    if path.is_symlink():
        raise ValueError("Use a regular file for organizer corrections.")
    ids = load(path).get("protectedThreadIds")
    if not isinstance(ids, list) or not all(isinstance(item, str) and item for item in ids):
        raise ValueError("Supply protectedThreadIds as an array of chat IDs.")
    return set(ids)


def classify(db, decisions, rules, live):
    rows = []
    for row in decisions:
        key = row["id"], seconds(row["updatedAt"])
        if key not in live:
            continue
        action = row["action"]
        if action == "keep":
            continue
        dest = row.get("targetSectionKey")
        if action not in ("section", "review", "loose") or ((action == "section") != (dest is not None)):
            raise ValueError("A classification must give one placement for a loose chat.")
        if dest is not None and dest not in rules:
            raise ValueError("The destination falls outside the approved section list.")
        rows.append((*key, action, dest))
    with db:
        db.executemany("INSERT OR REPLACE INTO choices VALUES (?, ?, ?, ?)", rows)


def build(state, snapshot, decisions, settings):
    if snapshot.get("pages", 0) < 1 or snapshot.get("historyComplete") is not True:
        raise ValueError("Supply the full local history and confirm the last page had no next cursor.")
    if not isinstance(snapshot.get("projects"), list):
        raise ValueError("Supply the live project list with the history snapshot.")
    project_paths = {Path(p["path"]).resolve() for p in snapshot["projects"]
                     if p.get("projectKind") == "local" and p.get("path")}
    sections = {s["sectionId"]: s for s in snapshot["sections"]}
    if not {"chats", "pinned", "threads"}.issubset(sections):
        raise ValueError("The sidebar listing is incomplete.")
    threads = snapshot["threads"]
    ids = {t["id"] for t in threads}
    if not threads or len(ids) != len(threads) or any(t["kind"] != "codex" or t["hostId"] != "local" for t in threads):
        raise ValueError("Supply one row per local Codex chat.")
    policy = require_state(state)
    rules = {s["key"]: s for s in policy["sections"]}
    protected = protected_ids(settings, policy)
    assigned = saved_assignments(settings)
    corrections = correction_ids(state)
    mapping = policy["bindings"]
    pins = set(sections["pinned"]["itemKeys"])
    custom = {}
    for sid, section in sections.items():
        if sid in ("chats", "pinned", "threads"):
            continue
        for key in section["itemKeys"]:
            if key in custom:
                raise ValueError("A sidebar item appears in two custom sections. Refresh the listing.")
            custom[key] = sid
    revisions = {(t["id"], seconds(t["updatedAt"])) for t in threads}
    ledger_path = state / "memory.sqlite3"
    check_db(ledger_path)
    check_db(state / "choices.sqlite3", "choices.sqlite3")
    ledger = closing(sqlite3.connect(ledger_path.as_uri() + "?mode=ro", uri=True)) if ledger_path.exists() else nullcontext(None)
    rows = []
    with ledger as history, closing(sqlite3.connect(state / "choices.sqlite3", timeout=30)) as cache:
        if history is not None:
            history.row_factory = sqlite3.Row
        cache.execute("CREATE TABLE IF NOT EXISTS choices (id TEXT, updated REAL, action TEXT, dest TEXT, PRIMARY KEY (id, updated))")
        cache.execute("CREATE TABLE IF NOT EXISTS catalog (criteria TEXT PRIMARY KEY)")
        catalog = json.dumps(rules, sort_keys=True, ensure_ascii=False)
        with cache:
            if not cache.execute("SELECT 1 FROM catalog WHERE criteria=?", (catalog,)).fetchone():
                cache.execute("DELETE FROM choices")
                cache.execute("DELETE FROM catalog")
                cache.execute("INSERT INTO catalog VALUES (?)", (catalog,))
        classify(cache, decisions, rules, revisions)
        for t in threads:
            chat = t["id"]
            key = "codex:thread:local:" + chat
            section = custom.get(key)
            pinned = key in pins
            project = t["projectId"]
            cwd = Path(t["cwd"]).resolve() if t.get("cwd") else None
            updated = seconds(t["updatedAt"])
            guards = []
            if chat in protected:
                guards.append("automation")
            if chat in corrections:
                guards.append("saved correction")
            if project is not None:
                guards.append("project")
            elif chat in assigned:
                guards.append("saved project assignment")
            elif cwd is None or any(cwd == p or p in cwd.parents for p in project_paths):
                guards.append("workspace association needs review")
            if pinned:
                guards.append("pin")
            if t["status"] not in ("idle", "notLoaded"):
                guards.append("running or unknown")
            if section:
                guards.append("custom section")
            facts = placement_history(history, {"source": "codex", "host": "local", "thread_id": chat,
                "section_id": section, "project_id": project, "pinned": pinned, "archived": False})
            choice = cache.execute("SELECT action, dest FROM choices WHERE id=? AND updated=?", (chat, updated)).fetchone()
            action, dest = choice or ("classify", None)
            target_id = None
            if guards or facts["hold"] or facts["pending_id"]:
                action, dest = "keep", None
            elif action == "section":
                target_id = mapping.get(dest)
                target_matches = (target_id in sections and target_id not in ("chats", "pinned", "threads")
                                  and sections[target_id]["name"] == rules[dest]["name"])
                if not target_matches or policy["automaticGrouping"] is not True:
                    action, target_id = "review", None
            rows.append({"source": "codex", "hostId": "local", "id": chat, "updatedAt": updated,
                "title": t["title"], "status": t["status"], "projectId": project, "pinned": pinned,
                "customSectionId": section, "protectedBy": guards, "sectionOwned": facts["section_owned"],
                "pendingAction": facts["pending_id"], "ledgerHold": facts["hold"], "action": action,
                "targetSectionKey": dest, "targetSectionId": target_id})
    return {"capturedAt": snapshot["capturedAt"], "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", default=state_path(), type=Path)
    parser.add_argument("snapshot", type=Path, help="Local Codex history with threads, sections, pages, and capturedAt.")
    parser.add_argument("--decisions", type=Path, help="Manifest of reviewed current rows with id, updatedAt, action, and targetSectionKey.")
    args = parser.parse_args()
    settings = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    state = args.state_dir.expanduser().absolute()
    require_state(state)
    decisions = load(args.decisions)["rows"] if args.decisions else []
    print(json.dumps(build(state, load(args.snapshot), decisions, settings), ensure_ascii=False))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (ValueError, KeyError, OSError, sqlite3.Error) as error:
        sys.exit(f"Could not build the sidebar inventory: {error}")
