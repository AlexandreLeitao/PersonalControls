import json
import unittest

from test_docker_cli import FakeRun

from personalcontrols.runner import CmdResult
from personalcontrols.screens import main_screen


def output(name, priority, **changes):
    return {"name": name, "connected": True, "enabled": True, "priority": priority, "id": 1, "modes": []} | changes


class MainScreenTest(unittest.TestCase):
    def read(self, reading):
        return main_screen(FakeRun(CmdResult(0, json.dumps(reading), "")))

    def test_the_first_priority_is_the_main_screen(self):
        self.assertEqual(self.read({"outputs": [output("DP-3", 2), output("DP-1", 1)], "screen": {}}), "DP-1")

    def test_kscreen_is_asked_with_a_short_timeout(self):
        fake = FakeRun(CmdResult(0, "{}", ""))
        main_screen(fake)
        self.assertEqual(fake.calls, [(["kscreen-doctor", "-j"], 2)])

    def test_a_screen_that_is_off_or_unplugged_does_not_count(self):
        for change in ({"connected": False}, {"enabled": False}):
            with self.subTest(change):
                self.assertEqual(self.read({"outputs": [output("DP-1", 1, **change)]}), "")
                self.assertEqual(self.read({"outputs": [output("DP-1", 1, **change), output("DP-3", 1)]}), "DP-3")

    def test_a_failed_command_gives_nothing(self):
        good = json.dumps({"outputs": [output("DP-1", 1)]})
        for result in (CmdResult(127, "", "kscreen-doctor: No such file or directory"), CmdResult(1, good, ""),
                       CmdResult(124, "", "kscreen-doctor timed out after 2 s")):
            with self.subTest(result):
                self.assertEqual(main_screen(FakeRun(result)), "")

    def test_damaged_json_gives_nothing(self):
        for text in ("", "No backend found", '{"outputs": [', "[" * 200_000):
            with self.subTest(text[:20]):
                self.assertEqual(main_screen(FakeRun(CmdResult(0, text, ""))), "")

    def test_odd_types_give_nothing(self):
        for reading in (None, 5, "outputs", [], {}, {"outputs": None}, {"outputs": 5}, {"outputs": {"name": "DP-1"}},
                        {"outputs": "DP-1"}, {"outputs": [None, 5, "DP-1", [], {}]},
                        {"outputs": [output(None, 1)]}, {"outputs": [output(["DP-1"], 1)]},
                        {"outputs": [output("DP-1", "1")]}, {"outputs": [output("DP-1", None)]},
                        {"outputs": [output("DP-1", True)]}, {"outputs": [output("DP-1", [1])]},
                        {"outputs": [output("DP-1", 1, connected="false")]},
                        {"outputs": [output("DP-1", 1, enabled=1)]}):
            with self.subTest(reading):
                self.assertEqual(self.read(reading), "")


if __name__ == "__main__":
    unittest.main()
