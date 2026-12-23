import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

from personalcontrols.config import CONFIG_PATH, CORNERS, STATE_PATH, Config, load_config


class LoadConfigTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.dir / "config.toml"
        self.stderr = self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def write(self, text):
        self.path.write_text(text, encoding="utf-8")

    def assert_defaults_and_one_line(self, path):
        self.stderr.seek(0)
        self.stderr.truncate()
        self.assertEqual(load_config(path), Config())
        lines = self.stderr.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn(str(path), lines[0])

    def test_missing_file_gives_defaults(self):
        self.assertEqual(load_config(self.dir / "none.toml"), Config())

    def test_values_are_read(self):
        self.write('ollama_url = "http://127.0.0.1:9999/"\ncorner = "top-left"\nscreen = "DP-3"\n')
        c = load_config(self.path)
        self.assertEqual((c.ollama_url, c.corner, c.screen), ("http://127.0.0.1:9999", "top-left", "DP-3"))
        self.assertEqual(c.webui_url, "http://127.0.0.1:3000")

    def test_broken_files_give_defaults(self):
        for text in ("", "corner = ", "corner = 5\n", 'corner = "middle"\n', "\x00\x01"):
            self.write(text)
            self.assertEqual(load_config(self.path).corner, "bottom-right")

    def test_a_missing_file_is_silent(self):
        load_config(self.dir / "none.toml")
        load_config(self.dir / "no-directory" / "none.toml")
        self.assertEqual(self.stderr.getvalue(), "")

    def test_a_file_that_cannot_be_parsed_gives_one_line_on_stderr(self):
        broken = {
            "truncated": b'screen = "DP-3"\ncorner = ',
            "control characters": b"\x00\x01",
            "invalid UTF-8": b'screen = "\xff\xfe"\n',
            "nested too deeply": b"screen = " + b"[" * 100_000,
        }
        for name, content in broken.items():
            with self.subTest(name):
                self.path.write_bytes(content)
                self.assert_defaults_and_one_line(self.path)

    def test_a_directory_gives_one_line_on_stderr(self):
        self.assert_defaults_and_one_line(self.dir)

    @unittest.skipIf(os.geteuid() == 0, "root can read every file")
    def test_a_file_without_read_permission_gives_one_line_on_stderr(self):
        self.write('corner = "top-left"\n')
        self.path.chmod(0)
        self.assert_defaults_and_one_line(self.path)

    def test_a_bad_value_does_not_affect_the_other_keys(self):
        good = {
            "ollama_url": "http://127.0.0.1:9999",
            "webui_url": "http://127.0.0.1:4000",
            "corner": "top-left",
            "screen": "DP-3",
        }
        for bad_key in good:
            for bad_value in ("5", "true", '["top-left"]', '{ a = "b" }'):
                with self.subTest(key=bad_key, value=bad_value):
                    lines = [f'{key} = "{value}"' for key, value in good.items() if key != bad_key]
                    self.write("\n".join([*lines, f"{bad_key} = {bad_value}"]))
                    expected = Config(**{k: v for k, v in good.items() if k != bad_key})
                    self.assertEqual(load_config(self.path), expected)
        self.assertEqual(self.stderr.getvalue(), "")

    def test_an_address_without_http_gives_the_default_for_its_key_and_one_line_on_stderr(self):
        for key, other, default in (("ollama_url", "webui_url", "http://127.0.0.1:11434"),
                                    ("webui_url", "ollama_url", "http://127.0.0.1:3000")):
            for bad in ("127.0.0.1:11434", "localhost:3000", "", "/", "http://", "https:///", "http:/127.0.0.1",
                        "ftp://127.0.0.1", "file:///etc/passwd", " http://127.0.0.1"):
                with self.subTest(key=key, value=bad):
                    self.stderr.seek(0); self.stderr.truncate()
                    self.write(f'{key} = "{bad}"\n{other} = "https://b:2"\ncorner = "top-left"\n')
                    self.assertEqual(load_config(self.path),
                                     Config(**{key: default, other: "https://b:2", "corner": "top-left"}))
                    self.assertEqual(self.stderr.getvalue(), f"personalcontrols: ignoring {key} in {self.path}: "
                                                             f"{bad!r} is not an address like {default}\n")

    def test_every_corner_is_accepted(self):
        for corner in CORNERS:
            self.write(f'corner = "{corner}"\n')
            self.assertEqual(load_config(self.path).corner, corner)

    def test_unknown_keys_are_ignored(self):
        self.write('theme = "dark"\nscreen = "DP-3"\n[window]\ncorner = "top-left"\n')
        self.assertEqual(load_config(self.path), Config(screen="DP-3"))
        self.assertEqual(self.stderr.getvalue(), "")

    def test_trailing_slash_is_stripped_from_both_urls(self):
        self.write('ollama_url = "http://a:1/"\nwebui_url = "http://b:2/chat/"\n')
        c = load_config(self.path)
        self.assertEqual((c.ollama_url, c.webui_url), ("http://a:1", "http://b:2/chat"))


class ConstantsTest(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(
            Config(),
            Config(
                ollama_url="http://127.0.0.1:11434",
                webui_url="http://127.0.0.1:3000",
                corner="bottom-right",
                screen="",
            ),
        )

    def test_paths(self):
        self.assertEqual(CONFIG_PATH, Path.home() / ".config/personalcontrols/config.toml")
        self.assertEqual(STATE_PATH, Path.home() / ".local/state/personalcontrols/state.json")


if __name__ == "__main__":
    unittest.main()
