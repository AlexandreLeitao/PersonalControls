import sys
from collections.abc import Callable
from functools import partial

from PyQt6.QtCore import QDir, QLockFile, QObject
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from personalcontrols.autostart import WORKDIR, is_enabled, set_enabled
from personalcontrols.backend import Backend
from personalcontrols.icons import tray_icon
from personalcontrols.view import menu_items

CONNECT_MS = 500
TURN_MS = 2000


class Tray(QObject):
    """The tray icon and its menu. Show it with icon.show()."""

    def __init__(self, backend: Backend, window: QObject, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._window = window
        self._state = ""
        self._items: list[dict | None] = []
        self._menu = QMenu()
        self.icon = QSystemTrayIcon(self)
        self.icon.setContextMenu(self._menu)  # which does not take ownership
        self.icon.activated.connect(self._activated)
        backend.changed.connect(self._update)
        self._update()

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason != QSystemTrayIcon.ActivationReason.Trigger:
            return
        if self._window.property("visible"):
            self._window.setProperty("visible", False)
        else:
            self._window.open()

    def _update(self) -> None:
        view = self._backend.view  # {} before the first reading
        state = view.get("trayState", "grey")
        if state != self._state:
            self._state = state
            self.icon.setIcon(tray_icon(state))
        items = menu_items(view, is_enabled())
        if items != self._items:  # a rebuild disturbs an open menu
            self._items = items
            self._fill_menu()

    def _fill_menu(self) -> None:
        for action in self._menu.actions():
            self._menu.removeAction(action)
            action.deleteLater()  # not now: a click on this action may be what brought us here
        for item in self._items:
            if item is None:
                self._menu.addSeparator()
                continue
            action = self._menu.addAction(item["label"])
            action.setEnabled(item["enabled"])
            if item["checked"] is not None:
                action.setCheckable(True)
                action.setChecked(item["checked"])
            action.triggered.connect(partial(self._clicked, item["id"]))

    def _clicked(self, item_id: str, checked: bool) -> None:
        if item_id == "quit":
            QApplication.quit()
        elif item_id == "autostart":
            self._start_on_login(checked)
        else:
            self._backend.menuAction(item_id)

    def _start_on_login(self, on: bool) -> None:
        try:
            set_enabled(on, sys.executable, WORKDIR)
        except OSError as error:
            self.icon.showMessage("PersonalControls", f"Start on login was not changed: {error.strerror or error}",
                                  QSystemTrayIcon.MessageIcon.Warning)
        self._items = []  # Qt has switched the check mark already, also when nothing changed on disk
        self._update()


class _Server(QLocalServer):
    def __init__(self, on_show: Callable[[], None]) -> None:
        super().__init__()
        self._on_show = on_show
        self.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.newConnection.connect(self._answer)

    def _answer(self) -> None:
        while (caller := self.nextPendingConnection()) is not None:
            caller.deleteLater()
            self._on_show()


def acquire_single_instance(name: str, on_show: Callable[[], None]) -> QLocalServer | None:
    """None means that another copy runs and was asked to show its window."""
    # Copies can start at the same moment, as at login, and have to take turns: listen would let each of them
    # win, because with UserAccessOption Qt replaces a socket that is already there.
    turn = QLockFile(QDir.temp().absoluteFilePath(f"{name}.lock"))
    turn.tryLock(TURN_MS)
    try:
        if _ask_to_show(name):
            return None
        server = _Server(on_show)
        if not server.listen(name):  # better a possible second copy than none
            print(f"personalcontrols: cannot listen for a second start: {server.errorString()}", file=sys.stderr)
        return server
    finally:
        turn.unlock()


def _ask_to_show(name: str) -> bool:
    socket = QLocalSocket()
    socket.connectToServer(name)  # the connection is the whole message
    return socket.waitForConnected(CONNECT_MS)
