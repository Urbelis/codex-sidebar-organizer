#!/usr/bin/env python3
"""Select local Codex chats for archive review. This tool cannot change chats."""

import argparse
import json
import math
import os
import re
from contextlib import closing
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from sidebar_setup import check_db, require_state, state_path


SECRET = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----|\bBearer\s+[A-Za-z0-9._~+/=-]{12,}|"
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{20,})\b",
    re.IGNORECASE,
)


def load_batch(path):
    if path == "-":
        batch = json.load(sys.stdin)
    else:
        batch = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(batch, dict) or not isinstance(batch.get("rows"), list):
        raise ValueError("The input must contain a rows array.")
    stamp = batch.get("capturedAt") or batch.get("snapshot")
    if not isinstance(stamp, str):
        raise ValueError("Supply capturedAt or snapshot as an ISO date with a time zone.")
    when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise ValueError("The snapshot date needs a time zone.")
    return batch["rows"], when.timestamp()


def seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("Supply a positive updatedAt in Unix seconds or milliseconds.")
    return value / 1000 if value > 10**11 else value


def identifier(row):
    thread_id = row.get("threadId") or row.get("id")
    if not isinstance(thread_id, str) or not thread_id.strip() or len(thread_id) > 160:
        raise ValueError("Supply a valid threadId or id.")
    if row.get("threadId") and row.get("id") and row["threadId"] != row["id"]:
        raise ValueError("The id and threadId fields disagree.")
    return thread_id


def can_review(row):
    if row.get("source") != "codex" or row.get("hostId") != "local":
        return False
    if row.get("status") not in ("idle", "notLoaded") or row.get("pinned") is not False:
        return False
    if "projectId" not in row or row["projectId"] is not None:
        return False
    if "customSectionId" not in row or row.get("ledgerHold") or row.get("pendingAction"):
        return False
    owned = bool(row["customSectionId"]) and row.get("sectionOwned") is True
    guards = row.get("protectedBy")
    return (row["customSectionId"] is None or owned) and isinstance(guards, list) and all(
        owned and guard == "custom section" for guard in guards
    )


def short_text(row, key, limit):
    value = row.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError(f"Supply a short, single-line {key} of at most {limit} characters.")
    if SECRET.search(value):
        raise ValueError(f"Remove sensitive credentials from {key}.")
    return value


def refresh_visibility(db):
    db.execute("""UPDATE reviews SET in_current =
        NOT EXISTS (SELECT 1 FROM reviews AS newer WHERE newer.thread_id = reviews.thread_id
                    AND newer.updated_at > reviews.updated_at) AND
        (NOT EXISTS (SELECT 1 FROM scan_time) OR EXISTS (
            SELECT 1 FROM live WHERE live.thread_id = reviews.thread_id AND
            live.updated_at = reviews.updated_at AND
            (live.turn_id IS NULL OR live.turn_id = reviews.turn_id)))""")


def scan(db, rows, captured_at, days, limit):
    if days < 0 or not 1 <= limit <= 10:
        raise ValueError("Use a nonnegative age and a limit from 1 to 10.")
    history = {(item["thread_id"], item["updated_at"]): item for item in db.execute("SELECT * FROM reviews")}
    newest = {}
    for thread_id, stamp in history:
        newest[thread_id] = max(stamp, newest.get(thread_id, 0))
    cutoff = captured_at - days * 86400
    latest = db.execute("SELECT captured_at FROM scan_time").fetchone()
    if latest and captured_at < latest[0]:
        raise ValueError("This inventory is older than the last complete scan.")
    seen = {}
    fresh, retry, eligible = [], [], []
    held = waiting = 0
    for row in rows:
        if not can_review(row):
            continue
        stamp = seconds(row["updatedAt"])
        if stamp > cutoff:
            continue
        thread_id = identifier(row)
        if stamp < newest.get(thread_id, 0):
            continue
        if thread_id in seen:
            raise ValueError("The manifest contains multiple rows for one local chat.")
        live_turn = row.get("latestTurnId")
        seen[thread_id] = (stamp, live_turn)
        entry = {"source": "codex", "hostId": "local", "id": thread_id, "title": row["title"], "updatedAt": stamp}
        prior = history.get((thread_id, stamp))
        if prior is None or (live_turn and prior["turn_id"] != live_turn):
            fresh.append(entry)
        elif prior["dismissed"]:
            held += 1
        elif prior["outcome"] == "eligible" and not prior["candidate_memory"]:
            fresh.append(entry)
        elif prior["outcome"] == "eligible":
            eligible.append(dict(entry, latestTurnId=prior["turn_id"], revision=prior["revision"],
                                 reason=prior["reason"], candidateMemory=prior["candidate_memory"]))
        elif prior["outcome"] == "hold":
            held += 1
        elif prior["reviewed_at"] < captured_at:
            retry.append((prior["reviewed_at"], stamp, thread_id, entry))
        else:
            waiting += 1
    db.execute("DELETE FROM live")
    db.executemany("INSERT INTO live VALUES (?, ?, ?)", [(key, *value) for key, value in seen.items()])
    db.execute("DELETE FROM scan_time")
    db.execute("INSERT INTO scan_time VALUES (?)", (captured_at,))
    refresh_visibility(db)

    def oldest(entry):
        return entry["updatedAt"], entry["id"]
    fresh.sort(key=oldest)
    eligible.sort(key=oldest)
    to_review = (fresh + [entry for _, _, _, entry in sorted(retry)])[:limit]
    return {"toReview": to_review, "eligible": eligible, "held": held, "waitingRetry": waiting,
            "candidateCount": len(seen)}


def record(db, rows, captured_at):
    values = []
    for row in rows:
        if row.get("source") != "codex" or row.get("hostId") != "local":
            raise ValueError("A review must identify its local Codex chat.")
        stamp = seconds(row["updatedAt"])
        if stamp > captured_at:
            raise ValueError("The chat update is newer than the review snapshot.")
        outcome = row["outcome"]
        if outcome not in ("eligible", "hold", "unverified"):
            raise ValueError("Use eligible, hold, or unverified as the outcome.")
        turn = row.get("latestTurnId")
        if turn is not None and (not isinstance(turn, str) or not turn.strip() or len(turn) > 160):
            raise ValueError("Supply a valid latestTurnId.")
        title = reason = memory = revision = None
        if outcome == "eligible":
            if not turn:
                raise ValueError("An eligible review needs the latest turn ID from the app.")
            title = short_text(row, "title", 512)
            reason = short_text(row, "reason", 600)
            memory = short_text(row, "candidateMemory", 1000)
        if turn:
            stamp_text = str(int(stamp)) if int(stamp) == stamp else str(stamp)
            revision = f"{stamp_text}:{turn}"
            if row.get("revision") is not None and row["revision"] != revision:
                raise ValueError("The revision disagrees with updatedAt and latestTurnId.")
        values.append((identifier(row), stamp, outcome, turn, captured_at, title, reason, memory, revision))
    db.executemany("""
        INSERT INTO reviews (thread_id, updated_at, outcome, turn_id, reviewed_at, title, reason,
            candidate_memory, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(thread_id, updated_at) DO UPDATE SET
            outcome=excluded.outcome, turn_id=excluded.turn_id, reviewed_at=excluded.reviewed_at,
            title=excluded.title, reason=excluded.reason, candidate_memory=excluded.candidate_memory,
            revision=excluded.revision, dismissed=CASE WHEN reviews.revision = excluded.revision
                THEN reviews.dismissed ELSE 0 END
        WHERE excluded.reviewed_at >= reviews.reviewed_at AND (
            (reviews.outcome != 'hold' AND
             (reviews.outcome = 'unverified' OR excluded.outcome IN ('hold', 'eligible')
              OR excluded.reviewed_at > reviews.reviewed_at)) OR
            (excluded.reviewed_at > reviews.reviewed_at AND reviews.turn_id IS NOT NULL AND
             excluded.turn_id IS NOT NULL AND reviews.turn_id != excluded.turn_id))
        """, values)
    refresh_visibility(db)
    return {"processed": len(values)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", default=state_path(), type=Path, help="Local directory for the private review index.")
    commands = parser.add_subparsers(dest="command", required=True)
    lookup = commands.add_parser("scan", help="List up to ten chats for review and all prior eligible matches.",
        description="Read a complete, fresh inventory. Snapshot omission removes old proposals from the inbox. "
        "Supply sectionOwned=true only after the ledger confirms "
        "this chat's placement. Set ledgerHold or pendingAction for any unresolved ledger restriction. "
        "A changed update time requires a fresh review. Recheck the latest turn before archival.")
    lookup.add_argument("input", help="Inventory JSON with capturedAt and rows. Use - for stdin.")
    lookup.add_argument("--days", type=int, default=30, help="Minimum age in days (default 30).")
    lookup.add_argument("--limit", type=int, default=10, help="Maximum chats for review, from 1 to 10.")
    save = commands.add_parser("record", help="Save the outcomes of a batch of reviews.",
        description="Read JSON with snapshot or capturedAt and rows. Each row needs source, hostId, "
        "id or threadId, updatedAt, and outcome (eligible, hold, or unverified). Eligible rows also "
        "need latestTurnId, title, reason, and candidateMemory. Supply a short, sanitized memory and reason. "
        "Exclude message transcripts, secrets, and sensitive personal details.")
    save.add_argument("input", help="Review JSON with a snapshot date and rows. Use - for stdin.")
    args = parser.parse_args()
    os.umask(0o077)
    rows, captured_at = load_batch(args.input)
    require_state(args.state_dir)
    path = args.state_dir / "archive-reviews.sqlite3"
    check_db(path, path.name)
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        path.chmod(0o600)
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS reviews (
            thread_id TEXT NOT NULL, updated_at REAL NOT NULL, outcome TEXT NOT NULL,
            turn_id TEXT, reviewed_at REAL NOT NULL, PRIMARY KEY(thread_id, updated_at))""")
        added = {"title": "TEXT", "reason": "TEXT", "candidate_memory": "TEXT", "revision": "TEXT",
                 "dismissed": "INTEGER NOT NULL DEFAULT 0", "in_current": "INTEGER NOT NULL DEFAULT 0"}
        existing = {r["name"] for r in db.execute("PRAGMA table_info(reviews)")}
        for column, definition in added.items():
            if column not in existing:
                db.execute(f"ALTER TABLE reviews ADD COLUMN {column} {definition}")
        db.execute("CREATE TABLE IF NOT EXISTS live (thread_id TEXT PRIMARY KEY, updated_at REAL, turn_id TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS scan_time (captured_at REAL NOT NULL)")
        if args.command == "scan":
            result = scan(db, rows, captured_at, args.days, args.limit)
        else:
            result = record(db, rows, captured_at)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as error:
        sys.exit(f"Archive review failed: {error}")
