#!/usr/bin/env python3
"""Find and dismiss saved Codex archive proposals. Read the current chat before acting on a proposal."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

from sidebar_setup import check_db, require_state, state_path


def proposal(row):
    """Build a reference for the exact text that the user can select."""
    data = {
        "source": "codex",
        "hostId": "local",
        "threadId": row["thread_id"],
        "updatedAt": row["updated_at"],
        "latestTurnId": row["turn_id"],
        "revision": row["revision"],
        "title": row["title"],
        "reason": row["reason"],
        "candidateMemory": row["candidate_memory"],
    }
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"ref": "arc-" + hashlib.sha256(encoded).hexdigest()[:24], **data}


def current(db, include_dismissed=False):
    # The queue owns eligibility, reviewed content, and freshness.
    query = """
        SELECT * FROM reviews
        WHERE outcome = 'eligible' AND in_current = 1
          AND revision IS NOT NULL AND title IS NOT NULL AND reason IS NOT NULL
          AND candidate_memory IS NOT NULL
    """
    if not include_dismissed:
        query += " AND dismissed = 0"
    query += " ORDER BY updated_at, thread_id"
    return [proposal(row) for row in db.execute(query)]


def select(proposals, ref):
    matches = [item for item in proposals if item["ref"] == ref]
    if len(matches) != 1:
        raise ValueError("This reference has no current proposal. Use list to find current references.")
    return matches[0]


def run(args):
    require_state(args.state_dir)
    path = args.state_dir / "archive-reviews.sqlite3"
    check_db(path, path.name)
    if not path.exists():
        if args.command in {"list", "find"}:
            return []
        raise ValueError("The inbox is empty. Record an eligible review first.")
    mode = "rw" if args.command == "dismiss" else "ro"
    uri = path.resolve().as_uri() + "?mode=" + mode
    with closing(sqlite3.connect(uri, uri=True, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        if args.command == "dismiss":
            with db:
                db.execute("BEGIN IMMEDIATE")
                item = select(current(db, include_dismissed=True), args.ref)
                db.execute("""UPDATE reviews SET dismissed=1
                    WHERE thread_id=? AND updated_at=? AND revision=? AND in_current=1""",
                    (item["threadId"], item["updatedAt"], item["revision"]))
            return {"ref": item["ref"], "dismissed": True}
        proposals = current(db)
        if args.command == "show":
            return select(proposals, args.ref)
        if args.command == "find":
            term = args.text.casefold().strip()
            if not term:
                raise ValueError("Supply search text for the proposal.")
            proposals = [p for p in proposals if any(term in p[key].casefold() for key in
                         ("ref", "threadId", "title", "reason", "candidateMemory"))]
        return [{k:p[k] for k in ("ref", "source", "hostId", "threadId", "revision", "updatedAt", "title")}
                for p in proposals]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", default=state_path(), type=Path, help="Directory used by sidebar_queue.py.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List current archive suggestions and their references.")
    find = commands.add_parser("find", help="Search by title, chat ID, reference, reason, or proposed note.")
    find.add_argument("text")
    show = commands.add_parser("show", help="Show the evidence and note for one current reference.")
    show.add_argument("ref")
    dismiss = commands.add_parser("dismiss", help="Dismiss this revision of a proposal.")
    dismiss.add_argument("ref")
    os.umask(0o077)
    print(json.dumps(run(parser.parse_args()), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, ValueError) as error:
        sys.exit(f"Archive inbox failed: {error}")
