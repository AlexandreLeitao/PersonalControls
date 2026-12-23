import json
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit

READ_TIMEOUT = 2
SHOW_TIMEOUT = 5
LOAD_TIMEOUT = 300
UNLOAD_TIMEOUT = 30

NOT_ANSWERING = "Ollama is not answering"

# Besides OSError: ValueError is a bad address or an answer that is not JSON, OverflowError a port
# out of range, and RecursionError an answer nested too deeply.
REQUEST_ERRORS = (OSError, HTTPException, ValueError, OverflowError, RecursionError)


@dataclass(frozen=True)
class Model:
    name: str
    size_disk: int
    loaded: bool
    size_vram: int
    gpu_share: float  # 0.0 when not loaded
    expires_in_s: int | None  # None when not loaded or when it stays loaded


@dataclass(frozen=True)
class OllamaState:
    reachable: bool
    version: str
    models: tuple[Model, ...]  # loaded first, then by name


# method, url, json body, timeout -> status, json
Http = Callable[[str, str, dict | None, float], tuple[int, dict]]


def http_json(method: str, url: str, body: dict | None, timeout: float) -> tuple[int, dict]:
    """Raises OSError when unreachable; an error status is returned, with {} when its body is not JSON."""
    if urlsplit(url).scheme not in ("http", "https"):  # urllib also opens files
        raise ValueError(f"not an http address: {url}")
    request = urllib.request.Request(url, method=method)
    if body is not None:
        request.data = json.dumps(body).encode()
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        with error:
            if error.code < 400:  # a redirect that urllib does not follow, so nothing was done
                raise
            try:
                return error.code, json.loads(error.read())
            except ValueError:
                return error.code, {}


class OllamaError(Exception):
    """A request failed; the text can be shown to the user."""


def _entries(answer: dict) -> dict[str, dict]:
    """The models in an answer, by name, without the entries that have none."""
    models = answer.get("models")
    if not isinstance(models, list):
        return {}
    named = [entry for entry in models if isinstance(entry, dict)]
    return {entry["name"]: entry for entry in named if isinstance(entry.get("name"), str) and entry["name"]}


def _size(entry: dict, key: str) -> int:
    value = entry.get(key)
    return max(value, 0) if type(value) is int else 0


def _seconds_left(expires_at: object, now: datetime) -> int | None:
    """None when the model stays loaded, which Ollama gives as a far-future or a zero date."""
    try:
        expires = datetime.fromisoformat(expires_at)
        left = expires - now
    except (TypeError, ValueError):  # not text, not a date, or a date without an offset
        return None
    if expires.year < 2000 or left > timedelta(days=365):
        return None
    return max(int(left.total_seconds()), 0)


def _model(name: str, installed: dict, loaded: dict | None, now: datetime) -> Model:
    size_disk = _size(installed, "size")
    if loaded is None:
        return Model(name, size_disk, False, 0, 0.0, None)
    size, size_vram = _size(loaded, "size"), _size(loaded, "size_vram")
    gpu_share = min(size_vram, size) / size if size else 0.0
    return Model(name, size_disk, True, size_vram, gpu_share, _seconds_left(loaded.get("expires_at"), now))


def with_installed(light: OllamaState, full: OllamaState) -> OllamaState:
    """The light state, with the version and the installed models of an earlier full one."""
    sizes = {model.name: model.size_disk for model in full.models}
    loaded = [replace(model, size_disk=sizes.pop(model.name, 0)) for model in light.models]
    others = [Model(name, size, False, 0, 0.0, None) for name, size in sorted(sizes.items())]
    return OllamaState(True, full.version, (*loaded, *others))


class OllamaClient:
    def __init__(self, base_url: str, http: Http = http_json,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._base_url = base_url
        self._http = http
        self._now = now

    def state(self, full: bool = True) -> OllamaState:
        """Never raises. Without full only the loaded models are read, so version and size_disk stay empty."""
        try:
            loaded = _entries(self._get("/api/ps"))
            version = self._get("/api/version").get("version") if full else ""
            installed = _entries(self._get("/api/tags")) if full else {}
        except OllamaError:
            return OllamaState(False, "", ())
        now = self._now()
        models = [_model(name, installed.get(name, {}), loaded.get(name), now) for name in installed | loaded]
        models.sort(key=lambda model: (not model.loaded, model.name))
        return OllamaState(True, version if isinstance(version, str) else "", tuple(models))

    def load(self, name: str) -> None:
        self._run_model(name, {}, LOAD_TIMEOUT)

    def unload(self, name: str) -> None:
        self._run_model(name, {"keep_alive": 0}, UNLOAD_TIMEOUT)

    def unload_all(self) -> None:
        """Tries every loaded model before raising an error that names the ones that failed."""
        failures = []
        for name in _entries(self._get("/api/ps")):
            try:
                self.unload(name)
            except OllamaError as error:
                failures.append(f"{name}: {error}")
        if failures:
            raise OllamaError("; ".join(failures))

    def _run_model(self, name: str, options: dict, timeout: float) -> None:
        """A request without a prompt only loads the model, or unloads it when keep_alive is 0."""
        if self._is_text_model(name):
            self._ask("POST", "/api/generate", {"model": name, "stream": False, **options}, timeout)
        else:
            self._ask("POST", "/api/embed", {"model": name, "input": "load", **options}, timeout)

    def _is_text_model(self, name: str) -> bool:
        capabilities = self._ask("POST", "/api/show", {"model": name}, SHOW_TIMEOUT).get("capabilities")
        return not isinstance(capabilities, list) or "completion" in capabilities

    def _get(self, path: str) -> dict:
        return self._ask("GET", path, None, READ_TIMEOUT)

    def _ask(self, method: str, path: str, body: dict | None, timeout: float) -> dict:
        try:
            status, answer = self._http(method, self._base_url + path, body, timeout)
        except REQUEST_ERRORS as error:
            raise OllamaError(NOT_ANSWERING) from error
        if status >= 400:
            reason = answer.get("error") if isinstance(answer, dict) else None
            raise OllamaError(reason if isinstance(reason, str) and reason.strip() else f"HTTP {status}")
        if not isinstance(answer, dict):
            raise OllamaError(NOT_ANSWERING)
        return answer
