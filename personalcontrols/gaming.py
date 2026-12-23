import json
import os
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from personalcontrols.docker_cli import Container, DockerCli, not_stopped
from personalcontrols.gpu import GpuInfo
from personalcontrols.ollama import OllamaClient, OllamaError
from personalcontrols.runner import CmdError


@dataclass(frozen=True)
class Saved:
    containers: tuple[str, ...]
    freed_vram_mib: int | None  # None until the containers stopped, or without a GPU reading
    freed_ram_bytes: int


def _is_amount(value: object) -> bool:
    return type(value) is int and 0 <= value < 2**63  # the view cannot turn every larger number into text


class NothingRunning(Exception):
    """There is no running container, so there is nothing to stop."""


class GamingMode:
    """Gaming mode is on while the state file exists. That file is the only record of what to start again."""

    def __init__(self, state_path: Path, docker: DockerCli, ollama: OllamaClient,
                 read_gpu: Callable[[], GpuInfo | None],
                 settle: Callable[[], None] = lambda: time.sleep(1.0)) -> None:
        self._state_path = state_path
        self._docker = docker
        self._ollama = ollama
        self._read_gpu = read_gpu
        self._settle = settle

    def saved(self) -> Saved | None:
        """Never raises: a broken state file counts as absent."""
        try:
            values = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):  # ValueError covers bad JSON and bad UTF-8
            return None
        if not isinstance(values, dict):
            return None
        names, vram, ram = (values.get(key) for key in ("containers", "freed_vram_mib", "freed_ram_bytes"))
        if not isinstance(names, list) or not names or not all(isinstance(name, str) for name in names):
            return None
        if not _is_amount(ram) or (vram is not None and not _is_amount(vram)):
            return None
        return Saved(tuple(names), vram, ram)

    def enter(self) -> Saved:
        """Raises CmdError when a container did not stop; the others are stopped and the list is kept.
        A container that docker would delete is not stopped and not in the list."""
        if not self._docker.engine_active():
            raise NothingRunning
        running = [container for container in self._docker.containers() if container.running]
        if not running:
            raise NothingRunning
        left_running = self._docker.deleted_by_stop([container.name for container in running])
        to_stop = [container for container in running if container.name not in left_running]
        if not to_stop:
            raise CmdError(not_stopped(left_running))
        before = self._read_gpu()
        stats = self._docker.stats()
        names = {container.name for container in to_stop}
        freed_ram = sum(stat.mem_bytes for name, stat in stats.items() if name in names)

        # An earlier list is there when a stop failed and the user tries again; its names must not get lost.
        earlier = self.saved()
        if earlier is not None:
            names.update(earlier.containers)
        saved = Saved(tuple(sorted(names)), None, freed_ram)
        self._write(saved)

        with suppress(OllamaError):
            self._ollama.unload_all()
        failures = self._stop(to_stop)
        if left_running:
            failures.append(not_stopped(left_running))
        self._settle()
        after = self._read_gpu()
        if before is not None and after is not None:
            saved = replace(saved, freed_vram_mib=max(0, before.vram_used_mib - after.vram_used_mib))
        self._write(saved)
        if failures:
            raise CmdError("; ".join(failures))
        return saved

    def leave(self) -> list[str]:
        """Starts the saved containers and returns the names of those that no longer exist."""
        saved = self.saved()
        if saved is None:
            return []
        if not self._docker.engine_active():
            self._docker.wake()
        existing = {container.name for container in self._docker.containers()}
        to_start = [name for name in saved.containers if name in existing]
        if to_start:
            self._docker.start_many(to_start)
        self._clear()
        return [name for name in saved.containers if name not in existing]

    def reconcile(self, containers: Sequence[Container]) -> bool:
        """Ends gaming mode, and returns True, when no saved container is left to start."""
        saved = self.saved()
        if saved is None:
            return False
        if any(container.name in saved.containers and not container.running for container in containers):
            return False
        self._clear()
        return True

    def _stop(self, to_stop: list[Container]) -> list[str]:
        """Tries every stop and returns the messages of the ones that failed."""
        failures = []
        failed_projects = []
        for project in sorted({container.project for container in to_stop if container.project}):
            try:
                self._docker.project_action(project, "stop")
            except CmdError as error:
                failures.append(str(error))
                failed_projects.append(project)
        try:
            # Compose leaves the containers of "docker compose run" running.
            running = [container.name for container in self._docker.containers() if container.running]
        except CmdError as error:
            failures.append(str(error))
            running = [container.name for container in to_stop if not container.project]
        for container in to_stop:
            if container.name in running and container.project not in failed_projects:
                try:
                    self._docker.container_action(container.name, "stop")
                except CmdError as error:
                    failures.append(str(error))
        return failures

    def _write(self, saved: Saved) -> None:
        """Replaces the file in one step, so neither a reader nor a failed write leaves half a list.
        Returns once the list is on disk, so a power cut after the containers stopped does not lose it."""
        folder = self._state_path.parent
        folder.mkdir(parents=True, exist_ok=True)
        temporary = self._state_path.with_name(self._state_path.name + ".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            file.write(json.dumps(asdict(saved)))
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, self._state_path)
        descriptor = os.open(folder, os.O_RDONLY)  # the new name is on disk only once its folder is
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _clear(self) -> None:
        self._state_path.unlink(missing_ok=True)
