import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from xml.etree import ElementTree

from fixtures import PLUGIN, ROOT, SKILL, private_environment


class PluginTests(unittest.TestCase):
    def test_marketplace_and_portable_manifest_refer_to_included_files(self):
        market = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text())
        plugin = json.loads((PLUGIN / "plugin.json").read_text())
        entry, = market["plugins"]
        self.assertEqual(entry["source"]["source"], "local")
        self.assertEqual((ROOT / entry["source"]["path"]).resolve(), PLUGIN)
        self.assertEqual(entry["name"], plugin["name"])
        self.assertEqual(plugin["$schema"], "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json")
        self.assertEqual((PLUGIN / "LICENSE").read_bytes(), (ROOT / "LICENSE").read_bytes())
        ext = plugin["extensions"]["com.openai"]
        self.assertIs(ext["requires_local_executor"], True)
        self.assertEqual(PLUGIN / ext["onboardingSkill"], SKILL / "SKILL.md")
        listing = ext["interface"]
        for field in ("displayName", "shortDescription"):
            self.assertTrue(0 < len(listing[field]) <= 30)
        for field in ("logo", "composerIcon"):
            asset = (PLUGIN / listing[field]).resolve()
            self.assertTrue(asset.is_relative_to(PLUGIN))
            icon = ElementTree.parse(asset).getroot()
            self.assertEqual(icon.get("height"), icon.get("width"))
            self.assertGreaterEqual(int(icon.get("width")), 48)

    @unittest.skipUnless(shutil.which("codex"), "Codex CLI is needed for the marketplace integration test.")
    def test_marketplace_install_and_manual_install_share_a_profile(self):
        home, codex, state = private_environment(self, initialize=False)

        def run(*cmd):
            output = subprocess.run(cmd, cwd=home, capture_output=True, text=True, timeout=60)
            self.assertEqual(output.returncode, 0, output.stderr)
            return output.stdout

        run("codex", "plugin", "marketplace", "add", str(ROOT), "--json")
        selector = "codex-sidebar-organizer@urbelis-plugins"
        before = json.loads(run("codex", "plugin", "list", "--marketplace", "urbelis-plugins", "--available", "--json"))
        self.assertIn(selector, [entry["pluginId"] for entry in before["available"]])
        installed = json.loads(run("codex", "plugin", "add", selector, "--json"))
        self.assertEqual(installed["pluginId"], selector)
        cache = Path(installed["installedPath"])
        self.assertTrue(cache.resolve().is_relative_to(codex.resolve()))
        cached_skill = cache / SKILL.relative_to(PLUGIN)
        self.assertEqual((cached_skill / "SKILL.md").read_bytes(), (SKILL / "SKILL.md").read_bytes())
        self.assertFalse(state.exists())

        setup = cached_skill / "bin/sidebar_setup.py"
        config = json.loads(run(sys.executable, "-B", str(setup), "init", "--organizer-thread-id", "example"))
        self.assertFalse(config["automaticGrouping"])
        self.assertFalse(config["automaticArchiving"])
        run(sys.executable, "-B", str(ROOT / "install.py"))
        manual = codex / "skills/codex-sidebar-organizer/bin/sidebar_setup.py"
        self.assertEqual(json.loads(run(sys.executable, "-B", str(manual), "status")), config)
