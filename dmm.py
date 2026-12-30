"""Keithley DMM6500 over a persistent LAN socket, native TSP mode.

Use probe_meter for HTTP-only discovery. One owner calls poll/control serially.
Only single/continuous controls can start a conversion. Polling alone is passive.
Reference: DMM6500-901-01, TSP commands dmm.measure.* and bufferVar.*.
"""

import base64
import http.client
import math
import re
import socket
import struct
import time
from datetime import datetime, timezone
from io import BytesIO


# Public identifier -> TSP function suffix, SI unit, buffer unit, allowed ranges.
_OHMS = (10, 100, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8)
_FUNCTIONS = {
    "VOLT:DC": ("DC_VOLTAGE", "V", "Volt DC", (0.1, 1, 10, 100, 1000)),
    "VOLT:AC": ("AC_VOLTAGE", "V", "Volt AC", (0.1, 1, 10, 100, 750)),
    "CURR:DC": ("DC_CURRENT", "A", "Amp DC", (1e-5, 1e-4, 1e-3, 0.01, 0.1, 1, 3)),
    "CURR:AC": ("AC_CURRENT", "A", "Amp AC", (1e-3, 0.01, 0.1, 1, 3)),
    "RES": ("RESISTANCE", "Ω", "Ohm", _OHMS),
    "FRES": ("4W_RESISTANCE", "Ω", "Ohm", (1, *_OHMS)),
    "CAP": ("CAPACITANCE", "F", "Farad", (1e-9, 1e-8, 1e-7, 1e-6, 1e-5, 1e-4, 1e-3)),
    "FREQ": ("ACV_FREQUENCY", "Hz", "Hertz", ()),
    "PER": ("ACV_PERIOD", "s", "Second", ()),
    "CONT": ("CONTINUITY", "Ω", "Ohm", ()),
    "DIOD": ("DIODE", "V", "Volt DC", ()),
    "TEMP": ("TEMPERATURE", "", None, ()),
}
# Temperature uses the meter's configured sensor and unit, not a forced default.
# A reading in the previous unit may still be in defbuffer1 after a panel change.
_TEMPERATURE = {
    "dmm.UNIT_CELSIUS": ("°C", "Celsius"),
    "dmm.UNIT_FAHRENHEIT": ("°F", "Fahrenheit"),
    "dmm.UNIT_KELVIN": ("K", "Kelvin"),
}
_TEMP_BUFFERS = dict(_TEMPERATURE.values())
_IMPEDANCE = {"dmm.IMPEDANCE_10M": "10MΩ", "dmm.IMPEDANCE_AUTO": "AUTO"}
_TSP_IMPEDANCE = {value: key for key, value in _IMPEDANCE.items()}
_SWITCH = {"dmm.ON": True, "dmm.OFF": False}
_AUTOZERO_MODES = {"VOLT:DC", "CURR:DC", "RES", "FRES"}
_PROFILE_KEYS = {"model", "serial", "function", "terminals", "auto", "range", "impedance", "autozero"}
_TSP = {key: "dmm.FUNC_" + spec[0] for key, spec in _FUNCTIONS.items()}
_FUNCTION = {tsp: key for key, tsp in _TSP.items()}
_IDLE = {"trigger.STATE_IDLE", "trigger.STATE_EMPTY", "trigger.STATE_ABORTED"}


def trigger_idle(state):
    return state in _IDLE


_HAS_RANGE = " or ".join("f==" + tsp for key, tsp in _TSP.items() if _FUNCTIONS[key][3])
_STATE = (
    "local f=dmm.measure.func; local r,a,n='-','-',0; "
    f"if {_HAS_RANGE} then r,a=dmm.measure.range,dmm.measure.autorange end; "
    "if f~=dmm.FUNC_NONE then n=dmm.measure.count end; "
    "local z,p,u='-','-','-'; "
    "if f==dmm.FUNC_DC_VOLTAGE then p=dmm.measure.inputimpedance end; "
    "if f==dmm.FUNC_DC_VOLTAGE or f==dmm.FUNC_DC_CURRENT or f==dmm.FUNC_RESISTANCE "
    "or f==dmm.FUNC_4W_RESISTANCE then z=dmm.measure.autozero.enable end; "
    "if f==dmm.FUNC_TEMPERATURE then u=dmm.measure.unit end; "
    "print(f,r,a,dmm.terminals,n,(trigger.model.state()),defbuffer1.n,defbuffer1.capacity,z,p,u)"
)
# A single local index keeps all elements of the measurement consistent even
# when an external trigger adds new readings during the query.
_LAST = (
    "local b=defbuffer1; local i=b.endindex; "
    "if b.n>0 and i>0 then print(i,b.seconds[i],b.fractionalseconds[i],"
    "b.readings[i],b.units[i]) else print('EMPTY') end"
)


def probe_meter(host):
    """Read public identification only. Never open the instrument control port."""
    connection = http.client.HTTPConnection(host, 80, timeout=2)
    try:
        connection.request("GET", "/home.html")
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"万用表识别页面返回 HTTP {response.status}")
        page = response.read(65536).decode("latin-1")
    except http.client.HTTPException as exc:
        raise OSError("万用表识别页面响应无效") from exc
    finally:
        connection.close()

    # The meter's HTML includes a commented-out example firmware revision.
    page = re.sub(r"<!--.*?-->", "", page, flags=re.S)
    cells = re.findall(r"<td\b[^>]*>\s*(Instrument Model|Firmware Revision)\s*:\s*</td>"
                       r"\s*<td\b[^>]*>\s*([^<]*?)\s*</td>", page, re.I)
    info = {name.lower(): value.strip() for name, value in cells}
    if info.get("instrument model", "").upper() != "DMM6500":
        raise ValueError("未识别到 DMM6500 万用表，请检查设备地址")
    return dict(model="DMM6500", firmware=info.get("firmware revision", ""), status="仅识别设备")


class _SessionExpired(ValueError):
    pass


_FRAME_LIMIT = 1_200_000


def _panel_request(host, path, limit, body=None):
    """Use the meter's front-panel web interface without following redirects."""
    headers = {
        "Authorization": "Basic " + base64.b64encode(b"admin:admin").decode("ascii"),
        "Connection": "close",
        "Cache-Control": "no-cache",
    }
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    # Firmware 1.7.14j can take five seconds to return a new session ID.
    conn = http.client.HTTPConnection(host, 80, timeout=7 if body else 2.5)
    try:
        conn.request("POST" if body is not None else "GET", path, body=body, headers=headers)
        response = conn.getresponse()
        if response.status in (401, 403):
            raise ValueError("万用表网页拒绝登录，请检查虚拟面板权限及出厂账号是否已更改")
        if response.status == 400 and body is None:
            raise _SessionExpired("万用表虚拟面板会话已失效，请重新截图")
        if response.status != 200:
            raise ValueError(f"读取万用表原屏失败，网页返回 HTTP {response.status}")
        return response.read(limit + 1)
    finally:
        conn.close()


def _screen_png(data):
    # The high-resolution frame is a 24-bit true-colour TGA, usually RLE.
    # Check dimensions before decoding. No cropping, scaling or text overlays.
    from PIL import Image
    if (not 18 <= len(data) <= _FRAME_LIMIT or data[:2] != b"\0\0"
            or data[2] not in (2, 10) or struct.unpack_from("<HHB", data, 12) != (800, 480, 24)):
        raise OSError("万用表原屏格式异常")
    with Image.open(BytesIO(data), formats=("TGA",)) as image:
        image.load()
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()


class MeterScreen:
    """On-demand web screenshots. No key events, TSP socket or background polling."""

    def __init__(self, host):
        self.host = host
        self._path = None

    def _start(self):
        reply = _panel_request(self.host, "/ajax_proc", 4096, body="function=9")
        session = re.search(rb"\bsession=(\d{1,20})\b", reply)
        if len(reply) > 4096 or not session:
            raise ValueError("无法建立万用表虚拟面板会话，请检查网页权限")
        self._path = "/images/fp.tga?" + session[1].decode("ascii") + ":"

    def capture(self):
        try:
            # Verify the model before sending credentials. Reuse only the
            # session for this instrument, never pixels from a previous shot.
            probe_meter(self.host)
            reuse = self._path is not None
            for attempt in range(2):
                if not self._path:
                    self._start()
                try:
                    url = self._path + str(time.time_ns() // 1_000_000)
                    return _screen_png(_panel_request(self.host, url, _FRAME_LIMIT))
                except _SessionExpired:
                    self._path = None
                    if attempt or not reuse:
                        raise
                except (OSError, http.client.HTTPException):
                    # A truncated frame can be fetched again in the same session.
                    if attempt:
                        raise
                    time.sleep(0.12)
        except (OSError, http.client.HTTPException) as exc:
            raise ValueError("未收到完整的万用表原屏，请检查网络后重新截图") from exc


def _ranges(mode, terminal):
    if mode.startswith("CURR:") and terminal == "rear":
        return (0.1, 1, 3, 10)
    return _FUNCTIONS[mode][3] if mode in _FUNCTIONS else ()


def _validate_settings(profile):
    """Reject malformed or unsupported settings before any instrument I/O."""
    if type(profile) is not dict or profile.keys() != _PROFILE_KEYS:
        raise ValueError("万用表配置字段缺失或不受支持")
    if (profile["model"] != "DMM6500" or not isinstance(profile["serial"], str)
            or not profile["serial"].strip() or profile["terminals"] not in ("front", "rear")):
        raise ValueError("万用表配置中的型号、序列号或端子无效")
    mode, auto, scale = profile["function"], profile["auto"], profile["range"]
    if not isinstance(mode, str) or mode not in _FUNCTIONS:
        raise ValueError("万用表测量功能不支持保存或恢复")
    ranges = _ranges(mode, profile["terminals"])
    if ranges:
        if type(auto) is not bool or type(scale) not in (float, int) or scale not in ranges:
            raise ValueError("万用表量程与功能或端子不匹配")
    elif auto is not None or scale is not None:
        raise ValueError("此测量功能不支持量程设置")
    imp, az = profile["impedance"], profile["autozero"]
    if imp is not None and (mode != "VOLT:DC" or type(imp) is not str or imp not in _TSP_IMPEDANCE):
        raise ValueError("万用表输入阻抗设置无效")
    if az is not None and (mode not in _AUTOZERO_MODES or type(az) is not bool):
        raise ValueError("万用表自动调零设置无效")


class DMM:
    def __init__(self, host, port=5025):
        self.host, self.port = host, port
        self._sock = self._stream = None
        self._continuous = self._pending = None
        self._last_id = self._last_mode = self._hidden_id = None
        self._seen = self._live = False

    def close(self):
        self._continuous = self._pending = None
        self._seen = self._live = False
        self._last_id = self._last_mode = self._hidden_id = None
        if self._stream:
            self._stream.close()
            self._stream = None
        if self._sock:
            self._sock.close()
            self._sock = None

    def _ask(self, command):
        try:
            self._sock.sendall((command + "\n").encode("ascii"))
            line = self._stream.readline(2048)
            if not line.endswith(b"\n"):
                raise ConnectionError("万用表返回数据不完整")
            return line.decode("ascii").strip()
        except (OSError, UnicodeError):
            self.close()
            raise

    def _connect(self):
        if self._sock is not None:
            return
        try:
            self._sock = socket.create_connection((self.host, self.port), timeout=2)
            self._sock.settimeout(4)
            self._stream = self._sock.makefile("rb")
            parts = [s.strip() for s in self._ask("*IDN?").split(",")]
            if (len(parts) < 4 or parts[0].upper() != "KEITHLEY INSTRUMENTS"
                    or parts[1].upper() not in ("MODEL DMM6500", "DMM6500")):
                raise ValueError("设备型号不匹配，需要 Keithley DMM6500")
            self._serial, self._firmware = parts[2:4]
            if self._ask("*LANG?").strip('"').upper() != "TSP":
                raise ValueError("DMM6500 需要 TSP 模式，请在仪器的 Command Set 菜单确认")
        except Exception:
            self.close()
            raise

    def _state(self):
        (func, scale, auto, terminals, count, trigger, used, capacity,
         autozero, impedance, temperature_unit) = self._ask(_STATE).split("\t")
        mode = _FUNCTION.get(func, "OTHER")
        unit = _FUNCTIONS[mode][1] if mode in _FUNCTIONS else ""
        if mode == "TEMP":
            unit = _TEMPERATURE.get(temperature_unit, ("", None))[0]
        terminal = {"dmm.TERMINALS_FRONT": "front", "dmm.TERMINALS_REAR": "rear"}.get(terminals)
        ranges = _ranges(mode, terminal)
        if mode == "FRES" and self._ask("print(dmm.measure.offsetcompensation.enable)") != "dmm.OFF":
            ranges = tuple(v for v in ranges if v <= 1e4)
        return dict(
            model="DMM6500", firmware=self._firmware, language="TSP",
            function=mode, unit=unit, range=None if scale == "-" else float(scale),
            ranges=list(ranges), auto=_SWITCH.get(auto),
            autozero=_SWITCH.get(autozero), impedance=_IMPEDANCE.get(impedance),
            terminals=terminal, count=int(count), trigger=trigger,
            buffer_count=int(used), buffer_capacity=int(capacity),
        )

    def profile(self):
        """Capture only restorable settings. Do not measure or change the buffer."""
        self._connect()
        state = self._state()
        settings = {k: state[k] for k in _PROFILE_KEYS - {"serial"}}
        settings["serial"] = self._serial
        _validate_settings(settings)
        return settings

    def _check_target(self, profile, state):
        self._check(state)
        if state["terminals"] != profile["terminals"]:
            raise ValueError("万用表端子位置与配置不一致，请先在实机核对接线")
        if (state["function"] == profile["function"] and profile["auto"] is False
                and profile["range"] not in state["ranges"]):
            raise ValueError("当前万用表设置不允许此手动量程")

    def _target_state(self, profile):
        _validate_settings(profile)
        if self._continuous or self._pending is not None:
            raise ValueError("请先停止万用表连续测量并等待单次测量完成")
        self._connect()
        if self._serial != profile["serial"]:
            raise ValueError("万用表序列号不匹配，不能恢复到另一台设备")
        state = self._state()
        self._check_target(profile, state)
        return state

    def validate_profile(self, profile):
        """Preflight independently of apply_profile, with no writes."""
        self._target_state(profile)

    def apply_profile(self, profile):
        """Restore the confirmed settings without resuming acquisition."""
        state = self._target_state(profile)
        mode = profile["function"]

        def write_and_verify(command):
            self._hidden_id, self._live = self._last_id, False
            self._guarded(state, command)
            actual = self._state()
            self._check_target(profile, actual)
            if actual["function"] != mode:
                raise ValueError("万用表功能恢复未确认，请核对实机")
            return actual

        if state["function"] != mode:
            # Ranges and AZERO are per-function. Re-read after the change,
            # including any four-wire offset-compensation range restriction.
            state = write_and_verify("dmm.measure.func=" + _TSP[mode])
        changes = []
        if profile["auto"] is True and state["auto"] is not True:
            changes.append("dmm.measure.autorange=dmm.ON")
        if profile["auto"] is False and (state["auto"] is not False or state["range"] != profile["range"]):
            changes.append("dmm.measure.range=" + format(profile["range"], ".10g"))
        if profile["impedance"] is not None and state["impedance"] != profile["impedance"]:
            changes.append("dmm.measure.inputimpedance=" + _TSP_IMPEDANCE[profile["impedance"]])
        if profile["autozero"] is not None and state["autozero"] != profile["autozero"]:
            changes.append("dmm.measure.autozero.enable=" + ("dmm.ON" if profile["autozero"] else "dmm.OFF"))
        if changes:
            state = write_and_verify("; ".join(changes))
        for key in ("auto", "range", "impedance", "autozero"):
            if key == "range" and profile["auto"] is True:
                continue  # The current automatic range depends on the input.
            if profile[key] is not None and profile[key] != state[key]:
                raise ValueError("万用表配置回读与目标不符，请核对实机")

    def _read(self, active=False):
        data = self._state()
        mode = (data["function"], data["terminals"])
        row = self._ask(_LAST)
        value = sample_time = sample_id = None
        status = "等待新读数"
        if row != "EMPTY":
            index, seconds, fraction, raw, unit = row.split("\t")
            sample_id = ":".join((index, seconds, fraction))
            # The meter encodes its wall clock as seconds since 1970 without a
            # zone. Match defbuffer1.timestamps; never add the PC offset twice.
            raw_seconds = int(seconds) + float(fraction)
            meter_clock = datetime.fromtimestamp(raw_seconds, timezone.utc).replace(tzinfo=None)
            sample_time = meter_clock.timestamp()
            expected_unit = _FUNCTIONS.get(data["function"], ("", "", None))[2]
            if data["function"] == "TEMP":
                expected_unit = _TEMP_BUFFERS.get(data["unit"])
            if self._seen and mode != self._last_mode and sample_id == self._last_id:
                self._hidden_id = sample_id
            if sample_id == self._hidden_id:
                status = "等待切换后首个读数"
            elif unit != expected_unit:
                status = "缓存单位与当前功能不符"
            else:
                number = float(raw)
                if math.isfinite(number) and abs(number) < 9e36:
                    value = number
                else:
                    status = "超量程或无效读数"
        changed = sample_id is not None and sample_id != self._last_id
        fresh = value is not None and changed and (self._seen or active)
        if value is None:
            self._live = False
        elif fresh:
            self._live = True
            status = "连续采样" if self._continuous else ("单次采样" if active else "已更新")
        else:
            status = "最近读数" if self._live else "历史缓存"
        if mode[0] == "OTHER":
            status = "当前功能不支持，请在仪器上切换"
        self._last_id, self._last_mode, self._seen = sample_id, mode, True
        data.update(value=value, sample_id=sample_id, sample_time=sample_time,
                    status=status, fresh=fresh, live=self._live,
                    continuous=bool(self._continuous))
        return data

    @staticmethod
    def _check(data, measure=False):
        if not trigger_idle(data["trigger"]):
            raise ValueError("万用表触发模型忙，请先在仪器上确认状态")
        if data["function"] not in _FUNCTIONS or not data["terminals"]:
            raise ValueError("当前功能或端子不支持远程操作")
        if measure and data["function"] == "TEMP" and not data["unit"]:
            raise ValueError("请在仪器上确认温度传感器和单位")
        if measure and data["count"] != 1:
            raise ValueError("请先将万用表测量计数设为 1")
        if measure and data["buffer_count"] >= data["buffer_capacity"]:
            raise ValueError("仪器缓冲区已满，已停止主动采样，请先备份数据")

    def _guarded(self, data, command, *, measure=False):
        # Repeat the interlocks on the instrument so a front-panel change
        # between two TCP round trips cannot target a different function.
        func = _TSP[data["function"]]
        terminal = "dmm.TERMINALS_FRONT" if data["terminals"] == "front" else "dmm.TERMINALS_REAR"
        extra = " and dmm.measure.count==1 and defbuffer1.n<defbuffer1.capacity" if measure else ""
        reply = self._ask(
            "local t=trigger.model.state(); "
            "if (t==trigger.STATE_EMPTY or t==trigger.STATE_IDLE or t==trigger.STATE_ABORTED)"
            f" and dmm.measure.func=={func} and dmm.terminals=={terminal}"
            f"{extra} then {command}; print('OK') else print('BUSY') end"
        )
        if reply != "OK":
            self._continuous = None
            raise ValueError("万用表状态已改变，请核对后重试")

    def _sample(self, data):
        """Append one reading. Never clear, change fill mode or abort a trigger."""
        self._check(data, measure=True)
        self._guarded(data, "dmm.measure.read(defbuffer1)", measure=True)
        previous = self._last_id
        result = self._read(active=True)
        if result["sample_id"] is None or result["sample_id"] == previous:
            raise ValueError("万用表未写入新读数，已停止主动采样")
        return result

    def poll(self):
        self._connect()
        if self._pending is not None:
            result, self._pending = self._pending, None
            return result
        if not self._continuous:
            return self._read()
        try:
            data = self._state()
            if (data["function"], data["terminals"]) != self._continuous:
                raise ValueError("测量功能或端子已变，已暂停采样")
            return self._sample(data)
        except Exception:
            self._continuous = None
            raise

    def control(self, action, value=None):
        """Only constants from the whitelist below can enter a command."""
        if action not in ("single", "continuous", "function", "auto", "range"):
            raise ValueError("不支持的万用表操作")
        if action in ("auto", "continuous") and type(value) is not bool:
            raise ValueError("开关必须是布尔值")
        if action == "continuous" and not value:
            self._continuous = None
            return
        self._connect()
        data = self._state()
        if self._last_mode and self._last_mode != (data["function"], data["terminals"]):
            self._continuous = None
            raise ValueError("测量功能或端子已变，请核对后重试")
        self._check(data, measure=action in ("single", "continuous"))
        if action == "continuous":
            self._continuous = (data["function"], data["terminals"])
            return
        if action == "single":
            if self._continuous:
                raise ValueError("请先停止连续采样")
            self._pending = self._sample(data)
            return
        if action == "function":
            if not isinstance(value, str) or value not in _TSP:
                raise ValueError("不支持的测量功能")
            self._continuous = None
            command = "dmm.measure.func=" + _TSP[value]
        elif action == "auto":
            if not data["ranges"]:
                raise ValueError("当前功能不支持量程设置")
            command = "dmm.measure.autorange=" + ("dmm.ON" if value else "dmm.OFF")
        else:
            if type(value) not in (int, float) or value not in data["ranges"]:
                raise ValueError("当前功能不支持此量程")
            command = "dmm.measure.range=" + format(value, ".10g")
        self._pending = None
        self._hidden_id = self._last_id
        self._live = False
        self._guarded(data, command)
        actual = self._state()
        if actual[action] != value or (action == "range" and actual["auto"] is not False):
            raise ValueError("万用表设置未生效，请检查面板和端子")
