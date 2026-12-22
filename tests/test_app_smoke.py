import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QML_DISABLE_DISK_CACHE", "1")  # it would write to ~/.cache

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PyQt6.QtCore import QLoggingCategory, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtQml import QQmlApplicationEngine, QQmlExpression, qmlContext
from PyQt6.QtQuickControls2 import QQuickStyle
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from personalcontrols.app import create_tray, load_window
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
window = load_window(engine, {"corner": "bottom-right", "screenName": sys.argv[1]})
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
other = next(s for s in app.screens() if s.name() != sys.argv[2])
after = {}
for name in ("screenAdded", "screenRemoved", "primaryScreenChanged"):
    window.setScreen(other)
    layer_screen.write(other)
    assert screens() == [other.name()] * 2
    getattr(app, name).emit(other)
    after[name] = screens()
print(json.dumps({"after": after, "warnings": warnings}))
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
    QQuickStyle.setStyle("org.kde.desktop")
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

    def run_on_two_screens(self, script, *args):
        with tempfile.TemporaryDirectory() as folder:
            layout = Path(folder, "screens.json")
            layout.write_text(json.dumps(TWO_SCREENS))
            env = os.environ | {"QT_QPA_PLATFORM": f"offscreen:configfile={layout}"}
            result = subprocess.run(
                [sys.executable, "-c", script, *args],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_screen_name_selects_the_screen(self):
        cases = {"DP-1": "DP-1", "DP-3": "DP-3", "": "DP-1", "HDMI-9": "DP-1"}
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(
                    self.run_on_two_screens(PRINT_SCREENS, name),
                    {"screens": [expected, expected], "visible": False, "warnings": []},
                )

    def test_screen_is_chosen_again_when_the_screens_change(self):
        # A sleeping monitor can disappear and come back as a new screen.
        for name, expected in {"": "DP-1", "DP-3": "DP-3"}.items():
            with self.subTest(name=name):
                result = self.run_on_two_screens(PRINT_SCREENS_AFTER_EACH_SIGNAL, name, expected)
                self.assertEqual(result["after"], {
                    "screenAdded": [expected, expected],
                    "screenRemoved": [expected, expected],
                    "primaryScreenChanged": [expected, expected],
                })
                self.assertEqual(result["warnings"], [])

    def test_escape_hides_the_window(self):
        window = self.load()
        window.show()
        window.requestActivate()
        app.processEvents()
        self.assertTrue(window.property("visible"))
        QTest.keyClick(window, Qt.Key.Key_Escape)
        self.assertFalse(window.property("visible"))


class TrayTest(unittest.TestCase):
    def setUp(self):
        self.engine = QQmlApplicationEngine()
        self.window = load_window(self.engine, {"corner": "bottom-right", "screenName": ""})
        self.tray = create_tray(self.window)

    def test_click_toggles_the_window(self):
        self.tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        self.assertTrue(self.window.property("visible"))
        self.tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        self.assertFalse(self.window.property("visible"))

    def test_other_activations_leave_the_window_alone(self):
        for reason in (QSystemTrayIcon.ActivationReason.Context,
                       QSystemTrayIcon.ActivationReason.MiddleClick,
                       QSystemTrayIcon.ActivationReason.DoubleClick):
            with self.subTest(reason=reason):
                self.tray.activated.emit(reason)
                self.assertFalse(self.window.property("visible"))

    def test_menu_has_only_quit(self):
        self.assertEqual([a.text() for a in self.tray.contextMenu().actions()], ["Quit"])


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


if __name__ == "__main__":
    unittest.main()
