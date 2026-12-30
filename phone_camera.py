"""A separate, opt-in LAN receiver. It never handles desktop or instrument APIs."""

import contextlib
import hmac
import ipaddress
import json
import secrets
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from urllib.parse import unquote, urlsplit

from camera_tls import receiver_tls
from photo_library import MAX_BYTES, PhotoLibrary
from phone_video import MAX_VIDEO_BYTES, PhoneVideos


_NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
_ASSETS = {"/": ("phone.html", "text/html; charset=utf-8"),
           "/phone.css": ("phone.css", "text/css; charset=utf-8"),
           "/phone.js": ("phone.js", "text/javascript; charset=utf-8"),
           "/icon.svg": ("icon.svg", "image/svg+xml")}


def lan_addresses():
    import psutil
    hosts = {}
    for addresses in psutil.net_if_addrs().values():
        for address in addresses:
            if address.family != socket.AF_INET or not address.netmask:
                continue
            ip = ipaddress.ip_address(address.address)
            for block in _NETWORKS:
                if ip in block:
                    network = ipaddress.ip_network((address.address, address.netmask), strict=False)
                    hosts[address.address] = network if network.subnet_of(block) else block
    return hosts


def _validate_frame(data):
    from PIL import Image
    try:
        with Image.open(BytesIO(data), formats=["JPEG"]) as image:
            if max(image.size) > 1024:
                raise ValueError("预览图过大")
            image.load()
    except (OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError("预览帧无效") from exc


class _Receiver(ThreadingHTTPServer):
    allow_reuse_address = False
    request_queue_size = 12

    def __init__(self, session, port, tls):
        self.session = session
        self.tls = tls
        self.slots = threading.BoundedSemaphore(12)
        super().__init__((session.host, port), _PhoneHandler)
        self.authority = f"{session.host}:{self.server_port}"
        self.origin = ("https://" if tls else "http://") + self.authority
        self.token = secrets.token_urlsafe(24)

    def verify_request(self, request, client_address):
        return ipaddress.ip_address(client_address[0]) in self.session.network

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(12)
            if self.tls:
                try:
                    request = self.tls.wrap_socket(request, server_side=True)
                except OSError:
                    request.close()
                    return
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class _PhoneHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def send_data(self, data, mime, status=200, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; "
                         "media-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        if status >= 400 or self.server.session.closed:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def reply(self, status=200, **fields):
        self.send_data(json.dumps(fields, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def dispatch(self):
        server = self.server
        session = server.session
        path = urlsplit(self.path).path
        if session.closed:
            return self.reply(410, error="配对已结束，请在电脑上重新生成二维码")
        if (self.headers.get("Host") != server.authority or
                self.headers.get("Origin", server.origin) != server.origin or
                self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1):
            return self.reply(403, error="请求来源无效")
        length = int(self.headers.get("Content-Length", 0))
        if self.command == "GET" and length == 0:
            if path in _ASSETS:
                name, mime = _ASSETS[path]
                return self.send_data((session.www / name).read_bytes(), mime)
            if path == "/BenchView.cer" and not server.tls:
                return self.send_data(session.cert, "application/x-x509-ca-cert", attachment="BenchView.cer")
        elif self.command != "POST":
            return self.reply(400, error="请求无效")
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(),
                                   ("Bearer " + server.token).encode()):
            return self.reply(403, error="配对码无效，请重新扫描电脑上的二维码")
        if self.command == "GET" and path == "/phone/status":
            session.last_seen = time.monotonic()
            return self.reply(ok=True, computer=socket.gethostname(), max_bytes=MAX_BYTES,
                              max_video_bytes=MAX_VIDEO_BYTES)
        if self.command != "POST":
            return self.reply(404, error="无此功能")
        if path == "/phone/stop" and length == 0:
            if server.tls:
                session.frame = (0, b"")
            return self.reply(ok=True)
        if path == "/phone/frame" and server.tls:
            if not 0 < length <= 512 * 1024 or self.headers.get_content_type() != "image/jpeg":
                return self.reply(400, error="预览格式无效")
            data = self.rfile.read(length)
            if len(data) != length:
                return self.reply(400, error="预览帧不完整")
            _validate_frame(data)
            session.frame = (time.time(), data)
            session.last_seen = time.monotonic()
            return self.reply(ok=True)
        if path not in ("/phone/photo", "/phone/video"):
            return self.reply(404, error="无此功能")
        video = path == "/phone/video"
        if video and not 0 < length <= MAX_VIDEO_BYTES:
            return self.reply(413, error="请选择 2 GiB 以内的视频")
        if not video and not 0 < length <= MAX_BYTES:
            return self.reply(413, error="请选择 40 MB 以内的照片")
        if not session.upload.acquire(blocking=False):
            return self.reply(409, error="上一个文件正在保存，请稍后重试")
        try:
            name = unquote(self.headers.get("X-Photo-Name", ""), errors="strict")
            upload_id = self.headers.get("X-Photo-Id")
            self.connection.settimeout(40)
            if video:
                item = session.videos.save(self.rfile, length, name, upload_id, lambda: session.closed)
                session.last_seen = time.monotonic()
                return self.reply(ok=True, video=item)
            data = self.rfile.read(length)
            if len(data) != length or session.closed:
                return self.reply(400, error="照片传输中断，请重新连接")
            photo = session.library.save(data, name, upload_id)
            session.last_seen = time.monotonic()
            return self.reply(ok=True, photo=photo)
        finally:
            self.connection.settimeout(12)
            session.upload.release()

    def do_GET(self):
        try:
            self.dispatch()
        except (ConnectionError, TimeoutError, ssl.SSLError):
            self.close_connection = True
        except ValueError as exc:
            self.reply(400, error=str(exc)[:150] or "格式无效")
        except OSError:
            self.reply(500, error="电脑无法保存文件，请检查目录权限及可用磁盘空间")

    do_POST = do_GET


class _Session:
    def __init__(self, camera, host, network):
        self.www, self.library = camera.www, camera.library
        self.videos = camera.videos
        self.host, self.network = host, network
        self.last_seen = 0
        self.frame = (0, b"")
        self.closed = False
        self.upload = threading.Lock()
        tls, self.cert, self.fingerprint, self.expires = receiver_tls(host, camera.tls_dir)
        with contextlib.ExitStack() as stack:
            self.live = stack.enter_context(_Receiver(self, camera.ports[0], tls))
            self.basic = stack.enter_context(_Receiver(self, camera.ports[1], None))
            self.urls = dict(live=self.live.origin + "/#" + self.live.token,
                             basic=self.basic.origin + "/#" + self.basic.token,
                             cert=self.basic.origin + "/BenchView.cer")
            for server in (self.live, self.basic):
                threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True).start()
                stack.callback(server.shutdown)
            self.resources = stack.pop_all()

    def close(self):
        self.closed = True
        self.frame = (0, b"")
        self.resources.close()

    def current(self):
        frame = self.frame
        return frame if time.time() - frame[0] < 3 else (0, b"")


class PhoneCamera:
    def __init__(self, home, www, *, ports=(17606, 17607), tls_dir=None, photos=None, videos=None):
        self.www, self.ports, self.tls_dir = www, ports, tls_dir
        self.library = PhotoLibrary(photos or home / "照片")
        self.videos = PhoneVideos(videos or home / "手机录像")
        self.session = None
        self.lock = threading.Lock()

    def set_folder(self, kind, folders, path):
        attr, factory = ('library', PhotoLibrary) if kind == 'photos' else ('videos', PhoneVideos)
        target = folders.from_text(path)
        with self.lock:
            session = self.session
            if session and not session.upload.acquire(blocking=False):
                raise ValueError('手机正在上传文件，请传输完成后再更改保存目录')
            try:
                if target != getattr(self, attr).folder:
                    library = factory(target)
                    folders.set_current(str(target))
                    setattr(self, attr, library)
                    if session:
                        setattr(session, attr, library)
                else:
                    folders.set_current(str(target))
            finally:
                if session:
                    session.upload.release()
        return target

    def start(self, host):
        with self.lock:
            addresses = lan_addresses()
            if not isinstance(host, str) or host not in addresses:
                raise ValueError("请选择本机当前使用的局域网地址")
            if self.session:
                if self.session.host == host:
                    return
                raise ValueError("请先断开手机，再切换网络地址")
            try:
                self.session = _Session(self, host, addresses[host])
            except OSError as exc:
                raise ValueError("手机接收服务启动失败，请检查本机地址、证书和端口 17606、17607") from exc

    def stop(self):
        with self.lock:
            current, self.session = self.session, None
            if current:
                current.close()

    def summary(self):
        session = self.session
        count, latest = self.library.summary()
        video_count, latest_video = self.videos.summary()
        return dict(active=bool(session), online=bool(session and session.last_seen and
                    time.monotonic() - session.last_seen < 16), count=count, latest=latest,
                    video_count=video_count, latest_video=latest_video,
                    frame=session.current()[0] if session else 0)

    def details(self, photo_offset=0, video_offset=0):
        if min(photo_offset, video_offset) < 0:
            raise ValueError('页码无效')
        photos = self.library.list(photo_offset)
        videos = self.videos.list(video_offset)
        if photo_offset and not photos:
            photos = self.library.list()
            photo_offset = 0
        if video_offset and not videos:
            videos = self.videos.list()
            video_offset = 0
        hosts = list(lan_addresses())
        with self.lock:
            session = self.session
            urls = session.urls if session else {}
            return dict(self.summary(), hosts=hosts, host=session.host if session else next(iter(hosts), ""),
                        url=urls.get("live", ""), basic_url=urls.get("basic", ""), cert_url=urls.get("cert", ""),
                        fingerprint=session.fingerprint if session else "", expires=session.expires if session else "",
                        photos=photos, videos=videos, photo_offset=photo_offset, video_offset=video_offset)

    def image(self):
        session = self.session
        if session:
            _, data = session.current()
            if data:
                return data
        raise FileNotFoundError

    def qr(self, mode):
        import qrcode
        session = self.session
        if not session or mode not in session.urls:
            raise FileNotFoundError
        buf = BytesIO()
        qrcode.make(session.urls[mode], box_size=8, border=4).save(buf, format="PNG")
        return buf.getvalue()
