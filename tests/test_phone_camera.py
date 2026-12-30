"""Exercise real phone receiver sockets and per-test TLS identities on loopback."""

import hashlib
import http.client
import ipaddress
import json
import ssl
import tempfile
import unittest
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlsplit

from phone_camera import PhoneCamera


HOST = "127.0.0.1"
WWW = Path(__file__).resolve().parents[1] / "web"


def jpeg(width, height):
    from PIL import Image
    buf = BytesIO()
    image = Image.new("RGB", (width, height), (15, 101, 203))
    image.putpixel((0, 0), (255, 255, 255))
    image.save(buf, "JPEG", quality=97)
    return buf.getvalue()


@unittest.skipUnless(find_spec("cryptography"), "cryptography required for receiver TLS")
class PhoneCameraTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = root / "bench"
        self.home.mkdir()
        self.enterContext(patch("phone_camera.lan_addresses",
                                return_value={HOST: ipaddress.ip_network("127.0.0.0/8")}))
        self.camera = PhoneCamera(self.home, WWW, ports=(0, 0), tls_dir=root / "tls")
        self.addCleanup(self.camera.stop)
        self.assertFalse(self.camera.summary()["active"])
        self.camera.start(HOST)
        info = self.camera.details()
        self.live, self.basic = urlsplit(info["url"]), urlsplit(info["basic_url"])
        self.assertEqual((self.live.scheme, self.basic.scheme), ("https", "http"))
        self.assertTrue(self.live.fragment and self.basic.fragment)
        self.assertNotEqual(self.live.fragment, self.basic.fragment)
        cert = urlsplit(info["cert_url"])
        self.assertEqual(cert.netloc, self.basic.netloc)
        ca = self.request(cert.path, endpoint=cert, auth=False)
        self.assertEqual(hashlib.sha256(ca).digest().hex(":").upper(), info["fingerprint"])
        # Trust only this test's CA in memory. Python verifies the chain and IP SAN.
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.context.load_verify_locations(cadata=ca)

    def request(self, path, body=None, *, endpoint=None, status=200, auth=True, headers=None):
        url = endpoint or self.live
        self.assertEqual(url.hostname, HOST)
        if url.scheme == "https":
            conn = http.client.HTTPSConnection(HOST, url.port, context=self.context, timeout=5)
        else:
            conn = http.client.HTTPConnection(HOST, url.port, timeout=5)
        fields = {"Connection": "close"}
        if auth:
            fields["Authorization"] = "Bearer " + url.fragment
        if body is not None:
            fields.update({"Origin": f"{url.scheme}://{url.netloc}", "Content-Type": "image/jpeg"})
        fields.update(headers or {})
        try:
            conn.request("GET" if body is None else "POST", path, body, fields)
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, data[:180])
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return json.loads(data) if response.headers.get_content_type() == "application/json" else data
        finally:
            conn.close()

    @unittest.skipUnless(find_spec("PIL"), "Pillow required for JPEG tests")
    def test_preview_in_memory_then_save_original(self):
        self.assertTrue(self.request("/phone/status")["ok"])
        self.assertTrue(self.camera.summary()["online"])
        frame = jpeg(400, 240)
        self.assertTrue(self.request("/phone/frame", frame)["ok"])
        self.assertEqual(self.camera.image(), frame)
        self.assertEqual(self.camera.summary()["count"], 0)
        self.assertFalse(any(path.is_file() for path in self.home.rglob("*")))

        photo = jpeg(1600, 960)
        fields = {"X-Photo-Name": quote("接线位置"), "X-Photo-Id": "ab" * 16}
        item = self.request("/phone/photo", photo, headers=fields)["photo"]
        self.assertEqual((item["name"], item["width"], item["height"]), ("接线位置.jpg", 1600, 960))
        self.assertEqual((self.home / "照片" / item["name"]).read_bytes(), photo)
        self.assertEqual(self.camera.summary()["latest"], item["id"])
        self.assertTrue(self.request("/phone/stop", b"")["ok"])
        with self.assertRaises(FileNotFoundError):
            self.camera.image()
        self.assertEqual(self.camera.details()["photos"], [item])

    def test_original_video_on_both_pairing_links(self):
        from test_phone_video import movie
        from phone_video import MAX_VIDEO_BYTES
        raw = movie()
        self.request('/phone/video', raw, auth=False, status=403)
        self.request('/phone/video', raw, status=400)
        self.assertFalse(self.camera.details()['videos'])
        for index, endpoint in enumerate((self.live, self.basic), 1):
            self.assertEqual(self.request('/phone/status', endpoint=endpoint)['max_video_bytes'],
                             MAX_VIDEO_BYTES)
            fields = {'X-Photo-Name': quote('测试录像'), 'Content-Type': 'video/mp4',
                      'X-Photo-Id': f'{index:032x}'}
            item = self.request('/phone/video', raw, endpoint=endpoint, headers=fields)['video']
            self.assertEqual(self.camera.summary()['latest_video'], item['id'])
            self.assertEqual(self.camera.summary()['video_count'], index)
            self.assertEqual((self.home / '手机录像' / item['name']).read_bytes(), raw)
            self.assertEqual(self.request('/phone/video', raw, endpoint=endpoint,
                                          headers=fields)['video'], item)
            self.request('/api/camera/video?id=' + item['id'], endpoint=endpoint, status=404)
        self.assertEqual(len(self.camera.details()['videos']), 2)
        self.assertEqual(self.camera.summary()['count'], 0)

    def test_reject_missing_wrong_or_cross_origin_authorization(self):
        self.request("/phone/status", auth=False, status=403)
        self.request("/phone/photo", b"", auth=False, status=403)
        self.request("/phone/status", headers={"Authorization": "Bearer " + self.basic.fragment}, status=403)
        self.request("/phone/status", headers={"Host": "other.invalid"}, status=403)
        self.request("/phone/frame", b"", headers={"Origin": "https://other.invalid"}, status=403)
        self.assertFalse(self.camera.summary()["online"])
        self.assertEqual(self.camera.summary()["count"], 0)

    def test_phone_ports_exclude_desktop_and_basic_port_excludes_frames(self):
        for endpoint in (self.live, self.basic):
            with self.subTest(scheme=endpoint.scheme):
                self.assertTrue(self.request("/phone/status", endpoint=endpoint)["ok"])
                self.request("/api/state", endpoint=endpoint, status=404)
                self.request("/api/control", b"", endpoint=endpoint, status=404)
                self.request("/api/camera", endpoint=endpoint, status=404)
        self.request("/phone/frame", b"", endpoint=self.basic, status=404)

    def test_repair_keeps_trusted_certificate_and_invalidates_both_tokens(self):
        self.assertTrue(self.request("/phone/status")["ok"])
        self.camera.stop()
        stopped = self.camera.details()
        self.assertFalse(stopped["active"] or stopped["online"] or stopped["url"] or stopped["basic_url"])
        self.camera.start(HOST)
        current = self.camera.details()
        for field, previous in (("url", self.live), ("basic_url", self.basic)):
            with self.subTest(field=field):
                new = urlsplit(current[field])
                self.assertNotEqual(new.fragment, previous.fragment)
                self.request("/phone/status", endpoint=new, status=403,
                             headers={"Authorization": "Bearer " + previous.fragment})
                self.assertTrue(self.request("/phone/status", endpoint=new)["ok"])
