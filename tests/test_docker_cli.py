import unittest

from personalcontrols.docker_cli import Container, DockerCli, Stat, not_stopped, parse_size
from personalcontrols.runner import CmdError, CmdResult

PS = "ollama\trunning\taistack\nopen-webui\texited\taistack\nscratch\trunning\t\n"
STATS = "ollama\t4.20%\t2.473GiB / 31.26GiB\nscratch\t--\t0B / 0B\n"
INSPECT = ["docker", "inspect", "--format", "{{.Name}}\t{{.HostConfig.AutoRemove}}"]     # with a real tab
PORT_TAKEN = (
    "Error response from daemon: failed to set up container networking: driver failed programming external "
    "connectivity on endpoint open-webui (8a1f): Bind for 127.0.0.1:3000 failed: port is already allocated"
)


class FakeRun:
    """Records every (cmd, timeout) and answers with the queued results in order."""

    def __init__(self, *results):
        self.calls = []
        self._results = list(results)

    def __call__(self, cmd, timeout):
        self.calls.append((cmd, timeout))
        return self._results.pop(0)


class ReadingTest(unittest.TestCase):
    def test_engine_active(self):
        self.assertTrue(DockerCli(FakeRun(CmdResult(0, "active\n", ""))).engine_active())
        self.assertFalse(DockerCli(FakeRun(CmdResult(3, "inactive\n", ""))).engine_active())

    def test_engine_counts_as_inactive_when_systemctl_fails(self):
        failures = (
            CmdResult(127, "", "systemctl: No such file or directory"),
            CmdResult(124, "", "systemctl timed out after 5 s"),
            CmdResult(1, "", "Failed to connect to bus\n"),
            CmdResult(3, "activating\n", ""),
            CmdResult(0, "", ""),
        )
        for result in failures:
            with self.subTest(result):
                self.assertIs(DockerCli(FakeRun(result)).engine_active(), False)

    def test_containers(self):
        fake = FakeRun(CmdResult(0, PS, ""))
        self.assertEqual(DockerCli(fake).containers(), [
            Container("ollama", True, "aistack", "running"),
            Container("open-webui", False, "aistack", "exited"),
            Container("scratch", True, "", "running"),
        ])
        self.assertEqual(fake.calls[0][0][:3], ["docker", "ps", "-a"])

    def test_containers_are_sorted_by_name(self):
        ps = "web\trunning\tb\ndb\trunning\tb\ncache\trunning\ta\n"
        names = [c.name for c in DockerCli(FakeRun(CmdResult(0, ps, ""))).containers()]
        self.assertEqual(names, ["cache", "db", "web"])

    def test_only_the_running_state_counts_as_running(self):
        for state in ("created", "restarting", "paused", "removing", "exited", "dead"):
            with self.subTest(state):
                fake = FakeRun(CmdResult(0, f"x\t{state}\t\n", ""))
                self.assertEqual(DockerCli(fake).containers(), [Container("x", False, "", state)])

    def test_no_containers(self):
        self.assertEqual(DockerCli(FakeRun(CmdResult(0, "", ""))).containers(), [])

    def test_lines_without_every_column_are_skipped(self):
        ps = "\nodd line\nscratch\trunning\t\n"
        self.assertEqual(DockerCli(FakeRun(CmdResult(0, ps, ""))).containers(),
                         [Container("scratch", True, "", "running")])
        stats = "\nodd line\nscratch\t1.00%\t1GiB / 2GiB\n"
        self.assertEqual(DockerCli(FakeRun(CmdResult(0, stats, ""))).stats(), {"scratch": Stat(1.0, 1073741824)})

    def test_stats(self):
        s = DockerCli(FakeRun(CmdResult(0, STATS, ""))).stats()
        self.assertEqual(s["ollama"], Stat(4.2, 2655363531))
        self.assertEqual(s["scratch"], Stat(0.0, 0))
        self.assertEqual(DockerCli(FakeRun(CmdResult(0, "", ""))).stats(), {})

    def test_stats_without_a_reading_are_zero(self):
        s = DockerCli(FakeRun(CmdResult(0, "scratch\t--\t-- / --\n", ""))).stats()
        self.assertEqual(s, {"scratch": Stat(0.0, 0)})

    def test_parse_size(self):
        self.assertEqual([parse_size(t) for t in ("0B", "512kB", "647.4MiB", "1GiB", "1.5GB", "junk")],
                         [0, 512000, 678848102, 1073741824, 1500000000, 0])

    def test_parse_size_knows_every_unit(self):
        self.assertEqual([parse_size(t) for t in ("2B", "2kB", "2MB", "2GB", "2KiB", "2MiB", "2GiB")],
                         [2, 2000, 2000000, 2000000000, 2048, 2097152, 2147483648])

    def test_parse_size_gives_zero_for_anything_else(self):
        for text in ("", "--", "5", "MiB", "1.2.3MiB", "5 parsecs", "-1GiB"):
            with self.subTest(text):
                self.assertEqual(parse_size(text), 0)


class ActionTest(unittest.TestCase):
    def test_actions_build_commands(self):
        fake = FakeRun(*[CmdResult(0, "", "")] * 3)
        d = DockerCli(fake)
        d.container_action("ollama", "restart")
        d.project_action("aistack", "stop")
        d.start_many(["ollama", "open-webui"])
        self.assertEqual([c for c, _ in fake.calls], [
            ["docker", "restart", "ollama"],
            ["docker", "compose", "-p", "aistack", "stop"],
            ["docker", "start", "ollama", "open-webui"],
        ])

    def test_start_stop_and_restart_are_accepted(self):
        for action, first in (("start", []), ("stop", [[*INSPECT, "ollama"]]), ("restart", [])):
            with self.subTest(action):
                fake = FakeRun(*[CmdResult(0, "/ollama\tfalse\n", "")] * 3)
                DockerCli(fake).container_action("ollama", action)
                DockerCli(fake).project_action("aistack", action)
                self.assertEqual([c for c, _ in fake.calls], [
                    *first,
                    ["docker", action, "ollama"],
                    ["docker", "compose", "-p", "aistack", action],
                ])

    def test_only_three_actions_exist(self):
        d = DockerCli(FakeRun())
        for bad in ("down", "rm", "kill", "up"):
            with self.assertRaises(ValueError):
                d.container_action("ollama", bad)
            with self.assertRaises(ValueError):
                d.project_action("aistack", bad)

    def test_failed_action_raises_cmd_error(self):
        with self.assertRaises(CmdError):
            DockerCli(FakeRun(CmdResult(1, "", "Error response from daemon: boom\n"))).container_action("x", "stop")

    def test_a_stop_first_asks_whether_docker_would_delete_the_container(self):
        fake = FakeRun(CmdResult(0, "/ollama\tfalse\n", ""), CmdResult(0, "ollama\n", ""))
        DockerCli(fake).container_action("ollama", "stop")
        self.assertEqual(fake.calls, [([*INSPECT, "ollama"], 10), (["docker", "stop", "ollama"], 120)])

    def test_a_container_that_docker_would_delete_is_not_stopped(self):
        fake = FakeRun(CmdResult(0, "/db\ttrue\n", ""))
        with self.assertRaises(CmdError) as cm:
            DockerCli(fake).container_action("db", "stop")
        self.assertEqual(str(cm.exception),
                         "Not stopped: Docker would delete db, because it was started with --rm")
        self.assertEqual(fake.calls, [([*INSPECT, "db"], 10)])

    def test_nothing_stops_without_a_clear_answer(self):
        for answer in (CmdResult(1, "", "Error response from daemon: boom\n"),
                       CmdResult(124, "", "docker timed out after 10 s"),
                       CmdResult(0, "", ""), CmdResult(0, "/db\t<no value>\n", ""), CmdResult(0, "/db2\tfalse\n", "")):
            with self.subTest(answer):
                fake = FakeRun(answer)
                with self.assertRaises(CmdError):
                    DockerCli(fake).container_action("db", "stop")
                self.assertEqual([c for c, _ in fake.calls], [[*INSPECT, "db"]])

    def test_deleted_by_stop(self):
        fake = FakeRun(CmdResult(0, "/ollama\tfalse\n/db\ttrue\n/web\tfalse\n/tmp-1\ttrue\n", ""))
        self.assertEqual(DockerCli(fake).deleted_by_stop(["ollama", "db", "web", "tmp-1"]), ["db", "tmp-1"])

    def test_the_message_for_several_containers(self):
        self.assertEqual(not_stopped(["db", "tmp-1"]),
                         "Not stopped: Docker would delete db, tmp-1, because they were started with --rm")

    def test_failed_wake_raises_cmd_error(self):
        fake = FakeRun(CmdResult(1, "", "Cannot connect to the Docker daemon\n"))
        with self.assertRaises(CmdError) as cm:
            DockerCli(fake).wake()
        self.assertEqual(str(cm.exception), "Cannot connect to the Docker daemon")

    def start_errors(self, stderr):
        """The error text of both ways to start a container, for the same docker output."""
        texts = []
        for start in (lambda d: d.container_action("open-webui", "start"),
                      lambda d: d.start_many(["open-webui", "ollama"])):
            with self.assertRaises(CmdError) as cm:
                start(DockerCli(FakeRun(CmdResult(1, "", stderr))))
            texts.append(str(cm.exception))
        return texts

    def test_failed_start_gives_the_reason_not_the_summary(self):
        for prefix in ("", "Error: "):
            with self.subTest(prefix):
                stderr = f"{PORT_TAKEN}\n{prefix}failed to start containers: open-webui\n"
                self.assertEqual(self.start_errors(stderr), [PORT_TAKEN] * 2)

    def test_failed_start_gives_every_reason_on_one_line(self):
        missing = "Error response from daemon: No such container: ollama"
        stderr = f"{PORT_TAKEN}\n{missing}\n\nfailed to start containers: open-webui, ollama\n"
        self.assertEqual(self.start_errors(stderr), [f"{PORT_TAKEN}; {missing}"] * 2)

    def test_failed_start_keeps_a_summary_that_stands_alone(self):
        summary = "failed to start containers: open-webui"
        self.assertEqual(self.start_errors(f"{summary}\n"), [summary] * 2)

    def test_failed_start_without_output_gives_the_exit_code(self):
        self.assertEqual(self.start_errors(""), ["exit code 1"] * 2)


class CommandTest(unittest.TestCase):
    COMMANDS = {
        "engine_active": (
            lambda d: d.engine_active(),
            ["systemctl", "is-active", "docker"], 5),
        "wake": (
            lambda d: d.wake(),
            ["docker", "info", "--format", "{{.ServerVersion}}"], 60),
        "containers": (
            lambda d: d.containers(),
            ["docker", "ps", "-a", "--format",
             r'{{.Names}}\t{{.State}}\t{{.Label "com.docker.compose.project"}}'], 10),
        "stats": (
            lambda d: d.stats(),
            ["docker", "stats", "--no-stream", "--format", r"{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"], 15),
        "deleted_by_stop": (
            lambda d: d.deleted_by_stop(["ollama", "open-webui"]),
            [*INSPECT, "ollama", "open-webui"], 10),
        "container_action": (                                  # a stop asks first, so it runs two commands
            lambda d: d.container_action("ollama", "restart"),
            ["docker", "restart", "ollama"], 120),
        "project_action": (
            lambda d: d.project_action("aistack", "restart"),
            ["docker", "compose", "-p", "aistack", "restart"], 120),
        "start_many": (
            lambda d: d.start_many(["ollama", "open-webui"]),
            ["docker", "start", "ollama", "open-webui"], 120),
    }

    def test_each_method_runs_one_exact_command_with_its_timeout(self):
        for name, (call, cmd, timeout) in self.COMMANDS.items():
            with self.subTest(name):
                fake = FakeRun(CmdResult(0, "", ""))
                call(DockerCli(fake))
                self.assertEqual(fake.calls, [(cmd, timeout)])

    def test_every_docker_command_raises_the_reason_it_failed(self):
        for name, (call, cmd, _) in self.COMMANDS.items():
            if cmd[0] != "docker":
                continue
            with self.subTest(name):
                with self.assertRaises(CmdError) as cm:
                    call(DockerCli(FakeRun(CmdResult(1, "", "Error response from daemon: boom\n"))))
                self.assertEqual(str(cm.exception), "Error response from daemon: boom")


if __name__ == "__main__":
    unittest.main()
