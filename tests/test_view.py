import unittest
from dataclasses import replace

from personalcontrols.docker_cli import Container, Stat
from personalcontrols.gaming import Saved
from personalcontrols.gpu import GpuInfo
from personalcontrols.host import HostInfo
from personalcontrols.ollama import Model, OllamaState
from personalcontrols.snapshot import Snapshot
from personalcontrols.view import build_view, fmt_bytes, fmt_duration, menu_items

GIB = 1024**3
HOST = HostInfo(12.0, round(13.1 * GIB), 33565248716)
GPU = GpuInfo(38, 62, 7578, 8192)
STACK = (Container("ollama", True, "aistack"), Container("open-webui", True, "aistack"))
STATS = {"ollama": Stat(4.2, 2655363531), "open-webui": Stat(0.3, 678848102)}
GEMMA = Model("gemma4:e4b", round(6.6 * GIB), True, round(6.5 * GIB), 1.0, 240)


def installed(name, size_gib=4.7):
    return Model(name, round(size_gib * GIB), False, 0, 0.0, None)


class ViewTestCase(unittest.TestCase):
    """Snapshots as collect() gives them, with the numbers of the mockup."""

    def snapshot(self, docker_active=True, ollama_reachable=True, gpu=GPU, extra=(), models=(GEMMA,)):
        return Snapshot(
            docker_active=docker_active,
            docker_error="",
            containers=(*STACK, *extra) if docker_active else (),
            stats=dict(STATS) if docker_active else {},
            host=HOST,
            gpu=gpu,
            ollama=OllamaState(True, "0.40.25", tuple(models)) if ollama_reachable else OllamaState(False, "", ()),
        )

    def working_snapshot(self):
        return self.snapshot()

    def stopped_snapshot(self):
        return replace(self.snapshot(models=[installed("gemma4:e4b", 6.6)]), stats={},
                       containers=tuple(replace(container, running=False) for container in STACK))

    def light_snapshot(self):
        light_model = replace(GEMMA, size_disk=0)
        return replace(self.snapshot(), stats={}, host=None, gpu=None,
                       ollama=OllamaState(True, "", (light_model,)))

    def snapshot_with_models(self, installed, partial, pinned):
        """That many models in all, the partial and the pinned one among them."""
        loaded = [Model(partial, round(4.7 * GIB), True, round(0.94 * GIB), 0.2, 240),
                  Model(pinned, round(5.2 * GIB), True, round(4.9 * GIB), 1.0, None)]
        others = [Model(f"other{n}:1b", round(0.8 * GIB), False, 0, 0.0, None) for n in range(installed - len(loaded))]
        return self.snapshot(models=loaded + others)


class FormattingTest(unittest.TestCase):
    def test_formatting(self):
        self.assertEqual([fmt_bytes(n) for n in (0, 678848102, 2655363531, 33565248716)],
                         ["0 MB", "647 MB", "2.5 GB", "31.3 GB"])
        self.assertEqual([fmt_duration(s) for s in (0, 59, 60, 240, 5400)],
                         ["under 1 min", "under 1 min", "1 min", "4 min", "1 h 30 min"])

    def test_bytes_change_unit_where_the_rounded_number_does(self):
        self.assertEqual([fmt_bytes(n) for n in (1023 * 1024**2, GIB - 1, GIB)], ["1023 MB", "1.0 GB", "1.0 GB"])

    def test_durations_around_an_hour(self):
        self.assertEqual([fmt_duration(s) for s in (3599, 3600, 3660, 90000)],
                         ["59 min", "1 h", "1 h 1 min", "25 h"])


class BuildViewTest(ViewTestCase):
    def assert_plain(self, value):
        """Only what converts to QML; a tuple or a dataclass does not."""
        self.assertIn(type(value), (dict, list, str, int, float, bool, type(None)))
        if type(value) is dict:
            for key, item in value.items():
                self.assertIs(type(key), str)
                self.assert_plain(item)
        elif type(value) is list:
            for item in value:
                self.assert_plain(item)

    def test_working_view_matches_the_mockup(self):
        v = build_view(self.working_snapshot(), None, [], {})
        self.assertEqual(v["pill"], "Model loaded")
        self.assertEqual(v["host"]["vramText"], "7.4 / 8.0 GB")
        self.assertTrue(v["host"]["vramHot"])
        self.assertEqual(v["projects"][0]["containers"][1],
                         {"name": "open-webui", "running": True, "canStop": True, "cpuText": "0.3%",
                          "memText": "647 MB", "busyKey": "container:open-webui"})
        self.assertEqual(v["ollama"]["models"][0]["detail"], "Loaded · 6.5 GB in video memory · unloads in 4 min")
        self.assertEqual(v["ollama"]["header"], "Ollama · 0.40.25")
        self.assertEqual(v["ollama"]["moreText"], "")

    def test_working_view_has_exactly_the_agreed_shape(self):
        self.assertEqual(build_view(self.working_snapshot(), None, [], {}), {
            "trayState": "amber",
            "pill": "Model loaded",
            "host": {"cpu": 0.12, "cpuText": "12%", "ram": HOST.ram_used_bytes / HOST.ram_total_bytes,
                     "ramText": "13.1 / 31 GB", "gpuAvailable": True, "gpu": 0.38, "gpuText": "38% · 62°C",
                     "vram": 7578 / 8192, "vramText": "7.4 / 8.0 GB", "vramHot": True},
            "dockerActive": True,
            "projects": [{"name": "aistack", "label": "aistack", "canStop": True, "busyKey": "project:aistack",
                          "controllable": True,
                          "containers": [{"name": "ollama", "running": True, "canStop": True, "cpuText": "4.2%",
                                          "memText": "2.5 GB", "busyKey": "container:ollama"},
                                         {"name": "open-webui", "running": True, "canStop": True, "cpuText": "0.3%",
                                          "memText": "647 MB", "busyKey": "container:open-webui"}]}],
            "ollama": {"reachable": True, "header": "Ollama · 0.40.25", "anyLoaded": True,
                       "models": [{"name": "gemma4:e4b", "loaded": True, "warn": False,
                                   "busyKey": "model:gemma4:e4b",
                                   "detail": "Loaded · 6.5 GB in video memory · unloads in 4 min"}],
                       "moreText": ""},
            "gaming": {"active": False, "canEnter": True, "canLeave": False, "banner": "", "restoreNote": ""},
            "busy": [],
            "errors": {"docker": "", "ollama": "", "gaming": ""},
        })

    def test_every_view_converts_to_qml(self):
        saved = Saved(("ollama",), 6656, 0)
        for name, s in (("working", self.working_snapshot()), ("stopped", self.stopped_snapshot()),
                        ("light", self.light_snapshot()),
                        ("degraded", self.snapshot(docker_active=False, ollama_reachable=False, gpu=None))):
            for state in (None, saved):
                with self.subTest(name, saved=state):
                    self.assert_plain(build_view(s, state, ("model:gemma4:e4b",), {"docker": "boom"}))

    def test_pill(self):
        gaming = Saved(("ollama",), None, 0)
        two = [GEMMA, replace(GEMMA, name="alpha:7b")]
        asleep = self.snapshot(docker_active=False)
        for expected, s, saved in (
            ("Gaming mode", asleep, gaming),
            ("Gaming mode", self.working_snapshot(), gaming),
            ("Docker not running", asleep, None),
            ("2 models loaded", self.snapshot(models=two), None),
            ("Model loaded", self.working_snapshot(), None),
            ("Running", self.snapshot(models=[installed("gemma4:e4b")]), None),
            ("All stopped", self.stopped_snapshot(), None),
        ):
            with self.subTest(expected):
                self.assertEqual(build_view(s, saved, [], {})["pill"], expected)

    def test_tray_state(self):
        self.assertEqual([build_view(s, None, [], {})["trayState"] for s in
                          (self.working_snapshot(), self.snapshot(models=()), self.stopped_snapshot())],
                         ["amber", "green", "grey"])

    def test_degraded_views(self):
        v = build_view(self.snapshot(docker_active=False, ollama_reachable=False, gpu=None), None, [], {})
        self.assertEqual((v["pill"], v["dockerActive"], v["projects"]), ("Docker not running", False, []))
        self.assertEqual((v["ollama"]["reachable"], v["ollama"]["header"]), (False, "Ollama"))
        self.assertEqual((v["host"]["gpuAvailable"], v["host"]["vramText"]), (False, "No data"))
        self.assertFalse(v["gaming"]["canEnter"])
        self.assertIsNone(build_view(self.light_snapshot(), None, [], {})["host"])

    def test_no_gpu_keeps_the_other_meters(self):
        host = build_view(self.snapshot(gpu=None), None, [], {})["host"]
        self.assertEqual((host["cpuText"], host["ramText"]), ("12%", "13.1 / 31 GB"))
        self.assertEqual({key: host[key] for key in ("gpuAvailable", "gpu", "gpuText", "vram", "vramText", "vramHot")},
                         {"gpuAvailable": False, "gpu": 0.0, "gpuText": "No data",
                          "vram": 0.0, "vramText": "No data", "vramHot": False})

    def test_video_memory_is_hot_above_85_percent(self):
        for used, hot in ((850, False), (851, True)):
            with self.subTest(used=used):
                v = build_view(self.snapshot(gpu=GpuInfo(38, 62, used, 1000)), None, [], {})
                self.assertIs(v["host"]["vramHot"], hot)

    def test_a_card_without_video_memory_does_not_crash(self):
        host = build_view(self.snapshot(gpu=GpuInfo(38, 62, 0, 0)), None, [], {})["host"]
        self.assertEqual((host["vram"], host["vramText"], host["vramHot"]), (0.0, "0.0 / 0.0 GB", False))

    def test_errors(self):
        s = replace(self.working_snapshot(), docker_error="permission denied")
        for errors, expected in (
            ({}, {"docker": "permission denied", "ollama": "", "gaming": ""}),
            ({"docker": ""}, {"docker": "permission denied", "ollama": "", "gaming": ""}),
            ({"docker": "boom"}, {"docker": "boom", "ollama": "", "gaming": ""}),
            ({"ollama": "no", "gaming": "Nothing is running."},
             {"docker": "permission denied", "ollama": "no", "gaming": "Nothing is running."}),
        ):
            with self.subTest(errors=errors):
                self.assertEqual(build_view(s, None, [], errors)["errors"], expected)

    def test_long_ids_in_errors_are_cut_as_docker_does(self):
        digits = "0123456789ABcdef" * 4
        for text, expected in (
            (f"endpoint open-webui ({digits}): in use", "endpoint open-webui (0123456789AB): in use"),
            (f"sha256:{digits[:32]} and {digits[1:]}", "sha256:0123456789AB and 123456789ABc"),
            (f"no such id: {digits[:31]}", f"no such id: {digits[:31]}"),
        ):
            with self.subTest(text):
                errors = dict.fromkeys(("docker", "ollama", "gaming"), text)
                self.assertEqual(build_view(self.working_snapshot(), None, [], errors)["errors"],
                                 dict.fromkeys(errors, expected))
                s = replace(self.working_snapshot(), docker_error=text)
                self.assertEqual(build_view(s, None, [], {})["errors"]["docker"], expected)

    def test_busy_is_passed_on_as_a_new_list(self):
        busy = ["model:gemma4:e4b", "container:ollama"]
        v = build_view(self.working_snapshot(), None, busy, {})
        self.assertEqual(v["busy"], ["model:gemma4:e4b", "container:ollama"])
        self.assertIsNot(v["busy"], busy)


class DockerViewTest(ViewTestCase):
    def test_other_containers_group(self):
        v = build_view(self.snapshot(extra=[Container("scratch", True, "")]), None, [], {})
        self.assertEqual((v["projects"][-1]["label"], v["projects"][-1]["controllable"]), ("Other containers", False))

    def test_stopped_container(self):
        s = replace(self.working_snapshot(), containers=(STACK[0], replace(STACK[1], running=False)))
        project = build_view(s, None, [], {})["projects"][0]
        self.assertTrue(project["canStop"])
        self.assertEqual(project["containers"][1],
                         {"name": "open-webui", "running": False, "canStop": False, "cpuText": "", "memText": "stopped",
                          "busyKey": "container:open-webui"})
        self.assertFalse(build_view(self.stopped_snapshot(), None, [], {})["projects"][0]["canStop"])

    def test_a_container_that_does_not_run_says_what_it_does_instead(self):
        for state, text, can_stop in (("restarting", "restarting", True), ("paused", "paused", False),
                                      ("exited", "stopped", False), ("created", "stopped", False),
                                      ("dead", "stopped", False), ("", "stopped", False)):
            with self.subTest(state):
                containers = (replace(STACK[0], running=False, state="exited"),
                              replace(STACK[1], running=False, state=state))
                v = build_view(replace(self.stopped_snapshot(), containers=containers), None, [], {})
                [project] = v["projects"]
                container = project["containers"][1]
                self.assertEqual((container["memText"], container["running"]), (text, False))
                self.assertEqual((container["canStop"], project["canStop"]), (can_stop, can_stop))
                self.assertEqual((v["trayState"], v["pill"], v["gaming"]["canEnter"]), ("grey", "All stopped", False))
                self.assertEqual(menu_items(v, False)[3]["label"], "Stop aistack" if can_stop else "Start aistack")

    def test_running_container_without_a_reading(self):
        container = build_view(replace(self.working_snapshot(), stats={}), None, [], {})["projects"][0]["containers"][0]
        self.assertEqual((container["running"], container["cpuText"], container["memText"]), (True, "", ""))


class OllamaViewTest(ViewTestCase):
    def test_model_rows(self):
        v = build_view(self.snapshot_with_models(installed=6, partial="alpha:7b", pinned="beta:8b"), None, [], {})
        details = {m["name"]: (m["detail"], m["warn"]) for m in v["ollama"]["models"]}
        self.assertEqual(details["alpha:7b"], ("Loaded · only 20% on the GPU, rest on CPU (slow)", True))
        self.assertEqual(details["beta:8b"], ("Loaded · 4.9 GB in video memory · stays loaded", False))
        self.assertEqual(v["ollama"]["header"], "Ollama · 0.40.25 · 6 models")
        self.assertEqual(v["ollama"]["moreText"], "2 more below · scroll the list")
        self.assertEqual(v["pill"], "2 models loaded")

    def test_model_that_is_not_loaded(self):
        ollama = build_view(self.snapshot(models=[installed("alpha:7b")]), None, [], {})["ollama"]
        self.assertFalse(ollama["anyLoaded"])
        self.assertEqual(ollama["models"], [{"name": "alpha:7b", "loaded": False, "warn": False,
                                             "busyKey": "model:alpha:7b", "detail": "Installed · 4.7 GB on disk"}])

    def test_almost_all_on_the_gpu_counts_as_fully(self):
        for share, warn in ((0.98, True), (0.99, False)):
            with self.subTest(share=share):
                model = build_view(self.snapshot(models=[replace(GEMMA, gpu_share=share)]), None, [], {})[
                    "ollama"]["models"][0]
                self.assertIs(model["warn"], warn)
                self.assertEqual("only 98% on the GPU" in model["detail"], warn)

    def test_four_models_fit_and_the_fifth_does_not(self):
        for count, header, more in ((4, "Ollama · 0.40.25", ""),
                                    (5, "Ollama · 0.40.25 · 5 models", "1 more below · scroll the list")):
            with self.subTest(count=count):
                s = self.snapshot_with_models(installed=count, partial="alpha:7b", pinned="beta:8b")
                ollama = build_view(s, None, [], {})["ollama"]
                self.assertEqual((ollama["header"], ollama["moreText"]), (header, more))

    def test_header_without_a_version(self):
        self.assertEqual(build_view(self.light_snapshot(), None, [], {})["ollama"]["header"], "Ollama")
        s = self.snapshot_with_models(installed=6, partial="alpha:7b", pinned="beta:8b")
        s = replace(s, ollama=replace(s.ollama, version=""))
        self.assertEqual(build_view(s, None, [], {})["ollama"]["header"], "Ollama")


class GamingViewTest(ViewTestCase):
    def can_enter(self, *busy):
        return build_view(self.working_snapshot(), None, busy, {})["gaming"]["canEnter"]

    def test_gaming_view(self):
        v = build_view(self.stopped_snapshot(), Saved(("ollama", "open-webui"), 6656, 3328599654), [], {})
        self.assertEqual(v["pill"], "Gaming mode")
        self.assertEqual(v["gaming"], {"active": True, "canEnter": False, "canLeave": True,
            "banner": "Freed 6.5 GB of video memory and 3.1 GB of RAM.",
            "restoreNote": "Starts again what was running before: ollama, open-webui."})
        v = build_view(self.stopped_snapshot(), Saved(("ollama",), None, 3328599654), [], {})
        self.assertEqual(v["gaming"]["banner"], "Freed 3.1 GB of RAM.")

    def test_no_video_memory_freed_is_a_figure_too(self):
        v = build_view(self.stopped_snapshot(), Saved(("ollama",), 0, 3328599654), [], {})
        self.assertEqual(v["gaming"]["banner"], "Freed 0 MB of video memory and 3.1 GB of RAM.")

    def test_there_is_no_banner_until_gaming_mode_is_done(self):
        gaming = build_view(self.working_snapshot(), Saved(("ollama",), None, 3328599654), ["gaming"], {})["gaming"]
        self.assertEqual((gaming["active"], gaming["banner"]), (True, ""))

    def test_can_enter_needs_a_running_container_and_no_saved_list(self):
        self.assertTrue(self.can_enter())
        self.assertFalse(build_view(self.stopped_snapshot(), None, [], {})["gaming"]["canEnter"])
        self.assertFalse(build_view(self.working_snapshot(), Saved(("ollama",), None, 0), [], {})["gaming"]["canEnter"])

    def test_container_actions_in_flight_block_gaming_mode(self):
        for key in ("docker", "container:ollama", "project:aistack", "gaming"):
            with self.subTest(key):
                self.assertFalse(self.can_enter("model:gemma4:e4b", key))

    def test_model_actions_in_flight_do_not_block_gaming_mode(self):
        self.assertTrue(self.can_enter("model:gemma4:e4b", "ollama"))


class MenuTest(ViewTestCase):
    def enabled(self, s, saved=None, busy=()):
        items = menu_items(build_view(s, saved, busy, {}), False)
        return {item["id"]: item["enabled"] for item in items if item is not None}

    def test_menu(self):
        items = menu_items(build_view(self.working_snapshot(), None, [], {}), start_on_login=True)
        self.assertEqual([i and i["label"] for i in items],
            ["Gaming mode", "Unload all models", None, "Stop aistack", "Restart aistack", None,
             "Open WebUI", "Start on login", "Quit"])
        self.assertTrue(items[7]["checked"])
        items = menu_items(build_view(self.stopped_snapshot(), Saved(("ollama",), None, 0), ["gaming"], {}), False)
        self.assertEqual([i and (i["id"], i["enabled"]) for i in items[:5]],
            [("gaming:leave", False), ("ollama:unload_all", False), None,
             ("project:aistack:start", False), ("project:aistack:restart", False)])

    def test_every_item_in_full(self):
        def item(item_id, label, checked=None):
            return {"id": item_id, "label": label, "enabled": True, "checked": checked}

        self.assertEqual(menu_items(build_view(self.working_snapshot(), None, [], {}), False), [
            item("gaming:enter", "Gaming mode"), item("ollama:unload_all", "Unload all models"), None,
            item("project:aistack:stop", "Stop aistack"), item("project:aistack:restart", "Restart aistack"), None,
            item("webui", "Open WebUI"), item("autostart", "Start on login", False), item("quit", "Quit")])

    def test_menu_before_the_first_reading(self):
        for start_on_login in (True, False):
            with self.subTest(start_on_login=start_on_login):
                items = menu_items({}, start_on_login)
                self.assertEqual([item["id"] for item in items], ["webui", "autostart", "quit"])
                self.assertEqual([item["enabled"] for item in items], [True, True, True])
                self.assertIs(items[1]["checked"], start_on_login)

    def test_back_to_work(self):
        items = menu_items(build_view(self.stopped_snapshot(), Saved(("ollama",), None, 0), [], {}), False)
        self.assertEqual((items[0]["id"], items[0]["label"], items[0]["enabled"]),
                         ("gaming:leave", "Back to work", True))

    def test_only_controllable_projects_are_listed(self):
        extra = [Container("scratch", True, ""), Container("site", False, "web")]
        ids = [key for key in self.enabled(self.snapshot(extra=extra)) if key.startswith("project:")]
        self.assertEqual(ids, ["project:aistack:stop", "project:aistack:restart",
                               "project:web:start", "project:web:restart"])

    def test_gaming_mode_cannot_wake_a_sleeping_engine(self):
        self.assertFalse(self.enabled(self.snapshot(docker_active=False))["gaming:enter"])

    def test_back_to_work_is_there_with_a_sleeping_engine(self):
        s = self.snapshot(docker_active=False)
        self.assertTrue(self.enabled(s, Saved(("ollama",), None, 0))["gaming:leave"])

    def test_gaming_mode_follows_can_enter(self):
        for busy, expected in ((["container:ollama"], False), (["docker"], False), (["model:gemma4:e4b"], True)):
            with self.subTest(busy=busy):
                self.assertIs(self.enabled(self.working_snapshot(), busy=busy)["gaming:enter"], expected)

    def test_back_to_work_waits_for_gaming_containers_and_projects(self):
        saved = Saved(("ollama",), None, 0)
        for busy, expected in ((["docker", "ollama", "model:gemma4:e4b"], True), (["gaming"], False),
                               (["docker", "container:ollama"], False), (["project:aistack"], False)):
            with self.subTest(busy=busy):
                self.assertIs(self.enabled(self.stopped_snapshot(), saved, busy)["gaming:leave"], expected)

    def test_an_item_is_disabled_by_its_own_key(self):
        s = self.snapshot(extra=[Container("site", True, "web")])
        enabled = self.enabled(s, busy=["ollama", "project:web"])
        self.assertEqual({key for key, on in enabled.items() if not on},
                         {"gaming:enter", "ollama:unload_all", "project:web:stop", "project:web:restart"})

    def test_gaming_disables_every_action(self):
        enabled = self.enabled(self.working_snapshot(), busy=["gaming"])
        self.assertEqual([key for key, on in enabled.items() if on], ["webui", "autostart", "quit"])


if __name__ == "__main__":
    unittest.main()
