import json
from contextlib import closing
import sqlite3
import subprocess
import sys
import unittest


from fixtures import BIN as TOOLS, private_environment
FIRST = "2032-03-01T12:00:00Z"
LATER = "2032-03-02T12:00:00Z"
UPDATED = 1800000000


class InboxTest(unittest.TestCase):
    def setUp(self):
        _, _, self.state = private_environment(self)
        self.row = dict(source="codex", hostId="local", threadId="chat-1", title="Example chat",
                        updatedAt=UPDATED, latestTurnId="turn-1", revision=f"{UPDATED}:turn-1",
                        outcome="eligible", reason="The user received the requested script.",
                        candidateMemory="Example weights use grams.")
        self.chat = dict(source="codex", hostId="local", id="chat-1", title="Example chat", updatedAt=UPDATED,
                         status="notLoaded", projectId=None, customSectionId=None, protectedBy=[], pinned=False)

    def cli(self, name, *args, data=None, ok=True):
        result = subprocess.run([sys.executable, str(TOOLS / name), "--state-dir", str(self.state), *args],
            text=True, capture_output=True, input=json.dumps(data) if data is not None else None)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        return result.stderr

    def inbox(self,*args,**kwargs):
        return self.cli("sidebar_inbox.py",*args,**kwargs)

    def record(self,rows,date=FIRST):
        return self.cli("sidebar_queue.py","record","-",data={"snapshot":date,"rows":rows})

    def scan(self,rows,date=FIRST):
        return self.cli("sidebar_queue.py","scan","-",data={"capturedAt":date,"rows":rows})

    def test_select_search_dedup_and_dismiss(self):
        self.assertEqual(self.inbox("list"),[])
        self.assertFalse((self.state / "archive-reviews.sqlite3").exists())
        self.record([self.row])
        first = self.inbox("list")
        self.assertEqual(len(first),1)
        ref = first[0]["ref"]
        self.assertEqual(self.inbox("find","GRAMS"),first)
        self.assertEqual(self.inbox("show",ref)["candidateMemory"],self.row["candidateMemory"])
        self.record([self.row])
        self.assertEqual(self.inbox("list"),first)
        self.assertEqual(self.inbox("dismiss",ref),self.inbox("dismiss",ref))
        self.record([self.row],LATER)
        self.assertEqual(self.inbox("list"),[])
        self.inbox("show",ref,ok=False)
        self.assertFalse(self.scan([self.chat],LATER)["eligible"])

    def test_changed_chat_invalidates_reference_and_new_revision_has_new_ref(self):
        self.record([self.row])
        old = self.inbox("list")[0]["ref"]
        new_chat = dict(self.chat,updatedAt=UPDATED+1)
        self.scan([new_chat],LATER)
        self.inbox("show",old,ok=False)
        new_review = dict(self.row,updatedAt=UPDATED+1,latestTurnId="turn-2",revision=f"{UPDATED+1}:turn-2")
        self.record([new_review],LATER)
        current = self.inbox("list")
        self.assertEqual(len(current),1)
        self.assertNotEqual(current[0]["ref"],old)
        self.inbox("dismiss",old,ok=False)
        self.assertEqual(self.inbox("list"),current)

    def test_guarded_or_absent_and_rechecked_holds(self):
        for kind in ("pin", "missing", "hold"):
            with self.subTest(kind=kind):
                _, _, self.state = private_environment(self)
                self.record([self.row])
                ref = self.inbox("list")[0]["ref"]
                if kind == "hold":
                    self.record([dict(self.row,outcome="hold",candidateMemory=None)],LATER)
                else:
                    self.scan([dict(self.chat,pinned=True)] if kind=="pin" else [],LATER)
                self.assertEqual(self.inbox("list"),[])
                self.inbox("show",ref,ok=False)

    def test_new_review_supersedes_an_older_offer_before_first_scan(self):
        self.record([self.row])
        first = self.inbox("list")[0]["ref"]
        second = dict(self.row, updatedAt=UPDATED+1, latestTurnId="turn-2", revision=f"{UPDATED+1}:turn-2")
        self.record([second],LATER)
        offers = self.inbox("list")
        self.assertEqual(len(offers),1)
        self.assertNotEqual(offers[0]["ref"],first)
        self.inbox("show",first,ok=False)

    def test_private_db_and_holds_exclude_text(self):
        hold = dict(self.row,threadId="hidden",outcome="hold",candidateMemory="Hidden sentinel")
        self.record([self.row,hold])
        file = self.state / "archive-reviews.sqlite3"
        self.assertEqual(file.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.state.stat().st_mode & 0o777,0o700)
        with closing(sqlite3.connect(file)) as db, db:
            self.assertNotIn("Hidden sentinel","".join(db.iterdump()))
        file.chmod(0o644)
        self.inbox("list",ok=False)


if __name__ == "__main__":
    unittest.main()
