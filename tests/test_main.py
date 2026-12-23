"""The whole app, as main() puts it together. It runs in processes that reach nothing but stand-ins."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROGRAMS = ("docker", "systemctl", "nvidia-smi", "kscreen-doctor")

CONTAINERS = {"ollama": ["running", "aistack", False], "open-webui": ["running", "aistack", False],
              "throwaway": ["running", "", True]}              # the last one was started with --rm

# Some builds of Qt and KDE print these on a system without a screen or without the Breeze icons.
NOT_FROM_THE_APP = (
    "qt.core.qobject.connect: QObject::connect: No such signal "
    "QPlatformNativeInterface::systemTrayWindowChanged(QScreen*)\n",
    'kf.iconthemes: Icon theme "breeze-internal" not found.\n',
)

# Takes the place of each program. The project stop ends only once the app has been told to quit.
STAND_IN = """#!%s -IS
import json, os, sys, time
world = os.path.dirname(os.path.dirname(os.path.abspath(sys.argv[0])))
command = [os.path.basename(sys.argv[0]), *sys.argv[1:]]
with open(f"{world}/calls", "a") as calls:
    calls.write(" ".join(command) + "\\n")
with open(f"{world}/containers.json") as file:
    containers = json.load(file)
match command:
    case ["systemctl", "is-active", "docker"]:
        print("active")
    case ["nvidia-smi", *_]:
        print("38, 62, 924, 8192")
    case ["kscreen-doctor", "-j"]:
        print('{"outputs": []}')
    case ["docker", "ps", "-a", *_]:
        for name, (state, project, _) in containers.items():
            print(name, state, project, sep="\\t")
    case ["docker", "stats", "--no-stream", *_]:
        for name, (state, _, _) in containers.items():
            if state == "running":
                print(name, "1.0%%", "500MiB / 31GiB", sep="\\t")
    case ["docker", "inspect", "--format", template, *names]:
        for name in names:                                     # a \\t in the template stays as it is, as in docker
            print(template.replace("{{.Name}}", f"/{name}")
                          .replace("{{.HostConfig.AutoRemove}}", str(containers[name][2]).lower()))
    case ["docker", "compose", "-p", project, "stop"]:
        while not os.path.exists(f"{world}/quitting"):
            time.sleep(0.01)
        for container in containers.values():
            if container[1] == project:
                container[0] = "exited"
        with open(f"{world}/containers.new", "w") as file:
            json.dump(containers, file)
        os.replace(f"{world}/containers.new", f"{world}/containers.json")
    case _:
        sys.exit(f"unexpected: {command}")
""" % sys.executable

# argv: the folder of the test, the port of the stand-in for Ollama.
# steps() yields what has to become true before it goes on.
DRIVE_MAIN = """
import json, os, subprocess, sys, time, traceback
from pathlib import Path
sys.modules["PyQt6.QtQuickControls2"] = None                   # PyQt6 has it only since 6.12
from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtWidgets import QApplication
from personalcontrols import app

world, port = Path(sys.argv[1]), int(sys.argv[2])
seen = {}

def only_stand_ins(event, args):
    if (event == "socket.connect" and args[1] != ("127.0.0.1", port)
            or event == "subprocess.Popen" and args[0] not in ("docker", "systemctl", "nvidia-smi", "kscreen-doctor",
                                                                sys.executable)):
        raise OSError(f"not allowed in a test: {args[:2]}")

class Browser:
    @staticmethod
    def openUrl(url):
        seen["opened"] = url.toString()
        return True

class Tray(app.Tray):
    def __init__(self, backend, window):
        super().__init__(backend, window)
        self.script = steps(self, window)
        self.ready = lambda: True
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.timer.start(10)

    def advance(self):
        if self.ready():
            self.deadline = time.monotonic() + 8
            self.ready = next(self.script, lambda: False)
        assert time.monotonic() < self.deadline, f"nothing happens after {seen}"

    def choose(self, text):
        next(action for action in self.icon.contextMenu().actions() if action.text() == text).trigger()

def steps(tray, window):
    QApplication.instance().aboutToQuit.connect(lambda: (world / "quitting").touch())
    yield lambda: window.property("source").property("view")
    seen["first reading"] = window.property("source").property("view")["pill"]
    names = {item.metaObject().className() for item in window.findChildren(QObject)}
    seen["KDE style"] = "KQuickStyleItem" in names             # it draws the buttons of that style only
    seen["icon, window"] = [tray.icon.isVisible(), window.property("visible")]
    second = subprocess.Popen([sys.executable, "-m", "personalcontrols"],
                              env=os.environ | {"TMPDIR": str(world / "other-tmp")})
    yield lambda: second.poll() is not None
    seen["second start"] = second.returncode
    yield lambda: window.property("visible")
    window.close()                                             # as when its monitor goes away; the app goes on
    tray.choose("Open WebUI")
    tray.choose("Gaming mode")
    yield lambda: "docker compose -p aistack stop" in (world / "calls").read_text()
    seen["saved before the stop"] = (world / "home/.local/state/personalcontrols/state.json").exists()
    tray.choose("Quit")

def give_up(*error):
    traceback.print_exception(*error)
    QApplication.exit(9)

sys.addaudithook(only_stand_ins)
sys.excepthook = give_up
app.QDesktopServices, app.Tray = Browser, Tray
code = app.main(["personalcontrols"])
seen["after main"] = {name: state for name, (state, *_) in json.loads((world / "containers.json").read_text()).items()}
print(json.dumps(seen))
sys.exit(code)
"""


class OllamaStandIn(BaseHTTPRequestHandler):
    """Ollama with one model, which is loaded until a request unloads it."""

    def do_GET(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or "null")
        self.server.requests.append((self.command, self.path, body))
        if self.path == "/api/generate" and body.get("keep_alive") == 0:
            self.server.loaded = False
        models = [{"name": "gemma4:e4b", "size": 6600, "size_vram": 6600}]
        answers = {"/api/version": {"version": "0.40.25"}, "/api/tags": {"models": models},
                   "/api/ps": {"models": models if self.server.loaded else []}}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(answers.get(self.path, {})).encode())

    do_POST = do_GET

    def log_message(self, *args):
        pass


class MainTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ("bin", "home/.config/personalcontrols", "tmp", "other-tmp"):
            (self.dir / folder).mkdir(parents=True)
        (self.dir / "run").mkdir(mode=0o700)                   # Qt wants it private
        (self.dir / "containers.json").write_text(json.dumps(CONTAINERS))
        for program in PROGRAMS:
            (self.dir / "bin" / program).write_text(STAND_IN)
            (self.dir / "bin" / program).chmod(0o755)
        self.ollama = HTTPServer(("127.0.0.1", 0), OllamaStandIn)
        self.ollama.requests, self.ollama.loaded = [], True
        thread = threading.Thread(target=self.ollama.serve_forever, args=(0.01,))
        thread.start()
        for cleanup in (self.ollama.server_close, thread.join, self.ollama.shutdown):    # the last one comes first
            self.addCleanup(cleanup)
        self.config = self.dir / "home/.config/personalcontrols/config.toml"
        self.settings = f'ollama_url = "http://127.0.0.1:{self.ollama.server_port}"\nwebui_url = "http://webui.test"\n'
        self.config.write_text(self.settings)

    def start(self, *args):
        process = self.enterContext(subprocess.Popen(
            [sys.executable, *args], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True,
            # Nothing comes from the real environment: no display, no message bus and no other program.
            env={"PATH": str(self.dir / "bin"), "HOME": str(self.dir / "home"), "TMPDIR": str(self.dir / "tmp"),
                 "XDG_RUNTIME_DIR": str(self.dir / "run"), "LANG": "C.UTF-8",
                 "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.dir}/no-bus",
                 "QT_QPA_PLATFORM": "offscreen", "QML_DISABLE_DISK_CACHE": "1",
                 "QT_LOGGING_RULES": "layershellqt.warning=false"},
        ))
        self.addCleanup(self.end, process)
        return process

    def finish(self, process, timeout):
        """What the process printed, and its errors."""
        output, errors = process.communicate(timeout=timeout)
        return output, "".join(line for line in errors.splitlines(keepends=True) if line not in NOT_FROM_THE_APP)

    def end(self, process):
        try:
            os.killpg(process.pid, signal.SIGKILL)             # with whatever it started
        except ProcessLookupError:
            pass

    def test_from_the_first_reading_to_quitting_while_gaming_mode_stops_the_containers(self):
        app = self.start("-c", DRIVE_MAIN, str(self.dir), str(self.ollama.server_port))
        output, errors = self.finish(app, 30)
        self.assertEqual((app.returncode, errors), (0, ""))
        self.assertEqual(json.loads(output), {
            "first reading": "Model loaded",
            "KDE style": True,
            "icon, window": [True, False],
            "second start": 0,                                 # and it opened the window of the first
            "opened": "http://webui.test",
            "saved before the stop": True,
            "after main": {"ollama": "exited", "open-webui": "exited", "throwaway": "running"},
        })
        state = json.loads((self.dir / "home/.local/state/personalcontrols/state.json").read_text())
        self.assertEqual(state, {"containers": ["ollama", "open-webui"], "freed_vram_mib": 0,
                                 "freed_ram_bytes": 2 * 500 * 1024**2})
        self.assertEqual(self.config.read_text(), self.settings)
        self.assertIn(("POST", "/api/generate", {"model": "gemma4:e4b", "stream": False, "keep_alive": 0}),
                      self.ollama.requests)
        calls = [call.split() for call in (self.dir / "calls").read_text().splitlines()]
        self.assertEqual({call[1] for call in calls if call[0] == "docker"}, {"ps", "stats", "inspect", "compose"})
        self.assertEqual([call for call in calls if call[1] == "compose"],
                         [["docker", "compose", "-p", "aistack", "stop"]])

    def test_ctrl_c_ends_the_app_at_once(self):
        app = self.start("-m", "personalcontrols")
        deadline = time.monotonic() + 20
        while ("GET", "/api/tags", None) not in self.ollama.requests:      # the end of the first reading
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        app.send_signal(signal.SIGINT)
        self.assertEqual(self.finish(app, 3), ("", ""))
        self.assertEqual(app.returncode, -signal.SIGINT)


if __name__ == "__main__":
    unittest.main()
