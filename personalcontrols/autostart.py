from pathlib import Path

AUTOSTART_PATH = Path.home() / ".config/autostart/personalcontrols.desktop"
MENU_PATH = Path.home() / ".local/share/applications/personalcontrols.desktop"
ICON_PATH = Path.home() / ".local/share/icons/hicolor/scalable/apps/personalcontrols.svg"
WORKDIR = Path(__file__).resolve().parent.parent  # python -m finds the package from here

# The green tray icon of icons.py.
ICON_SVG = """\
<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 22 22" fill="#27ae60">
  <rect x="3" y="4" width="16" height="4" rx="1.5"/>
  <rect x="3" y="9" width="16" height="4" rx="1.5"/>
  <rect x="3" y="14" width="16" height="4" rx="1.5"/>
</svg>
"""


def desktop_entry(python: str, workdir: Path) -> str:
    return f"""\
[Desktop Entry]
Type=Application
Name=PersonalControls
Comment=Docker and Ollama status and control
Exec={python} -m personalcontrols
Path={workdir}
Icon=personalcontrols
Terminal=false
Categories=Utility;System;
"""


def is_enabled(path: Path = AUTOSTART_PATH) -> bool:
    return path.is_file()


def set_enabled(on: bool, python: str, workdir: Path, path: Path = AUTOSTART_PATH) -> None:
    """Can raise OSError."""
    if on:
        _write(path, desktop_entry(python, workdir))
    else:
        path.unlink(missing_ok=True)


def install_menu_entry(python: str, workdir: Path, menu_path: Path = MENU_PATH, icon_path: Path = ICON_PATH) -> None:
    """Can raise OSError."""
    _write(menu_path, desktop_entry(python, workdir))
    _write(icon_path, ICON_SVG)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
