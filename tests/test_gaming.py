import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from personalcontrols.docker_cli import Container, Stat, not_stopped
from personalcontrols.gaming import GamingMode, NothingRunning, Saved
from personalcontrols.gpu import GpuInfo
from personalcontrols.ollama import Model, OllamaError, OllamaState
from personalcontrols.runner import CmdError


class FakeDocker:
    """DockerCli without docker. Actions are logged; readings are not. Set fail_on to the start of a
    log entry, or to "containers", "inspect" or "stats", to make that call fail without any effect.
    The names in with_rm were started with --rm, and those in one_off with "docker compose run"."""

    def __init__(self, log, containers):
        self.log = log
        self.active = True
        self.fail_on = None
        self.with_rm = set()
        self.one_off = set()
        self._containers = {container.name: container for container in containers}

    def add(self, container):
        self._containers[container.name] = container

    def remove(self, name):
        del self._containers[name]

    def start(self, name):
        self._set_running([name], True)

    def stop_all(self):
        self._set_running(list(self._containers), False)

    def engine_active(self):
        return self.active

    def wake(self):
        self._act("wake")
        self.active = True

    def containers(self):
        self._fail_if_asked("containers")
        return sorted(self._containers.values(), key=lambda container: container.name)

    def stats(self):
        self._fail_if_asked("stats")
        return {name: Stat(1.0, 1000) for name, container in self._containers.items() if container.running}

    def deleted_by_stop(self, names):
        self._fail_if_asked("inspect")
        return [name for name in names if name in self.with_rm]

    def container_action(self, name, action):
        if action == "stop" and name in self.with_rm:
            raise CmdError(not_stopped([name]))
        self._act(f"container {action} {name}")
        self._set_running([name], action != "stop")

    def project_action(self, project, action):
        self._act(f"project {action} {project}")
        members = {container.name for container in self._containers.values() if container.project == project}
        self._set_running(members - self.one_off, action != "stop")

    def start_many(self, names):
        self._act(" ".join(["start_many", *names]))
        self._set_running(names, True)

    def _act(self, entry):
        self.log.append(entry)
        self._fail_if_asked(entry)

    def _fail_if_asked(self, entry):
        if self.fail_on is not None and entry.startswith(self.fail_on):
            raise CmdError("Error response from daemon: boom")

    def _set_running(self, names, running):
        for name in names:
            state = "running" if running else "exited"
            self._containers[name] = replace(self._containers[name], running=running, state=state)


class FakeOllama:
    """OllamaClient without Ollama. Actions are logged; readings are not. Set fail to the error that
    every action should raise."""

    def __init__(self, log, models=()):
        self.log = log
        self.reachable = True
        self.fail = None
        self._models = {model.name: model for model in models}

    def add(self, model):
        self._models[model.name] = model

    def state(self, full=True):
        if not self.reachable:
            return OllamaState(False, "", ())
        if full:
            return OllamaState(True, "0.40.25", tuple(self._models.values()))
        loaded = tuple(replace(model, size_disk=0) for model in self._models.values() if model.loaded)
        return OllamaState(True, "", loaded)

    def load(self, name):
        self._act(f"load {name}")
        self._models[name] = replace(self._models[name], loaded=True, size_vram=1000, gpu_share=1.0, expires_in_s=300)

    def unload(self, name):
        self._act(f"unload {name}")
        self._set_unloaded([name])

    def unload_all(self):
        self._act("unload_all")
        self._set_unloaded(list(self._models))

    def _act(self, entry):
        self.log.append(entry)
        if self.fail is not None:
            raise self.fail

    def _set_unloaded(self, names):
        for name in names:
            self._models[name] = Model(name, self._models[name].size_disk, False, 0, 0.0, None)


def gpu(vram_used_mib):
    return GpuInfo(38, 62, vram_used_mib, 8192)


class GamingTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.dir / "state.json"
        self.log = []
        self.docker = FakeDocker(self.log, [
            Container("ollama", True, "aistack"),
            Container("open-webui", True, "aistack"),
            Container("scratch", True, ""),
        ])
        self.ollama = FakeOllama(self.log)
        self.read_gpu_values = [gpu(7424), gpu(924)]
        self.saved_at_settle = None
        self.gaming = self.gaming_mode(self.path)
        self.log_state_writes()

    def gaming_mode(self, path):
        return GamingMode(path, self.docker, self.ollama, lambda: self.read_gpu_values.pop(0), self.settle)

    def settle(self):
        self.log.append("settle")
        self.saved_at_settle = self.gaming.saved()

    def log_state_writes(self):
        real_replace = os.replace

        def logged_replace(source, target):
            real_replace(source, target)
            self.log.append("state-written")

        self.enterContext(patch("personalcontrols.gaming.os.replace", logged_replace))


class EnterTest(GamingTestCase):
    def test_enter_saves_then_stops_everything(self):
        saved = self.gaming.enter()       # ollama+open-webui in aistack, scratch standalone, all running
        self.assertEqual(saved, Saved(("ollama", "open-webui", "scratch"), 6500, 3000))
        self.assertEqual(self.log, ["state-written", "unload_all", "project stop aistack",
                                    "container stop scratch", "settle", "state-written"])
        self.assertEqual(json.loads(self.path.read_text())["containers"], ["ollama", "open-webui", "scratch"])

    def test_enter_with_nothing_running(self):
        self.docker.stop_all()
        with self.assertRaises(NothingRunning):
            self.gaming.enter()
        self.assertFalse(self.path.exists())

    def test_enter_survives_ollama_down_and_no_gpu(self):
        self.ollama.fail = OllamaError("Ollama is not answering")
        self.read_gpu_values = [None, None]
        self.assertIsNone(self.gaming.enter().freed_vram_mib)

    def test_enter_reports_a_failed_stop_but_keeps_the_list(self):
        self.docker.fail_on = "project stop aistack"
        with self.assertRaises(CmdError):
            self.gaming.enter()
        self.assertIn("container stop scratch", self.log)
        self.assertEqual(self.gaming.saved().containers, ("ollama", "open-webui", "scratch"))

    def test_enter_runs_no_docker_command_while_the_engine_sleeps(self):
        self.docker.active = False
        with (patch.object(self.docker, "containers") as containers, patch.object(self.docker, "stats") as stats,
              self.assertRaises(NothingRunning)):
            self.gaming.enter()
        containers.assert_not_called()
        stats.assert_not_called()
        self.assertEqual(self.log, [])
        self.assertFalse(self.path.exists())

    def test_the_file_holds_the_result_and_nothing_else_is_left(self):
        self.gaming.enter()
        self.assertEqual(json.loads(self.path.read_text()), {
            "containers": ["ollama", "open-webui", "scratch"], "freed_vram_mib": 6500, "freed_ram_bytes": 3000})
        self.assertEqual(os.listdir(self.dir), ["state.json"])
        self.assertEqual(self.gaming.saved(), Saved(("ollama", "open-webui", "scratch"), 6500, 3000))

    def test_freed_video_memory_is_unknown_until_the_containers_stopped(self):
        self.gaming.enter()
        self.assertEqual(self.saved_at_settle, Saved(("ollama", "open-webui", "scratch"), None, 3000))

    def test_enter_creates_the_state_folder(self):
        gaming = self.gaming_mode(self.dir / "state" / "personalcontrols" / "state.json")
        saved = gaming.enter()
        self.assertEqual(gaming.saved(), saved)

    def test_nothing_stops_when_the_list_cannot_be_saved(self):
        (self.dir / "file").write_text("")
        with self.assertRaises(OSError):
            self.gaming_mode(self.dir / "file" / "state.json").enter()
        self.assertEqual(self.log, [])

    def test_the_list_is_on_disk_before_anything_stops(self):
        real_fsync = os.fsync

        def logged_fsync(descriptor):
            real_fsync(descriptor)
            target = Path(os.readlink(f"/proc/self/fd/{descriptor}"))
            if target.samefile(self.dir):
                self.log.append("folder synced")
            else:
                self.log.append(f"synced {' '.join(json.loads(target.read_text())['containers'])}")

        with patch("personalcontrols.gaming.os.fsync", logged_fsync):
            self.gaming.enter()
        self.assertEqual(self.log[:5], ["synced ollama open-webui scratch", "state-written", "folder synced",
                                        "unload_all", "project stop aistack"])

    def test_nothing_stops_when_docker_cannot_be_read(self):
        for reading in ("containers", "inspect", "stats"):
            with self.subTest(reading):
                self.docker.fail_on = reading
                with self.assertRaises(CmdError):
                    self.gaming.enter()
                self.assertEqual(self.log, [])
                self.assertFalse(self.path.exists())

    def test_stopped_containers_are_not_saved(self):
        self.docker.add(Container("old", False, ""))
        self.docker.add(Container("aistack-old", False, "aistack"))
        self.assertEqual(self.gaming.enter().containers, ("ollama", "open-webui", "scratch"))
        self.assertNotIn("container stop old", self.log)

    def test_each_project_stops_once_in_name_order_before_the_other_containers(self):
        self.docker.add(Container("a-single", True, ""))
        self.docker.add(Container("z-worker", True, "alpha"))
        self.docker.add(Container("b-web", True, "site"))
        self.gaming.enter()
        self.assertEqual([entry for entry in self.log if " stop " in entry], [
            "project stop aistack", "project stop alpha", "project stop site",
            "container stop a-single", "container stop scratch"])

    def test_every_failed_stop_is_reported(self):
        self.docker.add(Container("web", True, "site"))
        self.docker.fail_on = "project stop"
        with self.assertRaises(CmdError) as caught:
            self.gaming.enter()
        self.assertEqual(str(caught.exception), "Error response from daemon: boom; Error response from daemon: boom")
        self.assertEqual(self.log[-3:], ["container stop scratch", "settle", "state-written"])
        self.assertEqual(self.gaming.saved().freed_vram_mib, 6500)

    def test_a_container_that_docker_would_delete_keeps_running(self):
        self.docker.with_rm = {"scratch", "tmp-1"}
        self.docker.add(Container("tmp-1", True, "aistack")); self.docker.one_off = {"tmp-1"}
        with self.assertRaises(CmdError) as caught:
            self.gaming.enter()
        self.assertEqual(str(caught.exception), not_stopped(["scratch", "tmp-1"]))
        self.assertEqual(self.log, ["state-written", "unload_all", "project stop aistack", "settle", "state-written"])
        self.assertEqual(self.gaming.saved(), Saved(("ollama", "open-webui"), 6500, 2000))
        self.assertEqual([c.name for c in self.docker.containers() if c.running], ["scratch", "tmp-1"])

    def test_a_container_that_keeps_running_is_reported_after_the_failed_stops(self):
        self.docker.with_rm = {"scratch"}
        self.docker.fail_on = "project stop"
        with self.assertRaises(CmdError) as caught:
            self.gaming.enter()
        self.assertEqual(str(caught.exception), f"Error response from daemon: boom; {not_stopped(['scratch'])}")

    def test_nothing_changes_when_docker_would_delete_everything_that_runs(self):
        self.docker.stop_all(); self.docker.start("scratch")
        self.docker.with_rm = {"scratch"}
        with self.assertRaises(CmdError) as caught:
            self.gaming.enter()
        self.assertEqual(str(caught.exception), not_stopped(["scratch"]))
        self.assertEqual(self.log, [])
        self.assertFalse(self.path.exists())

    def test_what_a_project_stop_leaves_running_is_stopped_by_name(self):
        self.docker.add(Container("aistack-web-run-1", True, "aistack"))
        self.docker.one_off = {"aistack-web-run-1"}
        self.assertEqual(self.gaming.enter().containers, ("aistack-web-run-1", "ollama", "open-webui", "scratch"))
        self.assertEqual([entry for entry in self.log if " stop " in entry], [
            "project stop aistack", "container stop aistack-web-run-1", "container stop scratch"])
        self.assertEqual([c.name for c in self.docker.containers() if c.running], [])

    def test_a_failed_stop_of_what_a_project_left_running_is_reported(self):
        self.docker.add(Container("aistack-web-run-1", True, "aistack"))
        self.docker.one_off = {"aistack-web-run-1"}
        self.docker.fail_on = "container stop aistack-web-run-1"
        with self.assertRaises(CmdError) as caught:
            self.gaming.enter()
        self.assertEqual(str(caught.exception), "Error response from daemon: boom")
        self.assertIn("container stop scratch", self.log)
        self.assertIn("aistack-web-run-1", self.gaming.saved().containers)

    def test_the_containers_of_a_project_that_did_not_stop_are_not_tried_again(self):
        self.docker.fail_on = "project stop aistack"
        with self.assertRaises(CmdError):
            self.gaming.enter()
        self.assertEqual([entry for entry in self.log if " stop " in entry],
                         ["project stop aistack", "container stop scratch"])

    def test_a_failed_reading_after_the_project_stops_is_reported_and_the_other_containers_stop(self):
        real_containers = self.docker.containers
        with patch.object(self.docker, "containers", side_effect=[real_containers(), CmdError("docker timed out")]):
            with self.assertRaises(CmdError) as caught:
                self.gaming.enter()
        self.assertEqual(str(caught.exception), "docker timed out")
        self.assertEqual([entry for entry in self.log if " stop " in entry],
                         ["project stop aistack", "container stop scratch"])

    def test_freed_video_memory(self):
        cases = (
            ([gpu(900), gpu(1000)], 0),
            ([gpu(900), gpu(900)], 0),
            ([None, gpu(924)], None),
            ([gpu(7424), None], None),
        )
        for readings, freed in cases:
            with self.subTest(readings):
                self.docker.start("scratch")
                self.read_gpu_values = list(readings)
                self.assertEqual(self.gaming.enter().freed_vram_mib, freed)

    def test_only_containers_with_a_reading_that_were_running_count_as_freed_ram(self):
        readings = {"ollama": Stat(1.0, 700), "scratch": Stat(1.0, 50), "just-started": Stat(1.0, 9000)}
        with patch.object(self.docker, "stats", return_value=readings):
            self.assertEqual(self.gaming.enter().freed_ram_bytes, 750)

    def test_entering_again_loses_no_saved_name(self):
        self.gaming.enter()
        self.docker.start("scratch")
        self.docker.add(Container("new", True, ""))
        self.read_gpu_values = [gpu(1000), gpu(900)]
        self.assertEqual(self.gaming.enter(), Saved(("new", "ollama", "open-webui", "scratch"), 100, 2000))

    def test_a_refused_enter_keeps_the_list(self):
        saved = self.gaming.enter()
        with self.assertRaises(NothingRunning):       # everything is stopped by now
            self.gaming.enter()
        self.docker.active = False
        with self.assertRaises(NothingRunning):
            self.gaming.enter()
        self.assertEqual(self.gaming.saved(), saved)


class LeaveTest(GamingTestCase):
    def test_leave_starts_exactly_the_saved_ones(self):
        self.docker.add(Container("old", False, ""))      # was already stopped before gaming mode
        self.gaming.enter()
        self.assertEqual(self.gaming.leave(), [])
        self.assertIn("start_many ollama open-webui scratch", self.log)
        self.assertIsNone(self.gaming.saved())

    def test_leave_wakes_a_sleeping_engine(self):
        self.gaming.enter(); self.docker.active = False; self.log.clear()
        self.gaming.leave()
        self.assertEqual(self.log[:2], ["wake", "start_many ollama open-webui scratch"])

    def test_leave_skips_removed_containers(self):
        self.gaming.enter(); self.docker.remove("scratch")
        self.assertEqual(self.gaming.leave(), ["scratch"])
        self.assertIn("start_many ollama open-webui", self.log)
        self.assertIsNone(self.gaming.saved())

    def test_leave_keeps_the_list_when_start_fails(self):
        self.gaming.enter(); self.docker.fail_on = "start_many"
        with self.assertRaises(CmdError):
            self.gaming.leave()
        self.assertIsNotNone(self.gaming.saved())

    def test_leave_does_not_wake_an_active_engine(self):
        self.gaming.enter()
        self.log.clear()
        self.gaming.leave()
        self.assertEqual(self.log, ["start_many ollama open-webui scratch"])

    def test_leave_starts_nothing_when_no_saved_container_is_left(self):
        self.gaming.enter()
        self.log.clear()
        for name in ("ollama", "open-webui", "scratch"):
            self.docker.remove(name)
        self.assertEqual(self.gaming.leave(), ["ollama", "open-webui", "scratch"])
        self.assertEqual(self.log, [])
        self.assertIsNone(self.gaming.saved())

    def test_leave_keeps_the_list_when_docker_does_not_answer(self):
        saved = self.gaming.enter()
        self.docker.active = False
        for call in ("wake", "containers"):
            with self.subTest(call):
                self.docker.fail_on = call
                with self.assertRaises(CmdError):
                    self.gaming.leave()
                self.assertEqual(self.gaming.saved(), saved)

    def test_leave_without_a_saved_list_does_not_touch_docker(self):
        self.docker.active = False
        with patch.object(self.docker, "containers") as containers:
            self.assertEqual(self.gaming.leave(), [])
        containers.assert_not_called()
        self.assertEqual(self.log, [])


class ReconcileTest(GamingTestCase):
    def test_reconcile(self):
        self.gaming.enter()
        self.assertFalse(self.gaming.reconcile(self.docker.containers()))     # all stopped
        self.docker.start("ollama")
        self.assertFalse(self.gaming.reconcile(self.docker.containers()))     # one of three
        self.docker.start("open-webui"); self.docker.start("scratch")
        self.assertTrue(self.gaming.reconcile(self.docker.containers()))
        self.assertIsNone(self.gaming.saved())

    def test_reconcile_without_a_saved_list(self):
        self.assertIs(self.gaming.reconcile(self.docker.containers()), False)
        self.assertIs(self.gaming.reconcile([]), False)

    def test_reconcile_clears_when_no_saved_container_is_left(self):
        self.gaming.enter()
        self.assertIs(self.gaming.reconcile([Container("other", False, "")]), True)
        self.assertIsNone(self.gaming.saved())

    def test_reconcile_looks_only_at_saved_containers_that_exist(self):
        saved = self.gaming.enter()
        self.docker.remove("scratch")
        self.docker.add(Container("other", True, ""))
        self.docker.start("ollama")
        self.assertIs(self.gaming.reconcile(self.docker.containers()), False)
        self.assertEqual(self.gaming.saved(), saved)
        self.docker.start("open-webui")
        self.docker.add(Container("other", False, ""))
        self.assertIs(self.gaming.reconcile(self.docker.containers()), True)
        self.assertIsNone(self.gaming.saved())


class SavedTest(GamingTestCase):
    def test_broken_state_file_counts_as_absent(self):
        for text in ("", "{", "[]", '{"containers": "ollama"}', '{"containers": [1, 2]}', "\x00"):
            self.path.write_text(text)
            self.assertIsNone(self.gaming.saved())
        self.assertEqual(self.gaming.leave(), [])

    def test_no_state_file(self):
        self.assertIsNone(self.gaming.saved())
        self.assertIsNone(self.gaming_mode(self.dir / "no-folder" / "state.json").saved())

    def test_state_file_is_read(self):
        self.path.write_text(
            '{"containers": ["ollama", "open-webui"], "freed_vram_mib": 6500, "freed_ram_bytes": 3328599654}')
        self.assertEqual(self.gaming.saved(), Saved(("ollama", "open-webui"), 6500, 3328599654))
        self.path.write_text('{"containers": ["ollama"], "freed_vram_mib": null, "freed_ram_bytes": 0}')
        self.assertEqual(self.gaming.saved(), Saved(("ollama",), None, 0))

    def test_one_wrong_value_makes_the_file_broken(self):
        good = {"containers": ["ollama"], "freed_vram_mib": 6500, "freed_ram_bytes": 3000}
        wrong = (
            {"containers": []}, {"containers": None}, {"containers": {"ollama": 1}}, {"containers": ["ollama", None]},
            {"freed_vram_mib": "6500"}, {"freed_vram_mib": 6500.5}, {"freed_vram_mib": True}, {"freed_vram_mib": []},
            {"freed_vram_mib": -1}, {"freed_vram_mib": 2**63}, {"freed_vram_mib": 10**400},
            {"freed_ram_bytes": None}, {"freed_ram_bytes": "3000"}, {"freed_ram_bytes": 0.5}, {"freed_ram_bytes": True},
            {"freed_ram_bytes": -1}, {"freed_ram_bytes": 2**63}, {"freed_ram_bytes": 10**400},
        )
        for change in wrong:
            with self.subTest(change):
                self.path.write_text(json.dumps(good | change))
                self.assertIsNone(self.gaming.saved())

    def test_unreadable_state_file_counts_as_absent(self):
        for content in (b'{"containers": ["\xff"]}', b"[" * 100_000):
            with self.subTest(content[:20]):
                self.path.write_bytes(content)
                self.assertIsNone(self.gaming.saved())
        self.assertIsNone(self.gaming_mode(self.dir).saved())       # a folder in its place


if __name__ == "__main__":
    unittest.main()
