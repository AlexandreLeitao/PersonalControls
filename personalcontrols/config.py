import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_PATH = Path.home() / ".config/personalcontrols/config.toml"
STATE_PATH = Path.home() / ".local/state/personalcontrols/state.json"
CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")


@dataclass(frozen=True)
class Config:
    ollama_url: str = "http://127.0.0.1:11434"
    webui_url: str = "http://127.0.0.1:3000"
    corner: str = "bottom-right"
    screen: str = ""


def load_config(path: Path) -> Config:
    """Never raises: whatever is missing or broken falls back to its default."""
    defaults = Config()
    try:
        with path.open("rb") as file:
            values = tomllib.load(file)
    except FileNotFoundError:
        return defaults
    # ValueError covers bad TOML and bad UTF-8; deep nesting exhausts tomllib's recursion.
    except (OSError, ValueError, RecursionError) as error:
        print(f"personalcontrols: ignoring settings in {path}: {error}", file=sys.stderr)
        return defaults

    def text(key: str) -> str:
        value = values.get(key)
        return value if isinstance(value, str) else getattr(defaults, key)

    corner = text("corner")
    return Config(
        ollama_url=text("ollama_url").rstrip("/"),
        webui_url=text("webui_url").rstrip("/"),
        corner=corner if corner in CORNERS else defaults.corner,
        screen=text("screen"),
    )
