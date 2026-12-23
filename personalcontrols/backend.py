import sys
from collections.abc import Callable
from dataclasses import replace
from functools import partial

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, pyqtProperty, pyqtSignal, pyqtSlot

from personalcontrols.config import Config
from personalcontrols.docker_cli import ACTIONS, DockerCli
from personalcontrols.gaming import GamingMode, NothingRunning
from personalcontrols.gpu import GpuInfo
from personalcontrols.host import HostInfo
from personalcontrols.ollama import OllamaClient, OllamaState, with_installed
from personalcontrols.runner import CmdError
from personalcontrols.snapshot import Snapshot, collect
from personalcontrols.view import build_view

REFRESH_OPEN_MS = 2000
REFRESH_CLOSED_MS = 10000

# Runs the job, then calls back with its result and None, or with None and its exception.
Submit = Callable[[Callable[[], object], Callable[[object, Exception | None], None]], None]


class _Relay(QObject):
    """Belongs to the interface thread, so an outcome emitted on another thread is delivered there."""

    finished = pyqtSignal(object, object, object)

    def __init__(self) -> None:
        super().__init__()
        self.finished.connect(self._deliver)

    @pyqtSlot(object, object, object)
    def _deliver(self, callback: Callable, result: object, error: Exception | None) -> None:
        try:
            callback(result, error)
        except Exception as failure:  # PyQt ends the app when an exception leaves a slot
            print(f"personalcontrols: callback failed: {failure!r}", file=sys.stderr)


class _Job(QRunnable):
    def __init__(self, relay: _Relay, job: Callable[[], object], callback: Callable) -> None:
        super().__init__()
        self._relay = relay
        self._job = job
        self._callback = callback

    def run(self) -> None:
        try:
            result = self._job()
        except Exception as error:
            self._relay.finished.emit(self._callback, None, error)
        else:
            self._relay.finished.emit(self._callback, result, None)


def thread_pool_submit() -> Submit:
    """Call it on the interface thread, and keep what it returns until the last callback."""
    relay = _Relay()

    def submit(job: Callable[[], object], callback: Callable[[object, Exception | None], None]) -> None:
        QThreadPool.globalInstance().start(_Job(relay, job, callback))

    return submit


def _one_line(error: Exception) -> str:
    return " ".join(str(error).split()) or type(error).__name__


class Backend(QObject):
    """What the window and the menu show and can do. Everything that may take time goes through submit."""

    changed = pyqtSignal()

    def __init__(self, docker: DockerCli, ollama: OllamaClient, gaming: GamingMode,
                 read_host: Callable[[], HostInfo], read_gpu: Callable[[], GpuInfo | None], config: Config,
                 submit: Submit, open_url: Callable[[str], bool | None], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._docker = docker
        self._ollama = ollama
        self._gaming = gaming
        self._read_host = read_host
        self._read_gpu = read_gpu
        self._config = config
        self._submit = submit
        self._open_url = open_url
        self._snapshot: Snapshot | None = None
        self._installed: OllamaState | None = None  # the last answer that had every model
        self._view: dict = {}
        self._busy: list[str] = []
        self._settling: list[str] = []  # finished, but shown as busy until a reading shows what they did
        self._errors: dict[str, str] = {}
        self._window_open = False
        self._reading = False
        self._stale = False  # the reading in flight started too early to be shown
        self._late = False  # the next reading was due while one was in flight
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(REFRESH_CLOSED_MS)

    @pyqtProperty("QVariant", notify=changed)
    def view(self) -> dict:
        return self._view

    def view_busy(self) -> list[str]:
        return self._view["busy"] if self._view else list(self._busy)

    @pyqtSlot(bool)
    def setWindowOpen(self, is_open: bool) -> None:
        self._window_open = is_open
        self._timer.setInterval(REFRESH_OPEN_MS if is_open else REFRESH_CLOSED_MS)
        if is_open:
            self._refresh_from_now()
        else:
            self._errors.clear()  # they have been seen; what fails from now on shows at the next opening
            self._rebuild()

    @pyqtSlot()
    def refresh(self) -> None:
        if self._reading:
            self._late = True
            return
        self._reading = True
        self._late = False
        every_model = self._window_open or self._installed is None
        self._submit(partial(collect, self._docker, self._ollama, self._read_host, self._read_gpu, self._window_open,
                             every_model),
                     partial(self._reading_done, every_model))

    @pyqtSlot(str, str)
    def containerAction(self, name: str, action: str) -> None:
        self._act(f"container:{name}", "docker", partial(self._if_awake, self._docker.container_action, name, action))

    @pyqtSlot(str, str)
    def projectAction(self, project: str, action: str) -> None:
        self._act(f"project:{project}", "docker", partial(self._if_awake, self._docker.project_action, project, action))

    @pyqtSlot()
    def startDocker(self) -> None:
        self._act("docker", "docker", self._docker.wake)

    @pyqtSlot(str)
    def loadModel(self, name: str) -> None:
        self._act(f"model:{name}", "ollama", partial(self._ollama.load, name))

    @pyqtSlot(str)
    def unloadModel(self, name: str) -> None:
        self._act(f"model:{name}", "ollama", partial(self._ollama.unload, name))

    @pyqtSlot()
    def unloadAll(self) -> None:
        self._act("ollama", "ollama", self._ollama.unload_all)

    @pyqtSlot()
    def enterGaming(self) -> None:
        # A container on its way up or down could be missed by the saved list and run during the game.
        if not any(key == "docker" or key.startswith(("container:", "project:")) for key in self._busy):
            self._act("gaming", "gaming", self._enter_gaming)

    @pyqtSlot()
    def leaveGaming(self) -> None:
        # A start does nothing to a container that is still stopping, so it would end up stopped and off the list.
        if not any(key.startswith(("container:", "project:")) for key in self._busy):
            self._act("gaming", "gaming", self._leave_gaming)

    @pyqtSlot()
    def openWebUi(self) -> None:
        url = self._config.webui_url
        try:
            error = f"Cannot open {url}" if self._open_url(url) is False else ""
        except Exception as failure:  # PyQt ends the app when an exception leaves a slot
            error = _one_line(failure)
        self._errors["gaming"] = error  # shown in the footer, where the button is
        self._rebuild()

    @pyqtSlot(str)
    def menuAction(self, item_id: str) -> None:
        """Takes the ids of view.menu_items and ignores the ones that are not the backend's."""
        slots = {"gaming:enter": self.enterGaming, "gaming:leave": self.leaveGaming,
                 "ollama:unload_all": self.unloadAll, "webui": self.openWebUi}
        if item_id in slots:
            slots[item_id]()
        elif item_id.startswith("project:"):
            name, _, action = item_id.removeprefix("project:").rpartition(":")  # a name may contain ":"
            if name and action in ACTIONS:
                self.projectAction(name, action)

    def _act(self, key: str, section: str, job: Callable[[], object]) -> None:
        if key in self._busy or "gaming" in self._busy:
            return
        self._busy.append(key)
        self._errors[section] = ""
        self._rebuild()
        self._submit(job, partial(self._action_done, key, section))

    def _action_done(self, key: str, section: str, _result: object, error: Exception | None) -> None:
        self._busy.remove(key)
        self._settling.append(key)
        if error is not None:
            self._errors[section] = _one_line(error)
        self._rebuild()
        self._refresh_from_now()

    def _refresh_from_now(self) -> None:
        """Like refresh, but a reading in flight does not count: another one follows it."""
        self._stale = self._reading
        self.refresh()

    def _reading_done(self, every_model: bool, snapshot: Snapshot | None, error: Exception | None) -> None:
        self._reading = False
        if self._stale:
            self._refresh_from_now()
            return
        if error is not None:
            print(f"personalcontrols: reading failed: {error!r}", file=sys.stderr)
        else:
            self._snapshot = self._with_every_model(snapshot, every_model)
            self._reconcile(snapshot)
        self._settling.clear()
        self._rebuild()
        if self._late and self._window_open:  # else a reading of just over 2 s would halve the pace
            self.refresh()

    def _with_every_model(self, snapshot: Snapshot, every_model: bool) -> Snapshot:
        """Completes a light reading, so that no rows appear under the pointer just after the window opens."""
        if not snapshot.ollama.reachable:
            return snapshot
        if every_model:
            self._installed = snapshot.ollama
            return snapshot
        return replace(snapshot, ollama=with_installed(snapshot.ollama, self._installed))

    def _reconcile(self, snapshot: Snapshot) -> None:
        # Without a container list it would seem that none of the saved containers exists any more.
        if "gaming" in self._busy or not snapshot.docker_active or snapshot.docker_error:
            return
        try:
            # Right after a gaming action the error says what that action could not do, so it stays.
            if self._gaming.reconcile(snapshot.containers) and "gaming" not in self._settling:
                self._errors["gaming"] = ""
        except Exception as error:  # PyQt ends the app when an exception leaves a callback
            self._errors["gaming"] = _one_line(error)

    def _rebuild(self) -> None:
        if self._snapshot is not None:
            busy = list(dict.fromkeys(self._busy + self._settling))  # a key that started again is in both
            try:
                self._view = build_view(self._snapshot, self._gaming.saved(), busy, self._errors)
            except Exception as error:  # every slot and callback comes through here; the previous view stays
                print(f"personalcontrols: view failed: {error!r}", file=sys.stderr)
        self.changed.emit()

    # The rest runs in jobs, off the interface thread.

    def _if_awake(self, docker_action: Callable[[str, str], None], name: str, action: str) -> None:
        if not self._docker.engine_active():  # any docker command would wake it
            raise CmdError("The Docker engine is not running.")
        docker_action(name, action)

    def _enter_gaming(self) -> None:
        try:
            self._gaming.enter()
        except NothingRunning:
            raise CmdError("Nothing is running.") from None

    def _leave_gaming(self) -> None:
        missing = self._gaming.leave()
        if missing:
            raise CmdError(f"No longer exists: {', '.join(missing)}")
