import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QML_DISABLE_DISK_CACHE", "1")  # it would write to ~/.cache

import contextlib
import io
import json
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QSystemTrayIcon
from test_app_smoke import ROOT
from test_backend import Held, sync
from test_window import WindowTestCase, setUpModule  # noqa: F401 (unittest calls setUpModule)

from personalcontrols.autostart import WORKDIR, desktop_entry, is_enabled, set_enabled
from personalcontrols.icons import tray_icon
from personalcontrols.tray import Tray, acquire_single_instance

# Tries to become the first copy under each name, at moments that all processes share.
START_TOGETHER = """
import json, sys, time
from PyQt6.QtCore import QCoreApplication
from personalcontrols.tray import acquire_single_instance
app = QCoreApplication([])
print("ready", flush=True)
start = float(sys.stdin.readline())
servers = []
for n, name in enumerate(sys.argv[1:]):
    while time.time() < start + n * 0.02:
        pass
    servers.append(acquire_single_instance(name, lambda: None))
print(json.dumps([server is not None for server in servers]), flush=True)
sys.stdin.readline()
"""


class SingleInstanceTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.name = str(self.dir / "socket")                       # a full path is used as it is

    def pump(self):
        QApplication.processEvents()

    def test_second_instance_asks_the_first_to_show(self):
        shown = []
        first = acquire_single_instance("personalcontrols-test", lambda: shown.append(1))
        self.assertIsNotNone(first)
        self.assertIsNone(acquire_single_instance("personalcontrols-test", lambda: None))
        self.pump()
        self.assertEqual(shown, [1])

    def test_stale_socket_is_taken_over(self):
        first = acquire_single_instance("personalcontrols-stale", lambda: None)
        first.close()                                              # leaves no listener
        self.assertIsNotNone(acquire_single_instance("personalcontrols-stale", lambda: None))

    def test_the_socket_of_a_crashed_copy_is_taken_over(self):
        with socket.socket(socket.AF_UNIX) as crashed:
            crashed.bind(self.name)
        self.assertTrue(Path(self.name).is_socket())
        shown = []
        first = acquire_single_instance(self.name, lambda: shown.append(1))
        self.assertIsNotNone(first)
        self.assertIsNone(acquire_single_instance(self.name, lambda: None))
        self.pump()
        self.assertEqual(shown, [1])

    def test_every_later_start_asks_again(self):
        shown = []
        first = acquire_single_instance(self.name, lambda: shown.append(1))
        for _ in range(3):
            self.assertIsNone(acquire_single_instance(self.name, lambda: None))
            self.pump()
        self.assertEqual(shown, [1, 1, 1])
        self.assertTrue(first.isListening())

    def test_the_socket_is_for_this_user_only(self):
        first = acquire_single_instance(self.name, lambda: None)
        self.assertEqual(first.fullServerName(), self.name)
        self.assertEqual(stat.S_IMODE(os.stat(self.name).st_mode) & 0o077, 0)

    def test_a_copy_that_is_leaving_does_not_stop_the_next_one(self):
        leaving = acquire_single_instance(self.name, lambda: None)
        leaving.close()
        first = acquire_single_instance(self.name, lambda: None)
        self.assertIsNotNone(first)
        del leaving
        self.assertIsNone(acquire_single_instance(self.name, lambda: None))

    def test_nothing_is_left_behind(self):
        first = acquire_single_instance(self.name, lambda: None)
        self.assertIsNone(acquire_single_instance(self.name, lambda: None))
        first.close()
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_copies_that_start_together_leave_one(self):
        names = [str(self.dir / f"socket{n}") for n in range(5)]
        copies = [self.enterContext(subprocess.Popen(
            [sys.executable, "-c", START_TOGETHER, *names], cwd=ROOT, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)) for _ in range(4)]
        for copy in copies:
            self.addCleanup(copy.kill)

        def tell(line):
            for copy in copies:
                copy.stdin.write(f"{line}\n")
                copy.stdin.flush()

        self.assertEqual([copy.stdout.readline() for copy in copies], ["ready\n"] * 4)
        tell(time.time() + 0.1)
        survived = [json.loads(copy.stdout.readline()) for copy in copies]
        tell("leave")
        self.assertEqual([sum(copies_of_one) for copies_of_one in zip(*survived)], [1] * len(names))
        self.assertEqual([copy.stderr.read() for copy in copies], [""] * 4)

    def test_the_app_starts_when_the_address_cannot_be_used(self):
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            server = acquire_single_instance(str(self.dir / "missing" / "socket"), lambda: None)
        self.assertIsNotNone(server)
        self.assertFalse(server.isListening())
        self.assertEqual(len(stderr.getvalue().splitlines()), 1, stderr.getvalue())


class TrayTestCase(WindowTestCase):
    def setUp(self):
        super().setUp()
        self.entry = Path(self.enterContext(tempfile.TemporaryDirectory())) / "autostart" / "personalcontrols.desktop"
        self.enterContext(patch("personalcontrols.tray.is_enabled", lambda: is_enabled(self.entry)))
        self.enterContext(patch("personalcontrols.tray.set_enabled", lambda *args: set_enabled(*args, self.entry)))

    def start(self, submit=sync):
        self.load_with_backend(submit)
        self.tray = Tray(self.backend, self.window)

    def menu(self):
        return [None if action.isSeparator() else action.text() for action in self.tray.icon.contextMenu().actions()]

    def item(self, text):
        return next(action for action in self.tray.icon.contextMenu().actions() if action.text() == text)

    def state(self):
        image = self.tray.icon.icon().pixmap(22, 22).toImage()
        return next(name for name in ("green", "amber", "grey") if tray_icon(name).pixmap(22, 22).toImage() == image)


class ClickTest(TrayTestCase):
    def activate(self, reason=QSystemTrayIcon.ActivationReason.Trigger):
        self.tray.icon.activated.emit(reason)

    def test_click_toggles_the_window(self):
        self.start()
        self.activate(); self.assertTrue(self.window.property("visible"))
        self.activate(); self.assertFalse(self.window.property("visible"))
        self.activate(); self.assertTrue(self.window.property("visible"))

    def test_other_activations_leave_the_window_alone(self):
        self.start()
        for reason in (QSystemTrayIcon.ActivationReason.Context,
                       QSystemTrayIcon.ActivationReason.MiddleClick,
                       QSystemTrayIcon.ActivationReason.DoubleClick):
            with self.subTest(reason=reason):
                self.activate(reason)
                self.assertFalse(self.window.property("visible"))

    def test_every_opening_is_announced_before_the_window_shows(self):
        self.start()
        seen = []
        self.window.opening.connect(lambda: seen.append(self.window.property("visible")))
        self.activate(); self.activate(); self.activate()
        self.assertEqual(seen, [False, False])

    def test_the_icon_is_not_shown_by_itself(self):
        self.start()
        self.assertFalse(self.tray.icon.isVisible())


class IconTest(TrayTestCase):
    def test_the_tray_icon_follows_the_view(self):
        self.install(1, 1)
        self.start()
        self.assertEqual(self.state(), "grey")
        self.backend.changed.emit(); self.assertEqual(self.state(), "grey")    # the view is still {}
        self.backend.refresh(); self.assertEqual(self.state(), "amber")
        self.backend.unloadAll(); self.assertEqual(self.state(), "green")
        self.docker.stop_all(); self.backend.refresh(); self.assertEqual(self.state(), "grey")

    def test_the_icon_changes_only_with_the_state(self):
        with patch("personalcontrols.tray.tray_icon", side_effect=tray_icon) as drawn:
            self.start()
            self.backend.refresh(); self.backend.refresh(); self.backend.setWindowOpen(True)
            self.docker.stop_all(); self.backend.refresh(); self.backend.refresh()
        self.assertEqual([call.args for call in drawn.call_args_list], [("grey",), ("green",), ("grey",)])


class MenuTest(TrayTestCase):
    def test_menu_before_the_first_reading(self):
        self.start()
        self.assertEqual(self.menu(), ["Open WebUI", "Start on login", "Quit"])
        self.backend.changed.emit()
        self.assertEqual(self.menu(), ["Open WebUI", "Start on login", "Quit"])

    def test_menu_after_a_reading(self):
        self.start()
        self.backend.refresh()
        self.assertEqual(self.menu(), ["Gaming mode", "Unload all models", None, "Stop aistack", "Restart aistack", None,
                                       "Open WebUI", "Start on login", "Quit"])
        self.assertEqual([action.text() for action in self.tray.icon.contextMenu().actions()
                          if not action.isEnabled() and not action.isSeparator()], ["Unload all models"])
        self.assertEqual([action.text() for action in self.tray.icon.contextMenu().actions() if action.isCheckable()],
                         ["Start on login"])

    def test_every_item_does_its_action(self):
        self.install(1, 1)
        self.start()
        self.backend.refresh()
        for text, entries in (("Unload all models", ["unload_all"]), ("Restart aistack", ["project restart aistack"]),
                              ("Stop aistack", ["project stop aistack"]), ("Start aistack", ["project start aistack"]),
                              ("Open WebUI", []), ("Gaming mode", ["unload_all", "project stop aistack"]),
                              ("Back to work", ["start_many ollama open-webui"])):
            with self.subTest(text):
                self.log.clear()
                self.item(text).trigger()
                QApplication.processEvents()
                self.assertEqual(self.log, entries)
        self.assertEqual(self.opened, ["http://127.0.0.1:3000"])

    def test_the_menu_shows_what_is_busy(self):
        held = Held()
        self.start(held)
        self.backend.refresh(); held.release()
        self.item("Stop aistack").trigger()
        self.assertFalse(self.item("Stop aistack").isEnabled())
        held.release()
        self.assertTrue(self.item("Start aistack").isEnabled())

    def test_the_menu_is_rebuilt_only_when_an_item_changes(self):
        self.start()
        self.backend.refresh()
        before = self.tray.icon.contextMenu().actions()
        self.backend.changed.emit(); self.backend.refresh(); self.backend.setWindowOpen(True)
        QApplication.processEvents()
        after = self.tray.icon.contextMenu().actions()
        self.assertEqual(len(after), len(before))
        self.assertTrue(all(new is old for new, old in zip(after, before)))
        self.docker.stop_all(); self.backend.refresh()
        self.assertIn("Start aistack", self.menu())

    def test_quit(self):
        self.start()
        with patch("personalcontrols.tray.QApplication") as application:
            self.item("Quit").trigger()
        application.quit.assert_called_once_with()


class StartOnLoginTest(TrayTestCase):
    def checked(self):
        return self.item("Start on login").isChecked()

    def test_a_click_turns_it_on_and_the_next_one_off(self):
        self.start()
        self.assertFalse(self.checked())
        self.item("Start on login").trigger()
        self.assertEqual(self.entry.read_text(encoding="utf-8"), desktop_entry(sys.executable, WORKDIR))
        self.assertTrue(self.checked())
        self.item("Start on login").trigger()
        self.assertFalse(self.entry.exists())
        self.assertFalse(self.checked())
        self.assertEqual(self.log, [])

    def test_the_menu_shows_the_state_on_disk(self):
        set_enabled(True, sys.executable, WORKDIR, self.entry)
        self.start()
        self.assertTrue(self.checked())
        self.entry.unlink()                                        # as System Settings does
        self.backend.changed.emit()
        self.assertFalse(self.checked())

    def test_a_click_does_what_the_menu_offered(self):
        self.start()
        set_enabled(True, sys.executable, WORKDIR, self.entry)     # meanwhile; the menu still offers to turn it on
        self.item("Start on login").trigger()
        self.assertTrue(self.entry.exists())
        self.assertTrue(self.checked())

    def test_a_failure_is_shown_and_the_menu_keeps_the_state_on_disk(self):
        self.entry.parent.write_text("a file where the folder should be")
        self.start()
        with patch.object(self.tray.icon, "showMessage") as message:
            self.item("Start on login").trigger()
        self.assertFalse(self.checked())
        title, text, *_ = message.call_args.args
        self.assertEqual(title, "PersonalControls")
        self.assertEqual(text, "Start on login was not changed: File exists")
        self.assertEqual(message.call_count, 1)


if __name__ == "__main__":
    unittest.main()
