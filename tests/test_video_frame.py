"""Offline checks for video rendering with synthetic measurements."""
from io import BytesIO
from unittest import TestCase, skipUnless
from importlib.util import find_spec

from video_frame import _display, _format, render_frame


NOW = 1704000000.125
METER = dict(online=True, remote=True, updated=NOW, value=-0.00001234567, unit="V",
             status="连续采样", auto=True, range=10, function="VOLT:DC", terminals="front",
             continuous=True, live=True, fresh=True, sample_time=NOW - 86400)


class VideoFrameTests(TestCase):
    def test_latest_and_held_values_are_distinguishable(self):
        self.assertEqual(_display(METER, NOW)[:2], ("LIVE", "-12.34567 µV"))
        for flag, fields in (("LAST READING", dict(fresh=False)), ("CACHED", dict(status="历史缓存"))):
            self.assertEqual(_display(dict(METER, **fields), NOW)[:2], (flag, "-12.34567 µV"))
        self.assertEqual(_format(20e6, "Ω", reading=False), "20 MΩ")
        self.assertEqual(_format(0.025, "°C"), "+0.02500000 °C")

    def test_never_show_disconnected_or_invalid_values(self):
        for fields in (dict(online=False), dict(remote=False), dict(value=float("nan")),
                       dict(status="缓存单位与当前功能不符"), dict(updated=NOW-6),
                       dict(value=None), dict(value=9.9e37)):
            self.assertEqual(_display(dict(METER, **fields), NOW)[1], "—")

    def test_scope_only_is_passthrough(self):
        self.assertEqual(render_frame("scope", b"test", {}, NOW), b"test")
        for source in ("unknown", "scope", "both"):
            with self.assertRaises(ValueError):
                render_frame(source, None, METER, NOW)

    @skipUnless(find_spec("PIL"), "Pillow required for raster checks")
    def test_resolution_and_original_scope_pixels(self):
        from PIL import Image
        out = BytesIO()
        test = Image.new("RGB", (800, 480), "#336699")
        test.putpixel((799, 479), (5, 7, 9))
        test.save(out, format="PNG")
        combined = Image.open(BytesIO(render_frame("both", out.getvalue(), METER, NOW)))
        self.assertEqual(combined.size, (800, 592))
        self.assertEqual(combined.crop((0, 0, 800, 480)).tobytes(), test.tobytes())
        single = Image.open(BytesIO(render_frame("dmm", None, METER, NOW)))
        self.assertEqual(single.size, (800, 480))
        self.assertNotEqual(single.tobytes(), Image.open(BytesIO(render_frame(
            "dmm", None, dict(METER, online=False), NOW))).tobytes())
