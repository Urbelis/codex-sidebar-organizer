import concurrent.futures
import json
from contextlib import closing
import sqlite3
import stat
import subprocess
import sys
import unittest

from fixtures import BIN, private_environment

SCRIPT = BIN / "sidebar_memory.py"


class LedgerTest(unittest.TestCase):
    def setUp(self):
        _, _, state = private_environment(self)
        self.db = state / "memory.sqlite3"
        self.live = {"source":"codex","host":"local","thread_id":"same-name","revision":"turn-17",
                     "section_id":None,"project_id":"project","pinned":False,"archived":False}
        self.record = {"action":"archive","title":"Release","note":"Use the approved Café date.","before":self.live}

    def call(self, cmd, *args, data=None, fail=False):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--db", str(self.db), cmd, *args],
            input=json.dumps(data, ensure_ascii=False) if data is not None else None,
            capture_output=True, text=True,
        )
        if fail:
            self.assertNotEqual(result.returncode, 0)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_archive_memory_persists_and_undo_survives(self):
        self.assertEqual(self.call("pending"), [])
        self.assertFalse(self.db.exists())
        grouping = {"action":"group", "title":"Release","destination":"work","before":self.live}
        ownership = self.call("prepare", data=grouping)
        self.live["section_id"] = "work"
        self.call("observe", ownership["id"], data=self.live)
        req = self.record
        first = self.call("prepare", data=req)
        self.assertTrue(first["dispatch"])
        self.assertEqual(stat.S_IMODE(self.db.stat().st_mode), 0o600)
        self.assertEqual([x["id"] for x in self.call("pending")], [first["id"]])
        self.assertFalse(self.call("prepare", data=req)["dispatch"])
        self.assertFalse(self.call("observe", first["id"], data=self.live)["dispatch"])
        achieved = {**self.live, "archived":True, "section_id":None}
        self.assertEqual(self.call("observe", first["id"], data=achieved)["state"], "done")
        self.assertEqual(self.call("pending"), [])
        entries = self.call("recall", "CAFÉ")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["note"], req["note"])
        self.assertEqual(entries[0]["checksum"], first["checksum"])
        self.assertEqual(self.call("show", first["id"])["undo"]["section_id"], "work")
        self.assertFalse(self.call("prepare", data=req)["dispatch"])

    def test_concurrent_start_and_expired_retry_grant_one_lease(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            receipts = list(pool.map(lambda _: self.call("prepare", data=self.record), range(12)))
        self.assertEqual(sum(r["dispatch"] for r in receipts), 1)
        self.assertEqual(len(set(r["id"] for r in receipts)), 1)
        aid = receipts[0]["id"]
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE actions SET lease_until=0")
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            retries = list(pool.map(lambda _: self.call("observe", aid, data=self.live), range(12)))
        self.assertEqual(sum(r["dispatch"] for r in retries), 1)
        self.assertEqual(len(self.call("pending")), 1)

    def test_separate_hosts_and_revision_conflicts(self):
        old = self.call("prepare", data=self.record)["id"]
        other = {**self.live, "host":"remote-2"}
        new = self.call("prepare", data={**self.record, "before":other})["id"]
        self.assertNotEqual(old, new)
        self.call("observe", old, data=other, fail=True)
        changed = {**self.live, "revision":"turn-18"}
        self.assertIn("still pending", self.call("prepare", data={**self.record, "before":changed}, fail=True))
        result = self.call("observe", old, data=changed)
        self.assertEqual(result["state"], "conflict")
        self.assertFalse(result["dispatch"])
        self.assertTrue(self.call("prepare", data={**self.record,"before":changed})["dispatch"])

    def test_group_and_manual_change(self):
        group = {"action":"group","title":"Release","destination":"custom-42","before":self.live}
        aid = self.call("prepare", data=group)["id"]
        self.assertEqual(self.call("observe", aid, data={**self.live,"section_id":"custom-42"})["state"], "done")
        group["destination"] = "custom-43"
        group["before"] = {**self.live,"revision":"turn-18","section_id":"custom-42"}
        later = self.call("prepare", data=group)["id"]
        self.assertEqual(self.call("observe", later, data={**group["before"],"pinned":True})["state"], "conflict")
        self.assertEqual(self.call("pending"), [])

    def test_manual_placement_and_undo_survive_new_turns(self):
        manual = {**self.live, "section_id":"managed-by-user"}
        self.assertEqual(self.call("inspect", data=manual)["hold"], "manual_section")
        self.assertFalse(self.db.exists())
        self.assertIn("manual_section", self.call("prepare", data={**self.record, "before":manual}, fail=True))
        group = {"action":"group","title":"Release","destination":"custom-42","before":self.live}
        aid = self.call("prepare", data=group)["id"]
        owned = {**self.live, "section_id":"custom-42"}
        self.call("observe", aid, data=owned)
        owned["revision"] = "turn-18"
        self.assertTrue(self.call("inspect", data=owned)["section_owned"])
        loose = {**owned, "section_id":None}
        self.assertEqual(self.call("inspect", data=loose)["hold"], "moved_after_group")
        self.assertIn("moved_after_group", self.call("prepare", data={**group,"before":loose}, fail=True))
        archive = self.call("prepare", data={**self.record,"before":owned})
        self.call("observe", archive["id"], data={**owned,"archived":True})
        restored = {**owned,"revision":"turn-19"}
        self.assertEqual(self.call("inspect", data=restored)["hold"], "restored_after_archive")
        self.assertIn("restored_after_archive", self.call("prepare", data={**self.record,"before":restored}, fail=True))
        other = self.call("inspect", data={**loose,"host":"another-host"})
        self.assertEqual(other["history"], [])
        self.assertIsNone(other["hold"])

    def test_invalid_payloads_do_not_write(self):
        cases = [
            {**self.record,"note":""},
            {**self.record,"note":"A first line\nA transcript"},
            {**self.record,"note":"Private token: ghp_" + "Z"*28},
            {**self.record,"note":"A"*1201},
            {**self.record,"before":{**self.live,"pinned":True}},
            {**self.record,"before":{**self.live,"revision":""}},
            {**self.record,"before":{**self.live,"archived":True}},
            {**self.record,"action":"delete"},
        ]
        for data in cases:
            self.call("prepare", data=data, fail=True)
        self.assertFalse(self.db.exists())

    def test_mismatched_retry_and_damaged_note_block_dispatch(self):
        aid = self.call("prepare", data=self.record)["id"]
        self.assertIn("different record", self.call("prepare", data={**self.record, "note":"Different"}, fail=True))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE actions SET checksum='damaged', lease_until=0")
        self.assertIn("checksum", self.call("observe", aid, data=self.live, fail=True))


if __name__ == "__main__":
    unittest.main()
