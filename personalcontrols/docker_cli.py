import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from personalcontrols.runner import CmdError, Run, check

ACTIONS = ("start", "stop", "restart")
ACTION_TIMEOUT = 120

# docker start ends a failure with this line, which names the containers but not the reason.
START_SUMMARY = ("failed to start containers:", "Error: failed to start containers:")

# docker ps and docker stats turn the \t in a format into a tab; docker inspect needs the tab itself.
PS_FORMAT = r'{{.Names}}\t{{.State}}\t{{.Label "com.docker.compose.project"}}'
STATS_FORMAT = r"{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"
INSPECT_FORMAT = "{{.Name}}\t{{.HostConfig.AutoRemove}}"

UNITS = {
    "B": 1,
    "kB": 1000, "MB": 1000**2, "GB": 1000**3,
    "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3,
}


@dataclass(frozen=True)
class Container:
    name: str
    running: bool
    project: str  # "" when the container belongs to no compose project
    state: str = ""  # docker's own word, such as "exited" or "restarting"


@dataclass(frozen=True)
class Stat:
    cpu_percent: float
    mem_bytes: int


def parse_size(text: str) -> int:
    """Bytes in a size as docker prints it, such as "647.4MiB"; 0 when it is not one."""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([A-Za-z]+)", text.strip())
    if match is None:
        return 0
    return round(float(match[1]) * UNITS.get(match[2], 0))


def _parse_percent(text: str) -> float:
    try:
        return float(text.removesuffix("%"))
    except ValueError:  # "--" while docker has no reading yet
        return 0.0


def not_stopped(names: Sequence[str]) -> str:
    """Why containers that were started with --rm keep running."""
    started = "it was started" if len(names) == 1 else "they were started"
    return f"Not stopped: Docker would delete {', '.join(names)}, because {started} with --rm"


def _rows(output: str) -> list[list[str]]:
    """The three columns of every line that has them."""
    rows = [line.split("\t", 2) for line in output.splitlines()]
    return [row for row in rows if len(row) == 3]


def _start_reasons(stderr: str) -> str:
    """Every reason docker start gave, on one line; its summary only when there is nothing else."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return "; ".join([line for line in lines if not line.startswith(START_SUMMARY)] or lines)


def _checked_action(action: str) -> str:
    if action not in ACTIONS:
        raise ValueError(f"unknown action: {action}")
    return action


class DockerCli:
    """Any docker command wakes a sleeping engine, so callers check engine_active() first."""

    def __init__(self, run: Run) -> None:
        self._run = run

    def engine_active(self) -> bool:
        return self._run(["systemctl", "is-active", "docker"], 5).stdout.strip() == "active"

    def wake(self) -> None:
        self._docker("info", "--format", "{{.ServerVersion}}", timeout=60)

    def containers(self) -> list[Container]:
        """Every container, stopped ones included, sorted by name."""
        output = self._docker("ps", "-a", "--format", PS_FORMAT, timeout=10)
        found = [Container(name, state == "running", project, state) for name, state, project in _rows(output)]
        return sorted(found, key=lambda container: container.name)

    def stats(self) -> dict[str, Stat]:
        """The load of the running containers, by container name."""
        output = self._docker("stats", "--no-stream", "--format", STATS_FORMAT, timeout=15)
        return {
            name: Stat(_parse_percent(cpu), parse_size(memory.partition("/")[0]))
            for name, cpu, memory in _rows(output)
        }

    def deleted_by_stop(self, names: Sequence[str]) -> list[str]:
        """Those of the names that docker deletes, with their anonymous volumes, as soon as they stop."""
        lines = self._docker("inspect", "--format", INSPECT_FORMAT, *names, timeout=10).splitlines()
        return [name for name in names if f"/{name}\tfalse" not in lines]  # to be safe, also one without an answer

    def container_action(self, name: str, action: str) -> None:
        if _checked_action(action) == "start":
            self.start_many([name])
            return
        if action == "stop" and self.deleted_by_stop([name]):
            raise CmdError(not_stopped([name]))
        self._docker(action, name, timeout=ACTION_TIMEOUT)

    def project_action(self, project: str, action: str) -> None:
        self._docker("compose", "-p", project, _checked_action(action), timeout=ACTION_TIMEOUT)

    def start_many(self, names: list[str]) -> None:
        result = self._run(["docker", "start", *names], ACTION_TIMEOUT)
        check(replace(result, stderr=_start_reasons(result.stderr)))

    def _docker(self, *args: str, timeout: float) -> str:
        return check(self._run(["docker", *args], timeout)).stdout
