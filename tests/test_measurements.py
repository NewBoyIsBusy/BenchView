import csv
import io
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from measurements import Recorder


def read_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


def instruments():
    return {
        "dmm": dict(online=True, model="DMM6500", function="VOLT:DC", value=-0.125,
                    unit="V", range=10, auto=False, continuous=True, sample_id="A",
                    updated=1788000010, sample_time=1788000009.5, fresh=True, live=True),
        "scope": dict(online=True, model="ZDS3024 Plus", timebase=0.002, run="Run",
                      updated=1788000011, sample_rate=1e6, channels=[
                          dict(id=4, enabled=True, unit="A", scale=10, probe=100,
                               min=-1, max=4.5, avg=0.0, vpp=5.5),
                          dict(id=1, enabled=False, unit="V", scale=5, avg=33),
                      ]),
    }


class RecorderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "records"
        self.r = Recorder(self.folder)
        self.addCleanup(self.r.stop)
        self.clock = self.enterContext(patch("measurements.time.monotonic", return_value=10))

    def test_snapshot_excel_and_offline(self):
        state = instruments()
        data = self.r.snapshot(state)
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        row, = read_rows(data)
        self.assertNotIn(None, row)
        self.assertNotIn(None, row.values())
        self.assertEqual(row["读数"], "-0.125")
        self.assertEqual(row["自动量程"], "否")
        self.assertEqual(row["CH4_峰峰值"], "5.5")
        self.assertEqual(row["CH4_平均值"], "0.0")
        self.assertEqual(row["CH1_开启"], "否")
        self.assertFalse(row["CH1_平均值"])
        self.assertFalse(row["CH3_开启"])
        self.assertFalse(self.folder.exists())
        state["scope"]["online"] = False
        state["dmm"].update(online=False, error="=SUM(1,2)\n")
        row, = read_rows(self.r.snapshot(state))
        self.assertEqual(row["万用表连接"], "离线")
        self.assertTrue(row["万用表状态"].startswith("'="))
        self.assertFalse(row["CH4_峰峰值"] or row["读数"] or row["时基(s/div)"])

    def test_recording_and_interrupted_process_recovery(self):
        self.r.tick(instruments())
        self.assertEqual(self.r.list_files(), [])
        name = self.r.start(0.5)["name"]
        self.r.tick(instruments())
        self.clock.return_value = 10.4
        self.r.tick(instruments())
        self.assertEqual(self.r.status()["rows"], 1)
        self.clock.return_value = 10.6
        self.r.tick(instruments())
        self.clock.return_value = 11
        self.r.tick(instruments())
        self.clock.return_value = 90.1
        self.r.tick({})
        self.r.tick({})
        content = self.r.read_bytes(name)
        self.assertEqual(len(read_rows(content)), 4)
        self.assertEqual(self.r.list_files()[0]["bytes"], len(content))
        # A second process can already read every complete row.
        restart = Recorder(self.folder)
        self.assertFalse(restart.status()["active"])
        self.assertEqual(restart.read_bytes(name), content)
        self.assertFalse(self.r.stop()["active"])
        self.clock.return_value = 100
        self.r.tick({})
        self.assertEqual(self.r.read_bytes(name), content)

    def test_cache_and_duplicate_handling(self):
        state = instruments()
        state["dmm"].update(fresh=False, live=False)
        snapshot, = read_rows(self.r.snapshot(state))
        self.assertEqual(snapshot["读数来源"], "缓存")
        self.assertEqual(snapshot["读数"], "-0.125")
        name = self.r.start(1)["name"]
        self.r.tick(state)
        self.clock.return_value = 11
        state["dmm"].update(sample_id="B", fresh=False, live=True)
        self.r.tick(state)
        self.clock.return_value = 12
        self.r.tick(state)
        rows = read_rows(self.r.read_bytes(name))
        self.assertEqual([r["读数"] for r in rows], ["", "-0.125", ""])
        self.assertEqual([r["读数来源"] for r in rows], ["缓存", "当前", "缓存"])

    def test_validation_and_no_overwrite(self):
        for invalid in (0, -1, 0.001, True, None, "1", float("nan")):
            with self.assertRaises(ValueError):
                self.r.start(invalid)
        with patch("measurements.time.time", return_value=1788000010):
            first = self.r.start(1)["name"]
            with self.assertRaises(ValueError):
                self.r.start(1)
            self.r.stop()
            second = self.r.start(1)["name"]
        self.assertNotEqual(first, second)
        (self.folder / "private.csv").write_text("private")
        self.assertEqual(len(self.r.list_files()), 2)
        for invalid in ("private.csv", "../" + first, "..\\" + first, str(self.folder / first),
                        first + ":hidden", first + "\n", None, first + ".csv"):
            with self.assertRaises(FileNotFoundError):
                self.r.path_for(invalid)

    def test_disk_error_preserves_complete_rows_and_allows_restart(self):
        with patch("measurements.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.r.start(2)
        self.assertIn("disk full", self.r.status()["error"])
        self.assertFalse(self.r.list_files())
        name = self.r.start(1)["name"]
        self.r.tick(instruments())
        data = self.r.read_bytes(name)
        self.clock.return_value = 11
        with patch("measurements.os.fsync", side_effect=OSError("disk full")):
            self.r.tick(instruments())
        self.assertFalse(self.r.status()["active"])
        self.assertIn("disk full", self.r.status()["error"])
        self.assertEqual(self.r.read_bytes(name), data)
        self.assertEqual(self.r.start(5)["error"], "")

    def test_concurrent_ticks_commit_once(self):
        self.r.start(1)
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(self.r.tick, [instruments()] * 16))
        self.assertEqual(self.r.status()["rows"], 1)


if __name__ == "__main__":
    unittest.main()
