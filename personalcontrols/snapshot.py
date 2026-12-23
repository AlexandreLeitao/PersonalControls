from collections.abc import Callable, Sequence
from dataclasses import dataclass

from personalcontrols.docker_cli import Container, DockerCli, Stat
from personalcontrols.gpu import GpuInfo
from personalcontrols.host import HostInfo
from personalcontrols.ollama import OllamaClient, OllamaState
from personalcontrols.runner import CmdError


@dataclass(frozen=True)
class Snapshot:
    docker_active: bool
    docker_error: str  # "" when reading Docker worked
    containers: tuple[Container, ...]
    stats: dict[str, Stat]  # {} in a light reading
    host: HostInfo | None  # None in a light reading
    gpu: GpuInfo | None
    ollama: OllamaState


@dataclass(frozen=True)
class ProjectGroup:
    name: str  # "" for the group of containers without a project
    containers: tuple[Container, ...]


def collect(docker: DockerCli, ollama: OllamaClient, read_host: Callable[[], HostInfo],
            read_gpu: Callable[[], GpuInfo | None], full: bool, every_model: bool = False) -> Snapshot:
    """Never raises. Without full only what the tray colour needs is read, and with every_model all of Ollama."""
    docker_active = docker.engine_active()
    docker_error = ""
    containers: tuple[Container, ...] = ()
    stats: dict[str, Stat] = {}
    if docker_active:
        try:
            containers = tuple(docker.containers())
            if full:
                stats = docker.stats()
        except CmdError as error:
            # An empty text would say that the container list can be trusted.
            docker_error = str(error) or "docker failed without a reason"
    return Snapshot(
        docker_active=docker_active,
        docker_error=docker_error,
        containers=containers,
        stats=stats,
        host=_host_or_none(read_host) if full else None,
        gpu=read_gpu() if full else None,
        ollama=ollama.state(full or every_model),
    )


def _host_or_none(read_host: Callable[[], HostInfo]) -> HostInfo | None:
    try:
        return read_host()
    except Exception:  # psutil lets through whatever reading or parsing /proc raises
        return None


def tray_state(s: Snapshot) -> str:
    if any(model.loaded for model in s.ollama.models):
        return "amber"
    if any(container.running for container in s.containers):
        return "green"
    return "grey"


def group_projects(containers: Sequence[Container]) -> list[ProjectGroup]:
    """Projects by name, and last the containers without one."""
    names = sorted({container.project for container in containers}, key=lambda name: (name == "", name))
    return [ProjectGroup(name, tuple(c for c in containers if c.project == name)) for name in names]
