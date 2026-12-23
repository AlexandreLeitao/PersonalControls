import tempfile
import unittest
from pathlib import Path

from personalcontrols.autostart import (
    AUTOSTART_PATH,
    ICON_PATH,
    MENU_PATH,
    WORKDIR,
    desktop_entry,
    install_menu_entry,
    is_enabled,
    set_enabled,
)


class AutostartTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_desktop_entry(self):
        text = desktop_entry("/usr/bin/python3", Path("/home/u/dev/PersonalControls"))
        self.assertIn("Exec=/usr/bin/python3 -m personalcontrols\n", text)
        self.assertIn("Path=/home/u/dev/PersonalControls\n", text)
        self.assertTrue(text.startswith("[Desktop Entry]\n"))

    def test_desktop_entry_in_full(self):
        self.assertEqual(desktop_entry("/usr/bin/python3", Path("/home/u/dev/PersonalControls")), (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=PersonalControls\n"
            "Comment=Docker and Ollama status and control\n"
            "Exec=/usr/bin/python3 -m personalcontrols\n"
            "Path=/home/u/dev/PersonalControls\n"
            "Icon=personalcontrols\n"
            "Terminal=false\n"
            "Categories=Utility;System;\n"
        ))

    def test_autostart_toggle(self):
        p = self.dir / "autostart" / "personalcontrols.desktop"
        self.assertFalse(is_enabled(p))
        set_enabled(True, "/usr/bin/python3", self.dir, p); self.assertTrue(is_enabled(p))
        set_enabled(False, "/usr/bin/python3", self.dir, p); self.assertFalse(is_enabled(p))
        set_enabled(False, "/usr/bin/python3", self.dir, p)          # already off: no error

    def test_autostart_file_is_the_desktop_entry(self):
        p = self.dir / "personalcontrols.desktop"
        p.write_text("an entry from before the folder moved, with more text than the new one\n" * 20)
        set_enabled(True, "/usr/bin/python3", self.dir, p)
        self.assertEqual(p.read_text(encoding="utf-8"), desktop_entry("/usr/bin/python3", self.dir))

    def test_install_menu_entry_writes_entry_and_icon(self):
        install_menu_entry("/usr/bin/python3", self.dir, self.dir / "a/pc.desktop", self.dir / "i/pc.svg")
        self.assertIn("Name=PersonalControls", (self.dir / "a/pc.desktop").read_text())
        self.assertIn("<svg", (self.dir / "i/pc.svg").read_text())

    def test_paths(self):
        home = Path.home()
        self.assertEqual(AUTOSTART_PATH, home / ".config/autostart/personalcontrols.desktop")
        self.assertEqual(MENU_PATH, home / ".local/share/applications/personalcontrols.desktop")
        self.assertEqual(ICON_PATH, home / ".local/share/icons/hicolor/scalable/apps/personalcontrols.svg")

    def test_the_working_folder_contains_the_package(self):
        self.assertTrue(WORKDIR.is_absolute())
        self.assertTrue((WORKDIR / "personalcontrols" / "__main__.py").is_file())


if __name__ == "__main__":
    unittest.main()
