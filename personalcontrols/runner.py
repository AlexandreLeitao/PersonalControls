import subprocess
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class CmdResult:
    returncode: int
    stdout: str
    stderr: str


Run = Callable[[list[str], float], CmdResult]


class CmdError(Exception):
    """A command failed; the text is one line that can be shown to the user."""


def run(cmd: list[str], timeout: float) -> CmdResult:
    """Never raises: 127 means the command could not start, 124 that it timed out."""
    try:
        done = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return CmdResult(124, "", f"{cmd[0]} timed out after {timeout:g} s")
    except OSError as error:
        return CmdResult(127, "", f"{cmd[0]}: {error.strerror}")
    except ValueError as error:  # an argument that cannot be passed on, such as one with a null byte
        return CmdResult(127, "", f"{cmd[0]}: {error}")
    return CmdResult(done.returncode, done.stdout, done.stderr)


def check(result: CmdResult) -> CmdResult:
    if result.returncode != 0:
        lines = [line.strip() for line in result.stderr.splitlines() if line.strip()]
        raise CmdError(lines[-1] if lines else f"exit code {result.returncode}")
    return result
