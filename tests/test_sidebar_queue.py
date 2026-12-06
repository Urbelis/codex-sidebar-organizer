import json
from contextlib import closing
import sqlite3
import subprocess
import sys
import unittest


from fixtures import BIN, private_environment

SCRIPT = BIN / "sidebar_queue.py"
DATE = "2032-03-01T08:00:00Z"
LATER = "2032-03-02T08:00:00Z"
OLD = 1700000000


def chat(number, **patch):
    row = dict(source="codex", hostId="local", id=f"chat-{number:02}", title=f"Chat {number}",
               updatedAt=OLD + number, projectId=None, customSectionId=None, pinned=False,
               protectedBy=[], status="notLoaded")
    return dict(row, **patch)


def result(row, outcome, turn=None):
    return dict(source="codex", hostId="local", threadId=row["id"], updatedAt=row["updatedAt"],
                title=row["title"], outcome=outcome, latestTurnId=turn, reason="Review finished.",
                candidateMemory="The sample uses whole numbers." if outcome == "eligible" else "DISCARD_SENTINEL",
                transcript="PRIVATE_TRANSCRIPT_SENTINEL")


class ArchiveQueueTests(unittest.TestCase):
    def setUp(self):
        _, _, self.state = private_environment(self)

    def invoke(self, command, rows, date=DATE, extra=(), ok=True):
        data = {"capturedAt" if command == "scan" else "snapshot": date, "rows": rows}
        call = subprocess.run([sys.executable, str(SCRIPT), "--state-dir", str(self.state),
                               command, "-", *extra], text=True, capture_output=True, input=json.dumps(data))
        if not ok:
            self.assertNotEqual(call.returncode, 0)
            return
        self.assertEqual(call.returncode, 0, call.stderr)
        return json.loads(call.stdout)

    def test_scope_and_explicit_owned_placement(self):
        protected = [{"pinned": True}, {"projectId": "p"}, {"source": "chatgpt"}, {"hostId": "remote"},
                     {"status": "active"}, {"status": "unknown"}, {"protectedBy": ["automation"]},
                     {"protectedBy": ["organizer"]}, {"customSectionId": "x"},
                     {"ledgerHold": "restored_after_archive"}, {"pendingAction": "pending"},
                     {"protectedBy": ["custom section", "pin"], "customSectionId": "x", "sectionOwned": True},
                     {"updatedAt": 1961668800}, {"protectedBy": None}]
        rows = [chat(i, **p) for i, p in enumerate(protected)] + [
            chat(20), chat(21, customSectionId="x", protectedBy=["custom section"], sectionOwned=True)]
        snapshot = self.invoke("scan", rows)
        self.assertEqual([r["id"] for r in snapshot["toReview"]], ["chat-20", "chat-21"])
        self.assertEqual(snapshot["candidateCount"], 2)

    def test_batch_cap_retry_order_and_later_pass(self):
        rows = [chat(i) for i in range(13)]
        first = self.invoke("scan", list(reversed(rows)))
        self.assertEqual(first["toReview"][-1]["id"], "chat-09")
        self.invoke("record", [result(r, "unverified") for r in rows[:10]])
        same = self.invoke("scan", rows)
        self.assertEqual(same["waitingRetry"], 10)
        self.assertEqual([r["id"] for r in same["toReview"]], ["chat-10", "chat-11", "chat-12"])
        next_pass = self.invoke("scan", rows, LATER)
        self.assertEqual([r["id"] for r in next_pass["toReview"][:4]], ["chat-10", "chat-11", "chat-12", "chat-00"])
        self.invoke("record", [result(r, "hold") for r in rows[10:]] +
                    [result(r, "unverified") for r in rows[:7]], LATER)
        tomorrow = self.invoke("scan", rows, "2032-03-03T08:00:00Z")
        self.assertEqual([r["id"] for r in tomorrow["toReview"][:3]], ["chat-07", "chat-08", "chat-09"])

    def test_retention_revision_recheck_and_private_state(self):
        rows = [chat(1), chat(2)]
        done = [result(rows[0], "eligible", "turn-1"), result(rows[1], "hold")]
        self.invoke("record", done)
        self.invoke("record", [result(rows[0], "unverified"), result(rows[1], "eligible", "turn-2")])
        rows[0]["updatedAt"] *= 1000
        scan = self.invoke("scan", rows)
        self.assertEqual(scan["held"], 1)
        self.assertEqual(scan["eligible"][0]["latestTurnId"], "turn-1")
        self.assertFalse(scan["toReview"])
        db_path = self.state / "archive-reviews.sqlite3"
        self.assertEqual(db_path.stat().st_mode & 0o777, 0o600)
        with closing(sqlite3.connect(db_path)) as db, db:
            dump = "\n".join(db.iterdump())
            self.assertNotIn("DISCARD_SENTINEL", dump)
            self.assertNotIn("PRIVATE_TRANSCRIPT_SENTINEL", dump)
            self.assertIn("The sample uses whole numbers.", dump)
        rows[1]["updatedAt"] += 1
        rows[0]["pinned"] = True
        changed = self.invoke("scan", rows)
        self.assertEqual([r["id"] for r in changed["toReview"]], ["chat-02"])
        self.assertFalse(changed["eligible"])

    def test_inbox_dismissal_and_stale_scan(self):
        rows = [chat(1)]
        review = result(rows[0], "eligible", "turn-1")
        self.invoke("record", [review])
        self.invoke("scan", rows)
        path = self.state / "archive-reviews.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE reviews SET dismissed=1")
        self.invoke("record", [review])
        self.assertFalse(self.invoke("scan", rows)["eligible"])
        rows[0]["latestTurnId"] = "turn-2"
        self.assertEqual(len(self.invoke("scan", rows, LATER)["toReview"]), 1)
        with closing(sqlite3.connect(path)) as db, db:
            self.assertEqual(db.execute("SELECT in_current FROM reviews").fetchone()[0], 0)
        review["latestTurnId"] = "turn-2"
        self.invoke("record", [review], LATER)
        self.assertEqual(len(self.invoke("scan", rows, LATER)["eligible"]), 1)
        self.invoke("scan", [], date="2032-03-03T08:00:00Z")
        self.invoke("scan", rows, LATER, ok=False)
        self.invoke("record", [review], LATER)
        with closing(sqlite3.connect(path)) as db, db:
            self.assertEqual(db.execute("SELECT in_current FROM reviews").fetchone()[0], 0)

    def test_invalid_batch_cannot_persist_part_of_a_review(self):
        rows = [chat(1), chat(2)]
        self.invoke("record", [result(rows[0], "hold"), result(rows[1], "eligible")], ok=False)
        scan = self.invoke("scan", rows)
        self.assertEqual(len(scan["toReview"]), 2)
        self.invoke("scan", rows, extra=("--limit", "11"), ok=False)
        secret = result(rows[1], "eligible", "turn-1")
        secret["reason"] = "Bearer " + ("T" * 24)
        self.invoke("record", [secret], ok=False)

    def test_new_review_replaces_older_inbox_content_before_full_scan(self):
        row = chat(3)
        first = result(row, "eligible", "turn-1")
        self.invoke("record", [first])
        row["updatedAt"] += 1
        newer = result(row, "eligible", "turn-2")
        self.invoke("record", [newer], LATER)
        self.invoke("record", [first])
        path = self.state / "archive-reviews.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            current = db.execute("SELECT turn_id FROM reviews WHERE in_current=1").fetchall()
            self.assertEqual(current, [("turn-2",)])
        self.assertFalse(self.invoke("scan", [chat(3)])["eligible"])
        self.invoke("scan", [row], LATER)
        self.invoke("record", [result(row, "unverified")], "2032-03-03T08:00:00Z")
        with closing(sqlite3.connect(path)) as db, db:
            current = db.execute("SELECT outcome, candidate_memory FROM reviews WHERE in_current=1").fetchall()
            self.assertEqual(current, [("unverified", None)])


if __name__ == "__main__":
    unittest.main()
