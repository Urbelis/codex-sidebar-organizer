#!/usr/bin/env python3
"""Preserve a short chat note and record sidebar changes in a local SQLite file."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

from sidebar_setup import check_db, state_path

LEASE_SECONDS = 600
SNAPSHOT = {"source", "host", "thread_id", "revision", "section_id", "project_id", "pinned", "archived"}
SECRET = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----|\bBearer\s+[A-Za-z0-9._~+/=-]{12,}|"
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{20,})\b",
    re.IGNORECASE,
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, host TEXT NOT NULL, thread TEXT NOT NULL,
    payload TEXT NOT NULL, checksum TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','done','conflict')),
    lease_until INTEGER NOT NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_per_chat
    ON actions (source, host, thread) WHERE state = 'pending';
"""
EXAMPLE = """A prepare record has this shape:
{"action":"archive","title":"Release notes","note":"Published the approved release notes.",
 "before":{"source":"codex","host":"local","thread_id":"chat-17","revision":"turn-9",
 "section_id":null,"project_id":null,"pinned":false,"archived":false}}

For group, use "action":"group" and add "destination":"<custom section ID>".
Use null for an ungrouped chat or a chat without a project.
Use the same content revision before and after each action. A latest turn and
item ID from a completed chat can identify that revision. Include an edit
marker or content digest when a source can change that item in place.
Use the same database on each run. Keep it on a local disk.
Pass only a short, safe note and title. Omit sensitive details and transcripts.

Save with prepare. Only dispatch=true grants a ten-minute lease for one app
call. Refresh the chat before that call and use its absolute target state.
After the app call, pass the fresh snapshot to observe. After an interruption,
list pending actions and pass their current app snapshots to observe. If the
old state still matches after the lease expires, observe grants another lease.
Inspect takes a fresh snapshot and returns that chat's history. A matching
completed group action identifies a section the organizer assigned. A manual
section, a restored archive, or a move away from an assigned section prevents
a new automatic change. Show gives the original placement for undo and a
checksum for memory exports.
"""


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


def read_input():
    raw = sys.stdin.buffer.read(16385)
    if len(raw) > 16384:
        raise ValueError("The record exceeds 16 KiB. Supply one short JSON record.")
    return json.loads(raw)


def field_text(value, key, limit=512, optional=False):
    if optional and value is None:
        return
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Supply a nonempty {key} of at most {limit} characters.")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"Use one line of plain text for {key}.")


def snapshot(data):
    if not isinstance(data, dict) or set(data) != SNAPSHOT:
        raise ValueError("Supply the eight snapshot fields shown in --help.")
    if data["source"] != "codex":
        raise ValueError("This ledger supports Codex chats.")
    for key in ("host", "thread_id", "revision", "section_id", "project_id"):
        field_text(data[key], key, optional=key in ("section_id", "project_id"))
    for key in ("pinned", "archived"):
        if type(data[key]) is not bool:
            raise ValueError(f"Supply a JSON boolean for {key}.")
    return data


def prepare_input(data):
    allowed = {"before", "action", "destination", "note", "title"}
    if not isinstance(data, dict) or set(data) - allowed:
        raise ValueError("Supply only the prepare fields shown in --help.")
    before = snapshot(data.get("before"))
    if before["pinned"] or before["archived"]:
        raise ValueError("Choose an unpinned, active chat.")
    action = data.get("action")
    if action not in ("archive", "group"):
        raise ValueError("Choose archive or group.")
    dest = data.get("destination")
    if action == "group":
        field_text(dest, "destination")
        if dest in ("chats", "threads", "pinned", before["section_id"]):
            raise ValueError("Choose a different custom section.")
    elif dest is not None:
        raise ValueError("Omit the destination for archive.")
    title = data.get("title")
    note = data.get("note")
    field_text(title, "title", limit=400)
    field_text(note, "note", limit=1200, optional=action == "group")
    if SECRET.search(title) or (note and SECRET.search(note)):
        raise ValueError("The title or note resembles a credential. Remove it before saving.")
    return {"before": before, "action": action, "destination": dest, "title": title, "note": note}


def unpack(row):
    record = json.loads(row["payload"])
    if digest(record) != row["checksum"]:
        raise ValueError("The saved record failed its checksum. Inspect a backup before using it.")
    return record


def get_row(db, action_id):
    row = db.execute("SELECT * FROM actions WHERE id = ?", (action_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown action ID. Use recall or pending to find its ID.")
    return row


def detail(row):
    record = unpack(row)
    before = record["before"]
    return {
        "id": row["id"], "state": row["state"], **record, "checksum": row["checksum"],
        "undo": {key: before[key] for key in ("source", "host", "thread_id", "archived", "section_id", "project_id", "pinned")},
    }


def receipt(db, action_id, reserved_until):
    row = get_row(db, action_id)
    unpack(row)
    return {
        "id": action_id, "state": row["state"], "checksum": row["checksum"],
        "dispatch": bool(reserved_until and row["state"] == "pending"
                         and row["lease_until"] == reserved_until and reserved_until > time.time()),
        "lease_until_unix": row["lease_until"] if row["state"] == "pending" else None,
    }


def placement_history(db, live):
    history = []
    if db is not None:
        key = (live["source"], live["host"], live["thread_id"])
        rows = db.execute(
            "SELECT * FROM actions WHERE source=? AND host=? AND thread=? ORDER BY rowid DESC", key
        )
        history = [detail(row) for row in rows]
    completed = [item for item in history if item["state"] == "done"]
    last_group = next((item for item in completed if item["action"] == "group"), None)
    owned = bool(last_group and last_group["destination"] == live["section_id"]
                 and last_group["before"]["project_id"] == live["project_id"])
    if live["pinned"]:
        hold = "pinned"
    elif live["archived"]:
        hold = "archived"
    elif any(item["action"] == "archive" for item in completed):
        hold = "restored_after_archive"
    elif last_group and not owned:
        hold = "moved_after_group"
    elif live["section_id"] is not None and not owned:
        hold = "manual_section"
    else:
        hold = None
    pending = next((item["id"] for item in history if item["state"] == "pending"), None)
    return {"section_owned": owned, "hold": hold, "pending_id": pending, "history": history}


def prepare(db, data):
    record = data
    before = record["before"]
    identity = (before["source"], before["host"], before["thread_id"])
    action_id = digest([*identity, before["revision"], record["action"], record["destination"]])
    reserved_until = None
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM actions WHERE id = ?", (action_id,)).fetchone()
        if row:
            if unpack(row) != record:
                raise ValueError(f"Action {action_id} already has a different record. Read it with show.")
        else:
            info = placement_history(db, before)
            if info["pending_id"]:
                raise ValueError(f"Action {info['pending_id']} is still pending for this chat. Run observe first.")
            if info["hold"]:
                raise ValueError(f"Keep the current placement. The chat has a hold ({info['hold']}).")
            now = int(time.time())
            db.execute(
                "INSERT INTO actions VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
                (action_id, *identity, encode(record), digest(record), now + LEASE_SECONDS, now, now),
            )
            reserved_until = now + LEASE_SECONDS
    # Return permission only after a committed read verifies the saved record.
    return receipt(db, action_id, reserved_until)


def observe(db, action_id, data, permit_retry=True):
    live = data
    reserved_until = None
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = get_row(db, action_id)
        record = unpack(row)
        before = record["before"]
        if any(before[key] != live[key] for key in ("source", "host", "thread_id")):
            raise ValueError("This snapshot belongs to another chat or host.")
        if row["state"] == "pending":
            now = int(time.time())
            target = dict(before)
            if record["action"] == "archive":
                target["archived"] = True
                # Archived lists can omit the chat's old section.
                if live["section_id"] is None:
                    target["section_id"] = None
            else:
                target["section_id"] = record["destination"]
            if live == target:
                state = "done"
            elif live == before:
                state = "pending"
                if permit_retry and row["lease_until"] <= now:
                    reserved_until = now + LEASE_SECONDS
            else:
                state = "conflict"
            expiry = reserved_until or row["lease_until"]
            db.execute(
                "UPDATE actions SET state=?, lease_until=?, updated=? WHERE id=?",
                (state, expiry, now, action_id),
            )
    return receipt(db, action_id, reserved_until)


def parser():
    cli = argparse.ArgumentParser(description=__doc__, epilog=EXAMPLE,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("--db", type=Path, default=state_path() / "memory.sqlite3", help="Private organizer memory database.")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="Save a note and original placement. Read JSON from stdin.")
    commands.add_parser("inspect", help="Read placement history for a fresh chat snapshot from stdin.")
    obs = commands.add_parser("observe", help="Record a fresh app snapshot. Read JSON from stdin.")
    obs.add_argument("id", help="Action ID from prepare.")
    show = commands.add_parser("show", help="Read the note, source, and original placement.")
    show.add_argument("id")
    commands.add_parser("pending", help="List actions that need an app readback.")
    recall = commands.add_parser("recall", help="Find notes by text, title, thread ID, or action ID.")
    recall.add_argument("query", help="Literal search text. An empty string lists all records.")
    return cli


def run(args):
    path = args.db.expanduser().absolute()
    check_db(path)
    mutating = args.command in ("prepare", "observe")
    if args.command == "prepare":
        data = prepare_input(read_input())
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    elif args.command in ("observe", "inspect"):
        data = snapshot(read_input())
    if args.command == "inspect" and not path.exists():
        return placement_history(None, data)
    if not path.exists() and args.command in ("recall", "pending"):
        return []
    mode = "rwc" if args.command == "prepare" else "rw" if mutating else "ro"
    uri = path.as_uri() + "?mode=" + mode
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
        db.row_factory = sqlite3.Row
        if mutating:
            db.execute("PRAGMA synchronous=FULL")
        if args.command == "prepare":
            db.executescript(SCHEMA)
            return prepare(db, data)
        if args.command == "inspect":
            return placement_history(db, data)
        if args.command == "observe":
            return observe(db, args.id, data)
        if args.command == "show":
            return detail(get_row(db, args.id))
        if args.command == "pending":
            rows = db.execute("SELECT * FROM actions WHERE state='pending' ORDER BY created, id")
            return [detail(row) for row in rows]
        query = args.query.casefold()
        matches = []
        for row in db.execute("SELECT * FROM actions ORDER BY created DESC, id"):
            record = detail(row)
            values = [record["title"], record["note"] or "", record["before"]["thread_id"], record["id"]]
            if any(query in value.casefold() for value in values):
                matches.append(record)
        return matches


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(json.dumps(run(parser().parse_args()), ensure_ascii=False))
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
