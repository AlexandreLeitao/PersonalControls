import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QML_DISABLE_DISK_CACHE", "1")  # it would write to ~/.cache

import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QLoggingCategory, QObject, QPoint, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtQml import QQmlApplicationEngine, QQmlExpression, QQmlProperty, qmlContext
from PyQt6.QtQuick import QQuickItem  # noqa: F401 (without this import PyQt knows items only as QObjects)
from PyQt6.QtQuickControls2 import QQuickStyle
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from test_app_smoke import ROOT, TWO_SCREENS
from test_backend import Held, sync
from test_gaming import FakeDocker, FakeOllama, gpu

from personalcontrols.app import load_window
from personalcontrols.backend import Backend
from personalcontrols.config import Config
from personalcontrols.docker_cli import Container, Stat
from personalcontrols.gaming import GamingMode
from personalcontrols.host import HostInfo
from personalcontrols.ollama import Model, OllamaError, OllamaState
from personalcontrols.runner import CmdError

GIB = 1024**3
GREEN, AMBER, BLUE, GREY = (QColor(name) for name in ("#27ae60", "#f67400", "#3daee9", "#9aa0a5"))
CLEAR = QColor("transparent")
LONG_ERROR = "; ".join(f"Error response from daemon: port {port} is already allocated" for port in range(3000, 3020))
PORT_IN_USE = (
    "Error response from daemon: failed to set up container networking: driver failed programming external "
    "connectivity on endpoint open-webui (3f0c9be1d27a4586e0b1c7d93a5f62840d1e7b3c9f8a2654b07de1935c4a8f16): "
    "failed to bind host port 127.0.0.1:3000/tcp: address already in use"
)

# The view stays the same, so the height can only come from the screen.
PRINT_HEIGHT_ON_EACH_SCREEN = """
import json
from PyQt6.QtCore import QObject, pyqtProperty
from PyQt6.QtQml import QQmlApplicationEngine
from PyQt6.QtWidgets import QApplication
from personalcontrols.app import load_window

class Backend(QObject):
    @pyqtProperty("QVariant", constant=True)
    def view(self):
        return {"projects": [{"containers": [{"name": f"c{n}"} for n in range(100)]}]}

app = QApplication([])
backend = Backend()
heights = {}
for screen in app.screens():
    engine = QQmlApplicationEngine()
    window = load_window(engine, {"backend": backend, "corner": "bottom-right", "screenName": screen.name()})
    heights[screen.name()] = window.property("height")
print(json.dumps(heights))
"""


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    if QQuickStyle.name() != "org.kde.desktop":  # another test file may have loaded QML already
        QQuickStyle.setStyle("org.kde.desktop")
    # Offscreen, layer-shell-qt warns that every window it shows is not a Wayland one.
    QLoggingCategory.setFilterRules("layershellqt.warning=false")


def installed(count, loaded):
    """That many models, of which the first ones are loaded."""
    return [Model(f"model{n}:1b", 5 * GIB, True, 6 * GIB, 1.0, 240) if n < loaded
            else Model(f"model{n}:1b", 5 * GIB, False, 0, 0.0, None) for n in range(count)]


def attached(item, name):
    return QQmlProperty(item, name, qmlContext(item))


def evaluate(item, expression):
    value, _ = QQmlExpression(qmlContext(item), item, expression).evaluate()
    return value


class WindowTestCase(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state.json"
        self.log = []
        self.docker = FakeDocker(self.log, [
            Container("ollama", True, "aistack"),
            Container("open-webui", True, "aistack"),
        ])
        self.ollama = FakeOllama(self.log)
        self.card = gpu(924)
        self.gaming = GamingMode(path, self.docker, self.ollama, lambda: self.card, settle=lambda: None)
        self.opened = []
        self.warnings = []
        self.window = self.engine = None
        self.addCleanup(self.unload)

    def load(self, context):
        """The window starts hidden."""
        self.unload()
        self.engine = QQmlApplicationEngine()
        self.engine.warnings.connect(lambda found: self.warnings.extend(w.toString() for w in found))
        self.window = load_window(self.engine, {"corner": "bottom-right", "screenName": ""} | context)

    def unload(self):
        if self.window is not None:
            self.window.setProperty("visible", False)
        self.window = self.engine = None

    def load_with_backend(self, submit=sync):
        self.backend = Backend(self.docker, self.ollama, self.gaming, lambda: HostInfo(12.0, 6 * GIB, 10 * GIB),
                               lambda: self.card, Config(), submit, self.opened.append)
        self.load({"backend": self.backend})

    def show(self, models, loaded):
        """The backend reads as for an open window, but the window itself stays hidden."""
        self.install(models, loaded)
        self.load_with_backend()
        self.backend.setWindowOpen(True)
        self.pump()

    def install(self, count, loaded):
        for model in installed(count, loaded):
            self.ollama.add(model)

    def open(self, submit=sync):
        self.load_with_backend(submit)
        self.window.setProperty("visible", True)
        self.pump()

    def refresh(self):
        self.backend.refresh()
        self.pump()

    def pump(self):
        app.processEvents()
        height = None
        while self.window.property("visible") and self.window.property("height") != height:
            height = self.window.property("height")
            self.window.grabWindow()                           # lays out what changed, as the next frame does
            app.processEvents()

    def find(self, name): return self.window.findChild(QObject, name)

    def items(self):
        """Everything that can be seen, the rows of the lists included, from top to bottom."""
        found, waiting = [], [self.window.contentItem()]
        while waiting:
            item = waiting.pop()
            if item.isVisible():
                found.append(item)
                waiting.extend(reversed(item.childItems()))
        return found

    def buttons(self, text=None):
        found = [item for item in self.items() if item.inherits("QQuickAbstractButton")]
        return [button for button in found if text in (None, button.property("text"))]

    def button(self, text, index=0):
        return self.buttons(text)[index]

    def button_texts(self, enabled=(True, False)):
        return [button.property("text") for button in self.buttons() if button.isEnabled() in enabled]

    def texts(self):
        """What the labels say. The style draws the text of its buttons without one."""
        return [item.property("text") for item in self.items() if item.inherits("QQuickText") and item.property("text")]

    def top(self, item):
        return item.mapToScene(QPointF(0, 0)).y()

    def right(self, item):
        return item.mapToScene(QPointF(item.width(), 0)).x()

    def press(self, button):
        self.pressed_at = button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint()
        QTest.mousePress(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, self.pressed_at)

    def release(self):
        QTest.mouseRelease(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, self.pressed_at)
        self.pump()

    def click(self, button):
        self.press(button)
        self.release()

    def hover(self, item):
        for inside in (QPointF(5, 5), QPointF(6, 6)):          # the first move only enters the window
            QTest.mouseMove(self.window, item.mapToScene(inside).toPoint())
        self.pump()


class StateTest(WindowTestCase):
    def test_working_window(self):
        self.show(models=6, loaded=1)
        self.assertEqual(self.warnings, [])
        self.assertEqual(self.find("pill").property("text"), "Model loaded")
        self.assertEqual(self.find("modelList").property("height"), 176)
        self.assertEqual(self.find("moreLabel").property("text"), "2 more below · scroll the list")
        self.assertTrue(self.find("gamingButton").property("visible"))
        self.assertFalse(self.find("backToWorkButton").property("visible"))
        self.assertFalse(self.find("startDockerButton").property("visible"))

    def test_short_model_list_has_no_scroll_hint(self):
        self.show(models=2, loaded=0)
        self.assertEqual(self.find("modelList").property("height"), 88)
        self.assertFalse(self.find("moreLabel").property("visible"))

    def test_gaming_window(self):
        self.show(models=1, loaded=1); self.backend.enterGaming(); self.pump()
        self.assertEqual(self.find("pill").property("text"), "Gaming mode")
        self.assertTrue(self.find("backToWorkButton").property("visible"))
        self.assertTrue(self.find("banner").property("visible"))
        self.assertEqual(self.warnings, [])

    def test_docker_asleep_and_ollama_down(self):
        self.docker.active = False; self.ollama.reachable = False
        self.show(models=0, loaded=0)
        self.assertTrue(self.find("startDockerButton").property("visible"))
        self.assertEqual(self.find("ollamaStatus").property("text"), "Not running")
        self.assertFalse(self.find("gamingButton").property("enabled"))
        self.assertEqual(self.warnings, [])

    def test_window_tells_the_backend_when_it_opens_and_closes(self):
        self.show(models=1, loaded=0)
        self.window.setProperty("visible", True); self.pump()
        self.assertEqual(self.backend._timer.interval(), 2000)
        self.window.setProperty("visible", False); self.pump()
        self.assertEqual(self.backend._timer.interval(), 10000)

    def test_everything_in_the_working_window(self):
        self.docker.add(Container("scratch", False, ""))
        self.install(2, 1)
        with patch.object(self.docker, "stats", return_value={"ollama": Stat(4.21, 2560 * 1024**2)}):
            self.open()
        self.assertEqual(self.texts(), [
            "PersonalControls", "Model loaded",
            "This PC", "CPU", "12%", "RAM", "6.0 / 10 GB", "GPU", "38% · 62°C", "Video memory", "0.9 / 8.0 GB",
            "Docker · aistack", "ollama", "4.2%", "2.5 GB", "open-webui",
            "Docker · Other containers", "scratch", "stopped",
            "Ollama · 0.40.25",
            "model0:1b", "Loaded · 6.0 GB in video memory · unloads in 4 min",
            "model1:1b", "Installed · 5.0 GB on disk",
            "Gaming mode", "Gaming mode unloads every model and stops every container.",
        ])
        self.assertEqual(self.button_texts(), [
            "Stop all", "Restart", "■", "↻", "■", "↻", "▶", "Unload all", "Unload", "Load", "Gaming mode", "Open WebUI",
        ])
        self.assertEqual(self.warnings, [])

    def test_everything_in_the_gaming_window(self):
        self.install(1, 1)
        self.open()
        self.backend.enterGaming(); self.pump()
        self.assertEqual(self.texts()[11:], [
            "Freed 0 MB of video memory and 0 MB of RAM.",
            "Docker · aistack", "ollama", "stopped", "open-webui", "stopped",
            "Ollama · 0.40.25", "model0:1b", "Installed · 5.0 GB on disk",
            "Back to work", "Starts again what was running before: ollama, open-webui.",
        ])
        self.assertEqual(self.button_texts(), ["Start all", "▶", "▶", "Unload all", "Load", "Back to work"])

    def test_everything_while_docker_sleeps_and_ollama_is_down(self):
        self.docker.active = False; self.ollama.reachable = False
        self.open()
        self.assertEqual(self.texts()[11:], [
            "Docker", "The Docker engine is not running.", "Ollama", "Not running",
            "Gaming mode", "Gaming mode unloads every model and stops every container.",
        ])
        self.assertEqual(self.button_texts(), ["Start Docker", "Unload all", "Gaming mode", "Open WebUI"])
        self.assertEqual(self.button_texts(enabled=[True]), ["Start Docker", "Open WebUI"])

    def test_a_container_that_restarts_all_the_time_can_be_stopped(self):
        self.docker.stop_all()
        self.docker.add(Container("open-webui", False, "aistack", "restarting"))
        self.docker.add(Container("scratch", False, "", "paused"))
        self.open()
        self.assertEqual(self.texts()[11:18], ["Docker · aistack", "ollama", "stopped", "open-webui", "restarting",
                                               "Docker · Other containers", "scratch"])
        self.assertIn("paused", self.texts())
        self.assertEqual(self.button_texts()[:6], ["Stop all", "Restart", "▶", "■", "↻", "▶"])
        [dot] = [item for item in self.items() if item.objectName() == "containerDot"][1:2]
        self.assertFalse(dot.property("filled"))
        self.assertEqual(self.find("pill").property("text"), "All stopped")
        self.assertFalse(self.find("gamingButton").property("enabled"))
        self.click(self.button("■"))
        self.assertEqual(self.log, ["container stop open-webui"])
        self.assertEqual(self.button_texts()[:4], ["Start all", "▶", "▶", "▶"])
        self.assertEqual(self.warnings, [])

    def test_the_meters_show_their_share(self):
        self.show(models=0, loaded=0)
        shares = [round(self.find(name).property("value"), 2)
                  for name in ("cpuMeter", "ramMeter", "gpuMeter", "vramMeter")]
        self.assertEqual(shares, [0.12, 0.6, 0.38, 0.11])

    def test_the_video_memory_bar_turns_amber_when_it_is_nearly_full(self):
        self.show(models=0, loaded=0)
        self.assertEqual(self.find("vramMeter").property("colour"), BLUE)
        self.card = gpu(7424); self.refresh()
        self.assertEqual(self.find("vramMeter").property("colour"), AMBER)
        self.assertEqual(self.find("gpuMeter").property("colour"), BLUE)

    def test_the_pill_has_the_colour_of_the_tray_icon(self):
        self.show(models=1, loaded=1)
        self.assertEqual(self.find("pill").property("colour"), AMBER)
        self.backend.unloadAll()
        self.assertEqual(self.find("pill").property("colour"), GREEN)
        self.docker.stop_all(); self.refresh()
        self.assertEqual(self.find("pill").property("colour"), GREY)

    def test_a_model_that_is_partly_on_the_cpu_stands_out(self):
        fast, slow = installed(2, 2)
        self.ollama.add(fast); self.ollama.add(replace(slow, gpu_share=0.2))
        self.open()
        fast, slow = [item for item in self.items() if item.objectName() == "modelDetail"]
        self.assertEqual(slow.property("text"), "Loaded · only 20% on the GPU, rest on CPU (slow)")
        self.assertEqual(fast.property("color"), evaluate(fast, "Kirigami.Theme.disabledTextColor"))
        self.assertNotEqual(slow.property("color"), fast.property("color"))
        amber = evaluate(slow, 'Qt.tint("#f67400", Qt.alpha(Kirigami.Theme.textColor, 0.3))')
        self.assertEqual(slow.property("color").name(), amber.name())

    def test_a_dot_is_filled_while_its_row_is_running_or_loaded(self):
        self.docker.add(Container("scratch", False, ""))
        self.install(2, 1)
        self.open()
        for name, colours in (("containerDot", [GREEN, GREEN, CLEAR]), ("modelDot", [AMBER, CLEAR])):
            with self.subTest(name):
                dots = [item for item in self.items() if item.objectName() == name]
                self.assertEqual([dot.property("filled") for dot in dots], [colour != CLEAR for colour in colours])
                self.assertEqual([dot.property("color") for dot in dots], colours)

    def test_the_big_buttons_have_their_colours(self):
        self.show(models=0, loaded=0)
        self.assertEqual(self.find("gamingButton").property("colour"), BLUE)
        self.assertEqual(self.find("backToWorkButton").property("colour"), GREEN)

    def test_long_names_that_differ_at_the_end_look_different(self):
        name = "hf.co/bartowski/Some-Very-Long-Model-Name-Instruct-GGUF"
        for model, tag in zip(installed(2, 0), ("Q4_K_M", "Q8_0")):
            self.ollama.add(replace(model, name=f"{name}:{tag}"))
            self.docker.add(Container(f"{name}-{tag}", True, "long"))
        self.open()
        picture = self.window.grabWindow()
        for separator in ":-":
            with self.subTest(separator):
                labels = [item for item in self.items() if str(item.property("text")).startswith(name + separator)]
                self.assertEqual([label.property("truncated") for label in labels], [True, True])
                first, second = [
                    picture.copy(label.mapRectToScene(QRectF(0, 0, label.width(), label.height())).toRect())
                    for label in labels
                ]
                self.assertEqual(first.size(), second.size())
                self.assertNotEqual(first, second)

    def test_names_that_differ_in_the_middle_can_be_told_apart(self):
        names = [f"hf.co/bartowski/<b>Some</b>-&Long-Model-{size}-Instruct-GGUF:Q4_K_M" for size in ("1B", "3B")]
        for model, name in zip(installed(2, 0), names):
            self.ollama.add(replace(model, name=name))
            self.docker.add(Container(name.replace(":", "-"), True, "long"))
        self.open()
        for expected in (names, [name.replace(":", "-") for name in names]):
            labels = [item for item in self.items() if item.property("text") in expected]
            for label, name in zip(labels, expected, strict=True):
                with self.subTest(name):
                    tooltip = label.findChild(QObject, "fullText")
                    tooltip.setProperty("delay", 0)
                    self.assertTrue(label.property("truncated"))
                    self.assertFalse(tooltip.property("visible"))
                    self.hover(label)
                    self.assertTrue(tooltip.property("visible"))
                    text = tooltip.property("contentItem")
                    self.assertEqual(text.property("text"), name)
                    self.assertTrue(evaluate(text, "textFormat === Text.PlainText"))
        self.assertEqual(self.warnings, [])

    def test_a_detail_that_is_cut_shows_when_the_model_unloads(self):
        hours = 3600 * 1000
        for model, seconds in zip(installed(3, 3), (30, hours + 60 * 58, hours + 60 * 59)):
            self.ollama.add(replace(model, size_vram=391 * 1024**2, expires_in_s=seconds))
        self.open()
        details = [item for item in self.items() if item.objectName() == "modelDetail"]
        self.assertEqual([detail.property("text").partition("unloads in ")[2] for detail in details],
                         ["under 1 min", "1000 h 58 min", "1000 h 59 min"])
        self.assertEqual([detail.property("truncated") for detail in details[1:]], [True, True])
        picture = self.window.grabWindow()
        first, second = [picture.copy(detail.mapRectToScene(QRectF(0, 0, detail.width(), detail.height())).toRect())
                         for detail in details[1:]]
        self.assertNotEqual(first, second)
        tooltip = details[1].findChild(QObject, "fullText")
        tooltip.setProperty("delay", 0)
        self.hover(details[1])
        self.assertTrue(tooltip.property("visible"))
        self.assertEqual(tooltip.property("contentItem").property("text"),
                         "Loaded · 391 MB in video memory · unloads in 1000 h 58 min")

    def test_amber_text_stays_amber_beside_a_bluish_text_colour(self):
        self.ollama.add(replace(installed(1, 1)[0], gpu_share=0.2))
        self.open()
        for name in ("pill", "modelDetail"):
            with self.subTest(name):
                [label] = [item for item in self.items() if item.objectName() == name]
                attached(label, "Kirigami.Theme.textColor").write(QColor("white"))     # whatever the theme has
                before = label.property("color")
                attached(label, "Kirigami.Theme.textColor").write(QColor("#232629"))   # the one of Breeze Light
                self.assertNotEqual(label.property("color"), before)
                self.assertAlmostEqual(label.property("color").hslHue(), AMBER.hslHue(), delta=3)

    def test_the_list_has_a_scroll_bar_only_when_it_scrolls(self):
        for count, visible in ((4, False), (5, True)):
            with self.subTest(count):
                self.install(count, 0)
                self.open()
                self.assertEqual(attached(self.find("modelList"), "ScrollBar.vertical").read().isVisible(), visible)
                self.assertEqual(self.right(self.button("Load")), self.right(self.button("Unload all")))


class MissingDataTest(WindowTestCase):
    def meters(self):
        return [self.find(name) for name in ("cpuMeter", "ramMeter", "gpuMeter", "vramMeter")]

    def values(self):
        return [(meter.property("valueText"), meter.property("value")) for meter in self.meters()]

    def test_a_light_reading_keeps_the_meters_in_place_without_numbers(self):
        self.install(6, 1)
        self.open()
        places = [(self.top(meter), meter.height()) for meter in self.meters()]
        self.window.setProperty("visible", False)
        self.refresh()
        self.assertIsNone(self.backend.view["host"])
        self.assertEqual(self.values(), [("", 0)] * 4)
        with patch.object(self.backend, "refresh"):            # the window opens before the full reading lands
            self.window.setProperty("visible", True); self.pump()
        self.assertEqual([(self.top(meter), meter.height()) for meter in self.meters()], places)
        self.assertEqual(self.warnings, [])

    def test_nothing_is_claimed_before_the_first_reading(self):
        self.open(submit=Held())
        self.assertEqual(self.backend.view, {})
        self.assertEqual(self.values(), [("", 0)] * 4)
        self.assertEqual(self.texts(), [
            "PersonalControls", "This PC", "CPU", "RAM", "GPU", "Video memory", "Docker", "Ollama",
            "Gaming mode", "Gaming mode unloads every model and stops every container.",
        ])
        self.assertEqual(self.button_texts(), ["Unload all", "Gaming mode", "Open WebUI"])
        self.assertEqual(self.button_texts(enabled=[True]), ["Open WebUI"])
        self.assertEqual(self.warnings, [])

    def test_a_missing_backend_gives_no_warning(self):
        self.load({})
        self.window.setProperty("visible", True); self.pump()
        self.click(self.button("Open WebUI"))
        self.window.setProperty("visible", False); self.pump()
        self.assertEqual(self.warnings, [])

    def test_a_pc_without_a_card(self):
        self.card = None
        self.show(models=0, loaded=0)
        self.assertEqual(self.values(), [("12%", 0.12), ("6.0 / 10 GB", 0.6), ("No data", 0), ("No data", 0)])
        self.assertEqual(self.warnings, [])

    def test_rows_that_go_away_give_no_warning(self):
        self.docker.add(Container("scratch", True, ""))
        self.install(6, 1)
        self.open()
        for name in ("scratch", "open-webui"):
            self.docker.remove(name)
        with patch.object(self.ollama, "state", return_value=OllamaState(True, "", ())):
            self.refresh()
        self.docker.active = False; self.ollama.reachable = False
        self.refresh()
        self.assertEqual(self.button_texts(), ["Start Docker", "Unload all", "Gaming mode", "Open WebUI"])
        self.assertEqual(self.warnings, [])


class ClickTest(WindowTestCase):
    def assert_click(self, button, *entries):
        self.log.clear()
        self.click(button)
        self.assertEqual(self.log, list(entries))

    def test_every_button_does_its_action(self):
        self.install(2, 1)
        self.open()
        self.assert_click(self.button("■", 1), "container stop open-webui")
        self.assert_click(self.button("↻"), "container restart ollama")
        self.assert_click(self.button("▶"), "container start open-webui")
        self.assert_click(self.button("Restart"), "project restart aistack")
        self.assert_click(self.button("Stop all"), "project stop aistack")
        self.assert_click(self.button("Start all"), "project start aistack")
        self.assert_click(self.button("Load"), "load model1:1b")
        self.assert_click(self.button("Unload"), "unload model0:1b")
        self.assert_click(self.button("Unload all"), "unload_all")
        self.assert_click(self.button("Gaming mode"), "unload_all", "project stop aistack")
        self.assert_click(self.button("Back to work"), "start_many ollama open-webui")
        self.docker.active = False; self.refresh()
        self.assert_click(self.button("Start Docker"), "wake")
        self.assertEqual(self.opened, [])
        self.assert_click(self.button("Open WebUI"))
        self.assertEqual(self.opened, ["http://127.0.0.1:3000"])
        self.assertEqual(self.warnings, [])

    def test_the_icon_buttons_have_names(self):
        self.docker.add(Container("scratch", False, ""))
        self.open()
        for text, name in (("■", "Stop"), ("↻", "Restart"), ("▶", "Start")):
            with self.subTest(text):
                self.assertEqual(attached(self.button(text), "Accessible.name").read(), name)
                self.assertEqual(attached(self.button(text), "ToolTip.text").read(), name)

    def test_a_tooltip_does_not_keep_escape_from_closing_the_window(self):
        self.open()
        self.window.requestActivate()
        button = self.button("■")
        button.setProperty("hoverEnabled", True)               # it follows the desktop, which offscreen has none
        attached(button, "ToolTip.delay").write(0)
        self.hover(button)
        self.assertTrue(attached(button, "ToolTip.visible").read())
        QTest.keyClick(self.window, Qt.Key.Key_Escape)
        self.assertFalse(self.window.property("visible"))

    def test_a_refresh_between_press_and_release_does_not_lose_the_click(self):
        self.install(6, 1)
        self.open()
        for number, (text, entry) in enumerate((("■", "container stop ollama"), ("Stop all", "project stop aistack"),
                                                ("Load", "load model1:1b"))):
            with self.subTest(text):
                self.log.clear()
                self.press(self.button(text))
                self.ollama.add(replace(installed(1, 1)[0], expires_in_s=60 * (number + 10)))
                with patch.object(self.docker, "stats", return_value={"open-webui": Stat(number + 10, 5000)}):
                    before = self.texts()
                    self.refresh()
                self.assertNotEqual(self.texts(), before)
                self.release()
                self.assertEqual(self.log, [entry])

    def test_a_click_is_for_the_model_that_was_in_the_row_at_the_press(self):
        self.install(3, 0)
        self.open()
        first, second, third = installed(3, 0)
        self.press(self.button("Load", 1))
        order = (replace(third, loaded=True), first, second)   # another program loaded the third one
        with patch.object(self.ollama, "state", return_value=OllamaState(True, "0.40.25", order)):
            self.refresh()
            self.release()
        self.assertEqual(self.log, ["load model1:1b"])

    def test_a_click_is_for_the_container_that_was_in_the_row_at_the_press(self):
        for running, text, action in ((True, "■", "stop"), (True, "↻", "restart"), (False, "▶", "start")):
            with self.subTest(text):
                self.docker.add(Container("open-webui", running, "aistack"))
                self.open()
                self.log.clear()
                self.press(self.button(text, -1))
                others = [Container("ollama", True, "aistack"), Container("postgres", running, "aistack")]
                with patch.object(self.docker, "containers", return_value=others):
                    self.refresh()
                    self.assertIn("postgres", self.texts())
                    self.release()
                self.assertEqual(self.log, [f"container {action} open-webui"])

    def test_a_click_is_for_the_project_that_was_there_at_the_press(self):
        for running, text, action in ((True, "Stop all", "stop"), (True, "Restart", "restart"),
                                      (False, "Start all", "start")):
            with self.subTest(text):
                for name in ("ollama", "open-webui"):
                    self.docker.add(Container(name, running, "aistack"))
                self.open()
                self.log.clear()
                self.press(self.button(text))
                with patch.object(self.docker, "containers", return_value=[Container("site", running, "web")]):
                    self.refresh()
                    self.assertIn("Docker · web", self.texts())
                    self.release()
                self.assertEqual(self.log, [f"project {action} aistack"])

    def test_a_press_on_a_button_that_goes_away_does_nothing(self):
        self.open()
        for text in ("Stop all", "■"):
            with self.subTest(text):
                self.press(self.button(text))
                self.docker.stop_all(); self.refresh()         # Start all and ▶ take their places
                self.release()
                self.assertEqual(self.log, [])
                self.docker.start("ollama"); self.refresh()

    def test_a_click_without_a_press_is_for_the_model_in_the_row(self):
        self.install(2, 1)
        self.open()
        evaluate(self.button("Load"), "click()")               # as a screen reader does
        self.assertEqual(self.log, ["load model1:1b"])

    def test_a_click_without_a_press_is_for_the_row_as_it_is_now(self):
        before = [Container(name, True, "aistack") for name in ("ollama", "open-webui")]
        after = [Container(name, True, "web") for name in ("db", "site")]
        for container in after:
            self.docker.add(container)
        for text, entry in (("↻", "container restart db"), ("Restart", "project restart web")):
            for end in ("on the button", "elsewhere"):
                with self.subTest(text, earlier_press_ended=end):
                    with patch.object(self.docker, "containers", return_value=before):
                        self.open()
                        self.press(self.button(text))
                        if end == "elsewhere":
                            self.pressed_at = QPoint(5, 5)
                            QTest.mouseMove(self.window, self.pressed_at)
                        self.release()
                    self.log.clear()
                    with patch.object(self.docker, "containers", return_value=after):
                        self.refresh()
                        self.button(text).clicked.emit()       # click() would send a press as well
                    self.assertEqual(self.log, [entry])

    def test_the_list_stays_where_it_was_scrolled_to(self):
        self.install(6, 1)
        self.open()
        self.find("modelList").setProperty("contentY", 88)
        self.ollama.add(replace(installed(1, 1)[0], expires_in_s=60))
        self.refresh()
        self.assertEqual(self.backend.view["ollama"]["models"][0]["detail"],
                         "Loaded · 6.0 GB in video memory · unloads in 1 min")
        self.assertEqual(self.find("modelList").property("contentY"), 88)


class BusyTest(WindowTestCase):
    def open(self):
        """Keeps the jobs from now on, with the first reading done."""
        self.held = Held()
        self.load_with_backend(self.held)
        self.window.setProperty("visible", True)
        self.held.release()
        self.pump()

    def finish(self):
        self.held.release()
        self.pump()

    def spinning(self):
        return [item.objectName() for item in self.items()
                if item.inherits("QQuickBusyIndicator") and item.property("running")]

    def layout(self):
        return [(item.property("text"), self.top(item), self.right(item), item.width(), item.height())
                for item in self.items() if item.inherits("QQuickAbstractButton") or item.inherits("QQuickText")]

    def test_an_action_shows_at_its_place_that_it_is_working(self):
        cases = (
            (lambda b: b.containerAction("ollama", "restart"), "containerSpinner", ["■", "↻", "Gaming mode"]),
            (lambda b: b.projectAction("aistack", "restart"), "projectSpinner", ["Stop all", "Restart", "Gaming mode"]),
            (lambda b: b.unloadAll(), "ollamaSpinner", ["Unload all"]),
        )
        self.install(2, 1)
        for act, spinner, disabled in cases:
            with self.subTest(spinner):
                self.open()
                layout = self.layout()
                self.assertEqual(self.spinning(), [])
                act(self.backend); self.pump()
                self.assertEqual(self.spinning(), [spinner])
                self.assertEqual(self.button_texts(enabled=[False]), disabled)
                self.assertEqual(self.layout(), layout)
                self.finish()
                self.assertEqual(self.spinning(), [])

    def test_starting_docker_shows_that_it_is_working(self):
        self.docker.active = False
        self.open()
        layout = self.layout()
        self.click(self.button("Start Docker"))
        self.assertEqual(self.spinning(), ["dockerSpinner"])
        self.assertFalse(self.button("Start Docker").isEnabled())
        self.assertEqual(self.layout(), layout)

    def test_gaming_mode_shows_that_it_is_working_and_blocks_every_button(self):
        self.install(2, 1)
        self.open()
        for text in ("Gaming mode", "Back to work"):
            with self.subTest(text):
                layout = self.layout()
                self.assertEqual(self.spinning(), [])
                self.click(self.button(text))
                self.assertEqual(self.spinning(), ["footerSpinner"])
                self.assertEqual(self.button_texts(enabled=[True]), [])
                if text == "Gaming mode":                      # Back to work hides the banner above it
                    self.assertEqual(self.layout(), layout)
                self.finish()

    def test_back_to_work_waits_until_a_container_has_stopped(self):
        self.install(1, 0)
        self.open()
        self.backend.enterGaming(); self.finish()
        self.backend.containerAction("ollama", "start"); self.finish()
        self.assertTrue(self.button("Back to work").isEnabled())
        self.click(self.button("■"))
        self.assertFalse(self.button("Back to work").isEnabled())
        self.finish()
        self.click(self.button("Load"))
        self.assertTrue(self.button("Back to work").isEnabled())

    def test_a_model_row_says_what_it_is_doing(self):
        self.install(2, 1)
        self.open()
        self.click(self.button("Load")); self.click(self.button("Unload"))
        self.assertEqual(self.button_texts(enabled=[False]), ["Unloading…", "Loading…"])
        self.assertEqual(self.spinning(), [])
        self.finish()
        self.assertEqual(self.button_texts()[-4:], ["Load", "Unload", "Gaming mode", "Open WebUI"])

    def test_a_hidden_window_does_not_animate(self):
        self.open()
        self.backend.enterGaming(); self.pump()
        self.assertTrue(self.find("footerSpinner").property("running"))
        self.window.setProperty("visible", False)
        self.assertFalse(self.find("footerSpinner").property("running"))
        self.window.setProperty("visible", True)
        self.assertTrue(self.find("footerSpinner").property("running"))


class ErrorTest(WindowTestCase):
    def test_each_error_is_in_its_section(self):
        self.install(1, 1)
        self.open()
        labels = [self.find(name) for name in ("dockerError", "ollamaError", "gamingError")]
        self.assertEqual([label.isVisible() for label in labels], [False] * 3)
        self.docker.fail_on = "container stop"; self.click(self.button("■"))
        self.ollama.fail = OllamaError("model <b>not</b> found"); self.click(self.button("Unload"))
        self.docker.fail_on = "project"; self.click(self.button("Gaming mode"))
        texts = self.texts()
        self.assertEqual(texts[texts.index("open-webui") + 3], "Error response from daemon: boom")
        self.assertEqual(texts[texts.index("model0:1b") + 2], "model <b>not</b> found")
        self.assertEqual(texts[-1], "Error response from daemon: boom")
        for label in labels:
            with self.subTest(label.objectName()):
                self.assertEqual(label.property("color"), evaluate(label, "Kirigami.Theme.negativeTextColor"))
                self.assertTrue(evaluate(label, "textFormat === Text.PlainText"))
        self.assertEqual(self.warnings, [])

    def test_a_long_error_wraps_and_stops_at_four_lines(self):
        self.open()
        for text in (LONG_ERROR, "x" * 1000):
            with self.subTest(text[:10]), patch.object(self.docker, "container_action", side_effect=CmdError(text)):
                self.click(self.button("■"))
                error = self.find("dockerError")
                self.assertEqual(error.property("lineCount"), 4)
                self.assertTrue(error.property("truncated"))
                self.assertLessEqual(error.property("contentWidth"), error.width())
                self.assertEqual(self.right(error), self.right(self.button("Unload all")))

    def test_the_reason_at_the_end_of_a_docker_error_can_be_read(self):
        self.docker.stop_all()
        self.open()
        with patch.object(self.docker, "container_action", side_effect=CmdError(PORT_IN_USE)):
            self.click(self.button("▶", 1))
        error = self.find("dockerError")
        self.assertTrue(error.property("text").endswith("(3f0c9be1d27a): failed to bind host port "
                                                        "127.0.0.1:3000/tcp: address already in use"))
        self.assertFalse(error.property("truncated"))

    def test_an_error_that_is_cut_shows_all_of_it_in_a_tooltip(self):
        for text, cut in ((f"model <b>not</b> found && {'gone ' * 100}".strip(), True), ("boom", False)):
            with self.subTest(cut=cut):
                self.open()
                self.ollama.fail = OllamaError(text); self.backend.unloadAll(); self.pump()
                error = self.find("ollamaError")
                self.assertEqual(error.property("truncated"), cut)
                tooltip = error.findChild(QObject, "fullText")
                tooltip.setProperty("delay", 0)
                self.assertFalse(tooltip.property("visible"))
                self.hover(error)
                self.assertEqual(tooltip.property("visible"), cut)
                label = tooltip.property("contentItem")
                self.assertEqual(label.property("text"), text)
                self.assertTrue(evaluate(label, "textFormat === Text.PlainText"))
                attached(tooltip, "Kirigami.Theme.textColor").write(AMBER)     # some themes have dark tooltips
                self.assertEqual(label.property("color"), AMBER)
        self.assertEqual(self.warnings, [])


class SizeTest(WindowTestCase):
    def test_the_open_window_follows_its_content(self):
        self.open()
        before = self.window.property("height")
        self.docker.add(Container("scratch", True, "aistack")); self.refresh()
        self.assertEqual(self.window.property("height"), before + 34)
        self.docker.remove("scratch"); self.refresh()
        self.assertEqual(self.window.property("height"), before)

    def test_a_model_list_that_goes_away_leaves_no_hole(self):
        self.open()
        without_models = self.window.property("height")
        self.install(6, 1)
        self.open()                                            # another window, which has never been without them
        self.assertGreater(self.window.property("height"), without_models + 176)
        with patch.object(self.ollama, "state", return_value=OllamaState(True, "0.40.25", ())):
            self.refresh()
        self.assertEqual(self.window.property("height"), without_models)

    def test_nothing_moves_when_the_first_full_reading_lands(self):
        def places():
            return (self.window.property("height"), self.top(self.button("■", 1)),
                    self.find("modelList").property("height"))

        for count, loaded in ((1, 0), (6, 0), (6, 1)):
            self.install(count, loaded)
            held = Held()
            self.load_with_backend(held)
            for opening in ("first", "second"):
                with self.subTest(opening, count=count, loaded=loaded):
                    self.backend.refresh(); held.release()     # with the window closed
                    self.window.setProperty("visible", True); self.pump()
                    self.assertIsNone(self.backend.view["host"])
                    before = places()
                    held.release(); self.pump()
                    self.assertIsNotNone(self.backend.view["host"])
                    self.assertEqual(places(), before)
                    self.window.setProperty("visible", False)
                    held.release()

    def test_a_new_error_does_not_bring_up_the_scroll_bar(self):
        self.open()
        widths = []
        scroll = self.find("contentScroll")
        scroll.availableWidthChanged.connect(lambda: widths.append(scroll.property("availableWidth")))
        with patch.object(self.docker, "container_action", side_effect=CmdError(LONG_ERROR)):
            self.backend.containerAction("ollama", "stop")
        QTest.qWait(50)                                        # real frames; pump would lay out everything in one go
        self.assertTrue(self.find("dockerError").isVisible())
        self.assertEqual(widths, [])

    def test_the_window_ends_below_its_last_line(self):
        self.install(6, 1)
        self.open()
        note = self.find("footerNote")
        self.assertAlmostEqual(self.window.property("height") - self.top(note) - note.height(), 13, delta=1)

    def test_the_window_has_its_height_before_it_shows(self):
        self.open()
        self.window.setProperty("visible", False)
        self.docker.add(Container("scratch", True, "")); self.install(3, 0)
        with patch.object(self.docker, "stats", side_effect=CmdError(LONG_ERROR)):
            self.backend.setWindowOpen(True)
        with patch.object(self.backend, "refresh"):
            self.window.setProperty("visible", True)
            height = self.window.property("height")
            self.pump()
        self.assertEqual(self.window.property("height"), height)

    def test_many_containers_scroll_with_the_whole_content(self):
        for n in range(40):
            self.docker.add(Container(f"c{n:02}", True, "many"))
        self.open()
        self.assertEqual(self.window.property("height"), app.primaryScreen().size().height() - 80)
        self.assertGreater(self.top(self.find("footerNote")), self.window.property("height"))
        scroll_bar = attached(self.find("contentScroll"), "ScrollBar.vertical").read()
        self.assertTrue(scroll_bar.isVisible())
        self.assertLess(self.right(self.button("Stop all")), scroll_bar.mapToScene(QPointF(0, 0)).x())
        self.assertEqual(self.warnings, [])

    def heights_on(self, screens):
        with tempfile.TemporaryDirectory() as folder:
            layout = Path(folder, "screens.json")
            layout.write_text(json.dumps(screens))
            result = subprocess.run(
                [sys.executable, "-c", PRINT_HEIGHT_ON_EACH_SCREEN], cwd=ROOT,
                env=os.environ | {"QT_QPA_PLATFORM": f"offscreen:configfile={layout}"},
                capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_the_limit_comes_from_the_screen_of_the_window(self):
        self.assertEqual(self.heights_on(TWO_SCREENS), {"DP-1": 1440 - 80, "DP-3": 1080 - 80})

    def test_the_window_keeps_a_height_when_every_monitor_is_gone(self):
        # On Wayland, Qt then gives the window a placeholder screen without a size.
        placeholder = TWO_SCREENS["screens"][0] | {"name": "", "x": 0, "width": 0, "height": 0}
        self.assertEqual(self.heights_on({"screens": [placeholder]}), {"": 200})


if __name__ == "__main__":
    unittest.main()
