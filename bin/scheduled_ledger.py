#!/usr/bin/env python3
"""Track an approved automatic section move in the organizer ledger."""

from contextlib import closing
import json
import os
import sqlite3
import sys

import sidebar_memory as ledger
from sidebar_setup import check_db, settings_lock


def allowed(settings, record):
    return (settings["automaticGrouping"] is True and record["action"] == "group"
            and record["destination"] in settings["bindings"].values()
            and record["before"]["project_id"] is None
            and record["before"]["thread_id"] != settings["organizerThreadId"])


def run(args):
    check_db(args.db)
    if args.command not in ("prepare", "observe"):
        result = ledger.run(args)
        if args.command == "pending":
            return [r for r in result if r["action"] == "group"]
        return result

    # Serialize grants against policy changes. Readback can still confirm a move
    # after someone disables grouping. Expired leases require a current approval.
    with settings_lock(args.db.parent):
        settings = check_db(args.db)
        if args.command == "prepare":
            data = ledger.prepare_input(ledger.read_input())
            if not allowed(settings, data):
                raise ValueError("Enable grouping and choose an approved section for a loose chat.")
            uri = args.db.absolute().as_uri() + "?mode=rwc"
            with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA synchronous=FULL")
                db.executescript(ledger.SCHEMA)
                return ledger.prepare(db, data)
        data = ledger.snapshot(ledger.read_input())
        uri = args.db.absolute().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            record = ledger.detail(ledger.get_row(db, args.id))
            if record["action"] != "group":
                raise ValueError("Archive actions require a separate user instruction.")
            return ledger.observe(db, args.id, data, permit_retry=allowed(settings, record))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(json.dumps(run(ledger.parser().parse_args()), ensure_ascii=False))
    except (ValueError, sqlite3.Error, OSError) as exc:
        sys.exit(str(exc))
