from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
import subprocess
import sys
import unittest

from fixtures import BIN, ROOT, private_environment


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.home, self.codex, self.state = private_environment(self, initialize=False)

    def command(self, script, *args, data=None, ok=True):
        call = subprocess.run(
            [sys.executable, str(script), *args], input=json.dumps(data) if data is not None else None,
            text=True, capture_output=True,
        )
        if ok:
            self.assertEqual(call.returncode, 0, call.stderr)
        else:
            self.assertNotEqual(call.returncode, 0)
        return call.stdout

    def setup_cli(self, *args, ok=True):
        output = self.command(BIN / "sidebar_setup.py", *args, ok=ok)
        return json.loads(output) if ok else None

    def save(self, name, data):
        path = self.home / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def enable(self, section_id="sample-section", title="Writing", ok=True):
        sections = [{"sectionId": k, "name": k, "itemKeys": []} for k in ("chats", "pinned", "threads")]
        sections.append({"sectionId": "sample-section", "name": title, "itemKeys": []})
        snapshot = {"capturedAt": datetime.now(timezone.utc).isoformat(), "pages": 1, "historyComplete": True,
                    "sections": sections, "projects": [{"projectKind": "local", "path": str(self.home / "demo")}],
                    "threads": [{"kind": "codex", "hostId": "local", "id": "organizer"}]}
        return self.setup_cli("enable-grouping", "--bindings", self.save("binding.json", {"sections": {"writing": section_id}}),
                              "--snapshot", self.save("snapshot.json", snapshot), ok=ok)

    def test_install_reinstall_and_local_edit(self):
        other = self.codex / "skills" / "existing-skill"
        other.mkdir(parents=True)
        marker = other / "SKILL.md"
        marker.write_text("A different skill.")
        files = self.codex / "skills" / "codex-sidebar-organizer"
        self.command(ROOT / "install.py")
        self.assertTrue((files / "SKILL.md").is_file())
        self.assertFalse(self.state.exists())
        self.assertEqual(marker.read_text(), "A different skill.")
        receipt = json.loads((files / ".organizer-install.json").read_text())
        installed = sorted(p.relative_to(files).as_posix() for p in files.rglob("*") if p.is_file())
        self.assertEqual(installed, sorted([*receipt["files"], ".organizer-install.json"]))
        self.assertIn("already installed", self.command(ROOT / "install.py"))
        helper = files / "bin" / "sidebar_setup.py"
        self.command(helper, "init", "--organizer-thread-id", "organizer")
        before = (self.state / "settings.json").read_bytes()
        (files / "SKILL.md").write_text("Local edit.")
        self.command(ROOT / "install.py", ok=False)
        self.assertEqual((files / "SKILL.md").read_text(), "Local edit.")
        self.assertEqual((self.state / "settings.json").read_bytes(), before)

    def test_repeat_initialization_and_policy_changes(self):
        self.setup_cli("paths")
        self.assertFalse(self.state.exists())
        config = self.setup_cli("init", "--organizer-thread-id", "organizer")
        self.assertFalse(config["automaticGrouping"])
        self.assertFalse(config["automaticArchiving"])
        self.assertEqual(config["bindings"], {})
        self.assertEqual(self.setup_cli("init", "--organizer-thread-id", "organizer"), config)
        self.setup_cli("init", "--organizer-thread-id", "other", ok=False)
        self.assertEqual(self.setup_cli("status"), config)
        self.enable("pinned", ok=False)
        self.enable(title="Wrong section", ok=False)
        enabled = self.enable()
        self.assertTrue(enabled["automaticGrouping"])
        self.assertEqual(enabled["bindings"], {"writing": "sample-section"})
        categories = self.save("categories.json", {"sections": [{"name": "Art", "key": "art", "criterion": "Art lessons."}]})
        revised = self.setup_cli("categories", categories)
        self.assertFalse(revised["automaticGrouping"])
        self.assertFalse(revised["automaticArchiving"])
        self.assertEqual(revised["bindings"], {})

    def test_revocation_disallows_retry_and_new_writes(self):
        self.setup_cli("init", "--organizer-thread-id", "organizer")
        driver = BIN / "scheduled_ledger.py"
        snapshot = {"source": "codex", "host": "local", "thread_id": "example", "revision": "turn-1",
                    "section_id": None, "project_id": None, "pinned": False, "archived": False}
        record = {"action": "group", "destination": "sample-section", "before": snapshot, "title": "Sample"}
        self.command(driver, "prepare", data=record, ok=False)
        self.enable()
        self.command(driver, "prepare", data=dict(record, destination="unbound"), ok=False)
        grant = json.loads(self.command(driver, "prepare", data=record))
        self.assertTrue(grant["dispatch"])
        self.setup_cli("disable-grouping")
        with closing(sqlite3.connect(self.state / "memory.sqlite3")) as db, db:
            db.execute("UPDATE actions SET lease_until=0")
        self.assertFalse(json.loads(self.command(driver, "observe", grant["id"], data=snapshot))["dispatch"])
        done = json.loads(self.command(driver, "observe", grant["id"], data=dict(snapshot, section_id="sample-section")))
        self.assertEqual(done["state"], "done")

    def test_installer_preserves_unmanaged_directory(self):
        root = self.codex / "skills" / "codex-sidebar-organizer"
        root.mkdir(parents=True)
        (root / "SKILL.md").write_text("Unmanaged local skill.")
        self.command(ROOT / "install.py", ok=False)
        self.assertEqual((root / "SKILL.md").read_text(), "Unmanaged local skill.")
        self.assertFalse((root / ".organizer-install.json").exists())
