import re
from collections.abc import Mapping, Sequence

from personalcontrols.docker_cli import Container, Stat
from personalcontrols.gaming import Saved
from personalcontrols.gpu import GpuInfo
from personalcontrols.host import HostInfo
from personalcontrols.ollama import Model, OllamaState
from personalcontrols.snapshot import ProjectGroup, Snapshot, group_projects, tray_state

MIB = 1024**2
GIB = 1024**3

VRAM_HOT = 0.85
FULLY_ON_GPU = 0.99
VISIBLE_MODELS = 4

NO_DATA = "No data"


def fmt_bytes(n: int) -> str:
    """Binary units with the short names, so 1 GB is 1024 MB."""
    if round(n / MIB) < 1024:
        return f"{n / MIB:.0f} MB"
    return f"{n / GIB:.1f} GB"


def fmt_duration(seconds: int) -> str:
    hours, minutes = divmod(seconds // 60, 60)
    if hours:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    return f"{minutes} min" if minutes else "under 1 min"


def build_view(s: Snapshot, saved: Saved | None, busy: Sequence[str], errors: Mapping[str, str]) -> dict:
    """Everything the window and the menu show, in types that convert to QML."""
    return {
        "trayState": tray_state(s),
        "pill": _pill(s, saved),
        "host": None if s.host is None else _host(s.host) | _gpu(s.gpu),
        "dockerActive": s.docker_active,
        "projects": [_project(group, s.stats) for group in group_projects(s.containers)],
        "ollama": _ollama(s.ollama),
        "gaming": _gaming(s.containers, saved, busy),
        "busy": list(busy),
        "errors": {
            "docker": _short_ids(errors.get("docker") or s.docker_error),
            "ollama": _short_ids(errors.get("ollama", "")),
            "gaming": _short_ids(errors.get("gaming", "")),
        },
    }


def _short_ids(error: str) -> str:
    """Cuts long ids to 12 digits, as docker does: the reason comes after them and must fit in the window."""
    return re.sub(r"([0-9a-fA-F]{12})[0-9a-fA-F]{20,}", r"\1", error)


def _pill(s: Snapshot, saved: Saved | None) -> str:
    if saved is not None:
        return "Gaming mode"
    if not s.docker_active:
        return "Docker not running"
    loaded = sum(model.loaded for model in s.ollama.models)
    if loaded:
        return "Model loaded" if loaded == 1 else f"{loaded} models loaded"
    return "Running" if _any_running(s.containers) else "All stopped"


def _any_running(containers: Sequence[Container]) -> bool:
    return any(container.running for container in containers)


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _host(host: HostInfo) -> dict:
    return {
        "cpu": host.cpu_percent / 100,
        "cpuText": f"{host.cpu_percent:.0f}%",
        "ram": _share(host.ram_used_bytes, host.ram_total_bytes),
        "ramText": f"{host.ram_used_bytes / GIB:.1f} / {host.ram_total_bytes / GIB:.0f} GB",
    }


def _gpu(gpu: GpuInfo | None) -> dict:
    if gpu is None:
        return {"gpuAvailable": False, "gpu": 0.0, "gpuText": NO_DATA,
                "vram": 0.0, "vramText": NO_DATA, "vramHot": False}
    vram = _share(gpu.vram_used_mib, gpu.vram_total_mib)
    return {
        "gpuAvailable": True,
        "gpu": gpu.util_percent / 100,
        "gpuText": f"{gpu.util_percent}% · {gpu.temp_c}°C",
        "vram": vram,
        "vramText": f"{gpu.vram_used_mib / 1024:.1f} / {gpu.vram_total_mib / 1024:.1f} GB",
        "vramHot": vram > VRAM_HOT,
    }


def _project(group: ProjectGroup, stats: Mapping[str, Stat]) -> dict:
    return {
        "name": group.name,
        "label": group.name or "Other containers",
        "canStop": any(_can_stop(container) for container in group.containers),
        "busyKey": f"project:{group.name}",
        "controllable": group.name != "",
        "containers": [_container(container, stats.get(container.name)) for container in group.containers],
    }


def _can_stop(container: Container) -> bool:
    # To docker a container between two tries is running already: a start does nothing, and a stop ends the loop.
    return container.running or container.state == "restarting"


def _container(container: Container, stat: Stat | None) -> dict:
    cpu_text, mem_text = "", ""
    if not container.running:
        mem_text = container.state if container.state in ("restarting", "paused") else "stopped"
    elif stat is not None:
        cpu_text, mem_text = f"{stat.cpu_percent:.1f}%", fmt_bytes(stat.mem_bytes)
    return {
        "name": container.name,
        "running": container.running,
        "canStop": _can_stop(container),
        "cpuText": cpu_text,
        "memText": mem_text,
        "busyKey": f"container:{container.name}",
    }


def _ollama(ollama: OllamaState) -> dict:
    count = len(ollama.models)
    header = "Ollama"
    if ollama.version:  # empty when Ollama does not answer, or in a light reading that was not completed
        header += f" · {ollama.version}"
        if count > VISIBLE_MODELS:
            header += f" · {count} models"
    return {
        "reachable": ollama.reachable,
        "header": header,
        "anyLoaded": any(model.loaded for model in ollama.models),
        "models": [_model(model) for model in ollama.models],
        "moreText": f"{count - VISIBLE_MODELS} more below · scroll the list" if count > VISIBLE_MODELS else "",
    }


def _model(model: Model) -> dict:
    partly_on_cpu = model.loaded and model.gpu_share < FULLY_ON_GPU
    if not model.loaded:
        detail = f"Installed · {fmt_bytes(model.size_disk)} on disk"
    elif partly_on_cpu:
        detail = f"Loaded · only {model.gpu_share * 100:.0f}% on the GPU, rest on CPU (slow)"
    else:
        left = model.expires_in_s
        until = "stays loaded" if left is None else f"unloads in {fmt_duration(left)}"
        detail = f"Loaded · {fmt_bytes(model.size_vram)} in video memory · {until}"
    return {
        "name": model.name,
        "loaded": model.loaded,
        "warn": partly_on_cpu,
        "busyKey": f"model:{model.name}",
        "detail": detail,
    }


def _gaming(containers: Sequence[Container], saved: Saved | None, busy: Sequence[str]) -> dict:
    # A container on its way up or down could be missed by the saved list and run during the game,
    # and Back to work would not start one that is still stopping.
    moving = any(key == "gaming" or key.startswith(("container:", "project:")) for key in busy)
    # The list is saved before anything stops, so while gaming is busy nothing may be freed yet.
    done = saved is not None and "gaming" not in busy
    return {
        "active": saved is not None,
        "canEnter": saved is None and not moving and "docker" not in busy and _any_running(containers),
        "canLeave": saved is not None and not moving,
        "banner": _banner(saved) if done else "",
        "restoreNote": "" if saved is None
        else f"Starts again what was running before: {', '.join(saved.containers)}.",
    }


def _banner(saved: Saved) -> str:
    ram = f"{fmt_bytes(saved.freed_ram_bytes)} of RAM"
    if saved.freed_vram_mib is None:
        return f"Freed {ram}."
    return f"Freed {fmt_bytes(saved.freed_vram_mib * MIB)} of video memory and {ram}."


def menu_items(view: dict, start_on_login: bool) -> list[dict | None]:
    """The right-click menu; None is a separator. The view is {} before the first reading."""
    always = [_item("webui", "Open WebUI"), _item("autostart", "Start on login", checked=start_on_login),
              _item("quit", "Quit")]
    if not view:
        return always
    busy = view["busy"]
    idle = "gaming" not in busy
    gaming, ollama = view["gaming"], view["ollama"]
    items: list[dict | None] = [
        _item("gaming:leave", "Back to work", gaming["canLeave"]) if gaming["active"]
        else _item("gaming:enter", "Gaming mode", gaming["canEnter"]),
        _item("ollama:unload_all", "Unload all models", ollama["anyLoaded"] and idle and "ollama" not in busy),
        None,
    ]
    for project in view["projects"]:
        if project["controllable"]:
            name, enabled = project["name"], idle and project["busyKey"] not in busy
            action, label = ("stop", "Stop") if project["canStop"] else ("start", "Start")
            items += [_item(f"project:{name}:{action}", f"{label} {name}", enabled),
                      _item(f"project:{name}:restart", f"Restart {name}", enabled)]
    return [*items, None, *always]


def _item(item_id: str, label: str, enabled: bool = True, checked: bool | None = None) -> dict:
    return {"id": item_id, "label": label, "enabled": enabled, "checked": checked}
