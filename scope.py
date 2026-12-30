"""SCPI driver for the ZDS3024 Plus on TCP port 5025.

One owner thread per instance. Polling only sends queries. Measurements are
the scope's screen statistics; no memory-depth or waveform dump is requested.
"""

import math
import re
import socket
import time


TIMEBASES = tuple(float(f"{m}e{e}") for e in range(-9, 2) for m in (1, 2, 5))
_BASE_SCALES = (.002, .005, .01, .02, .05, .1, .2, .5, 1, 2, 5)
_RUN = {"Run": ":RUN", "Stop": ":STOP", "Single": ":SINGle"}
_METRICS = {"avg": "VAVG", "min": "VMIN", "max": "VMAX", "vpp": "VPP"}

# ZDS3000/4000 Plus programming manual, Table 11.1. Short presses only.
# Keep acquisition, channel visibility and scales on their typed controls.
_PANEL_KEYS = frozenset({
    16, 17, 18, 19, 20, 21, 22, 23,      # Menu up/down and six soft keys
    32, 33, 34, 35, 36, 37, 38, 39,      # Back, A/B knobs, Select
    40, 41, 42, 44, 45,                  # Persist, Cursor, Intensity, Trace, Filter
    47, 48, 49, 50,                      # Combined Move (pan) and Zoom wheels
    51, 52, 53, 55, 56, 57, 58, 59,      # Measure, Search, Seg, Zoom and playback
    82, 83, 84, 85, 86,                  # Horizontal scale push, position, Acquire
    99, 100, 101, 102, 106, 107, 108, 109,  # CH1/2 scale push and position
    113, 114, 115, 116, 120, 121, 122, 123,  # CH3/4 scale push and position
    128, 129, 130, 131, 132,             # Level, trigger menu, Auto/Normal mode
    144, 145, 146, 147, 149, 151,        # Math, Decode, FFT, Ref, Digital, Analyze
})
_TRIGGER_MODES = ("EDGE", "PULSE", "SLOPE", "VIDEO", "RUNT", "PRUNT", "PATTERN",
                  "NEDGE", "DELAY", "TIMEOUT", "SHOLD")
_EDGE_CHANNELS = tuple(f"CHANNEL{n}" for n in range(1, 5))


def _profile_fields(obj, fields, label):
    if type(obj) is not dict or set(obj) != set(fields.split()):
        raise ValueError(f"{label}配置字段不完整或包含未知字段")


def _real(value, low, high, label):
    # A chained range check also rejects NaN and infinities.
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{label}超出可用范围")


def _check_profile(p):
    """Validate the entire JSON document before any writes, including inactive inputs."""
    _profile_fields(p, "model serial timebase time_offset channels trigger", "示波器")
    if not isinstance(p["serial"], str) or not p["serial"].strip():
        raise ValueError("示波器配置缺少序列号")
    if p["model"] != "ZDS3024 Plus":
        raise ValueError("示波器型号与配置不符")
    _select(p["timebase"], TIMEBASES)
    _real(p["time_offset"], -1e9, 1e9, "水平偏移")
    if type(p["channels"]) is not list or len(p["channels"]) != 4:
        raise ValueError("需要保存四个通道的配置")
    for n, ch in enumerate(p["channels"], 1):
        _profile_fields(ch, "id enabled unit probe scale vernier offset coupling bandwidth", f"CH{n}")
        if type(ch["id"]) is not int or ch["id"] != n:
            raise ValueError("通道必须按 CH1 至 CH4 顺序排列")
        if type(ch["enabled"]) is not bool or type(ch["vernier"]) is not bool:
            raise ValueError(f"CH{n} 通道开关或微调设置无效")
        if ch["unit"] not in ("V", "A") or ch["coupling"] not in ("AC", "DC", "GND") or ch["bandwidth"] not in ("OFF", "20M"):
            raise ValueError(f"CH{n} 单位、耦合或带宽设置无效")
        _real(ch["probe"], .001, 1000, f"CH{n} 探头倍率")
        factor = ch["probe"] if ch["unit"] == "V" else 1 / ch["probe"]
        if ch["vernier"]:
            _real(ch["scale"], float(f"{.002*factor:.10g}"), 5 * factor, f"CH{n} 微调档位")
        else:
            _select(ch["scale"], [v * factor for v in _BASE_SCALES])
        limit = (2 if ch["scale"] <= .1 * factor else 40) * factor
        _real(ch["offset"], -limit, limit, f"CH{n} 偏移")
    t = p["trigger"]
    if type(t) is not dict or t.get("mode") not in _TRIGGER_MODES or t.get("sweep") not in ("AUTO", "NORMAL"):
        raise ValueError("触发模式或触发方式无效")
    fields = "mode sweep"
    if t["mode"] == "EDGE":
        fields += " source"
        source = t.get("source")
        if source in _EDGE_CHANNELS:
            fields += " slope level"
            ch = p["channels"][_EDGE_CHANNELS.index(source)]
            if t.get("slope") not in ("POSITIVE", "NEGATIVE", "EITHER"):
                raise ValueError("边沿触发斜率无效")
            # Offset is the position of the zero marker relative to screen centre.
            center, span = -ch["offset"], 5.12 * ch["scale"]
            _real(t.get("level"), center - span, center + span, "边沿触发电平")
        elif source not in ("LINE", "EXTERNAL"):
            raise ValueError("不支持该边沿触发源")
    _profile_fields(t, fields, "触发")


def _profile_match(actual, target):
    if isinstance(target, dict):
        return actual.keys() == target.keys() and all(_profile_match(actual[k], v) for k, v in target.items())
    if isinstance(target, list):
        return len(actual) == len(target) and all(_profile_match(a, b) for a, b in zip(actual, target))
    if type(target) in (int, float):
        return math.isclose(actual, target, rel_tol=1e-6, abs_tol=1e-14)
    return actual == target


def _select(value, allowed):
    if type(value) in (float, int) and 0 < value <= 1e6:
        for choice in allowed:
            if math.isclose(value, choice, rel_tol=1e-10):
                return choice
    raise ValueError("请选择示波器支持的档位")


def _number(reply):
    try:
        val = float(reply)
    except ValueError:
        return None
    # Reject instrument sentinel values, NaN and infinity before JSON export.
    return val if abs(val) < 1e30 else None


class Scope:
    def __init__(self, host, port=5025):
        self.host, self.port = host, port
        self._socket = self._stream = None
        self._pending_writes = 0
        self.model = self.firmware = None

    def close(self):
        stream, sock = self._stream, self._socket
        self._socket = self._stream = None
        self._pending_writes = 0
        self.model = self.firmware = None
        try:
            if stream:
                stream.close()
        finally:
            if sock:
                sock.close()

    def _connect(self):
        if self._socket is not None:
            return
        try:
            self._socket = socket.create_connection((self.host, self.port), timeout=1.8)
            self._stream = self._socket.makefile("rb")
            parts = [part.strip() for part in self._query("*IDN?").split(",")]
            if len(parts) < 4 or parts[:2] != ["ZHIYUAN ELECT", "ZDS3024 Plus"]:
                raise ConnectionError("目标设备不是致远 ZDS3024 Plus，请核对示波器 IP")
            self.model, self.serial, self.firmware = parts[1], parts[2], parts[3]
        except Exception:
            self.close()
            raise

    def _send(self, cmd):
        try:
            self._socket.sendall((cmd + "\n").encode("ascii"))
            if "?" not in cmd:
                self._pending_writes += 1
        except OSError:
            self.close()
            raise

    def _query(self, cmd):
        self._send(cmd)
        # ZDS3024 Plus V1.33 sends 0,"No error" after :KEY. Some setters
        # send no acknowledgement. Consume only status lines attributable to
        # pending writes, never a bare numeric query result such as 0.
        pending, self._pending_writes = self._pending_writes, 0
        error = None
        reply = self._readline()
        for _ in range(pending):
            status = re.fullmatch(r'([+-]?\d+)\s*,\s*"([^"]*)"', reply)
            if status is None:
                break
            if int(status[1]) != 0 and error is None:
                error = reply
            reply = self._readline()
        if error is not None:
            raise ValueError('示波器返回错误 ' + error[:120])
        return reply

    def _readline(self):
        try:
            data = self._stream.readline(512)
            if not data.endswith(b"\n"):
                raise ConnectionError("示波器响应不完整")
            return data.decode("ascii", "replace").strip()
        except OSError:
            self.close()
            raise

    def _sync_replies(self):
        """Find a known reply boundary after a possible extra line from a write."""
        self._send("*IDN?")
        for _ in range(8):
            fields = [p.strip() for p in self._readline().split(",")]
            if fields[:4] == ["ZHIYUAN ELECT", self.model, self.serial, self.firmware]:
                return
            if fields[0] == "ZHIYUAN ELECT":
                break  # An identity response for a different instrument.
        self.close()
        raise ConnectionError("无法确认示波器响应顺序或设备身份")

    def _positive(self, query):
        value = _number(self._query(query))
        if value is None or value <= 0:
            raise ConnectionError("示波器未返回有效的采集配置")
        return value

    def _state(self):
        # Unknown text may be a temporary state or a preceding key's reply.
        # Drain through a verified read-only boundary, never replay the key.
        for attempt in range(2):
            if attempt:
                time.sleep(.04)
            value = self._query(":GLOBal:RUN:STATe?").capitalize()
            if value in _RUN:
                return value
            self._sync_replies()
        return "Unknown"

    def _probe(self, prefix):
        text = self._query(prefix + ":UNITs?").upper()
        unit = {"VOLTAGE": "V", "VOLT": "V", "AMPERE": "A", "AMP": "A"}.get(text)
        probe = self._positive(prefix + ":PROBe?")
        if not unit or not .001 <= probe <= 1000:
            raise ConnectionError("示波器探头类型或倍率未知")
        # Voltage probes report attenuation. Current probes report V/A.
        factor = probe if unit == "V" else 1 / probe
        scales = [float(f"{v * factor:.10g}") for v in _BASE_SCALES]
        return unit, probe, scales

    def _channel(self, n):
        prefix = f":CHANnel{n}"
        visible = self._query(prefix + ":DISPlay?")
        if visible not in ("0", "1"):
            raise ConnectionError(f"无法确认 CH{n} 的启用状态")
        unit, probe, scales = self._probe(prefix)
        ch = dict(id=n, enabled=visible == "1", unit=unit, probe=probe,
                  scales=scales, scale=self._positive(prefix + ":SCALe?"))
        for key, metric in _METRICS.items():
            ch[key] = None
            if not ch["enabled"]:
                continue
            source = ("DISPlay," if key == "avg" else "") + prefix[1:]
            # Do not use the setting form, which would change the on-screen list.
            if self._query(f":MEASure:{metric}:STATe? {source}").upper() == "VALID":
                ch[key] = _number(self._query(f":MEASure:{metric}? {source}"))
        return ch

    def poll(self):
        self._connect()
        return dict(model=self.model, firmware=self.firmware, run=self._state(),
                    timebase=self._positive(":TIMebase:SCALe?"),
                    sample_rate=self._positive(":ACQuire:SRATe?"),
                    channels=[self._channel(n) for n in range(1, 5)])

    def profile(self):
        """Read the supported settings only. No waveform, measurements or setup file."""
        self._connect()

        def flag(key):
            result = self._query(key + "?")
            if result not in ("0", "1"):
                raise ValueError(f"无法确认开关状态 {key}")
            return result == "1"

        p = dict(model=self.model, serial=self.serial, timebase=self._positive(":TIMebase:SCALe?"),
                 time_offset=_number(self._query(":TIMebase:OFFSet?")), channels=[])
        for n in range(1, 5):
            key = f":CHANnel{n}:"
            unit, probe, _ = self._probe(key[:-1])
            p["channels"].append(dict(
                id=n, enabled=flag(key + "DISPlay"), unit=unit, probe=probe,
                scale=self._positive(key + "SCALe?"), vernier=flag(key + "VERNier"),
                offset=_number(self._query(key + "OFFSet?")),
                coupling=self._query(key + "COUPling?").upper(),
                bandwidth=self._query(key + "BWLimit?").upper()))
        t = p["trigger"] = dict(mode=self._query(":TRIGger:MODE?").upper(),
                                sweep=self._query(":TRIGger:SWEep?").upper())
        if t["mode"] == "EDGE":
            t["source"] = self._query(":TRIGger:EDGE:SOURce?").upper()
            if t["source"] in _EDGE_CHANNELS:
                t["slope"] = self._query(":TRIGger:EDGE:SLOPe?").upper()
                t["level"] = _number(self._query(":TRIGger:EDGE:LEVel?"))
        _check_profile(p)
        return p

    def _preflight(self, profile):
        _check_profile(profile)
        try:
            live = self.profile()
        except ConnectionError as exc:
            raise ValueError(f"无法核实示波器配置，{exc}") from exc
        if live["serial"] != profile["serial"]:
            raise ValueError("示波器序列号不匹配，请确认选中了正确的仪器")
        for actual, desired in zip(live["channels"], profile["channels"]):
            if (actual["unit"], actual["probe"]) != (desired["unit"], desired["probe"]):
                raise ValueError(f"CH{desired['id']} 探头单位或倍率与配置不符，请先核对探头")
        # Other trigger types have additional controls that the profile does not store.
        old, new = live["trigger"], profile["trigger"]
        if "level" not in new and (old["mode"], old.get("source")) != (new["mode"], new.get("source")):
            raise ValueError("仅支持恢复模拟通道边沿触发，其他类型请先在仪器上匹配触发类型和来源")
        return live

    def validate_profile(self, profile):
        """Read-only preflight for a combined save/restore operation."""
        self._preflight(profile)

    def apply_profile(self, profile):
        """Revalidate, apply differences, then read back. Never start, stop or reset."""
        old = self._preflight(profile)
        if old == profile:
            return

        def put(key, value):
            if type(value) is bool:
                value = int(value)
            elif type(value) in (int, float):
                value = format(value, ".12g")
            self._send(f"{key} {value}")

        # Enable new inputs before hiding old inputs. Never transiently hide all.
        pairs = list(zip(old["channels"], profile["channels"]))
        for enabled in (True, False):
            for before, ch in pairs:
                if ch["enabled"] == enabled and before["enabled"] != enabled:
                    put(f":CHANnel{ch['id']}:DISPlay", enabled)
        changed_vertical = set()
        for before, ch in pairs:
            key = f":CHANnel{ch['id']}:"
            for field, cmd in (("coupling", "COUPling"), ("bandwidth", "BWLimit"), ("vernier", "VERNier")):
                if ch[field] != before[field]:
                    put(key + cmd, ch[field])
            scaling = ch["vernier"] != before["vernier"] or ch["scale"] != before["scale"]
            if scaling:
                put(key + "SCALe", ch["scale"])
            if scaling or ch["offset"] != before["offset"]:
                put(key + "OFFSet", ch["offset"])
                changed_vertical.add(f"CHANNEL{ch['id']}")

        if profile["timebase"] != old["timebase"]:
            put(":TIMebase:SCALe", profile["timebase"])
        if profile["timebase"] != old["timebase"] or profile["time_offset"] != old["time_offset"]:
            put(":TIMebase:OFFSet", profile["time_offset"])

        before, t = old["trigger"], profile["trigger"]
        if before["mode"] != t["mode"]:
            put(":TRIGger:MODE", "EDGE")
        if "level" in t:
            if t["source"] != before.get("source"):
                put(":TRIGger:EDGE:SOURce", t["source"])
            if t["slope"] != before.get("slope") or t["source"] != before.get("source"):
                put(":TRIGger:EDGE:SLOPe", t["slope"])
            if t["level"] != before.get("level") or t["source"] != before.get("source") or t["source"] in changed_vertical:
                put(":TRIGger:EDGE:LEVel", t["level"])
        if t["sweep"] != before["sweep"] or before["mode"] != t["mode"]:
            put(":TRIGger:SWEep", t["sweep"])
        # A single readback checks coupled settings too. Do not replay a failed write.
        time.sleep(.08)
        if not _profile_match(self.profile(), profile):
            raise ValueError("示波器配置回读不符，可能只恢复了部分参数，请核对仪器面板")

    def control(self, action, value):
        """Write one validated command and check the setting when queryable."""
        if action == "key":
            if type(value) is not int or value not in _PANEL_KEYS:
                raise ValueError("该示波器按键不可远程操作")
            self._connect()
            # :KEY has no query form. Never retry a relative step or toggle.
            self._send(f":KEY {value},0")
            return
        if action == "run" and isinstance(value, str) and value in _RUN:
            self._connect()
            self._send(_RUN[value])
            # Single may already have triggered and stopped at readback time.
            if value != "Single":
                self._verify(self._state, value)
            return
        if action == "timebase":
            target = _select(value, TIMEBASES)
            key = ":TIMebase:SCALe"
        elif action in ("channel", "scale") and isinstance(value, dict):
            n = value.get("id")
            if type(n) is not int or not 1 <= n <= 4:
                raise ValueError("请选择 CH1 至 CH4")
            prefix = f":CHANnel{n}"
            if action == "channel":
                if type(value.get("enabled")) is not bool:
                    raise ValueError("通道启用状态无效")
                target = int(value["enabled"])
                key = prefix + ":DISPlay"
            else:
                self._connect()
                _, _, choices = self._probe(prefix)
                target = _select(value.get("scale"), choices)
                key = prefix + ":SCALe"
        else:
            raise ValueError("示波器操作或参数无效")

        self._connect()
        self._send(f"{key} {target:.10g}")
        self._verify(lambda: _number(self._query(key + "?")), target)

    @staticmethod
    def _verify(read, target):
        for delay in (.05, .1, .2):
            time.sleep(delay)
            if read() == target:
                return
        raise ValueError("示波器回读与设置不符，请查看当前模式和档位")
