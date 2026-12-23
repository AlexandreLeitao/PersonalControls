"""The files that a package installs next to the app."""

import unittest
from pathlib import Path

from personalcontrols.autostart import ICON_SVG, desktop_entry

PACKAGING = Path(__file__).resolve().parent.parent / "packaging"


class PackagingTest(unittest.TestCase):
    def test_the_launcher_entry_is_the_one_of_the_app_with_the_installed_command(self):
        expected = desktop_entry("python3", Path("/folder")).replace(
            "Exec=python3 -m personalcontrols\nPath=/folder\n", "Exec=personalcontrols\n")
        self.assertIn("Exec=personalcontrols\n", expected)
        self.assertEqual((PACKAGING / "personalcontrols.desktop").read_text(encoding="utf-8"), expected)

    def test_the_icon_is_the_one_of_the_app(self):
        self.assertEqual((PACKAGING / "personalcontrols.svg").read_text(encoding="utf-8"), ICON_SVG)


if __name__ == "__main__":
    unittest.main()
