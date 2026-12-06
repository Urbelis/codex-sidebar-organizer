import json
import subprocess
import sys
import unittest

from fixtures import BIN, private_environment

sys.path.insert(0, str(BIN))
import sidebar_refresh


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.root, self.settings, self.state = private_environment(self)
        file = self.state / "settings.json"
        config = json.loads(file.read_text())
        config.update(automaticGrouping=True, sections=[{"key": "art", "name": "Art", "criterion": "Art lessons."}],
                      bindings={"art": "drawing"})
        file.write_text(json.dumps(config))
        self.sections = [{"sectionId":k,"name":n,"itemKeys":v} for k,n,v in [
            ("pinned","Pinned",["codex:thread:local:pin"]),
            ("chats","Chats",[]), ("threads","Projects",[]),
            ("drawing","Art",["codex:thread:local:manual"])]]
        self.threads = [{"id":k,"kind":"codex","hostId":"local","updatedAt":1000,
                         "title":k,"cwd":str(self.root / "loose"),"projectId":None,"status":"notLoaded"}
                        for k in ["loose","manual","pin","project","organizer","active","automation","corrected"]]
        self.threads[3]["projectId"] = "proj"
        self.threads[5]["status"] = "active"
        target = self.settings / "automations" / "test" / "automation.toml"
        target.parent.mkdir(parents=True)
        target.write_text('target_thread_id = "automation"\n')
        (self.state / "corrections.json").write_text('{"protectedThreadIds":["corrected"]}')
        self.snapshot = {"historyComplete":True,"capturedAt":"2032-03-01T09:00:00Z","pages":1,
                         "threads":self.threads,"sections":self.sections,"projects":[]}
        self.decisions = [{"id":t["id"],"updatedAt":1000,"action":"section","targetSectionKey":"art"} for t in self.threads]

    def rows(self, decisions=()):
        return {r["id"]:r for r in sidebar_refresh.build(self.state,self.snapshot,decisions,self.settings)["rows"]}

    def test_scoped_grouping_and_changed_chat(self):
        rows = self.rows(self.decisions)
        self.assertEqual(["loose"], [r["id"] for r in rows.values() if r["action"] == "section"])
        self.assertEqual("drawing", rows["loose"]["targetSectionId"])
        self.assertEqual("manual_section", rows["manual"]["ledgerHold"])
        self.assertEqual("section", self.rows()["loose"]["action"])
        self.threads[0]["updatedAt"] = 1001
        self.assertEqual("classify", self.rows()["loose"]["action"])

    def test_derived_project_membership(self):
        self.snapshot["projects"] = [{"projectKind":"local","path":str(self.root / "loose")}]
        row = self.rows(self.decisions)["loose"]
        self.assertEqual("keep", row["action"])
        self.assertIn("workspace association needs review", row["protectedBy"])

    def test_saved_local_project_outside_working_folder(self):
        import sqlite3
        from contextlib import closing
        path = self.settings / ".codex-global-state.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE settings (scope TEXT, key TEXT, value TEXT)")
            db.execute("INSERT INTO settings VALUES ('global','thread-project-assignments',?)",
                       (json.dumps({"loose": {"projectKind":"local","projectId":"existing"}}),))
        row = self.rows(self.decisions)["loose"]
        self.assertIn("saved project assignment", row["protectedBy"])
        self.assertEqual("keep", row["action"])

    def test_removed_or_renamed_section(self):
        self.sections[-1]["name"] = "Other"
        self.assertEqual("review", self.rows(self.decisions)["loose"]["action"])
        self.sections.pop()
        self.assertEqual("review", self.rows()["loose"]["action"])

    def test_unknown_rule_or_partial_listing(self):
        self.decisions[0]["targetSectionKey"] = "new-rule"
        with self.assertRaises(ValueError):
            self.rows(self.decisions)
        self.snapshot.pop("historyComplete")
        with self.assertRaises(ValueError):
            self.rows()

    def test_scheduled_driver_refuses_archive_and_archive_retries(self):
        base = BIN
        db = self.state / "memory.sqlite3"
        source = {"source":"codex","host":"local","thread_id":"a","revision":"turn",
                  "pinned":False,"archived":False,"section_id":None,"project_id":None}
        def call(script, args, data=None):
            return subprocess.run([sys.executable,str(script),"--db",str(db), *args],
                input=json.dumps(data),text=True,capture_output=True)
        driver = base / "scheduled_ledger.py"
        ledger = base / "sidebar_memory.py"
        request = {"before":source,"action":"archive","title":"Fixture","note":"Saved example."}
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"PYTHONPATH":str(ledger.parent)}):
            self.assertNotEqual(0,call(driver,["prepare"],request).returncode)
            self.assertFalse(db.exists())
            record = json.loads(call(ledger,["prepare"],request).stdout)
            self.assertTrue(record["dispatch"])
            self.assertEqual([],json.loads(call(driver,["pending"]).stdout))
            self.assertNotEqual(0,call(driver,["observe",record["id"]],source).returncode)
