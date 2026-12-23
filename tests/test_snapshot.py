import unittest

import psutil
from test_docker_cli import FakeRun

from personalcontrols.docker_cli import Container, DockerCli, Stat
from personalcontrols.gpu import GpuInfo
from personalcontrols.host import HostInfo
from personalcontrols.ollama import Model, OllamaState
from personalcontrols.runner import CmdError, CmdResult
from personalcontrols.snapshot import Snapshot, collect, group_projects, tray_state

CONTAINERS = [Container("ollama", True, "aistack"), Container("scratch", False, "")]
STATS = {"ollama": Stat(4.2, 1000)}
HOST = HostInfo(12.5, 600, 1000)
GPU = GpuInfo(38, 62, 924, 8192)
OLLAMA = OllamaState(True, "0.40.25", (Model("gemma4:e4b", 6600, False, 0, 0.0, None),))


class FakeDocker:
    """DockerCli without docker, with every call recorded. Set fail or fail_stats to the error that
    containers() or stats() should raise."""

    def __init__(self):
        self.calls = []
        self.active = True
        self.fail = None
        self.fail_stats = None

    def engine_active(self):
        self.calls.append("engine_active")
        return self.active

    def containers(self):
        self.calls.append("containers")
        if self.fail is not None:
            raise self.fail
        return list(CONTAINERS)

    def stats(self):
        self.calls.append("stats")
        if self.fail_stats is not None:
            raise self.fail_stats
        return dict(STATS)


class FakeOllama:
    """OllamaClient without Ollama, with the full argument of every state() call recorded."""

    def __init__(self):
        self.state_calls = []

    def state(self, full=True):
        self.state_calls.append(full)
        return OLLAMA


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.docker = FakeDocker()
        self.ollama = FakeOllama()
        self.pc_calls = []
        self.host_error = None

    def read_host(self):
        self.pc_calls.append("host")
        if self.host_error is not None:
            raise self.host_error
        return HOST

    def read_gpu(self):
        self.pc_calls.append("gpu")
        return GPU

    def test_sleeping_engine_is_never_touched(self):
        self.docker.active = False
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=True)
        self.assertEqual((s.docker_active, s.containers, s.stats), (False, (), {}))
        self.assertEqual(self.docker.calls, ["engine_active"])
        self.assertTrue(s.ollama.reachable)            # Ollama is still asked, it is found by address

    def test_sleeping_engine_is_not_an_error_and_the_pc_is_still_read(self):
        self.docker.active = False
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=True)
        self.assertEqual((s.docker_error, s.host, s.gpu), ("", HOST, GPU))

    def test_sleeping_engine_gets_no_docker_command(self):
        for full in (True, False):
            with self.subTest(full=full):
                run = FakeRun(CmdResult(3, "inactive\n", ""))
                collect(DockerCli(run), self.ollama, self.read_host, self.read_gpu, full=full)
                self.assertEqual([cmd for cmd, _ in run.calls], [["systemctl", "is-active", "docker"]])

    def test_full_reading(self):
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=True)
        self.assertEqual(self.docker.calls, ["engine_active", "containers", "stats"])
        self.assertIsNotNone(s.host); self.assertIsNotNone(s.gpu)
        self.assertEqual(self.ollama.state_calls, [True])

    def test_full_reading_carries_every_value(self):
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=True)
        self.assertEqual(s, Snapshot(True, "", tuple(CONTAINERS), STATS, HOST, GPU, OLLAMA))

    def test_light_reading(self):
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=False)
        self.assertEqual(self.docker.calls, ["engine_active", "containers"])
        self.assertEqual((s.host, s.gpu, s.stats), (None, None, {}))
        self.assertEqual(self.ollama.state_calls, [False])

    def test_light_reading_has_the_containers_and_leaves_the_pc_alone(self):
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=False)
        self.assertEqual((s.docker_active, s.docker_error, s.containers), (True, "", tuple(CONTAINERS)))
        self.assertEqual(s.ollama, OLLAMA)
        self.assertEqual(self.pc_calls, [])

    def test_light_reading_with_every_model_reads_nothing_else_in_full(self):
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=False, every_model=True)
        self.assertEqual(self.ollama.state_calls, [True])
        self.assertEqual(self.docker.calls, ["engine_active", "containers"])
        self.assertEqual((s.host, s.gpu, self.pc_calls), (None, None, []))

    def test_docker_error_is_reported_not_raised(self):
        self.docker.fail = CmdError("permission denied")
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=True)
        self.assertEqual((s.docker_error, s.containers), ("permission denied", ()))

    def test_failing_container_list_ends_the_docker_reading_only(self):
        self.docker.fail = CmdError("permission denied")
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=True)
        self.assertEqual(self.docker.calls, ["engine_active", "containers"])
        self.assertEqual(s, Snapshot(True, "permission denied", (), {}, HOST, GPU, OLLAMA))

    def test_docker_error_is_reported_in_a_light_reading(self):
        self.docker.fail = CmdError("permission denied")
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=False)
        self.assertEqual((s.docker_active, s.docker_error, s.containers), (True, "permission denied", ()))

    def test_failing_stats_keep_the_containers(self):
        self.docker.fail_stats = CmdError("docker timed out after 15 s")
        s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=True)
        self.assertEqual(s, Snapshot(True, "docker timed out after 15 s", tuple(CONTAINERS), {}, HOST, GPU, OLLAMA))

    def test_docker_error_is_never_empty_after_a_failure(self):
        for name in ("fail", "fail_stats"):
            with self.subTest(name):
                self.docker = FakeDocker()
                setattr(self.docker, name, CmdError(""))
                s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=True)
                self.assertNotEqual(s.docker_error, "")

    def test_failing_host_reading_gives_none(self):
        for error in (psutil.AccessDenied(), OSError("no /proc"), RuntimeError("no reading")):
            with self.subTest(repr(error)):
                self.host_error = error
                s = collect(self.docker, self.ollama, self.read_host, self.read_gpu, full=True)
                self.assertEqual(s, Snapshot(True, "", tuple(CONTAINERS), STATS, None, GPU, OLLAMA))


class TrayStateTest(unittest.TestCase):
    def snap(self, running=False, loaded=False, docker_active=True):
        containers = (Container("ollama", running, "aistack"), Container("scratch", False, "")) if docker_active else ()
        models = (Model("gemma4:e4b", 6600, loaded, 0, 0.0, None), Model("alpha:7b", 4700, False, 0, 0.0, None))
        return Snapshot(docker_active, "", containers, {}, None, None, OllamaState(True, "", models))

    def test_tray_state(self):
        self.assertEqual(tray_state(self.snap(running=True, loaded=True)), "amber")
        self.assertEqual(tray_state(self.snap(running=False, loaded=True)), "amber")
        self.assertEqual(tray_state(self.snap(running=True, loaded=False)), "green")
        self.assertEqual(tray_state(self.snap(running=False, loaded=False)), "grey")
        self.assertEqual(tray_state(self.snap(docker_active=False, loaded=False)), "grey")

    def test_model_loaded_outside_docker_is_amber(self):
        self.assertEqual(tray_state(self.snap(docker_active=False, loaded=True)), "amber")


class GroupProjectsTest(unittest.TestCase):
    def test_group_projects(self):
        groups = group_projects([Container("z", True, ""), Container("b", True, "web"),
                                 Container("a", False, "aistack"), Container("c", True, "aistack")])
        self.assertEqual([(g.name, [c.name for c in g.containers]) for g in groups],
                         [("aistack", ["a", "c"]), ("web", ["b"]), ("", ["z"])])

    def test_there_are_no_empty_groups(self):
        self.assertEqual(group_projects([]), [])
        self.assertEqual([g.name for g in group_projects([Container("a", True, "aistack")])], ["aistack"])
        self.assertEqual([g.name for g in group_projects([Container("z", True, "")])], [""])


if __name__ == "__main__":
    unittest.main()
