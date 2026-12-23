import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import contextlib
import io
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6 import sip
from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication
from test_gaming import FakeDocker, FakeOllama, gpu

from personalcontrols.backend import Backend, thread_pool_submit
from personalcontrols.config import Config
from personalcontrols.docker_cli import Container, not_stopped
from personalcontrols.gaming import GamingMode
from personalcontrols.host import HostInfo
from personalcontrols.ollama import Model, OllamaError, OllamaState


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


def sync(job, callback):
    try:
        result = job()
    except Exception as error:
        callback(None, error)
    else:
        callback(result, None)


class Held:
    """Keeps every job with its callback until it is released."""

    def __init__(self):
        self.jobs = []

    def __call__(self, job, callback):
        self.jobs.append((job, callback))

    def release(self, index=None):
        """Without an index all of them, including ones added meanwhile."""
        if index is not None:
            sync(*self.jobs.pop(index))
            return
        while self.jobs:
            sync(*self.jobs.pop(0))

    def run_early(self, index):
        """Runs the job now; its result lands when it is released."""
        job, callback = self.jobs[index]
        result = job()
        self.jobs[index] = (lambda: result, callback)


class BackendTestCase(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state.json"
        self.log = []
        self.docker = FakeDocker(self.log, [
            Container("ollama", True, "aistack"),
            Container("open-webui", True, "aistack"),
        ])
        self.ollama = FakeOllama(self.log, [
            Model("gemma4:e4b", 6600, True, 6500, 1.0, 240),
            Model("qwen3:8b", 5200, False, 0, 0.0, None),
        ])
        self.gaming = GamingMode(self.path, self.docker, self.ollama, lambda: gpu(924), settle=lambda: None)
        self.opened = []

    def backend(self, submit, open_url=None):
        return Backend(self.docker, self.ollama, self.gaming, lambda: HostInfo(12.0, 600, 1000), lambda: gpu(924),
                       Config(), submit, open_url or self.opened.append)

    def running(self, b):
        """The containers that the view shows, by name."""
        return {container["name"]: container["running"]
                for project in b.view["projects"] for container in project["containers"]}


class ReadingTest(BackendTestCase):
    def test_first_refresh_fills_the_view(self):
        b = self.backend(submit=sync)
        self.assertEqual(b.view, {})
        b.refresh()
        self.assertEqual(b.view["pill"], "Model loaded")

    def test_window_open_switches_to_full_readings(self):
        b = self.backend(submit=sync)
        b.refresh(); self.assertIsNone(b.view["host"])
        b.setWindowOpen(True); self.assertIsNotNone(b.view["host"])
        self.assertEqual(b._timer.interval(), 2000)
        b.setWindowOpen(False); self.assertEqual(b._timer.interval(), 10000)

    def test_the_timer_refreshes_from_the_start(self):
        held = Held(); b = self.backend(submit=held)
        self.assertTrue(b._timer.isActive())
        self.assertEqual(b._timer.interval(), 10000)
        self.assertEqual(held.jobs, [])
        b._timer.timeout.emit()
        self.assertEqual(len(held.jobs), 1)

    def test_refresh_does_nothing_during_a_reading(self):
        held = Held(); b = self.backend(submit=held)
        b.refresh(); b.refresh(); b._timer.timeout.emit()
        self.assertEqual(len(held.jobs), 1)
        held.release(0)
        self.assertEqual(held.jobs, [])                        # and the reading counted
        self.assertEqual(b.view["pill"], "Model loaded")
        b.refresh()
        self.assertEqual(len(held.jobs), 1)

    def test_a_tick_during_a_reading_of_the_open_window_is_made_up_for_once(self):
        held = Held(); b = self.backend(submit=held)
        b.setWindowOpen(True)
        b._timer.timeout.emit(); b._timer.timeout.emit()
        self.assertEqual(len(held.jobs), 1)                    # two readings never run at once
        held.release(0)
        self.assertIsNotNone(b.view["host"])                   # the slow reading counts all the same
        self.assertEqual(len(held.jobs), 1)
        held.release(0)
        self.assertEqual(held.jobs, [])

    def test_a_tick_that_leads_to_a_fresh_reading_is_not_made_up_for_as_well(self):
        held = Held(); b = self.backend(submit=held)
        b.setWindowOpen(True); b._timer.timeout.emit()
        b.containerAction("ollama", "stop"); held.release(1)   # the reading in flight is dropped
        held.release(0); held.release(0)
        self.assertEqual(self.running(b), {"ollama": False, "open-webui": True})
        self.assertEqual(held.jobs, [])

    def test_a_missed_tick_does_not_matter_once_the_window_is_closed(self):
        held = Held(); b = self.backend(submit=held)
        b.setWindowOpen(True); b._timer.timeout.emit(); b.setWindowOpen(False)
        held.release(0)
        self.assertEqual(held.jobs, [])

    def test_closing_the_window_goes_back_to_light_readings(self):
        b = self.backend(submit=sync)
        b.setWindowOpen(True); b.setWindowOpen(False)
        self.assertIsNotNone(b.view["host"])                   # closing alone reads nothing
        b.refresh()
        self.assertIsNone(b.view["host"])

    def test_a_light_reading_keeps_the_installed_models_and_the_version(self):
        b = self.backend(submit=sync)
        b.setWindowOpen(True); b.setWindowOpen(False)
        self.ollama.unload("gemma4:e4b"); self.ollama.load("qwen3:8b")         # as another program does
        b.refresh()
        self.assertIsNone(b.view["host"])
        self.assertEqual(b.view["ollama"]["header"], "Ollama · 0.40.25")
        self.assertEqual([(model["name"], model["loaded"]) for model in b.view["ollama"]["models"]],
                         [("qwen3:8b", True), ("gemma4:e4b", False)])

    def test_the_installed_models_are_read_while_closed_until_they_are_known(self):
        b = self.backend(submit=sync)
        with patch.object(self.ollama, "state", wraps=self.ollama.state) as state:
            self.ollama.reachable = False; b.refresh(); b.refresh()
            self.ollama.reachable = True; b.refresh(); b.refresh()
        self.assertEqual([call.args for call in state.call_args_list], [(True,), (True,), (True,), (False,)])
        self.assertEqual(len(b.view["ollama"]["models"]), 2)
        self.assertIsNone(b.view["host"])

    def test_the_installed_models_are_those_of_the_last_full_answer(self):
        b = self.backend(submit=sync); b.setWindowOpen(True)
        only = Model("new:1b", 800, False, 0, 0.0, None)
        with patch.object(self.ollama, "state", return_value=OllamaState(True, "0.41.0", (only,))):
            b.refresh()
        self.ollama.reachable = False
        for is_open in (True, False):                          # no answer says nothing about them
            b.setWindowOpen(is_open); b.refresh()
            self.assertEqual((b.view["ollama"]["reachable"], b.view["ollama"]["models"]), (False, []))
        self.ollama.reachable = True; b.refresh()
        self.assertEqual(b.view["ollama"]["header"], "Ollama · 0.41.0")
        self.assertEqual([model["name"] for model in b.view["ollama"]["models"]], ["gemma4:e4b", "new:1b"])

    def test_opening_the_window_during_a_light_reading_ends_with_a_full_one(self):
        held = Held(); b = self.backend(submit=held)
        b.refresh(); b.setWindowOpen(True)
        self.assertEqual(len(held.jobs), 1)
        held.release(0)
        self.assertEqual(b.view, {})                           # the light one is dropped
        self.assertEqual(len(held.jobs), 1)
        held.release()
        self.assertIsNotNone(b.view["host"])

    def test_a_reading_that_ends_in_an_error_keeps_the_view_and_the_next_one_counts(self):
        b = self.backend(submit=sync); b.refresh()
        before = b.view
        with patch.object(self.docker, "engine_active", side_effect=RuntimeError("odd")):
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                b.refresh()
        self.assertEqual(stderr.getvalue(), "personalcontrols: reading failed: RuntimeError('odd')\n")
        self.assertEqual(b.view, before)
        self.docker.stop_all(); b.refresh()
        self.assertEqual(self.running(b), {"ollama": False, "open-webui": False})

    def test_a_view_that_cannot_be_built_keeps_the_previous_one(self):
        b = self.backend(submit=sync); b.refresh()
        before, seen = b.view, []
        b.changed.connect(lambda: seen.append(b.view))
        self.docker.stop_all()
        with patch("personalcontrols.backend.build_view", side_effect=OverflowError("too large")):
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                b.refresh()
        self.assertEqual(stderr.getvalue(), "personalcontrols: view failed: OverflowError('too large')\n")
        self.assertEqual(b.view, before)
        self.assertEqual(seen, [before])
        b.refresh()
        self.assertEqual(self.running(b), {"ollama": False, "open-webui": False})

    def test_changed_is_emitted_for_every_new_view(self):
        held = Held(); b = self.backend(submit=held)
        seen = []
        b.changed.connect(lambda: seen.append((b.view.get("pill"), b.view_busy())))
        b.refresh(); self.assertEqual(seen, [])
        held.release(); self.assertEqual(seen, [("Model loaded", [])])
        b.unloadAll(); self.assertEqual(seen[1:], [("Model loaded", ["ollama"])])
        held.release(); self.assertEqual(seen[2:], [("Model loaded", ["ollama"]), ("Running", [])])

    def test_qml_can_read_the_view(self):
        b = self.backend(submit=sync); b.setWindowOpen(True)
        self.assertEqual(b.property("view"), b.view)


class ActionTest(BackendTestCase):
    def test_action_is_busy_until_done_then_refreshes(self):
        held = Held(); b = self.backend(submit=held)
        b.containerAction("ollama", "stop")
        self.assertEqual(b.view_busy(), ["container:ollama"])
        b.containerAction("ollama", "stop")                    # double click
        self.assertEqual(len(held.jobs), 1)
        held.release()
        self.assertEqual(b.view_busy(), [])
        self.assertEqual(self.docker.log.count("container stop ollama"), 1)

    def test_failure_shows_in_its_section_and_clears_on_retry(self):
        b = self.backend(submit=sync); self.docker.fail_on = "container stop ollama"
        b.containerAction("ollama", "stop")
        self.assertEqual(b.view["errors"]["docker"], "Error response from daemon: boom")
        self.docker.fail_on = None
        b.containerAction("ollama", "stop")
        self.assertEqual(b.view["errors"]["docker"], "")

    def test_closing_the_window_clears_every_error(self):
        b = self.backend(submit=sync, open_url=lambda url: False); b.setWindowOpen(True)
        self.docker.fail_on = "container stop ollama"; b.containerAction("ollama", "stop")
        self.ollama.fail = OllamaError("model not found"); b.unloadAll()
        b.openWebUi()
        self.assertEqual([bool(text) for text in b.view["errors"].values()], [True] * 3)
        b.setWindowOpen(False)
        self.assertEqual(b.view["errors"], {"docker": "", "ollama": "", "gaming": ""})

    def test_an_error_from_the_menu_is_there_when_the_window_opens(self):
        held = Held(); b = self.backend(submit=held)
        self.docker.fail_on = "project stop"
        for moment in ("before", "during", "after"):           # the window closes before, during or never
            with self.subTest(moment):
                b.setWindowOpen(moment != "before"); held.release()
                b.menuAction("project:aistack:stop")
                if moment == "during":
                    b.setWindowOpen(False)
                held.release()
                b.setWindowOpen(True); held.release()
                self.assertEqual(b.view["errors"]["docker"], "Error response from daemon: boom")

    def test_a_container_that_docker_would_delete_is_an_error_in_its_section(self):
        self.docker.with_rm = {"ollama"}
        b = self.backend(submit=sync); b.containerAction("ollama", "stop")
        self.assertEqual(b.view["errors"]["docker"], not_stopped(["ollama"]))
        self.assertEqual(self.running(b), {"ollama": True, "open-webui": True})
        self.assertEqual(self.log, [])

    def test_every_action_has_its_key_its_section_and_its_effect(self):
        cases = (
            (lambda b: b.containerAction("ollama", "stop"), "container:ollama", "docker", "container stop ollama"),
            (lambda b: b.projectAction("aistack", "stop"), "project:aistack", "docker", "project stop aistack"),
            (lambda b: b.startDocker(), "docker", "docker", "wake"),
            (lambda b: b.loadModel("qwen3:8b"), "model:qwen3:8b", "ollama", "load qwen3:8b"),
            (lambda b: b.unloadModel("gemma4:e4b"), "model:gemma4:e4b", "ollama", "unload gemma4:e4b"),
            (lambda b: b.unloadAll(), "ollama", "ollama", "unload_all"),
        )
        for act, key, section, entry in cases:
            with self.subTest(entry):
                self.log.clear(); self.docker.fail_on = None; self.ollama.fail = None
                held = Held(); b = self.backend(submit=held)
                b.refresh(); held.release()
                act(b)
                self.assertEqual(b.view["busy"], [key])
                self.assertEqual(self.log, [])                 # nothing runs on the interface thread
                held.release()
                self.assertEqual(self.log, [entry])
                self.assertEqual(b.view["errors"], {"docker": "", "ollama": "", "gaming": ""})
                self.docker.fail_on = entry; self.ollama.fail = OllamaError("model not found")
                act(b); held.release()
                failure = {"docker": "Error response from daemon: boom", "ollama": "model not found"}[section]
                self.assertEqual(b.view["errors"], {"docker": "", "ollama": "", "gaming": "", section: failure})
                act(b)
                self.assertEqual(b.view["errors"][section], "")        # cleared at the start already

    def test_different_actions_run_side_by_side(self):
        held = Held(); b = self.backend(submit=held)
        b.containerAction("ollama", "restart"); b.containerAction("open-webui", "stop"); b.loadModel("qwen3:8b")
        self.assertEqual(b.view_busy(), ["container:ollama", "container:open-webui", "model:qwen3:8b"])
        held.release(1)
        self.assertEqual(b.view_busy(), ["container:ollama", "model:qwen3:8b"])

    def test_an_action_that_finishes_during_a_reading_leads_to_a_fresh_one(self):
        held = Held(); b = self.backend(submit=held)
        b.refresh(); held.release()
        self.docker.add(Container("scratch", True, ""))
        b.refresh(); held.run_early(0)
        b.containerAction("ollama", "stop"); held.release(1)
        self.assertEqual(len(held.jobs), 1)                    # still only the old reading
        held.release(0)
        self.assertEqual(self.running(b), {"ollama": True, "open-webui": True})        # it is not shown
        self.assertEqual(len(held.jobs), 1)
        held.release(0)
        self.assertEqual(self.running(b), {"ollama": False, "open-webui": True, "scratch": True})
        self.assertEqual(held.jobs, [])

    def test_a_finished_action_is_shown_as_busy_until_its_reading_lands(self):
        held = Held(); b = self.backend(submit=held)
        b.refresh(); held.release()
        b.containerAction("ollama", "stop")
        b.refresh()                                            # started before the action is done
        held.release(0)
        self.assertEqual(self.running(b), {"ollama": True, "open-webui": True})
        self.assertEqual(b.view["busy"], ["container:ollama"])
        held.release(0)                                        # the early reading, which is dropped
        b.loadModel("qwen3:8b")                                # rebuilds the view
        self.assertCountEqual(b.view["busy"], ["container:ollama", "model:qwen3:8b"])
        held.release(0)
        self.assertEqual(self.running(b), {"ollama": False, "open-webui": True})
        self.assertEqual(b.view["busy"], ["model:qwen3:8b"])

    def test_a_reading_that_ends_in_an_error_releases_the_finished_action(self):
        held = Held(); b = self.backend(submit=held)
        b.refresh(); held.release()
        b.containerAction("ollama", "stop"); held.release(0)
        seen = []
        b.changed.connect(lambda: seen.append(b.view["busy"]))
        with patch.object(self.docker, "engine_active", side_effect=RuntimeError("odd")):
            with contextlib.redirect_stderr(io.StringIO()):
                held.release()
        self.assertEqual(seen, [[]])

    def test_a_finished_action_that_starts_again_stays_busy_until_its_own_reading_lands(self):
        for first in (0, 1):                                   # what ends first: the reading or the second action
            with self.subTest(first):
                held = Held(); b = self.backend(submit=held)
                b.refresh(); held.release()
                b.containerAction("ollama", "stop"); held.release(0)
                b.containerAction("ollama", "start")
                self.assertEqual(len(held.jobs), 2)            # it is not ignored
                self.assertEqual(b.view["busy"], ["container:ollama"])
                for index in (first, 0):
                    held.release(index)
                    self.assertEqual(b.view["busy"], ["container:ollama"])
                held.release(0)
                self.assertEqual(b.view["busy"], [])
                self.assertEqual(held.jobs, [])

    def test_an_action_runs_and_ends_although_the_view_cannot_be_built(self):
        held = Held(); b = self.backend(submit=held)
        b.refresh(); held.release()
        with patch("personalcontrols.backend.build_view", side_effect=OverflowError("too large")):
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                b.containerAction("ollama", "stop")
                self.assertEqual(len(held.jobs), 1)
                held.release()                                 # the action, then the reading
        self.assertEqual(self.log, ["container stop ollama"])
        self.assertEqual(stderr.getvalue(), "personalcontrols: view failed: OverflowError('too large')\n" * 3)
        b.containerAction("ollama", "start")                   # the key is free again
        self.assertEqual(b.view["busy"], ["container:ollama"])
        self.assertEqual(self.running(b), {"ollama": False, "open-webui": True})

    def test_a_sleeping_engine_is_not_woken_by_an_action(self):
        self.docker.active = False
        for act in (lambda b: b.containerAction("ollama", "start"), lambda b: b.projectAction("aistack", "start")):
            b = self.backend(submit=sync)
            with self.subTest(act), patch.object(self.docker, "containers") as containers:
                act(b)
                self.assertEqual(b.view["errors"]["docker"], "The Docker engine is not running.")
                self.assertEqual(self.log, [])
                containers.assert_not_called()

    def test_start_docker_wakes_the_engine(self):
        self.docker.active = False
        b = self.backend(submit=sync); b.refresh()
        self.assertFalse(b.view["dockerActive"])
        b.startDocker()
        self.assertEqual(self.log, ["wake"])
        self.assertTrue(b.view["dockerActive"])

    def test_errors_are_one_line_and_never_empty(self):
        b = self.backend(submit=sync)
        for error, text in ((OllamaError("llama runner\n  has stopped:\t42 \n"), "llama runner has stopped: 42"),
                            (OllamaError(" \n"), "OllamaError"), (TimeoutError(), "TimeoutError")):
            with self.subTest(text):
                self.ollama.fail = error
                b.loadModel("qwen3:8b")
                self.assertEqual(b.view["errors"]["ollama"], text)

    def test_an_unknown_docker_action_is_an_error_in_its_section(self):
        b = self.backend(submit=sync)
        with patch.object(self.docker, "container_action", side_effect=ValueError("unknown action: rm")):
            b.containerAction("ollama", "rm")
        self.assertEqual(b.view["errors"]["docker"], "unknown action: rm")

    def test_open_webui(self):
        b = self.backend(submit=sync); b.openWebUi()
        self.assertEqual(self.opened, ["http://127.0.0.1:3000"])

    def test_a_failing_browser_is_an_error_in_the_footer(self):
        def fail(url):
            raise RuntimeError("no browser")

        b = self.backend(submit=sync, open_url=fail); b.refresh()
        b.openWebUi()
        self.assertEqual(b.view["errors"]["gaming"], "no browser")

    def test_an_address_that_cannot_be_opened_is_an_error_until_it_works(self):
        for answer in (True, None):
            with self.subTest(then=answer):
                answers = [False, answer]
                b = self.backend(submit=sync, open_url=lambda url: answers.pop(0)); b.refresh()
                b.openWebUi()
                self.assertEqual(b.view["errors"]["gaming"], "Cannot open http://127.0.0.1:3000")
                b.openWebUi()
                self.assertEqual(b.view["errors"]["gaming"], "")


class GamingTest(BackendTestCase):
    def test_refresh_during_enter_does_not_clear_the_saved_list(self):
        held = Held(); b = self.backend(submit=held)
        b.enterGaming()
        self.path.write_text('{"containers": ["ollama", "open-webui"], "freed_vram_mib": null, "freed_ram_bytes": 0}')
        b.refresh(); held.release(1)                           # the refresh; all containers still running
        self.assertIsNotNone(self.gaming.saved())

    def test_a_reading_from_before_gaming_mode_does_not_clear_the_saved_list(self):
        held = Held(); b = self.backend(submit=held)
        b.refresh(); held.run_early(0)                         # all containers still running
        b.enterGaming(); held.release(1)
        saved = self.gaming.saved()
        self.assertEqual(saved.containers, ("ollama", "open-webui"))
        held.release(0)
        self.assertEqual(self.gaming.saved(), saved)
        held.release()
        self.assertEqual(self.gaming.saved(), saved)
        self.assertEqual(b.view["pill"], "Gaming mode")
        self.assertEqual(self.running(b), {"ollama": False, "open-webui": False})

    def test_a_reading_without_a_container_list_keeps_the_saved_list(self):
        b = self.backend(submit=sync); b.enterGaming()
        saved = self.gaming.saved()
        self.docker.fail_on = "containers"; b.refresh()
        self.assertEqual(b.view["errors"]["docker"], "Error response from daemon: boom")
        self.assertEqual(self.gaming.saved(), saved)
        self.docker.fail_on = None; self.docker.active = False; b.refresh()
        self.assertEqual(self.gaming.saved(), saved)
        self.assertTrue(b.view["gaming"]["active"])

    def test_everything_else_waits_for_gaming(self):
        held = Held(); b = self.backend(submit=held)
        b.enterGaming(); b.loadModel("gemma4:e4b"); b.projectAction("aistack", "restart")
        self.assertEqual(b.view_busy(), ["gaming"])

    def test_every_action_waits_for_gaming(self):
        held = Held(); b = self.backend(submit=held)
        b.leaveGaming()
        b.containerAction("ollama", "start"); b.projectAction("aistack", "start"); b.startDocker()
        b.loadModel("qwen3:8b"); b.unloadModel("gemma4:e4b"); b.unloadAll(); b.enterGaming(); b.leaveGaming()
        self.assertEqual(b.view_busy(), ["gaming"])
        self.assertEqual(len(held.jobs), 1)

    def test_entering_waits_for_docker_actions(self):
        for act in (lambda b: b.containerAction("ollama", "restart"), lambda b: b.projectAction("aistack", "restart"),
                    lambda b: b.startDocker()):
            held = Held(); b = self.backend(submit=held)
            act(b)
            busy = b.view_busy()
            with self.subTest(busy):
                b.enterGaming()
                self.assertEqual(b.view_busy(), busy)
                self.assertEqual(len(held.jobs), 1)
                held.release(); b.enterGaming()
                self.assertEqual(b.view_busy(), ["gaming"])

    def test_leaving_waits_for_containers_and_projects(self):
        for act in (lambda b: b.containerAction("ollama", "stop"), lambda b: b.projectAction("aistack", "stop")):
            self.docker.start("ollama")
            self.path.write_text('{"containers": ["ollama"], "freed_vram_mib": null, "freed_ram_bytes": 0}')
            held = Held(); b = self.backend(submit=held)
            act(b)
            busy = b.view_busy()
            with self.subTest(busy):
                b.leaveGaming(); b.menuAction("gaming:leave")
                self.assertEqual(b.view_busy(), busy)
                self.assertEqual(len(held.jobs), 1)
                held.release(); b.leaveGaming(); held.release()
                self.assertEqual(self.log[-1], "start_many ollama")
                self.assertTrue(self.running(b)["ollama"])
                self.assertIsNone(self.gaming.saved())

    def test_leaving_does_not_wait_for_docker_or_a_model(self):
        held = Held(); b = self.backend(submit=held)
        b.startDocker(); b.loadModel("qwen3:8b"); b.unloadAll(); b.leaveGaming()
        self.assertEqual(b.view_busy(), ["docker", "model:qwen3:8b", "ollama", "gaming"])

    def test_entering_does_not_wait_for_a_model(self):
        held = Held(); b = self.backend(submit=held)
        b.loadModel("qwen3:8b"); b.unloadAll(); b.enterGaming()
        self.assertEqual(b.view_busy(), ["model:qwen3:8b", "ollama", "gaming"])

    def test_gaming_round_trip(self):
        b = self.backend(submit=sync)
        b.enterGaming(); self.assertEqual(b.view["pill"], "Gaming mode")
        b.leaveGaming(); self.assertFalse(b.view["gaming"]["active"])

    def test_back_to_work_wakes_a_sleeping_engine(self):
        b = self.backend(submit=sync); b.enterGaming()
        self.docker.active = False; self.log.clear()
        b.leaveGaming()
        self.assertEqual(self.log, ["wake", "start_many ollama open-webui"])
        self.assertEqual(self.running(b), {"ollama": True, "open-webui": True})

    def test_gaming_messages(self):
        b = self.backend(submit=sync); self.docker.stop_all()
        b.enterGaming(); self.assertEqual(b.view["errors"]["gaming"], "Nothing is running.")

    def test_back_to_work_names_the_containers_that_are_gone(self):
        self.docker.add(Container("scratch", True, "")); self.docker.add(Container("web", True, ""))
        b = self.backend(submit=sync); b.enterGaming()
        self.docker.remove("scratch"); b.leaveGaming()
        self.assertEqual(b.view["errors"]["gaming"], "No longer exists: scratch")
        self.assertFalse(b.view["gaming"]["active"])
        b.enterGaming(); self.assertEqual(b.view["errors"]["gaming"], "")
        self.docker.remove("open-webui"); self.docker.remove("web"); b.leaveGaming()
        self.assertEqual(b.view["errors"]["gaming"], "No longer exists: open-webui, web")

    def test_a_failed_stop_is_reported_and_the_list_kept(self):
        self.docker.add(Container("scratch", True, "")); self.docker.fail_on = "container stop scratch"
        b = self.backend(submit=sync); b.enterGaming()
        self.assertEqual(b.view["errors"]["gaming"], "Error response from daemon: boom")
        self.assertTrue(b.view["gaming"]["active"])

    def test_a_container_that_docker_would_delete_is_named_in_the_footer(self):
        self.docker.add(Container("scratch", True, "")); self.docker.with_rm = {"scratch"}
        b = self.backend(submit=sync); b.enterGaming(); b.refresh()
        self.assertEqual(b.view["errors"]["gaming"], not_stopped(["scratch"]))
        self.assertTrue(b.view["gaming"]["active"])
        self.assertEqual(self.running(b), {"ollama": False, "open-webui": False, "scratch": True})
        b.leaveGaming()
        self.assertEqual(b.view["errors"]["gaming"], "")
        self.docker.stop_all(); self.docker.start("scratch")
        b.enterGaming(); b.refresh()
        self.assertEqual(b.view["errors"]["gaming"], not_stopped(["scratch"]))
        self.assertFalse(b.view["gaming"]["active"])

    def test_an_error_of_back_to_work_goes_once_everything_runs_again(self):
        b = self.backend(submit=sync); b.enterGaming()
        self.docker.fail_on = "start_many"; b.leaveGaming(); b.refresh()
        self.assertEqual(b.view["errors"]["gaming"], "Error response from daemon: boom")
        for name in ("ollama", "open-webui"):
            self.assertEqual(b.view["errors"]["gaming"], "Error response from daemon: boom")
            b.containerAction(name, "start")
        self.assertEqual(b.view["errors"]["gaming"], "")
        self.assertFalse(b.view["gaming"]["active"])

    def test_gaming_mode_that_could_stop_nothing_says_why(self):
        self.docker.fail_on = "project stop"
        b = self.backend(submit=sync); b.enterGaming()         # the reading after it ends gaming mode again
        self.assertFalse(b.view["gaming"]["active"])
        b.refresh()
        self.assertEqual(b.view["errors"]["gaming"], "Error response from daemon: boom")

    def test_manual_restart_ends_gaming_mode(self):
        b = self.backend(submit=sync); b.enterGaming()
        for name in ("ollama", "open-webui"): self.docker.start(name)
        b.refresh()
        self.assertFalse(b.view["gaming"]["active"])

    def test_a_saved_list_that_cannot_be_cleared_is_an_error(self):
        b = self.backend(submit=sync); b.enterGaming()
        for name in ("ollama", "open-webui"): self.docker.start(name)
        with patch.object(self.gaming, "_clear", side_effect=PermissionError(13, "Permission denied", "state.json")):
            b.refresh()
        self.assertEqual(b.view["errors"]["gaming"], "[Errno 13] Permission denied: 'state.json'")
        self.assertEqual(self.running(b), {"ollama": True, "open-webui": True})


class MenuTest(BackendTestCase):
    def test_menu_ids_start_their_actions(self):
        for item_id, key in (("gaming:enter", "gaming"), ("gaming:leave", "gaming"), ("ollama:unload_all", "ollama"),
                             ("project:aistack:stop", "project:aistack")):
            with self.subTest(item_id):
                b = self.backend(submit=Held())
                b.menuAction(item_id)
                self.assertEqual(b.view_busy(), [key])

    def test_the_two_gaming_ids_differ(self):
        b = self.backend(submit=sync)
        b.menuAction("gaming:enter"); self.assertTrue(b.view["gaming"]["active"])
        b.menuAction("gaming:leave"); self.assertFalse(b.view["gaming"]["active"])

    def test_project_ids(self):
        self.docker.add(Container("web", False, "site:blue"))
        b = self.backend(submit=sync)
        for item_id in ("project:aistack:stop", "project:aistack:start", "project:site:blue:restart"):
            b.menuAction(item_id)
        self.assertEqual(self.log, ["project stop aistack", "project start aistack", "project restart site:blue"])

    def test_webui_id(self):
        b = self.backend(submit=sync); b.menuAction("webui")
        self.assertEqual(self.opened, ["http://127.0.0.1:3000"])

    def test_other_ids_are_ignored(self):
        held = Held(); b = self.backend(submit=held)
        for item_id in ("autostart", "quit", "", "project", "project:", "project:stop", "project::stop",
                        "project:aistack", "project:aistack:", "project:aistack:down", "gaming:",
                        "container:ollama:stop"):
            with self.subTest(item_id):
                b.menuAction(item_id)
                self.assertEqual(held.jobs, [])
                self.assertEqual(b.view_busy(), [])
        self.assertEqual(self.opened, [])


class ThreadPoolSubmitTest(unittest.TestCase):
    def setUp(self):
        self.submit = thread_pool_submit()
        self.outcomes = []

    def callback(self, result, error):
        self.outcomes.append((result, error, threading.get_ident()))

    def finish_jobs(self):
        self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))

    def test_a_result_reaches_the_callback_on_the_interface_thread(self):
        self.submit(threading.get_ident, self.callback)
        self.finish_jobs()
        self.assertEqual(self.outcomes, [])                    # it waits for the event loop
        app.processEvents()
        [(job_thread, error, callback_thread)] = self.outcomes
        self.assertIsNone(error)
        self.assertEqual(callback_thread, threading.get_ident())
        self.assertNotEqual(job_thread, callback_thread)

    def test_an_exception_reaches_the_callback(self):
        failure = OllamaError("model not found")

        def job():
            raise failure

        self.submit(job, self.callback)
        self.finish_jobs(); app.processEvents()
        self.assertEqual(self.outcomes, [(None, failure, threading.get_ident())])

    def test_jobs_run_side_by_side_without_blocking_the_caller(self):
        both = threading.Barrier(3, timeout=5)
        self.submit(both.wait, self.callback); self.submit(both.wait, self.callback)
        both.wait()
        self.finish_jobs(); app.processEvents()
        self.assertEqual([error for _, error, _ in self.outcomes], [None, None])

    def test_an_exception_in_a_callback_does_not_leave_it(self):
        def fail(result, error):
            raise RuntimeError("odd")

        # With the default hook PyQt would end the test run instead of calling it.
        with patch.object(sys, "excepthook") as hook, contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.submit(int, fail)
            self.finish_jobs(); app.processEvents()
        hook.assert_not_called()
        self.assertEqual(stderr.getvalue(), "personalcontrols: callback failed: RuntimeError('odd')\n")


class ThreadPoolBackendTest(BackendTestCase):
    def test_an_action_and_its_reading(self):
        b = self.backend(submit=thread_pool_submit())
        b.containerAction("ollama", "stop")
        self.assertEqual(b.view_busy(), ["container:ollama"])
        for _ in range(2):                                     # the action, then the reading
            self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
            app.processEvents()
        self.assertEqual(b.view_busy(), [])
        self.assertEqual(self.running(b), {"ollama": False, "open-webui": True})

    def test_a_reading_that_lands_after_the_backend_is_deleted(self):
        b = self.backend(submit=thread_pool_submit())
        with patch.object(sys, "excepthook") as hook, contextlib.redirect_stderr(io.StringIO()) as stderr:
            b.refresh()
            sip.delete(b)
            self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
            app.processEvents()
        hook.assert_not_called()
        self.assertRegex(stderr.getvalue(), r"\Apersonalcontrols: callback failed: RuntimeError\(.*deleted.*\)\n\Z")


if __name__ == "__main__":
    unittest.main()
