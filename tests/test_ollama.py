import json
import socket
import threading
import unittest
from datetime import datetime, timezone
from http.client import BadStatusLine, IncompleteRead, InvalidURL
from http.server import BaseHTTPRequestHandler, HTTPServer

from personalcontrols.ollama import Model, OllamaClient, OllamaError, OllamaState, http_json, with_installed

BASE = "http://ollama.test:11434"
NOW = datetime(2026, 12, 22, 23, 0, 0, tzinfo=timezone.utc)
UNREACHABLE = OllamaState(False, "", ())

TAGS = {"models": [{"name": "zeta:1b", "size": 800}, {"name": "gemma4:e4b", "size": 6600},
                   {"name": "alpha:7b", "size": 4700}]}
PS = {"models": [{"name": "gemma4:e4b", "size": 7000, "size_vram": 7000,
                  "expires_at": "2026-12-22T23:04:00.123456789Z"}]}

NO_USABLE_ANSWER = (
    ConnectionRefusedError(),
    TimeoutError(),
    ValueError("unknown url type: '/api/ps'"),
    json.JSONDecodeError("Expecting value", "<html>", 0),
    InvalidURL("nonnumeric port: 'port'"),
    IncompleteRead(b"{"),
    BadStatusLine("nonsense"),
    OverflowError("connect(): port must be 0-65535."),
    RecursionError(),
    (200, []),
    (200, None),
    (200, "text"),
    (200, 1),
)


class FakeHttp:
    """Answers each (method, path) with its (status, json) or raises its exception, and records the requests."""

    def __init__(self, answers):
        self.requests = []
        self._answers = answers

    def __call__(self, method, url, body, timeout):
        path = url.removeprefix(BASE)
        self.requests.append((method, path, body, timeout))
        answer = self._answers[method, path]
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def calls(self):
        return [(method, path) for method, path, _, _ in self.requests]

    def posts(self, path):
        return [body for method, asked, body, _ in self.requests if (method, asked) == ("POST", path)]


class ClientTestCase(unittest.TestCase):
    def client(self, *, version={"version": "0.40.25"}, tags={"models": []}, ps={"models": []},
               show={"capabilities": ["completion"]}, generate={}, embed={}, error=None):
        """A client of a fake server.

        An answer is the JSON of a 200, a (status, json) or an exception; error replaces them all.
        """
        answers = {
            ("GET", "/api/version"): version,
            ("GET", "/api/tags"): tags,
            ("GET", "/api/ps"): ps,
            ("POST", "/api/show"): show,
            ("POST", "/api/generate"): generate,
            ("POST", "/api/embed"): embed,
        }
        self.http = FakeHttp({
            request: error or ((200, answer) if isinstance(answer, dict) else answer)
            for request, answer in answers.items()
        })
        return OllamaClient(BASE, self.http, lambda: NOW)

    def error_of(self, action):
        with self.assertRaises(OllamaError) as cm:
            action()
        return str(cm.exception)


class StateTest(ClientTestCase):
    def test_state_merges_and_orders(self):
        s = self.client(tags=TAGS, ps=PS).state()
        self.assertTrue(s.reachable)
        self.assertEqual(s.version, "0.40.25")
        self.assertEqual([m.name for m in s.models], ["gemma4:e4b", "alpha:7b", "zeta:1b"])
        self.assertEqual(s.models[0], Model("gemma4:e4b", 6600, True, 7000, 1.0, 240))
        self.assertEqual(s.models[1], Model("alpha:7b", 4700, False, 0, 0.0, None))

    def test_partial_gpu_share(self):
        ps = {"models": [{"name": "alpha:7b", "size": 5000, "size_vram": 1000, "expires_at": "2026-12-22T23:01:00Z"}]}
        self.assertEqual(self.client(tags=TAGS, ps=ps).state().models[0].gpu_share, 0.2)

    def test_odd_expiry_means_stays_loaded(self):
        for stamp in ("0001-01-01T00:00:00Z", "2318-01-01T00:00:00+00:00", "", "not a date", None):
            ps = {"models": [{"name": "gemma4:e4b", "size": 7000, "size_vram": 7000, "expires_at": stamp}]}
            m = self.client(tags=TAGS, ps=ps).state().models[0]
            self.assertTrue(m.loaded)
            self.assertIsNone(m.expires_in_s)

    def test_expiry_just_passed_is_zero(self):
        ps = {"models": [{"name": "gemma4:e4b", "size": 7000, "size_vram": 7000, "expires_at": "2026-12-22T22:59:58Z"}]}
        self.assertEqual(self.client(tags=TAGS, ps=ps).state().models[0].expires_in_s, 0)

    def test_loaded_but_not_installed_is_listed(self):
        s = self.client(tags={"models": []}, ps=PS).state()
        self.assertEqual((s.models[0].name, s.models[0].size_disk), ("gemma4:e4b", 0))

    def test_unreachable_and_bad_answers(self):
        self.assertEqual(self.client(error=ConnectionRefusedError()).state(), OllamaState(False, "", ()))
        self.assertEqual(self.client(tags={"unexpected": 1}, ps={}).state().models, ())

    def test_light_state_reads_only_ps(self):
        c = self.client(tags=TAGS, ps=PS)
        s = c.state(full=False)
        self.assertEqual([m.name for m in s.models], ["gemma4:e4b"])
        self.assertEqual([path for _, path in self.http.calls], ["/api/ps"])

    def test_light_state_leaves_out_what_it_did_not_read(self):
        s = self.client(tags=TAGS, ps=PS).state(full=False)
        self.assertEqual(s, OllamaState(True, "", (Model("gemma4:e4b", 0, True, 7000, 1.0, 240),)))

    def test_a_light_state_with_the_installed_models_is_like_a_full_one(self):
        client = self.client(tags=TAGS, ps=PS)
        nothing_loaded = self.client(tags=TAGS, ps={"models": []}).state()
        self.assertEqual(with_installed(client.state(full=False), nothing_loaded), client.state())
        self.assertEqual(with_installed(OllamaState(True, "", ()), client.state()), nothing_loaded)

    def test_a_loaded_model_that_was_not_known_is_listed_too(self):
        light = self.client(ps=PS).state(full=False)
        self.assertEqual(with_installed(light, OllamaState(True, "0.40.25", ())),
                         OllamaState(True, "0.40.25", light.models))

    def test_state_only_reads_and_each_read_has_a_short_timeout(self):
        self.client(tags=TAGS, ps=PS).state()
        self.assertCountEqual(self.http.requests, [
            ("GET", "/api/version", None, 2), ("GET", "/api/tags", None, 2), ("GET", "/api/ps", None, 2)])

    def test_expiry_in_any_offset(self):
        for stamp, seconds in (("2026-12-23T00:05:00.5+01:00", 300), ("2026-12-22T18:00:59.999999999-05:00", 59),
                               ("2027-12-22T22:59:59Z", 365 * 86400 - 1), ("2027-12-22T23:00:01Z", None),
                               ("1999-12-31T23:59:59Z", None), ("9999-12-31T23:59:59-23:59", None),
                               ("0001-01-01T00:00:00+23:59", None), ("2026-12-22T23:04:00", None), (5, None)):
            with self.subTest(stamp):
                ps = {"models": [{"name": "a", "size": 1, "size_vram": 1, "expires_at": stamp}]}
                self.assertEqual(self.client(ps=ps).state().models[0].expires_in_s, seconds)

    def test_no_usable_answer_means_unreachable(self):
        for answer in NO_USABLE_ANSWER:
            for full in (True, False):
                with self.subTest(answer, full=full):
                    self.assertEqual(self.client(error=answer).state(full), UNREACHABLE)

    def test_one_failed_read_means_unreachable(self):
        for read in ("version", "tags", "ps"):
            for answer in (ConnectionResetError(), (500, {"error": "boom"}), (404, {})):
                with self.subTest(read, answer=answer):
                    self.assertEqual(self.client(**{read: answer}).state(), UNREACHABLE)

    def test_models_that_are_not_a_list_count_as_none(self):
        for models in (None, "text", 1, {"name": "a"}):
            with self.subTest(models):
                s = self.client(tags={"models": models}, ps={"models": models}).state()
                self.assertEqual(s, OllamaState(True, "0.40.25", ()))

    def test_entries_without_a_name_are_skipped(self):
        models = [None, "text", 1, [], {}, {"name": None}, {"name": 5}, {"name": ""}, {"name": "a", "size": 3}]
        s = self.client(tags={"models": models}, ps={"models": models}).state()
        self.assertEqual(s.models, (Model("a", 3, True, 0, 0.0, None),))

    def test_sizes_that_are_not_sizes_count_as_zero(self):
        for size in (None, "7000", -1, True, [], float("nan")):
            with self.subTest(size):
                entries = {"models": [{"name": "a", "size": size, "size_vram": size}]}
                self.assertEqual(self.client(tags=entries, ps=entries).state().models,
                                 (Model("a", 0, True, 0, 0.0, None),))

    def test_gpu_share_never_exceeds_one(self):
        ps = {"models": [{"name": "a", "size": 1, "size_vram": 10**400}]}
        self.assertEqual(self.client(ps=ps).state().models[0].gpu_share, 1.0)

    def test_version_that_is_not_text_is_empty(self):
        for version in ({"version": None}, {"version": 1}, {"unexpected": 1}):
            with self.subTest(version):
                self.assertEqual(self.client(version=version).state(), OllamaState(True, "", ()))


class ActionTest(ClientTestCase):
    def test_load_and_unload_text_model(self):
        c = self.client(show={"capabilities": ["completion", "vision"]})
        c.load("gemma4:e4b"); c.unload("gemma4:e4b")
        self.assertEqual(self.http.posts("/api/generate"), [
            {"model": "gemma4:e4b", "stream": False},
            {"model": "gemma4:e4b", "stream": False, "keep_alive": 0}])

    def test_load_embedding_model_uses_embed(self):
        c = self.client(show={"capabilities": ["embedding"]})
        c.load("embed-x")
        self.assertEqual(self.http.posts("/api/embed"), [{"model": "embed-x", "input": "load"}])
        self.assertEqual(self.http.posts("/api/generate"), [])

    def test_errors_carry_ollama_message(self):
        c = self.client(show={"capabilities": ["completion"]}, generate=(500, {"error": "model requires more system memory"}))
        with self.assertRaises(OllamaError) as cm:
            c.load("big:70b")
        self.assertEqual(str(cm.exception), "model requires more system memory")
        with self.assertRaises(OllamaError) as cm:
            self.client(error=ConnectionRefusedError()).load("x")
        self.assertEqual(str(cm.exception), "Ollama is not answering")

    def test_unload_all_tries_every_model(self):
        ps = {"models": [{"name": "a", "size": 1, "size_vram": 1, "expires_at": ""},
                         {"name": "b", "size": 1, "size_vram": 1, "expires_at": ""}]}
        c = self.client(tags={"models": []}, ps=ps, show={"capabilities": ["completion"]})
        c.unload_all()
        self.assertEqual([p["model"] for p in self.http.posts("/api/generate")], ["a", "b"])

    def test_each_action_asks_for_the_kind_of_model_first(self):
        show = ("POST", "/api/show", {"model": "m"}, 5)
        generate = {"model": "m", "stream": False}
        embed = {"model": "m", "input": "load"}
        for capability, action, request in (
            ("completion", "load", ("POST", "/api/generate", generate, 300)),
            ("completion", "unload", ("POST", "/api/generate", {**generate, "keep_alive": 0}, 30)),
            ("embedding", "load", ("POST", "/api/embed", embed, 300)),
            ("embedding", "unload", ("POST", "/api/embed", {**embed, "keep_alive": 0}, 30)),
        ):
            with self.subTest(capability, action=action):
                getattr(self.client(show={"capabilities": [capability]}), action)("m")
                self.assertEqual(self.http.requests, [show, request])

    def test_model_without_a_capabilities_list_is_a_text_model(self):
        for show in ({}, {"capabilities": None}, {"capabilities": "embedding"}):
            with self.subTest(show):
                self.client(show=show).load("m")
                self.assertEqual(self.http.posts("/api/generate"), [{"model": "m", "stream": False}])

    def test_model_with_an_empty_capabilities_list_is_not_a_text_model(self):
        self.client(show={"capabilities": []}).load("m")
        self.assertEqual(self.http.posts("/api/embed"), [{"model": "m", "input": "load"}])

    def test_unknown_model_is_not_loaded(self):
        c = self.client(show=(404, {"error": "model 'm' not found"}))
        self.assertEqual(self.error_of(lambda: c.load("m")), "model 'm' not found")
        self.assertEqual(self.http.calls, [("POST", "/api/show")])

    def test_error_without_a_text_gives_the_status(self):
        for body in ({}, {"error": ""}, {"error": None}, {"error": {"code": 1}}, [], None):
            with self.subTest(body):
                self.assertEqual(self.error_of(lambda: self.client(generate=(503, body)).load("m")), "HTTP 503")

    def test_actions_without_a_usable_answer(self):
        for answer in NO_USABLE_ANSWER:
            for failing in ("error", "generate"):
                for action in ("load", "unload"):
                    with self.subTest(answer, failing=failing, action=action):
                        call = getattr(self.client(**{failing: answer}), action)
                        self.assertEqual(self.error_of(lambda: call("m")), "Ollama is not answering")

    def test_unload_all_without_a_usable_answer(self):
        for answer in NO_USABLE_ANSWER:
            with self.subTest(answer):
                self.assertEqual(self.error_of(self.client(ps=answer).unload_all), "Ollama is not answering")
                self.assertEqual(self.http.calls, [("GET", "/api/ps")])

    def test_unload_all_with_nothing_loaded_does_nothing(self):
        self.client(tags=TAGS).unload_all()
        self.assertEqual(self.http.calls, [("GET", "/api/ps")])

    def test_unload_all_names_every_failure_after_trying_all(self):
        ps = {"models": [{"name": "a"}, {"name": "b"}, {"name": "c"}]}
        self.client(ps=ps)

        def http(method, url, body, timeout):
            status, answer = self.http(method, url, body, timeout)
            if url.endswith("/api/generate") and body["model"] != "b":
                return 500, {"error": f"{body['model']} is stuck"}
            return status, answer

        self.assertEqual(self.error_of(OllamaClient(BASE, http).unload_all), "a: a is stuck; c: c is stuck")
        self.assertEqual([p["model"] for p in self.http.posts("/api/generate")], ["a", "b", "c"])


class RawAnswer(BaseHTTPRequestHandler):
    """Records the request and sends back the server's bytes as they are, so a test can break any part."""

    def do_GET(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.requests.append((self.command, self.path, self.headers.get("Content-Type"), body))
        self.wfile.write(self.server.answer)

    do_POST = do_GET

    def log_message(self, *args):
        pass


class HttpJsonTest(unittest.TestCase):
    def serve(self, answer):
        """The address of a local server that gives this answer to every request."""
        self.server = HTTPServer(("127.0.0.1", 0), RawAnswer)
        self.server.answer = answer
        self.server.requests = []
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        return f"http://127.0.0.1:{self.server.server_port}"

    def test_get(self):
        url = self.serve(b'HTTP/1.1 200 OK\r\n\r\n{"version": "0.40.25"}')
        self.assertEqual(http_json("GET", f"{url}/api/version", None, 5), (200, {"version": "0.40.25"}))
        self.assertEqual(self.server.requests, [("GET", "/api/version", None, b"")])

    def test_post_sends_json(self):
        url = self.serve(b"HTTP/1.1 200 OK\r\n\r\n{}")
        self.assertEqual(http_json("POST", f"{url}/api/show", {"model": "é"}, 5), (200, {}))
        [(method, path, content_type, body)] = self.server.requests
        self.assertEqual((method, path, content_type), ("POST", "/api/show", "application/json"))
        self.assertEqual(json.loads(body), {"model": "é"})

    def test_error_status_is_returned(self):
        url = self.serve(b'HTTP/1.1 404 Not Found\r\n\r\n{"error": "model not found"}')
        self.assertEqual(http_json("POST", url, {}, 5), (404, {"error": "model not found"}))

    def test_error_status_without_json_is_returned_with_an_empty_body(self):
        for body in (b"", b"<html>Bad Gateway</html>", b"\xff"):
            with self.subTest(body):
                url = self.serve(b"HTTP/1.1 502 Bad Gateway\r\n\r\n" + body)
                self.assertEqual(http_json("GET", url, None, 5), (502, {}))

    def test_redirected_post_is_not_a_success(self):
        url = self.serve(b"HTTP/1.1 308 Permanent Redirect\r\nLocation: /elsewhere\r\n\r\n{}")
        with self.assertRaises(OSError):
            http_json("POST", url, {}, 5)

    def test_unreachable_raises_os_error(self):
        with socket.create_server(("127.0.0.1", 0)) as closed:
            port = closed.getsockname()[1]
        with self.assertRaises(OSError):
            http_json("GET", f"http://127.0.0.1:{port}/api/ps", None, 5)

    def test_silent_server_raises_os_error_after_the_timeout(self):
        with socket.create_server(("127.0.0.1", 0)) as silent:
            with self.assertRaises(OSError):
                http_json("GET", f"http://127.0.0.1:{silent.getsockname()[1]}/api/ps", None, 0.05)

    def test_only_http_addresses_are_opened(self):
        for url in ("", "/api/ps", "127.0.0.1:11434/api/ps", f"file://{__file__}", "data:application/json,{}"):
            with self.subTest(url):
                with self.assertRaises(ValueError):
                    http_json("GET", url, None, 5)

    def test_client_survives_broken_answers(self):
        for answer in (b"", b"nonsense\r\n\r\n", b"HTTP/1.1 200 OK\r\n\r\n", b"HTTP/1.1 200 OK\r\n\r\n<html>",
                       b"HTTP/1.1 200 OK\r\n\r\n\xff", b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{}",
                       b"HTTP/1.1 500 Oops\r\nContent-Length: 100\r\n\r\n{}",
                       b"HTTP/1.1 200 OK\r\n\r\n" + b"[" * 200_000):
            with self.subTest(answer[:60]):
                client = OllamaClient(self.serve(answer))
                self.assertEqual(client.state(), UNREACHABLE)
                with self.assertRaises(OllamaError) as cm:
                    client.unload_all()
                self.assertEqual(str(cm.exception), "Ollama is not answering")

    def test_client_survives_broken_addresses(self):
        for address in ("", " ", "ollama", "127.0.0.1:11434", "http://", "http:///", "http://127.0.0.1:port",
                        "http://127.0.0.1:99999", "http://127.0.0.1:-1", "http://[::1", "http://127.0.0.1 x",
                        "http://127.0.0.1:1/é", "http://" + "a" * 70 + ".invalid", "ftp://", "file:///"):
            with self.subTest(address):
                client = OllamaClient(address)
                self.assertEqual(client.state(), UNREACHABLE)
                for action in (lambda: client.load("m"), lambda: client.unload("m"), client.unload_all):
                    with self.assertRaises(OllamaError) as cm:
                        action()
                    self.assertEqual(str(cm.exception), "Ollama is not answering")


if __name__ == "__main__":
    unittest.main()
