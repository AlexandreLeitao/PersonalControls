from functools import partial
from pathlib import Path

from PyQt6.QtCore import QObject, QThreadPool, QUrl
from PyQt6.QtGui import QDesktopServices, QGuiApplication
from PyQt6.QtQml import QQmlApplicationEngine, QQmlProperty, qmlContext
from PyQt6.QtQuickControls2 import QQuickStyle
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from personalcontrols.backend import Backend, thread_pool_submit
from personalcontrols.config import CONFIG_PATH, STATE_PATH, load_config
from personalcontrols.docker_cli import DockerCli
from personalcontrols.gaming import GamingMode
from personalcontrols.gpu import read_gpu
from personalcontrols.host import read_host
from personalcontrols.icons import tray_icon
from personalcontrols.ollama import OllamaClient
from personalcontrols.runner import run

MAIN_QML = Path(__file__).parent / "qml" / "Main.qml"
ROOT_PROPERTIES = ("corner", "screenName")


class ScreenPlacement(QObject):
    """Keeps the window on the screen called screenName, or else on the main screen."""

    def __init__(self, window: QObject) -> None:
        super().__init__(window)  # as a child, so that it stops with the window
        app = QGuiApplication.instance()
        # A sleeping monitor can disappear and come back as a new QScreen.
        for changed in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            changed.connect(self.apply)
        self.apply()

    def apply(self) -> None:
        window = self.parent()
        name = window.property("screenName")
        named = (screen for screen in QGuiApplication.screens() if screen.name() == name)
        screen = next(named, QGuiApplication.primaryScreen())
        window.setScreen(screen)
        # Without this the compositor picks the screen. QML cannot set it: the entries of
        # Qt.application.screens are not QScreens.
        QQmlProperty(window, "LayerShell.Window.screen", qmlContext(window)).write(screen)


def load_window(engine: QQmlApplicationEngine, context: dict[str, object]) -> QObject:
    for name, value in context.items():
        engine.rootContext().setContextProperty(name, value)
    # Inside Main.qml the root's own properties hide context properties of the same name.
    engine.setInitialProperties({n: context[n] for n in ROOT_PROPERTIES if n in context})
    engine.load(QUrl.fromLocalFile(str(MAIN_QML)))
    if not engine.rootObjects():
        raise RuntimeError(f"cannot load {MAIN_QML}")
    window = engine.rootObjects()[0]
    ScreenPlacement(window)
    return window


def create_tray(window: QObject) -> QSystemTrayIcon:
    def toggle(reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            window.setProperty("visible", not window.property("visible"))

    tray = QSystemTrayIcon(tray_icon("green"))
    tray.activated.connect(toggle)
    menu = QMenu()
    menu.addAction("Quit", QApplication.quit)
    tray.setContextMenu(menu)
    tray.menu = menu  # setContextMenu does not take ownership
    return tray


def show_tray_state(tray: QSystemTrayIcon, backend: Backend) -> None:
    def update() -> None:
        tray.setIcon(tray_icon(backend.view.get("trayState", "grey")))  # the view is {} before the first reading

    backend.changed.connect(update)
    update()


def create_application(argv: list[str]) -> QApplication:
    app = QApplication(argv)
    # Plasma stores the icon's show or hide choice under its Id, which is the display name.
    # Unset, both names come from argv[0].
    app.setApplicationName("personalcontrols")
    app.setApplicationDisplayName("PersonalControls")
    app.setQuitOnLastWindowClosed(False)
    app.setDesktopFileName("personalcontrols")
    return app


def main(argv: list[str]) -> int:
    app = create_application(argv)
    QQuickStyle.setStyle("org.kde.desktop")
    config = load_config(CONFIG_PATH)
    docker = DockerCli(run)
    ollama = OllamaClient(config.ollama_url)
    read_card = partial(read_gpu, run)
    submit = thread_pool_submit()
    backend = Backend(docker, ollama, GamingMode(STATE_PATH, docker, ollama, read_card), read_host, read_card, config,
                      submit, lambda url: QDesktopServices.openUrl(QUrl(url)))
    engine = QQmlApplicationEngine()
    window = load_window(engine, {"backend": backend, "corner": config.corner, "screenName": config.screen})
    tray = create_tray(window)
    show_tray_state(tray, backend)
    tray.show()
    backend.refresh()
    exit_code = app.exec()
    tray.hide()
    window.setProperty("visible", False)
    app.processEvents()  # hides them now, not once the jobs are done
    # A job that ends after the objects it reports to are gone would abort the process.
    QThreadPool.globalInstance().waitForDone()
    return exit_code
