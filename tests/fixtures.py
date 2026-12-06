import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "codex-sidebar-organizer"
SKILL = PLUGIN / "skills" / "codex-sidebar-organizer"
BIN = SKILL / "bin"


def private_environment(test, initialize=True):
    directory = tempfile.TemporaryDirectory()
    test.addCleanup(directory.cleanup)
    home = Path(directory.name)
    codex = home / "codex"
    xdg = home / "state"
    variables = patch.dict(os.environ, {"HOME": str(home), "CODEX_HOME": str(codex), "XDG_STATE_HOME": str(xdg)})
    old_mask = os.umask(0o077)
    test.addCleanup(os.umask, old_mask)
    variables.start()
    test.addCleanup(variables.stop)
    codex.mkdir()
    if initialize:
        subprocess.run(
            [sys.executable, str(BIN / "sidebar_setup.py"), "init", "--organizer-thread-id", "organizer"],
            check=True, capture_output=True, text=True,
        )
    return home, codex, xdg / "codex-sidebar-organizer"
