"""Shared test scaffolding: headless Qt, isolated HOME and a small fake registry."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_HOME = tempfile.mkdtemp(prefix="lp-test-home-")
os.environ["HOME"] = _HOME                      # QSettings / Path.home() stay out of the real profile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication      # noqa: E402

APP = QApplication.instance() or QApplication([])

FAKE_APPS = [
    {"key": "echo", "name": "Echo", "glyph": "E", "desc": "sleeps", "kind": "app", "section": "Applications",
     "cmd": [sys.executable, "-c", "import time; print('hi', flush=True); time.sleep(30)"]},
    {"key": "bare", "name": "Bare", "glyph": "B", "desc": "bare exe name", "kind": "app", "section": "Tools",
     "cmd": ["definitely-not-installed-xyz"]},
    {"key": "daemon", "name": "Daemon", "glyph": "D", "desc": "d", "kind": "service", "section": "Core Runtime",
     "cmd": [sys.executable, "-c", "pass"]},
    {"key": "loadmodel", "name": "Model", "glyph": "L", "desc": "m", "kind": "daemonload", "section": "Core Runtime"},
]


def make_window(apps=None, **settings):
    from rama_launchpad_core.core.settings import Settings
    from rama_launchpad_core.ui.window import Launchpad
    tmp = Path(tempfile.mkdtemp(prefix="lp-test-"))
    st = Settings(tmp / "settings.json")
    for k, v in settings.items():
        st.set(k, v)
    win = Launchpad(settings=st, apps=apps if apps is not None else [dict(a) for a in FAKE_APPS], root=tmp,
                    overlay_path=tmp / "apps.json", log_dir=tmp / "logs")
    return win, tmp


def pump(seconds=0.3):
    import time
    end = time.time() + seconds
    while time.time() < end:
        APP.processEvents(); time.sleep(0.01)
