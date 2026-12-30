"""Render recorded DMM6500 values without querying either instrument."""

import math
from datetime import datetime
from functools import lru_cache
from io import BytesIO


_FUNCTIONS = {
    "VOLT:DC": "DC VOLTAGE", "VOLT:AC": "AC VOLTAGE",
    "CURR:DC": "DC CURRENT", "CURR:AC": "AC CURRENT",
    "RES": "2-WIRE OHMS", "FRES": "4-WIRE OHMS",
    "CAP": "CAPACITANCE", "FREQ": "FREQUENCY", "PER": "PERIOD",
    "CONT": "CONTINUITY", "DIOD": "DIODE", "TEMP": "TEMPERATURE",
}
_BG, _PANEL, _EDGE = "#0b121b", "#121f2c", "#2c3d4c"
_WHITE, _DIM, _GREEN, _AMBER = "#edf4fb", "#a8bdce", "#68ed9c", "#ffd27d"


def _format(value, unit, *, reading=True):
    """Keep temperature units intact and retain seven significant digits."""
    scale = 0
    if value and unit not in ("K", "°F", "°C"):
        scale = max(-4, min(3, math.floor(math.log10(abs(value)) / 3)))
    number = value / 1000.0**scale
    if reading:
        digits = 6 - math.floor(math.log10(abs(number))) if number else 6
        text = f"{number:+.{digits}f}" if 0 <= digits <= 8 else f"{number:+.6e}"
    else:
        text = f"{number:g}"
    return text + " " + ("p", "n", "µ", "m", "", "k", "M", "G")[scale + 4] + unit


def _display(meter, now):
    """Use the PC reception clock for age. The meter clock may be offset."""
    if not meter.get("online"):
        return "OFFLINE", "—", {}, _AMBER
    if not meter.get("remote"):
        return "REMOTE OFF", "—", {}, _AMBER
    if now - meter.get("updated", now) > 5:
        return "STALE", "—", {}, _AMBER
    value = meter.get("value")
    unit = meter.get("unit")
    status = meter.get("status")
    if status in ("等待新读数", "等待切换后首个读数"):
        return "WAITING", "—", meter, _DIM
    if (type(value) not in (float, int) or not math.isfinite(value) or abs(value) >= 9e36
            or not unit or status in ("缓存单位与当前功能不符", "超量程或无效读数")):
        return "INVALID", "—", meter, _AMBER
    text = _format(value, unit)
    if status == "历史缓存" or not meter.get("live"):
        return "CACHED", text, meter, _AMBER
    if not meter.get("fresh") or status == "最近读数" or now - meter.get("updated", now) > 1:
        return "LAST READING", text, meter, _AMBER
    return ("LIVE" if meter.get("continuous") else "NEW READING"), text, meter, _GREEN


@lru_cache(maxsize=96)
def _font(size, mono):
    from PIL import ImageFont

    names = ("consolab.ttf", "DejaVuSansMono-Bold.ttf") if mono else ("seguisb.ttf", "segoeui.ttf", "DejaVuSans.ttf")
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def _panel(meter, now, compact):
    from PIL import Image, ImageDraw

    status, value, info, color = _display(meter, now)
    function = _FUNCTIONS.get(info.get("function"), "—")
    scale = info.get("range")
    span = "—"
    if scale and info.get("unit"):
        span = ("AUTO  " if info.get("auto") else "MANUAL  ") + _format(scale, info["unit"], reading=False)
    stamp = datetime.fromtimestamp(now)
    clock = stamp.strftime("%H:%M:%S.%f")[:-3]
    panel = Image.new("RGB", (800, 112 if compact else 480), _BG)
    draw = ImageDraw.Draw(panel)

    def label(x, y, text, size, fill=_WHITE, *, mono=False, width=0, right=False):
        font = _font(size, mono)
        if width and font.getlength(text) > width:
            font = _font(max(10, int(size * width / font.getlength(text))), mono)
        draw.text((x, y), text, font=font, fill=fill, anchor="rm" if right else "lm")

    if compact:
        draw.line((0, 0, 799, 0), _EDGE, 2)
        draw.line((213, 20, 213, 92), _EDGE)
        label(22, 32, "DMM6500", 21)
        label(22, 76, function, 18, _DIM)
        label(236, 65, value, 48, color, mono=True, width=347)
        label(236, 21, status, 14, color)
        label(778, 31, span, 17, _WHITE, right=True, width=186)
        label(778, 78, clock, 22, _DIM, mono=True, right=True)
    else:
        draw.rounded_rectangle((26, 81, 774, 341), 16, fill=_PANEL, outline=_EDGE)
        label(30, 42, "DMM6500", 28)
        label(186, 44, "DIGITAL MULTIMETER", 15, _DIM)
        label(770, 43, stamp.strftime("%Y-%m-%d  ") + clock, 21, _DIM, mono=True, right=True)
        label(52, 123, function, 23)
        label(745, 123, status, 18, color, right=True)
        draw.line((52, 156, 745, 156), _EDGE)
        label(52, 248, value, 103, color, mono=True, width=693)
        terminals = {"front": "FRONT", "rear": "REAR"}.get(info.get("terminals"), "—")
        azero = {True: "ON", False: "OFF"}.get(info.get("autozero"), "—")
        for x, key, field in ((33, "RANGE", span), (410, "TERMINALS", terminals), (620, "AUTOZERO", azero)):
            label(x, 389, key, 15, _DIM)
            label(x, 427, field, 24)
    return panel


def render_frame(source: str, frame: bytes | None, meter: dict, now: float) -> bytes:
    """Return a PNG, preserving the full scope raster above the optional DMM strip."""
    if source not in ("scope", "dmm", "both"):
        raise ValueError("请选择录像来源")
    if source != "dmm" and not frame:
        raise ValueError("示波器画面不可用")
    if source == "scope":
        return frame
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("录制万用表画面需要 Pillow") from exc
    panel = _panel(meter, now, source == "both")
    if source == "both":
        with Image.open(BytesIO(frame), formats=("PNG",)) as scope:
            if panel.width != scope.width:
                panel = panel.resize((scope.width, panel.height), Image.Resampling.LANCZOS)
            joined = Image.new("RGB", (scope.width, scope.height + panel.height))
            joined.paste(scope, (0, 0))
            joined.paste(panel, (0, scope.height))
            panel = joined
    out = BytesIO()
    panel.save(out, format="PNG", compress_level=2)
    return out.getvalue()
