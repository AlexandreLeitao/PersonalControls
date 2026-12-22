import unittest

from personalcontrols.runner import CmdError, CmdResult, check, run


class RunTest(unittest.TestCase):
    def test_run_captures_output(self):
        r = run(["sh", "-c", "echo out; echo err >&2; exit 3"], 5)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, "out\n", "err\n"))

    def test_missing_binary_does_not_raise(self):
        self.assertEqual(run(["no-such-binary-xyz"], 5).returncode, 127)

    def test_timeout_does_not_raise(self):
        r = run(["sleep", "5"], 0.2)
        self.assertEqual(r.returncode, 124)
        self.assertIn("timed out", r.stderr)

    def test_a_command_that_cannot_start_names_the_command(self):
        commands = {
            "missing": ["no-such-binary-xyz"],
            "not executable": ["/"],
            "null byte in an argument": ["echo", "a\0b"],
        }
        for name, cmd in commands.items():
            with self.subTest(name):
                r = run(cmd, 5)
                self.assertEqual((r.returncode, r.stdout), (127, ""))
                self.assertRegex(r.stderr, rf"^{cmd[0]}: \w")

    def test_output_that_is_not_utf8_does_not_raise(self):
        r = run(["sh", "-c", r"printf 'a\377b'; printf '\377' >&2"], 5)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "a\ufffdb", "\ufffd"))


class CheckTest(unittest.TestCase):
    def test_check_raises_last_stderr_line(self):
        with self.assertRaises(CmdError) as cm:
            check(CmdResult(1, "", "warning\nError: no such container: x\n\n"))
        self.assertEqual(str(cm.exception), "Error: no such container: x")
        with self.assertRaises(CmdError) as cm:
            check(CmdResult(2, "", ""))
        self.assertEqual(str(cm.exception), "exit code 2")

    def test_blank_stderr_counts_as_empty(self):
        with self.assertRaises(CmdError) as cm:
            check(CmdResult(2, "ignored\n", " \n\t\n"))
        self.assertEqual(str(cm.exception), "exit code 2")

    def test_success_returns_the_result(self):
        result = CmdResult(0, "out\n", "a warning\n")
        self.assertIs(check(result), result)


if __name__ == "__main__":
    unittest.main()
