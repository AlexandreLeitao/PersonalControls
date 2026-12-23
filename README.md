# PersonalControls

A small tray app for KDE Plasma. It shows what Docker, Ollama and the PC are doing. It starts and stops containers, loads and unloads models, and frees the PC for a game with one click.

![Two views of the window: on the left, containers running and a model loaded; on the right, gaming mode with everything stopped](screenshots/window.png)

Left: at work. Right: in gaming mode. The data in the picture is made up.

## What you need

- KDE Plasma on Wayland.
- The system Python with the system packages for PyQt6 and psutil. Do not install PyQt6 from PyPI: that copy cannot load the KDE parts of the window.
- The KDE packages Kirigami, qqc2-desktop-style and layer-shell-qt.
- The `docker` command, working without a password.
- `nvidia-smi` for the graphics card numbers. Without it the window says "No data" there.

## Start it

In this folder, run:

```
python3 -m personalcontrols
```

Only the tray icon appears. Click it to open the window.

If the app is already running, starting it again opens the window of the running copy.

## Put it in the application launcher

In this folder, run:

```
python3 -m personalcontrols --install
```

This adds PersonalControls and its icon to the launcher and prints the two files it wrote. It does not start the app.

To start the app at every login, right-click the tray icon and choose **Start on login**. Choose it again to turn it off.

If you move this folder, do these steps in this order. A copy that is still running keeps using the old folder.

1. Quit the app.
2. In the new folder, run `python3 -m personalcontrols --install`.
3. In the new folder, run `python3 -m personalcontrols`.
4. If **Start on login** is on, turn it off and on again.

## Use it

The colour of the tray icon tells you the state:

| Colour | Meaning |
|---|---|
| Green | At least one container is running and no model is loaded |
| Amber | At least one Ollama model is loaded |
| Grey outline | No container is running and no model is loaded |

- **Left-click** the icon to open or close the window. Esc closes it too.
- **Right-click** the icon for the menu.

The CPU number of a container counts one processor thread as 100%, so it can go above 100%, while the CPU meter under "This PC" counts the whole processor as 100%.

**Gaming mode** unloads every model and stops every running container. The app remembers which containers were running, even after a reboot.

**Back to work** starts those containers again. It does not load the models again: Ollama does that when you next use them.

The Docker engine can be asleep, for example after a reboot. Then the window says that it is not running. **Start Docker** and **Back to work** are the only two actions that wake it.

**Quit** is in the right-click menu. An action that is still running is finished first.

## Settings

The settings file is `~/.config/personalcontrols/config.toml`. You do not need one: without it the app uses these defaults.

```toml
ollama_url = "http://127.0.0.1:11434"
webui_url = "http://127.0.0.1:3000"
corner = "bottom-right"
screen = ""
```

| Key | Meaning |
|---|---|
| `ollama_url` | The address of Ollama |
| `webui_url` | The address of Open WebUI |
| `corner` | Where the window opens: `bottom-right`, `bottom-left`, `top-right` or `top-left` |
| `screen` | The name of the screen for the window, such as `DP-1`. Empty means the main screen in KDE |

`kscreen-doctor -o` lists the names of your screens. If the named screen is not connected, the window opens on the main screen.

Both addresses must start with `http://` or `https://`.

The app reads the file when it starts. After a change, quit the app and start it again. If the app cannot read the file, it uses all the defaults. If one value is wrong, it uses the default for that key only.

## Files it writes

| File | What it is |
|---|---|
| `~/.local/state/personalcontrols/state.json` | The containers that Back to work starts. It exists only in gaming mode |
| `~/.config/autostart/personalcontrols.desktop` | Starts the app at login. It exists only while Start on login is on |
| `~/.local/share/applications/personalcontrols.desktop` | The launcher entry, from `--install` |
| `~/.local/share/icons/hicolor/scalable/apps/personalcontrols.svg` | The launcher icon, from `--install` |
| `~/.cache/personalcontrols/` | A cache that Qt makes so that the window loads faster. You can delete it |

To take the app out of the launcher, delete the launcher entry and the launcher icon.

## What it never does

- It never removes a container, a volume, an image or a model. It only starts, stops and restarts containers, and loads and unloads models.
- It never stops a container that was started with `docker run --rm`, because Docker would then delete it; Gaming mode leaves it running and says so.
- It never changes anything without a click from you.
- It never wakes the Docker engine by itself, not even when it starts at login.
- It never asks for a password.
- It is never a burden while a game runs. While its window is closed, it draws nothing and checks the PC only about every 10 seconds.

## Tests

In this folder, run:

```
python3 -m unittest discover -s tests -v
```

The tests use stand-ins for Docker and Ollama. They do not touch your containers or models.

## License

PersonalControls is free software under the GNU General Public License, version 3 or later. The full text is in [LICENSE](LICENSE). It comes with no warranty.
