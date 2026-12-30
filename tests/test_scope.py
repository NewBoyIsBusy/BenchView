"""Scripted SCPI replies. These tests never open a real socket."""

import io
import json
from copy import deepcopy
import unittest
from unittest.mock import patch

from scope import Scope


IDN = "ZHIYUAN ELECT,ZDS3024 Plus,000,V1.33,3.0"
POLL_TAIL = ("2", "4e+06") + ("0", "VOLTage", "10", "5") * 4


class ScopeTest(unittest.TestCase):
    def setUp(self):
        conn = patch("scope.socket.create_connection")
        self.sock = conn.start().return_value
        self.addCleanup(conn.stop)
        sleep = patch("scope.time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)
        self.dev = Scope("unused.invalid")
        self.addCleanup(self.dev.close)

    def replies(self, *items, ident=IDN):
        data = "\r\n".join((ident, *items, ""))
        self.sock.makefile.return_value = io.BytesIO(data.encode())

    def commands(self):
        return [c.args[0].decode().rstrip("\n") for c in self.sock.sendall.call_args_list]

    def test_poll_reads_only_and_never_fills_gaps_with_zero(self):
        self.replies("Run", "2", "4e+06",
                     "0", "VOLTage", "10", "5",
                     "1", "VOLTage", "10", "10",
                     "Valid", "0.2", "Valid", "0", "Valid", "0.4", "Valid", "0.4",
                     "0", "VOLTage", "10", "5",
                     "1", "AMPere", "0.005", "100",
                     "Valid", "NaN", "?", "Invalid", "Valid", "9.999e37")
        state = self.dev.poll()
        json.dumps(state, allow_nan=False)
        off, voltage, _, current = state["channels"]
        self.assertIsNone(off["avg"])
        self.assertEqual(voltage["avg"], .2)
        self.assertEqual(voltage["min"], 0)
        self.assertEqual(current["unit"], "A")
        self.assertIn(100, current["scales"])
        for field in ("min", "max", "avg", "vpp"):
            self.assertIsNone(current[field])
        self.assertTrue(all("?" in cmd for cmd in self.commands()))
        self.assertIn(":MEASure:VAVG? DISPlay,CHANnel2", self.commands())

    def test_wrong_device_blocks_writes(self):
        self.replies(ident="Other,ZDS3024 Plus,0,1")
        with self.assertRaises(ConnectionError):
            self.dev.control("run", "Stop")
        self.assertEqual(self.commands(), ["*IDN?"])
        self.sock.close.assert_called_once()

    def test_no_command_injection_or_unlisted_settings(self):
        self.replies("VOLTage", "10")
        for cmd, value in (
                ("run", "Run\n*RST"), ("run", []), ("timebase", "1;:STOP"),
                ("timebase", False), ("timebase", float("nan")), ("timebase", 6),
                ("channel", {"id": True, "enabled": True}),
                ("channel", {"id": 1, "enabled": "0"}),
                ("scale", {"id": 5, "scale": 1}), ("raw", "*RST"),
                ("scale", {"id": 2, "scale": 500})):
            with self.subTest(action=cmd, value=value), self.assertRaises(ValueError):
                self.dev.control(cmd, value)
        self.assertTrue(all("?" in cmd for cmd in self.commands()))

    def test_controls_with_readback(self):
        self.replies("Stop", "1e-06", "1", "AMPere", ".005", "40", "Run")
        self.dev.control("run", "Stop")
        self.dev.control("timebase", 1e-6)
        self.dev.control("channel", {"id": 2, "enabled": True})
        self.dev.control("scale", {"id": 4, "scale": 40})
        self.dev.control("run", "Run")
        self.dev.control("run", "Single")
        writes = [cmd for cmd in self.commands() if "?" not in cmd]
        self.assertEqual(writes, [":STOP", ":TIMebase:SCALe 1e-06", ":CHANnel2:DISPlay 1",
                                  ":CHANnel4:SCALe 40", ":RUN", ":SINGle"])

    def test_panel_keys_send_exactly_one_short_press_with_no_query(self):
        self.replies()
        keys = [16, 23, 32, 35, 39, 41, 44, 47, 48, 49, 50, 51, 55, 59, 82, 86, 102, 106,
                115, 120, 123, 128, 132, 144, 147, 149, 151]
        for key in keys:
            self.dev.control("key", key)
        self.assertEqual(self.commands(), ["*IDN?"] + [f":KEY {k},0" for k in keys])

    def test_panel_key_blocklist_and_injection_rejected_before_connection(self):
        # Clear, Print, Mark/Clear, Auto, Default, Force, Save/Recall and Utility
        # are intentionally absent, as are keys with separate typed controls.
        for key in (43, 46, 54, 64, 67, 133, 148, 150, 65, 66, 80, 96, 97,
                    -1, 152, True, 55.0, "55", "55,1", "55,0\n*RST", [55], None):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.dev.control("key", key)
        self.assertEqual(self.commands(), [])

    def test_panel_keys_require_correct_device_and_never_retry_on_disconnect(self):
        self.replies(ident="Other,ZDS3024 Plus,000,V1.33")
        with self.assertRaises(ConnectionError):
            self.dev.control("key", 55)
        self.assertEqual(self.commands(), ["*IDN?"])
        self.replies()
        self.sock.sendall.side_effect = [None, TimeoutError()]
        with self.assertRaises(TimeoutError):
            self.dev.control("key", 55)
        self.assertEqual(self.commands(), ["*IDN?", "*IDN?", ":KEY 55,0"])

    @staticmethod
    def profile_replies():
        return ("2", "0",
                "VOLTage", "10", "0", "5", "0", "-2.1", "DC", "20M",
                "VOLTage", "10", "1", "0.2", "0", "0.364", "DC", "20M",
                "VOLTage", "10", "0", "5", "0", "7.8", "DC", "20M",
                "AMPere", "0.005", "1", "100", "0", "-164", "DC", "20M",
                "EDGE", "AUTO", "CHANnel4", "POSitive", "120")

    def test_read_validate_and_apply_identical_profile_never_write(self):
        self.replies(*(self.profile_replies() * 3))
        config = self.dev.profile()
        self.assertEqual(config["trigger"], dict(mode="EDGE", source="CHANNEL4",
                                                slope="POSITIVE", level=120, sweep="AUTO"))
        self.assertFalse(config["channels"][1]["vernier"])
        self.assertEqual(config["channels"][3]["offset"], -164)
        self.assertNotIn("run", config)
        self.assertNotIn("min", config["channels"][1])
        config = json.loads(json.dumps(config, allow_nan=False))
        self.dev.validate_profile(config)
        self.dev.apply_profile(config)
        self.assertTrue(all(c.endswith("?") for c in self.commands()))

    def test_profile_rejects_malformed_and_incompatible_settings_without_writes(self):
        self.replies(*(self.profile_replies() * 2))
        p = self.dev.profile()
        for field, invalid in (("id", 3), ("id", True), ("enabled", 1), ("scale", 3.25),
                               ("offset", float("nan")), ("offset", 999999), ("probe", None),
                               ("coupling", "AC;*RST"), ("bandwidth", "20M\n:STOP")):
            bad = deepcopy(p)
            bad["channels"][0][field] = invalid
            with self.subTest(field=field, invalid=invalid), self.assertRaises(ValueError):
                self.dev.apply_profile(bad)
        for bad in (None, {}, dict(p, model="other"), dict(p, run="Stop"),
                    dict(p, timebase=.011), dict(p, channels=p["channels"][:3]),
                    dict(p, trigger=dict(p["trigger"], slope="POSITIVE\n:RUN")),
                    dict(p, trigger=dict(p["trigger"], level=1e9))):
            with self.assertRaises(ValueError):
                self.dev.validate_profile(bad)
        p["channels"][3]["probe"] = .01
        with self.assertRaisesRegex(ValueError, "探头单位或倍率"):
            self.dev.apply_profile(p)
        self.assertTrue(all(c.endswith("?") for c in self.commands()))

    def test_fine_scale_position_coupling_and_trigger_restore(self):
        src = self.profile_replies()
        target = list(src)
        target[:10] = ["1e-3", "2e-4", "VOLTage", "10", "1", "3.25", "1", "0.2", "AC", "OFF"]
        target[12] = "0"
        target[-4:] = ["NORMal", "CHANnel1", "NEGative", "1"]
        self.replies(*target, *src, *target)
        p = self.dev.profile()
        self.assertTrue(p["channels"][0]["vernier"])
        self.dev.apply_profile(p)
        writes = [s for s in self.commands() if not s.endswith("?")]
        self.assertEqual(writes, [
            ":CHANnel1:DISPlay 1", ":CHANnel2:DISPlay 0",
            ":CHANnel1:COUPling AC", ":CHANnel1:BWLimit OFF",
            ":CHANnel1:VERNier 1", ":CHANnel1:SCALe 3.25", ":CHANnel1:OFFSet 0.2",
            ":TIMebase:SCALe 0.001", ":TIMebase:OFFSet 0.0002",
            ":TRIGger:EDGE:SOURce CHANNEL1", ":TRIGger:EDGE:SLOPe NEGATIVE",
            ":TRIGger:EDGE:LEVel 1", ":TRIGger:SWEep NORMAL"])

    def test_unsupported_trigger_details_are_left_alone(self):
        src = self.profile_replies()
        self.replies(*src[:-5], "PULSe", "AUTO", *src)
        p = self.dev.profile()
        self.assertEqual(p["trigger"], {"mode":"PULSE", "sweep":"AUTO"})
        with self.assertRaisesRegex(ValueError, "边沿触发"):
            self.dev.apply_profile(p)
        self.assertTrue(all(c.endswith("?") for c in self.commands()))

    def test_rejected_profile_write_is_not_replayed(self):
        self.replies(*(self.profile_replies() * 3))
        p = self.dev.profile()
        p["time_offset"] = 1
        with self.assertRaisesRegex(ValueError, "回读不符"):
            self.dev.apply_profile(p)
        self.assertEqual(self.commands().count(":TIMebase:OFFSet 1"), 1)

    def test_unconfirmed_state_does_not_resend_command(self):
        self.replies("Run", "Run", "Run")
        with self.assertRaisesRegex(ValueError, "回读与设置不符"):
            self.dev.control("run", "Stop")
        self.assertEqual(self.commands().count(":STOP"), 1)
        self.sock.close.assert_not_called()

    def test_extra_key_lines_do_not_shift_poll_or_replay_press(self):
        self.replies("", "OK", "Run", IDN, "STOP", *POLL_TAIL)
        self.dev.control("key", 82)
        result = self.dev.poll()
        self.assertEqual(result["run"], "Stop")
        self.assertEqual(result["timebase"], 2)
        self.assertEqual(result["sample_rate"], 4e6)
        self.assertEqual(self.commands()[:6], [
            "*IDN?", ":KEY 82,0", ":GLOBal:RUN:STATe?", "*IDN?",
            ":GLOBal:RUN:STATe?", ":TIMebase:SCALe?"])
        self.assertEqual([cmd for cmd in self.commands() if "?" not in cmd], [":KEY 82,0"])
        self.sock.close.assert_not_called()

    def test_real_key_ack_is_not_the_run_state(self):
        self.replies('0,"No error"', 'Run', *POLL_TAIL, '0,"No error"', 'Run', *POLL_TAIL)
        for key in (51, 32):
            self.dev.control("key", key)
            result = self.dev.poll()
            self.assertEqual(result["run"], "Run")
        self.assertEqual(self.commands().count("*IDN?"), 1)
        self.assertEqual(self.commands().count(":GLOBal:RUN:STATe?"), 2)
        self.sock.close.assert_not_called()

    def test_reject_write_error_without_leaving_stale_reply(self):
        self.replies('-222,"Data out of range"', "2", "Run", *POLL_TAIL)
        with self.assertRaisesRegex(ValueError, "Data out of range"):
            self.dev.control('timebase', .2)
        self.assertEqual(self.dev.poll()["run"], "Run")
        self.assertEqual(self.commands().count(":TIMebase:SCALe 0.2"), 1)
        self.sock.close.assert_not_called()

    def test_unknown_state_no_guess_poll_other_fields_then_recover(self):
        self.replies("?", IDN, "temporary", "1", IDN, *POLL_TAIL, "Run", *POLL_TAIL)
        result = self.dev.poll()
        self.assertEqual(result["run"], "Unknown")
        self.assertEqual(result["timebase"], 2)
        self.assertEqual(len(result["channels"]), 4)
        self.assertEqual(self.dev.poll()["run"], "Run")
        self.assertEqual(self.commands().count(":GLOBal:RUN:STATe?"), 3)
        self.sock.close.assert_not_called()

    def test_invalid_boundary_closes_socket_before_more_queries(self):
        self.replies("?", IDN.replace("000", "234"), IDN)
        with self.assertRaisesRegex(ConnectionError, "设备身份"):
            self.dev.poll()
        self.assertEqual(self.commands(), ["*IDN?", ":GLOBal:RUN:STATe?", "*IDN?"])
        self.sock.close.assert_called_once()

    def test_boundary_drain_is_bounded(self):
        self.replies("?", *([""] * 8), IDN)
        with self.assertRaises(ConnectionError):
            self.dev.poll()
        self.sock.close.assert_called_once()

    def test_socket_timeout_during_resync_is_not_an_unknown_state(self):
        stream = self.sock.makefile.return_value
        stream.readline.side_effect = [IDN.encode()+b"\n", b"ACK\n", TimeoutError()]
        self.dev.control("key", 55)
        with self.assertRaises(TimeoutError):
            self.dev.poll()
        self.assertEqual(self.commands().count(":KEY 55,0"), 1)
        self.sock.close.assert_called_once()

    def test_incomplete_reply_closes_session(self):
        self.replies()
        with self.assertRaises(ConnectionError):
            self.dev.poll()
        self.sock.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
