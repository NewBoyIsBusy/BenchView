"""Offline DMM6500 front-panel capture tests. No LAN or TSP connection."""

import base64
import unittest
from importlib.util import find_spec
from io import BytesIO
from unittest.mock import Mock, patch

import dmm


HOST = "unit-test.invalid"
HOME = b"<td>Instrument Model:</td><td>DMM6500</td>"
SESSION = b"session=12345"


class MeterScreenTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("dmm.socket.create_connection",
                                side_effect=AssertionError("Unexpected instrument connection")))
        self.http = self.enterContext(patch("dmm.http.client.HTTPConnection"))
        self.requests = []

        def request(method, url, body=None, headers=None):
            self.requests.append((method, url, body, headers or {}))

        self.http.return_value.request.side_effect = request

    def replies(self, *frames):
        self.requests.clear()
        responses = []
        for frame in frames:
            status, data = (frame, b"") if isinstance(frame, int) else (200, frame)
            reply = Mock(status=status)
            reply.read.side_effect = BytesIO(data).read
            responses.append(reply)
        self.http.return_value.getresponse.side_effect = responses

    @unittest.skipUnless(find_spec("PIL"), "Pillow required for pixel comparison")
    def test_native_pixels_and_single_session_even_after_bad_frame(self):
        from PIL import Image

        # Asymmetric edges and mixed RLE packets reveal cropping, flips and BGR errors.
        original = Image.new("RGB", (800, 480), (13, 57, 98))
        for x in range(800):
            original.putpixel((x, 0), (x % 256, 110, 55))
        original.putpixel((799, 479), (230, 1, 79))
        raw = BytesIO()
        original.save(raw, format="TGA", compression="tga_rle")
        tga = raw.getvalue()
        self.assertEqual((tga[2], tga[16]), (10, 24))
        for bad in ([], [tga[:80]]):
            with self.subTest(retry=bool(bad)):
                self.replies(HOME, SESSION, *bad, tga)
                png = dmm.MeterScreen(HOST).capture()
                with Image.open(BytesIO(png), formats=["PNG"]) as screen:
                    self.assertEqual(screen.size, original.size)
                    self.assertTrue(screen.convert("RGB").tobytes() == original.tobytes())
                self.assertEqual(len(self.requests), 3 + len(bad))
                self.assertEqual(self.requests[0], ("GET", "/home.html", None, {}))
                method, path, body, _ = self.requests[1]
                self.assertEqual((method, path), ("POST", "/ajax_proc"))
                self.assertIn(body, (b"function=9", "function=9"))
                for method, path, body, _ in self.requests[2:]:
                    self.assertEqual((method, body), ("GET", None))
                    self.assertRegex(path, r"^/images/fp\.tga\?12345:\d+$")
                for _, _, _, headers in self.requests[1:]:
                    self.assertEqual(headers["Authorization"],
                                     "Basic " + base64.b64encode(b"admin:admin").decode())
                for call in self.http.call_args_list:
                    self.assertEqual(call.args[0], HOST)

    def test_reuses_session_only_and_renews_after_expiry(self):
        screen = dmm.MeterScreen(HOST)
        self.replies(HOME, SESSION, b"first", HOME, b"second", HOME, 400, b"session=88", b"third")
        with patch("dmm._screen_png", side_effect=lambda frame: frame):
            self.assertEqual([screen.capture() for _ in range(3)], [b"first", b"second", b"third"])
        self.assertEqual(sum(r[0] == "POST" for r in self.requests), 2)
        self.assertIn("?12345:", self.requests[4][1])
        self.assertIn("?88:", self.requests[-1][1])

    def test_unknown_model_stops_before_authentication(self):
        self.replies(HOME.replace(b"DMM6500", b"DMM6500X"))
        with self.assertRaises(ValueError):
            dmm.MeterScreen(HOST).capture()
        self.assertEqual(self.requests, [("GET", "/home.html", None, {})])

    def test_no_auth_retries_or_redirects(self):
        for failure in (401, 403, 302):
            for prefix in [(HOME,), (HOME, SESSION)]:
                with self.subTest(failure=failure, step=len(prefix)):
                    self.replies(*prefix, failure)
                    with self.assertRaises(ValueError):
                        dmm.MeterScreen(HOST).capture()
                    self.assertEqual(len(self.requests), len(prefix) + 1)

    def test_bad_session_stops_before_fetching_image(self):
        self.replies(HOME, b"session=invalid")
        with self.assertRaises(ValueError):
            dmm.MeterScreen(HOST).capture()
        self.assertEqual(len(self.requests), 2)

    @unittest.skipUnless(find_spec("PIL"), "Pillow required for frame checks")
    def test_invalid_frame_then_low_resolution_fails_without_fallback(self):
        from PIL import Image

        low = BytesIO()
        Image.new("RGB", (400, 240)).save(low, format="TGA")
        self.replies(HOME, SESSION, b"<html>busy</html>", low.getvalue())
        with self.assertRaises(ValueError):
            dmm.MeterScreen(HOST).capture()
        self.assertEqual([request[0] for request in self.requests], ["GET", "POST", "GET", "GET"])
