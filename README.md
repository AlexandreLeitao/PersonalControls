# PersonalControls

A small tray app for KDE Plasma. It shows what Docker, Ollama and the PC are doing. It starts and stops containers, loads and unloads models, and frees the PC for a game with one click.

![Two views of the window: on the left, containers running and a model loaded; on the right, gaming mode with everything stopped](screenshots/window.png)

Left: at work. Right: in gaming mode. The data in the picture is made up.

## What you need

- KDE Plasma 6.6 or newer, on Wayland.
- The system packages from the next section.
- The `docker` command, working without a password.
- An NVIDIA card with `nvidia-smi`, if you want the graphics card numbers.

**AMD and Intel graphics cards are not supported yet.** The app still runs, and containers, models and Gaming mode work the same. Only the GPU and video memory meters say "No data".

So far the app has been used on one PC only: CachyOS, which is based on Arch, with Plasma 6.8 and an NVIDIA card. Its tests also run on Fedora, Ubuntu and Debian testing, but nobody has used it on a real desktop there yet. If you do, please [say how it went](https://github.com/AlexandreLeitao/PersonalControls/issues).

## Install it

### As a package, on Arch

This also works on systems based on Arch, such as CachyOS. In a new, empty folder, run:

```
curl -LO https://raw.githubusercontent.com/AlexandreLeitao/PersonalControls/master/packaging/arch/PKGBUILD
makepkg -si
```

This builds the latest release and installs it with the packages it needs. PersonalControls is then in the application launcher, and you can skip to [Use it](#use-it). It does not update by itself: for a new release, run the same two commands again.

If you used the app from a folder before, first turn off **Start on login**, quit the app and [take that copy out of the launcher](#files-it-writes).

To remove the package, turn off **Start on login**, quit the app and run `sudo pacman -R personalcontrols`.

### From a folder, on any system

1. Install the system packages.

   Arch, CachyOS, EndeavourOS, Manjaro:

   ```
   sudo pacman -S --needed python-pyqt6 python-psutil kirigami qqc2-desktop-style layer-shell-qt
   ```

   Fedora 44 or newer:

   ```
   sudo dnf install python3-pyqt6 python3-psutil kf6-kirigami kf6-qqc2-desktop-style layer-shell-qt
   ```

   Ubuntu 26.04 or newer, Debian testing:

   ```
   sudo apt install python3-pyqt6 python3-pyqt6.qtqml python3-pyqt6.qtquick python3-psutil qml6-module-org-kde-kirigami qml6-module-org-kde-desktop qml6-module-org-kde-layershell
   ```

   Do not install PyQt6 with pip: that copy cannot load the KDE parts of the window.

2. Download the source code of the [latest release](https://github.com/AlexandreLeitao/PersonalControls/releases/latest) and unpack it where it can stay, for example in your home folder.

"This folder" below means the unpacked folder. `python3 -m personalcontrols --version` prints the version.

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

On Ubuntu and Debian the tests also need the package `python3-pyqt6.qtsvg`.

The tests use stand-ins for Docker and Ollama. They do not touch your containers or models.

## License

PersonalControls is free software under the GNU General Public License, version 3 or later. The full text is in [LICENSE](LICENSE). It comes with no warranty.
