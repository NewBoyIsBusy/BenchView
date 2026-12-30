"""Scripted DMM6500 replies.  These tests never make a LAN connection."""

import io
import unittest
from datetime import datetime
from unittest.mock import patch

from dmm import DMM, _LAST, _STATE, probe_meter


IDN = "KEITHLEY INSTRUMENTS,MODEL DMM6500,1234,1.7.14j"
STATE = ("dmm.FUNC_DC_VOLTAGE\t1\tdmm.ON\tdmm.TERMINALS_FRONT\t1\ttrigger.STATE_EMPTY\t8\t100000"
         "\tdmm.ON\tdmm.IMPEDANCE_10M\t-")
LAST = "8\t1798536054\t0.013460814\t-0.000165224052\tVolt DC"
NEW = "9\t1798536055\t0.013460814\t-0.000165224052\tVolt DC"
PROFILE = dict(model="DMM6500", serial="1234", function="VOLT:DC", terminals="front",
               auto=True, range=1., impedance="10MΩ", autozero=True)


class HttpDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.tsp = self.enterContext(patch("dmm.socket.create_connection",
                                           side_effect=AssertionError("unexpected socket")))
        self.http = self.enterContext(patch("dmm.http.client.HTTPConnection"))
        self.connection = self.http.return_value
        self.reply = self.connection.getresponse.return_value
        self.reply.status = 200

    def test_metadata_only_no_control_session(self):
        self.reply.read.return_value = (b'<td class="body">Instrument Model:</td>\n'
                                        b'<td colspan="3"> DMM6500 </td>'
                                        b'<td>Firmware Revision:</td><td> 1.7.14j </td>'
                                        b'<!-- <td>Firmware Revision:</td><td>1.0</td> -->')
        self.assertEqual(probe_meter("unit-test.invalid"), {
            "model": "DMM6500", "firmware": "1.7.14j", "status": "仅识别设备",
        })
        self.http.assert_called_once_with("unit-test.invalid", 80, timeout=2)
        self.connection.request.assert_called_once_with("GET", "/home.html")
        self.connection.close.assert_called_once()
        self.tsp.assert_not_called()

    def test_missing_firmware_is_not_invented(self):
        self.reply.read.return_value = (b"<td>Instrument Model:</td><td>DMM6500</td>"
                                        b"<!-- <td>Firmware Revision:</td><td>1.0</td> -->")
        self.assertEqual(probe_meter("unit-test.invalid")["firmware"], "")

    def test_unrecognized_model_or_non_success_rejected(self):
        self.reply.read.return_value = b"<td>Instrument Model:</td><td>DMM6500X</td>"
        with self.assertRaises(ValueError):
            probe_meter("unit-test.invalid")
        self.reply.status = 302
        with self.assertRaises(ValueError):
            probe_meter("unit-test.invalid")
        self.assertEqual(self.connection.request.call_count, 2)
        self.assertEqual(self.connection.close.call_count, 2)
        self.tsp.assert_not_called()

    def test_timeout_closes_http_without_retry(self):
        self.connection.getresponse.side_effect = TimeoutError()
        with self.assertRaises(OSError):
            probe_meter("unit-test.invalid")
        self.connection.request.assert_called_once_with("GET", "/home.html")
        self.connection.close.assert_called_once()
        self.tsp.assert_not_called()


class DMMTest(unittest.TestCase):
    def setUp(self):
        patcher = patch("dmm.socket.create_connection")
        self.connect = patcher.start()
        self.addCleanup(patcher.stop)
        self.dmm = DMM("unit-test.invalid")
        self.addCleanup(self.dmm.close)

    def reply(self, *lines, identify=True):
        if identify:
            lines = (IDN, "TSP", *lines)
        data = ("\n".join(lines) + "\n").encode("ascii")
        self.connect.return_value.makefile.return_value = io.BytesIO(data)

    def commands(self):
        return [c.args[0].decode().strip() for c in self.connect.return_value.sendall.call_args_list]

    def test_passive_history_and_identical_value_with_new_time(self):
        self.reply(STATE, LAST, STATE, LAST, STATE, NEW, STATE, NEW)
        old = self.dmm.poll()
        self.assertEqual(old["unit"], "V")
        self.assertEqual(old["range"], 1)
        self.assertTrue(old["auto"])
        self.assertTrue(old["autozero"])
        self.assertEqual(old["impedance"], "10MΩ")
        self.assertEqual(datetime.fromtimestamp(old["sample_time"]).isoformat(timespec="milliseconds"),
                         "2026-12-29T09:20:54.013")
        self.assertFalse(old["fresh"] or old["live"] or old["continuous"])
        self.assertFalse(self.dmm.poll()["live"])
        fresh = self.dmm.poll()
        self.assertTrue(fresh["fresh"] and fresh["live"])
        self.assertNotEqual(old["sample_id"], fresh["sample_id"])
        self.assertEqual(fresh["value"], old["value"])
        self.assertFalse(self.dmm.poll()["fresh"])
        self.assertEqual(self.commands(), ["*IDN?", "*LANG?"] + [_STATE, _LAST] * 4)

    def test_panel_reports_configured_flags_without_modifying_them(self):
        self.reply(STATE.replace("dmm.IMPEDANCE_10M", "dmm.IMPEDANCE_AUTO")
                   .replace("100000\tdmm.ON", "100000\tdmm.OFF"), "EMPTY")
        reading = self.dmm.poll()
        self.assertFalse(reading["autozero"])
        self.assertEqual(reading["impedance"], "AUTO")
        self.assertNotIn("dmm.measure.inputimpedance=", _STATE)
        self.assertNotIn("dmm.measure.autozero.enable=", _STATE)

    def test_panel_functions_confirmed_before_accepting_new_reading(self):
        for key, tsp, unit, buffer_unit in (
                ("PER", "ACV_PERIOD", "s", "Second"),
                ("CONT", "CONTINUITY", "Ω", "Ohm"),
                ("DIOD", "DIODE", "V", "Volt DC"),
                ("TEMP", "TEMPERATURE", "°C", "Celsius")):
            with self.subTest(key=key):
                self.dmm.close()
                state = (f"dmm.FUNC_{tsp}\t-\t-\tdmm.TERMINALS_FRONT\t1\ttrigger.STATE_EMPTY"
                         "\t8\t100000\t-\t-\t" + ("dmm.UNIT_CELSIUS" if key == "TEMP" else "-"))
                self.reply(STATE, LAST, STATE, "OK", state, state, LAST, state,
                           NEW.replace("Volt DC", buffer_unit))
                self.dmm.poll()
                self.dmm.control("function", key)
                self.assertIsNone(self.dmm.poll()["value"])
                reading = self.dmm.poll()
                self.assertEqual(reading["function"], key)
                self.assertEqual(reading["unit"], unit)
                self.assertEqual(reading["value"], -0.000165224052)
                self.assertTrue(reading["fresh"])
                self.assertIsNone(reading["impedance"])
                self.assertIsNone(reading["autozero"])
                self.assertEqual(reading["ranges"], [])
                self.assertTrue(any("dmm.measure.func=dmm.FUNC_" + tsp + ";" in cmd
                                    for cmd in self.commands()))

    def test_temperature_uses_actual_unit_and_rejects_stale_or_invalid_unit(self):
        temp = ("dmm.FUNC_TEMPERATURE\t-\t-\tdmm.TERMINALS_FRONT\t1\ttrigger.STATE_EMPTY"
                "\t8\t100000\t-\t-\tdmm.UNIT_")
        self.reply(temp+"KELVIN", LAST.replace("Volt DC", "Celsius"),
                   temp+"KELVIN", NEW.replace("Volt DC", "Kelvin"),
                   temp+"FAHRENHEIT", LAST.replace("Volt DC", "Fahrenheit"),
                   temp+"UNKNOWN")
        self.assertIsNone(self.dmm.poll()["value"])
        self.assertEqual(self.dmm.poll()["unit"], "K")
        self.assertEqual(self.dmm.poll()["unit"], "°F")
        with self.assertRaisesRegex(ValueError, "温度传感器"):
            self.dmm.control("single")
        self.assertFalse(any("dmm.measure.read(" in cmd for cmd in self.commands()))

    def test_no_data_overrange_and_wrong_units(self):
        overload = LAST.replace("-0.000165224052", "+9.900000E+37")
        self.reply(STATE, "EMPTY", STATE, overload, STATE, NEW.replace("Volt DC", "Amp DC"))
        for _ in range(3):
            reading = self.dmm.poll()
            self.assertIsNone(reading["value"])
            self.assertFalse(reading["fresh"])

    def test_only_explicit_single_requests_one_read(self):
        self.reply(STATE, LAST, STATE, "OK", STATE, NEW, STATE, NEW)
        self.dmm.poll()
        self.dmm.control("single")
        result = self.dmm.poll()
        self.assertTrue(result["fresh"])
        self.assertFalse(result["continuous"])
        self.assertFalse(self.dmm.poll()["fresh"])
        self.assertEqual(sum("dmm.measure.read(" in c for c in self.commands()), 1)

    def test_continuous_is_local_and_stops_on_full(self):
        self.reply(STATE, STATE, "OK", STATE, NEW, STATE.replace("8\t100000", "100000\t100000"),
                   STATE, NEW)
        self.dmm.control("continuous", True)
        self.assertTrue(self.dmm.poll()["continuous"])
        with self.assertRaisesRegex(ValueError, "缓冲区已满"):
            self.dmm.poll()
        self.assertFalse(self.dmm.poll()["continuous"])
        self.assertEqual(sum("dmm.measure.read(" in c for c in self.commands()), 1)

    def test_continuous_stops_before_conversion_on_terminal_change(self):
        self.reply(STATE, STATE.replace("FRONT", "REAR"))
        self.dmm.control("continuous", True)
        with self.assertRaisesRegex(ValueError, "端子已变"):
            self.dmm.poll()
        self.assertFalse(any("measure.read(" in c for c in self.commands()))

    def test_front_panel_change_cancels_range_request(self):
        self.reply(STATE, LAST, STATE.replace("DC_VOLTAGE", "AC_VOLTAGE"))
        self.dmm.poll()
        with self.assertRaisesRegex(ValueError, "端子已变"):
            self.dmm.control("range", 10)
        self.assertFalse(any("dmm.measure.range=" in c for c in self.commands()))

    def test_no_auto_retry_after_control_timeout(self):
        self.reply(STATE, LAST, STATE)
        self.dmm.poll()
        with self.assertRaises(ConnectionError):
            self.dmm.control("single")
        self.reply(STATE, NEW)
        self.assertFalse(self.dmm.poll()["fresh"])
        self.assertEqual(sum("dmm.measure.read(" in c for c in self.commands()), 1)

    def test_reject_triggers_bad_ranges_injection_and_wrong_argument_types(self):
        self.reply(STATE.replace("EMPTY", "RUNNING"), STATE.replace("FRONT\t1", "FRONT\t3"),
                   STATE, STATE, STATE, STATE)
        for action, arg in (("single", None), ("continuous", True), ("range", -1),
                            ("range", True), ("function", "VOLT:DC; reset()"), ("range", "1"),
                            ("auto", 1), ("continuous", "false"), ("other", 1)):
            with self.assertRaises(ValueError):
                self.dmm.control(action, arg)
        self.assertEqual(self.commands(), ["*IDN?", "*LANG?"] + [_STATE] * 6)

    def test_reject_unknown_model_and_language_before_tsp(self):
        self.reply("Example,NotAMeter,1,1", identify=False)
        with self.assertRaisesRegex(ValueError, "型号"):
            self.dmm.control("function", "RES")
        self.reply(IDN, "SCPI", identify=False)
        with self.assertRaisesRegex(ValueError, "TSP"):
            self.dmm.control("single")
        self.assertEqual(self.commands(), ["*IDN?", "*IDN?", "*LANG?"])

    def test_manual_range_disables_autorange_and_hides_old_data(self):
        changed = STATE.replace("1\tdmm.ON", "10\tdmm.OFF")
        self.reply(STATE, LAST, STATE, "OK", changed, changed, LAST, changed, "OK", STATE)
        self.dmm.poll()
        self.dmm.control("range", 10)
        result = self.dmm.poll()
        self.assertFalse(result["auto"])
        self.assertIsNone(result["value"])
        self.dmm.control("auto", True)
        self.assertTrue(any("dmm.measure.range=10;" in c for c in self.commands()))
        self.assertTrue(any("dmm.measure.autorange=dmm.ON;" in c for c in self.commands()))

    def test_failed_readback_is_reported(self):
        self.reply(STATE, "OK", STATE)
        with self.assertRaisesRegex(ValueError, "未生效"):
            self.dmm.control("function", "RES")
        self.assertTrue(any("dmm.measure.func=dmm.FUNC_RESISTANCE;" in c for c in self.commands()))

    def test_profile_capture_validate_noop_do_not_write(self):
        self.reply(STATE, STATE, STATE)
        profile = self.dmm.profile()
        self.assertEqual(profile, PROFILE)
        self.assertIsNone(self.dmm.validate_profile(profile))
        self.assertIsNone(self.dmm.apply_profile(profile))
        self.assertEqual(self.commands(), ["*IDN?", "*LANG?", _STATE, _STATE, _STATE])

    def test_profile_invalid_fields_rejected_before_connect(self):
        for updates in (
            {"auto": 1}, {"range": True}, {"range": float("nan")}, {"impedance": "AUTO; reset()"},
            {"autozero": "on"}, {"terminals": "wrong"}, {"model": "DMM65000"},
            {"function": "AC;reset()"}, {"function": "PER"}, {"dummy": "anything"},
            {"function": "CURR:DC", "range": 10, "impedance": None},
        ):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.dmm.apply_profile(dict(PROFILE, **updates))
        self.connect.assert_not_called()

    def test_profile_busy_wrong_meter_wrong_terminals_are_read_only(self):
        self.reply(STATE, STATE.replace("STATE_EMPTY", "STATE_RUNNING"), STATE)
        with self.assertRaisesRegex(ValueError, "序列号"):
            self.dmm.validate_profile(dict(PROFILE, serial="9876"))
        with self.assertRaisesRegex(ValueError, "端子位置"):
            self.dmm.apply_profile(dict(PROFILE, terminals="rear"))
        with self.assertRaisesRegex(ValueError, "触发模型忙"):
            self.dmm.apply_profile(PROFILE)
        self.dmm.control("continuous", True)
        with self.assertRaisesRegex(ValueError, "连续测量"):
            self.dmm.apply_profile(PROFILE)
        self.assertEqual(self.commands(), ["*IDN?", "*LANG?", _STATE, _STATE, _STATE])

    def test_profile_switch_function_restore_and_verify_manual_settings(self):
        old = STATE.replace("DC_VOLTAGE", "AC_VOLTAGE").replace("dmm.ON\tdmm.IMPEDANCE_10M", "-\t-")
        target = dict(PROFILE, auto=False, range=10., autozero=False, impedance="AUTO")
        restored = (STATE.replace("1\tdmm.ON", "10\tdmm.OFF")
                    .replace("dmm.ON\tdmm.IMPEDANCE_10M", "dmm.OFF\tdmm.IMPEDANCE_AUTO"))
        self.reply(old, "OK", STATE, "OK", restored, restored)
        self.dmm.apply_profile(target)
        self.assertEqual(self.dmm.profile(), target)
        commands = [c for c in self.commands() if c.startswith("local t=")]
        self.assertEqual(len(commands), 2)
        self.assertIn("then dmm.measure.func=dmm.FUNC_DC_VOLTAGE;", commands[0])
        self.assertIn("dmm.measure.range=10;", commands[1])
        self.assertIn("dmm.measure.autozero.enable=dmm.OFF;", commands[1])
        self.assertIn("dmm.measure.inputimpedance=dmm.IMPEDANCE_AUTO;", commands[1])
        for c in commands:
            self.assertNotIn("measure.read(", c)
            self.assertNotIn("clear(", c)
            self.assertNotIn("trigger.model.initiate", c)
            self.assertNotIn("dmm.terminals=dmm.", c)

    def test_profile_restore_auto_does_not_force_old_scale(self):
        manual = STATE.replace("1\tdmm.ON", "10\tdmm.OFF")
        self.reply(manual, "OK", STATE.replace("1\tdmm.ON", "100\tdmm.ON"))
        self.dmm.apply_profile(PROFILE)
        self.assertIn("then dmm.measure.autorange=dmm.ON;", self.commands()[-2])
        self.assertNotIn("dmm.measure.range=", self.commands()[-2])

    def test_profile_inactive_function_no_range_and_mismatch(self):
        temp = ("dmm.FUNC_TEMPERATURE\t-\t-\tdmm.TERMINALS_FRONT\t1\ttrigger.STATE_EMPTY"
                "\t8\t100000\t-\t-\tdmm.UNIT_KELVIN")
        self.reply(temp, temp, STATE, "OK", STATE)
        profile = self.dmm.profile()
        self.assertIsNone(profile["range"])
        self.assertIsNone(profile["auto"])
        self.dmm.apply_profile(profile)
        with self.assertRaisesRegex(ValueError, "回读"):
            self.dmm.apply_profile(dict(PROFILE, auto=False))

    def test_profile_rereads_after_switch_and_stops_if_terminal_changed(self):
        self.reply(STATE, "OK", STATE.replace("DC_VOLTAGE", "DC_CURRENT").replace("FRONT", "REAR"))
        with self.assertRaisesRegex(ValueError, "端子位置"):
            self.dmm.apply_profile(dict(PROFILE, function="CURR:DC", auto=False, range=3., impedance=None))
        self.assertEqual(sum(c.startswith("local t=") for c in self.commands()), 1)


if __name__ == "__main__":
    unittest.main()
