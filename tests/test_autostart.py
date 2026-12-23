import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
from personalcontrols.runner import CmdResult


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

    def test_a_failed_write_leaves_no_file_that_counts_as_on(self):
        def full_disk(path, text, encoding):
            path.touch()
            raise OSError(28, "No space left on device")

        p = self.dir / "personalcontrols.desktop"
        with patch.object(Path, "write_text", full_disk), self.assertRaises(OSError):
            set_enabled(True, "/usr/bin/python3", self.dir, p)
        self.assertFalse(is_enabled(p))
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_a_failed_write_keeps_the_entry_that_was_there(self):
        p = self.dir / "personalcontrols.desktop"
        p.write_text("the old entry")
        with (patch("personalcontrols.autostart.os.replace", side_effect=PermissionError(13, "Permission denied")),
              self.assertRaises(PermissionError)):
            set_enabled(True, "/usr/bin/python3", self.dir, p)
        self.assertEqual(p.read_text(), "the old entry")
        self.assertEqual(list(self.dir.iterdir()), [p])

    def install(self, run):
        install_menu_entry("/usr/bin/python3", self.dir, run, self.dir / "a/pc.desktop", self.dir / "i/pc.svg")

    def test_install_menu_entry_writes_entry_and_icon(self):
        self.install(lambda cmd, timeout: CmdResult(0, "", ""))
        self.assertIn("Name=PersonalControls", (self.dir / "a/pc.desktop").read_text())
        self.assertIn("<svg", (self.dir / "i/pc.svg").read_text())

    def test_install_tells_plasma_about_the_icon_once_it_is_there(self):
        for result in (CmdResult(0, "", ""), CmdResult(127, "", "dbus-send: No such file or directory")):
            with self.subTest(result):
                calls = []

                def run(cmd, timeout):
                    calls.append((cmd, timeout, (self.dir / "i/pc.svg").exists()))
                    return result

                self.install(run)                              # a failure does not matter
                self.assertEqual(calls, [(["dbus-send", "--session", "--type=signal", "/KIconLoader",
                                           "org.kde.KIconLoader.iconChanged", "int32:0"], 5, True)])
                (self.dir / "i/pc.svg").unlink()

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
