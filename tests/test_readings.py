import unittest
from types import SimpleNamespace
from unittest.mock import patch

from test_docker_cli import FakeRun

from personalcontrols.gpu import GpuInfo, read_gpu
from personalcontrols.host import HostInfo, read_host
from personalcontrols.runner import CmdResult


class GpuTest(unittest.TestCase):
    def test_gpu_parses_first_card(self):
        fake = FakeRun(CmdResult(0, "38, 62, 924, 8192\n5, 40, 10, 4096\n", ""))
        self.assertEqual(read_gpu(fake), GpuInfo(38, 62, 924, 8192))
        self.assertEqual(fake.calls[0][0], ["nvidia-smi",
            "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits"])

    def test_gpu_unavailable_gives_none(self):
        for result in (CmdResult(127, "", "not found"), CmdResult(0, "", ""),
                       CmdResult(0, "[N/A], 62, 924, 8192\n", ""), CmdResult(0, "garbage\n", "")):
            self.assertIsNone(read_gpu(FakeRun(result)))

    def test_gpu_rounds_decimals(self):
        fake = FakeRun(CmdResult(0, "49, 36.66, 968, 8192\n", ""))
        self.assertEqual(read_gpu(fake), GpuInfo(49, 37, 968, 8192))

    def test_gpu_query_has_a_timeout(self):
        fake = FakeRun(CmdResult(0, "38, 62, 924, 8192\n", ""))
        read_gpu(fake)
        self.assertEqual([timeout for _, timeout in fake.calls], [5])

    def test_gpu_reading_that_is_not_four_numbers_gives_none(self):
        for line in ("38, 62, 924", "38, 62, 924, 8192, 1", "38, 62, 924, ", "38, nan, 924, 8192",
                     "38, inf, 924, 8192"):
            with self.subTest(line):
                self.assertIsNone(read_gpu(FakeRun(CmdResult(0, f"{line}\n", ""))))

    def test_gpu_output_of_a_failed_command_is_not_used(self):
        self.assertIsNone(read_gpu(FakeRun(CmdResult(9, "38, 62, 924, 8192\n", ""))))


class HostTest(unittest.TestCase):
    def test_host_reading_is_sane(self):
        h = read_host()
        self.assertTrue(0 <= h.cpu_percent <= 100)
        self.assertTrue(0 < h.ram_used_bytes < h.ram_total_bytes)

    def test_host_reading_comes_from_psutil(self):
        memory = SimpleNamespace(total=1000, available=400, used=500)
        with (patch("psutil.cpu_percent", return_value=12.5) as cpu_percent,
              patch("psutil.virtual_memory", return_value=memory)):
            self.assertEqual(read_host(), HostInfo(12.5, 600, 1000))
        # Without an interval psutil answers 0.0 on every thread that has not asked before.
        cpu_percent.assert_called_once_with(interval=0.1)


if __name__ == "__main__":
    unittest.main()
