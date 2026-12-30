"""Streaming, original-quality phone video reception and local playback."""

from collections import OrderedDict
from datetime import datetime
import hashlib
from itertools import count
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import tempfile
import threading
from typing import BinaryIO, Callable

from screenshots import _stem
from video_library import _bounds


MAX_VIDEO_BYTES = 2 * 1024**3
_MIMES = {'.mp4': 'video/mp4', '.mov': 'video/quicktime', '.m4v': 'video/mp4',
          '.3gp': 'video/3gpp'}
_BAD_VIDEO = '录像不完整或格式不支持，请选择 MP4、MOV、M4V 或 3GP 视频'
_CHUNK = 256 * 1024


def _inspect(stream, length):
    """Walk only the relevant ISO BMFF boxes. Never read whole media payloads."""
    budget = 50_000

    def read(offset, size):
        stream.seek(offset)
        data = stream.read(size)
        if len(data) != size:
            raise ValueError(_BAD_VIDEO)
        return data

    def boxes(offset, end):
        nonlocal budget
        while offset < end:
            budget -= 1
            if budget < 0 or offset + 8 > end:
                raise ValueError(_BAD_VIDEO)
            size, kind = struct.unpack('>I4s', read(offset, 8))
            header = 8
            if size == 1:
                size = int.from_bytes(read(offset + 8, 8), 'big')
                header = 16
            elif size == 0:
                size = end - offset
            if size < header or offset + size > end:
                raise ValueError(_BAD_VIDEO)
            yield kind, offset + header, offset + size
            offset += size

    def video_track(start, end):
        for kind, lo, hi in boxes(start, end):
            if kind == b'mdia':
                for tag, a, b in boxes(lo, hi):
                    if tag == b'hdlr' and b - a >= 12 and read(a + 8, 4) == b'vide':
                        return True
        return False

    extension = None
    track = media = False
    for kind, lo, hi in boxes(0, length):
        if kind == b'ftyp':
            if extension or hi - lo < 8 or (hi - lo) % 4:
                raise ValueError(_BAD_VIDEO)
            brand = read(lo, 4)
            if brand == b'qt  ':
                extension = '.mov'
            elif brand in (b'M4V ', b'M4VH', b'M4VP'):
                extension = '.m4v'
            elif brand.startswith((b'3gp', b'3gr', b'3gs', b'3ge', b'3gg')):
                extension = '.3gp'
            elif brand in (b'isom', b'mp41', b'mp42', b'avc1', b'MSNV', b'dash',
                           b'hvc1', b'hev1') or re.fullmatch(b'iso[0-9]', brand):
                extension = '.mp4'
            else:
                raise ValueError(_BAD_VIDEO)
        elif extension is None and kind not in (b'wide', b'free', b'skip'):
            raise ValueError(_BAD_VIDEO)
        elif kind == b'mdat' and hi > lo:
            media = True
        elif kind == b'moov':
            for tag, a, b in boxes(lo, hi):
                if tag == b'trak' and video_track(a, b):
                    track = True
    if not (extension and media and track):
        raise ValueError(_BAD_VIDEO)
    return extension


def _identity(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or not 0 < info.st_size <= MAX_VIDEO_BYTES
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise FileNotFoundError
    key = f'{path.name}:{info.st_mtime_ns}:{info.st_size}:{info.st_ino}'
    return hashlib.blake2s(os.fsencode(key), digest_size=16).hexdigest(), info


def _open(path, info):
    handle = path.open('rb')
    try:
        opened = os.fstat(handle.fileno())
        if not os.path.samestat(info, opened) or opened.st_nlink != 1:
            raise FileNotFoundError
        return handle
    except Exception:
        handle.close()
        raise


def _space(folder, remaining):
    if shutil.disk_usage(folder).free < remaining + 64 * 1024**2:
        raise ValueError('电脑可用空间不足，请清理录像目录后重试')


class PhoneVideos:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self._lock = threading.Lock()
        self._entries = {}
        self._uploads = OrderedDict()
        self._summary = (0, '')
        try:
            self._refresh()
        except (OSError, ValueError):
            pass

    def _directory(self, create=False):
        if self.folder.is_symlink() or self.folder.is_junction():
            raise ValueError('手机录像文件夹不能指向其他目录')
        if create:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._directory()
        return self.folder

    def open_folder(self):
        os.startfile(str(self._directory(create=True)))

    def _refresh(self):
        folder = self._directory()
        entries = {}
        if folder.is_dir():
            for path in folder.iterdir():
                if path.suffix.lower() not in _MIMES:
                    continue
                try:
                    key, info = _identity(path)
                    if key not in self._entries:
                        with _open(path, info) as stream:
                            _inspect(stream, info.st_size)
                    entries[key] = path, info
                except (OSError, ValueError):
                    continue
        self._entries = dict(sorted(entries.items(), key=lambda kv: kv[1][1].st_mtime_ns))
        self._summary = len(entries), next(reversed(self._entries), '')

    def _item(self, key):
        path, info = self._entries[key]
        return dict(id=key, name=path.name, size=info.st_size, time=info.st_mtime)

    def list(self):
        with self._lock:
            self._refresh()
            return [self._item(key) for key in reversed(tuple(self._entries)[-12:])]

    def summary(self):
        return self._summary

    def _entry(self, key):
        self._directory()
        if not isinstance(key, str) or key not in self._entries:
            raise FileNotFoundError
        path, info = self._entries[key]
        if _identity(path)[0] != key:
            raise FileNotFoundError
        return path, info

    def save(self, stream: BinaryIO, length: int, name: str, upload_id: str,
             cancelled: Callable[[], bool]) -> dict:
        if type(length) is not int or not 0 < length <= MAX_VIDEO_BYTES:
            raise ValueError('请选择非空录像，最大 2 GiB')
        if not isinstance(upload_id, str) or not re.fullmatch('[0-9a-fA-F]{32}', upload_id):
            raise ValueError('无效的录像上传编号')
        if not isinstance(name, str) or re.search(r'[\u202a-\u202e\u2066-\u2069]', name):
            raise ValueError('无效的录像名称')
        upload_id = upload_id.lower()
        suffix = Path(name.strip()).suffix.lower()
        default = datetime.now().strftime('Phone_%Y%m%d_%H%M%S_%f')[:-3]
        stem = _stem(name, default, suffix if suffix in _MIMES else '.mp4')
        folder = self._directory(create=True)
        _space(folder, length)
        digest = hashlib.blake2s()
        temp = tempfile.NamedTemporaryFile(dir=folder, prefix='.phone-', suffix='.part', delete=False)
        path = Path(temp.name)
        try:
            with temp:
                remaining = length
                check_at = length - 8 * 1024**2
                while remaining:
                    if cancelled():
                        raise ValueError('录像传输已取消')
                    if remaining <= check_at:
                        _space(folder, remaining)
                        check_at = remaining - 8 * 1024**2
                    chunk = stream.read(min(remaining, _CHUNK))
                    if not chunk or len(chunk) > remaining:
                        raise ValueError('录像传输中断，请重新发送')
                    temp.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
                temp.flush()
                extension = _inspect(temp, length)
            # No lock is held while the phone sends the possibly very large file.
            with self._lock:
                if cancelled():
                    raise ValueError('录像传输已取消')
                self._directory()
                if upload_id in self._uploads:
                    key, previous = self._uploads[upload_id]
                    if previous != digest.digest():
                        raise ValueError('上传编号已用于另一段录像，请重新选择')
                    self._entry(key)
                    return self._item(key)
                for index in count(1):
                    marker = '' if index == 1 else f' ({index})'
                    target = folder / f'{stem}{marker}{extension}'
                    try:
                        if os.name == 'nt':
                            path.rename(target)  # Windows never replaces an existing destination.
                        else:
                            target.hardlink_to(path)
                            path.unlink()
                    except FileExistsError:
                        continue
                    break
                key, info = _identity(target)
                self._entries[key] = target, info
                self._uploads[upload_id] = key, digest.digest()
                if len(self._uploads) > 256:
                    self._uploads.popitem(last=False)
                self._summary = len(self._entries), key
                return self._item(key)
        finally:
            path.unlink(missing_ok=True)

    def serve(self, handler, video_id):
        try:
            with self._lock:
                path, info = self._entry(video_id)
                stream = _open(path, info)
        except (OSError, ValueError) as exc:
            raise FileNotFoundError from exc
        with stream:
            length = info.st_size
            header = handler.headers.get('Range')
            bounds = _bounds(header, length)
            start, stop = bounds or (0, 0)
            remaining = stop - start
            stream.seek(start)
            try:
                handler.send_response(416 if bounds is None else 206 if header is not None else 200)
                handler.send_header('Content-Type', _MIMES[path.suffix.lower()])
                handler.send_header('Accept-Ranges', 'bytes')
                handler.send_header('Content-Length', str(remaining))
                handler.send_header('Cache-Control', 'no-store')
                handler.send_header('X-Content-Type-Options', 'nosniff')
                handler.send_header('Cross-Origin-Resource-Policy', 'same-origin')
                if header is not None:
                    part = '*' if bounds is None else f'{start}-{stop - 1}'
                    handler.send_header('Content-Range', f'bytes {part}/{length}')
                handler.end_headers()
                if getattr(handler, 'command', 'GET') == 'HEAD':
                    return
                while remaining:
                    chunk = stream.read(min(_CHUNK, remaining))
                    if not chunk:
                        handler.close_connection = True
                        break
                    handler.wfile.write(chunk)
                    remaining -= len(chunk)
            except (ConnectionError, TimeoutError):
                handler.close_connection = True
