import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QML_DISABLE_DISK_CACHE", "1")  # it would write to ~/.cache

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QLoggingCategory, Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtQml import QQmlApplicationEngine, QQmlExpression, qmlContext
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from personalcontrols import __version__
from personalcontrols.app import instance_name, load_window
from personalcontrols.autostart import ICON_SVG, WORKDIR, desktop_entry
from personalcontrols.icons import tray_icon

ROOT = Path(__file__).resolve().parent.parent

ANCHOR_TOP, ANCHOR_BOTTOM, ANCHOR_LEFT, ANCHOR_RIGHT = 1, 2, 4, 8

TWO_SCREENS = {
    "screens": [
        {"name": "DP-1", "x": 1920, "y": 0, "width": 3440, "height": 1440,
         "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1},
        {"name": "DP-3", "x": 0, "y": 0, "width": 1920, "height": 1080,
         "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1},
    ]
}

# argv: the screen in the settings, KDE's main screen.
# window.screen() is only what Qt believes; the compositor goes by the layer-shell screen.
LOAD_WINDOW_ON_SCREEN = """
import json, sys
from PyQt6.QtQml import QQmlApplicationEngine, QQmlProperty, qmlContext
from PyQt6.QtWidgets import QApplication
from personalcontrols.app import load_window
app = QApplication([])
engine = QQmlApplicationEngine()
warnings = []
engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
main = [sys.argv[2]]
window = load_window(engine, {"corner": "bottom-right", "screenName": sys.argv[1]}, lambda: main[0])
layer_screen = QQmlProperty(window, "LayerShell.Window.screen", qmlContext(window))
def screens():
    chosen = layer_screen.read()
    return [window.screen().name(), chosen and chosen.name()]
"""

PRINT_SCREENS = LOAD_WINDOW_ON_SCREEN + """
print(json.dumps({"screens": screens(), "visible": window.property("visible"), "warnings": warnings}))
"""

# Offscreen screens cannot be unplugged, so the window is moved away and the signal sent by hand.
PRINT_SCREENS_AFTER_EACH_SIGNAL = LOAD_WINDOW_ON_SCREEN + """
other = next(s for s in app.screens() if s.name() != sys.argv[3])
after = {}
for name in ("screenAdded", "screenRemoved", "primaryScreenChanged"):
    window.setScreen(other)
    layer_screen.write(other)
    assert screens() == [other.name()] * 2
    getattr(app, name).emit(other)
    after[name] = screens()
print(json.dumps({"after": after, "warnings": warnings}))
"""

# The window goes away between the openings, except before the last call of open().
PRINT_SCREENS_AT_EACH_OPENING = LOAD_WINDOW_ON_SCREEN + """
at_load = screens()
shown_on = []
window.visibleChanged.connect(lambda visible: visible and shown_on.append(screens()))
for name in ("DP-1", "DP-3", "", "DP-3"):
    main[0] = name
    window.open()
    assert window.property("visible")
    window.setProperty("visible", False)
window.open()
main[0] = "DP-1"
window.open()
print(json.dumps({"at_load": at_load, "shown_on": shown_on, "still_on": screens(),
                  "visible": window.property("visible"), "warnings": warnings}))
"""

PRINT_APPLICATION_NAMES = """
from personalcontrols.app import create_application
app = create_application(["/home/me/personalcontrols/__main__.py"])
print(app.applicationName())
print(app.applicationDisplayName())
"""


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    os.environ["QT_QUICK_CONTROLS_STYLE"] = "org.kde.desktop"
    # Offscreen, layer-shell-qt warns that every window it shows is not a Wayland one.
    QLoggingCategory.setFilterRules("layershellqt.warning=false")


class ApplicationTest(unittest.TestCase):
    def test_names_do_not_come_from_the_launch_command(self):
        # The tray icon registers itself under these names.
        result = subprocess.run(
            [sys.executable, "-c", PRINT_APPLICATION_NAMES],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["personalcontrols", "PersonalControls"])

    def test_install_needs_no_display(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as programs:
            dbus_send = Path(programs, "dbus-send")            # a stand-in, and the only program there is
            dbus_send.write_text(f'#!/bin/sh\necho "$@" >> {programs}/sent\nexit 1\n')
            dbus_send.chmod(0o755)
            result = subprocess.run(
                [sys.executable, "-m", "personalcontrols", "--install"], cwd=ROOT,
                env={"HOME": home, "PATH": programs, "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent",
                     "QT_QPA_PLATFORM": "none"},               # a QApplication would end the process
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertEqual(Path(programs, "sent").read_text(),
                             "--session --type=signal /KIconLoader org.kde.KIconLoader.iconChanged int32:0\n")
            entry = Path(home, ".local/share/applications/personalcontrols.desktop")
            icon = Path(home, ".local/share/icons/hicolor/scalable/apps/personalcontrols.svg")
            self.assertEqual(result.stdout.splitlines(), [str(entry), str(icon)])
            self.assertEqual({path for path in Path(home).rglob("*") if path.is_file()}, {entry, icon})
            self.assertEqual(entry.read_text(encoding="utf-8"), desktop_entry(sys.executable, WORKDIR))

    def test_version_needs_no_display(self):
        result = subprocess.run([sys.executable, "-m", "personalcontrols", "--version"], cwd=ROOT,
                                env={"QT_QPA_PLATFORM": "none"}, capture_output=True, text=True, timeout=30)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, f"PersonalControls {__version__}\n", ""))

    def test_every_start_by_a_user_has_the_same_name(self):
        name = f"personalcontrols-{os.getuid()}"
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"XDG_RUNTIME_DIR": folder}):
            for temporary in ("/tmp", "/var/tmp"):
                with patch.dict(os.environ, {"TMPDIR": temporary}):
                    self.assertEqual(instance_name(), f"{folder}/{name}")
        with patch("personalcontrols.app.QStandardPaths.writableLocation", return_value=""):   # there is none
            self.assertEqual(instance_name(), name)


class WindowTest(unittest.TestCase):
    def load(self, corner="bottom-right", screen_name=""):
        self.engine = QQmlApplicationEngine()
        return load_window(self.engine, {"corner": corner, "screenName": screen_name})

    def evaluate(self, window, expression):
        value, undefined = QQmlExpression(qmlContext(window), window, expression).evaluate()
        self.assertFalse(undefined, expression)
        return value

    def test_window_loads_without_qml_warnings(self):
        engine = QQmlApplicationEngine()
        warnings = []
        engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
        window = load_window(engine, {"corner": "bottom-right", "screenName": ""})
        self.assertEqual(window.property("width"), 400)
        self.assertFalse(window.property("visible"))
        self.assertEqual(warnings, [])

    def test_context_values_reach_the_root_properties(self):
        window = self.load("top-left", "DP-3")
        self.assertEqual(window.property("corner"), "top-left")
        self.assertEqual(window.property("screenName"), "DP-3")

    def test_each_corner_anchors_the_window_to_its_two_edges(self):
        edges = {
            "bottom-right": ANCHOR_BOTTOM | ANCHOR_RIGHT,
            "bottom-left": ANCHOR_BOTTOM | ANCHOR_LEFT,
            "top-right": ANCHOR_TOP | ANCHOR_RIGHT,
            "top-left": ANCHOR_TOP | ANCHOR_LEFT,
        }
        for corner, expected in edges.items():
            with self.subTest(corner=corner):
                window = self.load(corner)
                self.assertEqual(self.evaluate(window, "Number(LayerShell.Window.anchors)"), expected)

    def test_layer_shell_settings_are_in_place_before_the_first_show(self):
        window = self.load()
        self.assertFalse(window.property("visible"))
        for expression in (
            'LayerShell.Window.scope === "personalcontrols"',
            "LayerShell.Window.layer === LayerShell.Window.LayerTop",
            "LayerShell.Window.keyboardInteractivity === LayerShell.Window.KeyboardInteractivityOnDemand",
            "LayerShell.Window.exclusionZone === 0",
            "LayerShell.Window.margins.left === 8",
            "LayerShell.Window.margins.top === 8",
            "LayerShell.Window.margins.right === 8",
            "LayerShell.Window.margins.bottom === 8",
        ):
            with self.subTest(expression):
                self.assertTrue(self.evaluate(window, expression))

    def run_on_two_screens(self, script, *args, screens=TWO_SCREENS):
        with tempfile.TemporaryDirectory() as folder:
            layout = Path(folder, "screens.json")
            layout.write_text(json.dumps(screens))
            env = os.environ | {"QT_QPA_PLATFORM": f"offscreen:configfile={layout}"}
            result = subprocess.run(
                [sys.executable, "-c", script, *args],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_the_screen_is_the_named_one_or_the_main_one(self):
        for name, main, expected in (
            ("DP-1", "", "DP-1"), ("DP-3", "", "DP-3"), ("", "", "DP-1"), ("HDMI-9", "", "DP-1"),
            ("DP-1", "DP-3", "DP-1"), ("", "DP-3", "DP-3"), ("HDMI-9", "DP-3", "DP-3"), ("", "HDMI-9", "DP-1"),
        ):
            with self.subTest(name=name, main=main):
                self.assertEqual(
                    self.run_on_two_screens(PRINT_SCREENS, name, main),
                    {"screens": [expected, expected], "visible": False, "warnings": []},
                )

    def test_a_screen_without_a_name_is_not_the_one_in_the_settings(self):
        # On Wayland, Qt has a placeholder like that while every monitor is gone.
        placeholder, monitor = TWO_SCREENS["screens"]
        self.assertEqual(
            self.run_on_two_screens(PRINT_SCREENS, "", "DP-3", screens={"screens": [placeholder | {"name": ""}, monitor]}),
            {"screens": ["DP-3", "DP-3"], "visible": False, "warnings": []},
        )

    def test_screen_is_chosen_again_when_the_screens_change(self):
        # A sleeping monitor can disappear and come back as a new screen.
        for name, main, expected in (("", "", "DP-1"), ("DP-3", "", "DP-3"), ("", "DP-3", "DP-3")):
            with self.subTest(name=name, main=main):
                result = self.run_on_two_screens(PRINT_SCREENS_AFTER_EACH_SIGNAL, name, main, expected)
                self.assertEqual(result["after"], {
                    "screenAdded": [expected, expected],
                    "screenRemoved": [expected, expected],
                    "primaryScreenChanged": [expected, expected],
                })
                self.assertEqual(result["warnings"], [])

    def test_a_changed_main_screen_is_used_at_the_next_opening(self):
        result = self.run_on_two_screens(PRINT_SCREENS_AT_EACH_OPENING, "", "DP-3")
        self.assertEqual(result, {
            "at_load": ["DP-3", "DP-3"],
            "shown_on": [["DP-1", "DP-1"], ["DP-3", "DP-3"], ["DP-1", "DP-1"], ["DP-3", "DP-3"], ["DP-3", "DP-3"]],
            "still_on": ["DP-3", "DP-3"],                      # an open window stays where it is
            "visible": True,
            "warnings": [],
        })

    def test_a_window_that_is_open_stays_open(self):
        window = self.load()
        window.open(); self.assertTrue(window.property("visible"))
        window.open(); self.assertTrue(window.property("visible"))
        window.setProperty("visible", False)

    def test_escape_hides_the_window(self):
        window = self.load()
        window.show()
        window.requestActivate()
        app.processEvents()
        self.assertTrue(window.property("visible"))
        QTest.keyClick(window, Qt.Key.Key_Escape)
        self.assertFalse(window.property("visible"))


class IconTest(unittest.TestCase):
    def test_tray_icon_states_differ(self):
        images = {s: tray_icon(s).pixmap(22, 22).toImage() for s in ("green", "amber", "grey")}
        self.assertFalse(images["green"].isNull())
        self.assertNotEqual(images["green"], images["amber"])
        self.assertNotEqual(images["green"], images["grey"])

    def test_filled_bars_use_the_state_colour_with_clear_gaps(self):
        for state, colour in (("green", "#27ae60"), ("amber", "#f67400")):
            for size in (22, 44):
                with self.subTest(state=state, size=size):
                    scale = size // 22
                    image = tray_icon(state).pixmap(size, size).toImage()
                    self.assertEqual(image.width(), size)
                    for y in (6, 11, 16):
                        self.assertEqual(image.pixelColor(11 * scale, y * scale), QColor(colour))
                    for y in (2, 8, 13, 19):
                        self.assertEqual(image.pixelColor(11 * scale, y * scale).alpha(), 0)

    def test_grey_bars_are_hollow(self):
        image = tray_icon("grey").pixmap(44, 44).toImage()
        for top in (4, 9, 14):
            with self.subTest(top=top):
                self.assertEqual(image.pixelColor(22, top * 2), QColor("#9aa0a5"))
                self.assertEqual(image.pixelColor(22, top * 2 + 4).alpha(), 0)

    def test_the_launcher_icon_is_the_green_tray_icon(self):
        drawn = QImage(44, 44, QImage.Format.Format_ARGB32_Premultiplied)
        drawn.fill(Qt.GlobalColor.transparent)
        painter = QPainter(drawn)
        QSvgRenderer(ICON_SVG.encode()).render(painter)
        painter.end()
        expected = tray_icon("green").pixmap(44, 44).toImage().convertToFormat(drawn.format())
        self.assertEqual(drawn, expected)


if __name__ == "__main__":
    unittest.main()
