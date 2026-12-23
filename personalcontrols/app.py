import os
import signal
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path

from PyQt6.QtCore import QObject, QStandardPaths, QThreadPool, QUrl
from PyQt6.QtGui import QDesktopServices, QGuiApplication, QScreen
from PyQt6.QtQml import QQmlApplicationEngine, QQmlProperty, qmlContext
from PyQt6.QtWidgets import QApplication

from personalcontrols import __version__
from personalcontrols.autostart import ICON_PATH, MENU_PATH, WORKDIR, install_menu_entry
from personalcontrols.backend import Backend, thread_pool_submit
from personalcontrols.config import CONFIG_PATH, STATE_PATH, load_config
from personalcontrols.docker_cli import DockerCli
from personalcontrols.gaming import GamingMode
from personalcontrols.gpu import read_gpu
from personalcontrols.host import read_host
from personalcontrols.ollama import OllamaClient
from personalcontrols.runner import run
from personalcontrols.screens import main_screen
from personalcontrols.tray import Tray, acquire_single_instance

MAIN_QML = Path(__file__).parent / "qml" / "Main.qml"
ROOT_PROPERTIES = ("corner", "screenName")


class ScreenPlacement(QObject):
    """Keeps the window on the screen called screenName, or else on the main screen."""

    def __init__(self, window: QObject, main_screen: Callable[[], str]) -> None:
        super().__init__(window)  # as a child, so that it stops with the window
        self._main_screen = main_screen
        app = QGuiApplication.instance()
        # A sleeping monitor can disappear and come back as a new QScreen. A new choice of the main screen
        # gives no signal, so it is looked up again at every opening.
        for moment in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged, window.opening):
            moment.connect(self.apply)
        self.apply()

    def apply(self) -> None:
        window = self.parent()
        screen = self._choose()
        window.setScreen(screen)
        # Without this the compositor picks the screen. QML cannot set it: the entries of
        # Qt.application.screens are not QScreens.
        QQmlProperty(window, "LayerShell.Window.screen", qmlContext(window)).write(screen)

    def _choose(self) -> QScreen:
        # While every monitor is gone Qt has a screen without a name.
        screens = {screen.name(): screen for screen in QGuiApplication.screens() if screen.name()}
        # On Wayland Qt's primary screen is only the first one it was told about, not the user's choice.
        return (screens.get(self.parent().property("screenName")) or screens.get(self._main_screen())
                or QGuiApplication.primaryScreen())


def load_window(engine: QQmlApplicationEngine, context: dict[str, object],
                main_screen: Callable[[], str] = lambda: "") -> QObject:
    """main_screen gives the name of the user's main screen, or "" when it is not known."""
    for name, value in context.items():
        engine.rootContext().setContextProperty(name, value)
    # Inside Main.qml the root's own properties hide context properties of the same name.
    engine.setInitialProperties({n: context[n] for n in ROOT_PROPERTIES if n in context})
    engine.load(QUrl.fromLocalFile(str(MAIN_QML)))
    if not engine.rootObjects():
        raise RuntimeError(f"cannot load {MAIN_QML}")
    window = engine.rootObjects()[0]
    ScreenPlacement(window, main_screen)
    return window


def create_application(argv: list[str]) -> QApplication:
    app = QApplication(argv)
    # Plasma stores the icon's show or hide choice under its Id, which is the display name.
    # Unset, both names come from argv[0].
    app.setApplicationName("personalcontrols")
    app.setApplicationDisplayName("PersonalControls")
    app.setQuitOnLastWindowClosed(False)
    app.setDesktopFileName("personalcontrols")
    return app


def instance_name() -> str:
    """The same for every start by this user. A plain name would lie in $TMPDIR, which can differ between them."""
    name = f"personalcontrols-{os.getuid()}"
    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    return f"{folder}/{name}" if folder else name


def main(argv: list[str]) -> int:
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Python's own handler waits for the next slot, and then aborts
    if "--version" in argv[1:]:
        print(f"PersonalControls {__version__}")
        return 0
    if "--install" in argv[1:]:
        install_menu_entry(sys.executable, WORKDIR, run)
        print(MENU_PATH, ICON_PATH, sep="\n")
        return 0
    app = create_application(argv)
    server = acquire_single_instance(instance_name(), lambda: window.open())
    if server is None:
        return 0
    os.environ["QT_QUICK_CONTROLS_STYLE"] = "org.kde.desktop"  # QQuickStyle is only in PyQt6 6.12 and later
    config = load_config(CONFIG_PATH)
    docker = DockerCli(run)
    ollama = OllamaClient(config.ollama_url)
    read_card = partial(read_gpu, run)
    submit = thread_pool_submit()
    backend = Backend(docker, ollama, GamingMode(STATE_PATH, docker, ollama, read_card), read_host, read_card, config,
                      submit, lambda url: QDesktopServices.openUrl(QUrl(url)))
    engine = QQmlApplicationEngine()
    window = load_window(engine, {"backend": backend, "corner": config.corner, "screenName": config.screen},
                         partial(main_screen, run))
    tray = Tray(backend, window)
    tray.icon.show()
    backend.refresh()
    exit_code = app.exec()
    server.close()  # first: a job can take minutes, and a copy started meanwhile must not ask this one to show
    tray.icon.hide()
    window.setProperty("visible", False)
    app.processEvents()  # hides them now, not once the jobs are done
    # A job that ends after the objects it reports to are gone would abort the process.
    QThreadPool.globalInstance().waitForDone()
    return exit_code
