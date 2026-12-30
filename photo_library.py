"""BenchView phone photos. Keep the original file and derive JPEG previews on demand."""

import hashlib
import os
import re
import stat
import threading
from collections import OrderedDict
from datetime import datetime
from functools import lru_cache
from io import BytesIO
from itertools import count
from pathlib import Path

from screenshots import _stem


MAX_BYTES = 40 * 1024 * 1024
MAX_PIXELS = 85_000_000
_EXT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "HEIF": ".heif", "AVIF": ".avif"}
_SUFFIXES = set(_EXT.values()) | {".jpeg", ".heic"}


@lru_cache(maxsize=1)
def _pillow():
    # Loading codecs only when a photo is requested keeps instrument startup independent.
    from PIL import Image
    try:
        from pillow_heif import register_heif_opener
    except ImportError:
        pass
    else:
        register_heif_opener(thumbnails=False, depth_images=False, aux_images=False, decode_threads=2)
    Image.init()
    return Image


def _inspect(data, *, decode=False, edge=None):
    """Validate the detected container. Only previews get rotated and re-encoded."""
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise ValueError("请选择非空照片，最大 40 MB")
    Image = _pillow()
    formats = [fmt for fmt in _EXT if fmt in Image.OPEN]
    try:
        with Image.open(BytesIO(data), formats=formats) as image:
            if image.width * image.height > MAX_PIXELS or max(image.size) > 65535:
                raise ValueError("照片分辨率过高，请选择 8500 万像素以内的照片")
            if edge:
                from PIL import ImageOps
                image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
                result = BytesIO()
                ImageOps.exif_transpose(image).convert("RGB").save(result, "JPEG", quality=89)
                return result.getvalue()
            if decode:
                # A header and filename alone are insufficient to accept an upload.
                image.load()
            width, height = image.size
            if image.getexif().get(274) in (5, 6, 7, 8):
                width, height = height, width
            extension = _EXT[image.format]
            if image.format == "HEIF" and image.get_format_mimetype() == "image/heic":
                extension = ".heic"
            return extension, width, height
    except Image.DecompressionBombError as exc:
        raise ValueError("照片分辨率过高，请选择 8500 万像素以内的照片") from exc
    except (OSError, SyntaxError, EOFError, RuntimeError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("照片损坏或格式不支持，请选择 JPEG、PNG、WebP、HEIC、HEIF 或 AVIF") from exc


def _regular(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or not 0 < info.st_size <= MAX_BYTES
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise FileNotFoundError
    return info


def _identifier(path, info):
    # A browser may refer to an inventory entry, never to an arbitrary filename.
    key = f"{path.name}:{info.st_mtime_ns}:{info.st_size}:{info.st_ino}"
    return hashlib.blake2s(os.fsencode(key), digest_size=16).hexdigest()


class PhotoLibrary:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self._lock = threading.Lock()
        self._summary = (0, "")
        self._entries = {}
        self._sizes = {}
        self._uploads = OrderedDict()
        self._thumbnails = OrderedDict()
        try:
            self._refresh()
        except (OSError, ValueError):
            # A missing or unsafe photo directory must not prevent instrument startup.
            pass

    def _directory(self, create=False):
        if self.folder.is_symlink() or self.folder.is_junction():
            raise ValueError("照片文件夹不能指向其他目录")
        if create:
            self.folder.mkdir(exist_ok=True, parents=True)
            self._directory()
        return self.folder

    def open_folder(self):
        os.startfile(str(self._directory(create=True)))

    def _refresh(self):
        folder = self._directory()
        entries = {}
        if folder.is_dir():
            for path in folder.iterdir():
                if path.suffix.lower() not in _SUFFIXES:
                    continue
                try:
                    info = _regular(path)
                except OSError:
                    continue
                entries[_identifier(path, info)] = (path, info)
        self._entries = dict(sorted(entries.items(), key=lambda item: item[1][1].st_mtime_ns))
        self._sizes = {key: size for key, size in self._sizes.items() if key in self._entries}
        self._update_summary()

    def _update_summary(self):
        self._summary = (len(self._entries), next(reversed(self._entries), ""))

    def summary(self):
        # The 3 Hz instrument status loop never waits for disk access or image decoding.
        return self._summary

    def _checked_entry(self, photo_id):
        self._directory()
        if not isinstance(photo_id, str) or photo_id not in self._entries:
            raise FileNotFoundError
        path, _ = self._entries[photo_id]
        info = _regular(path)
        if _identifier(path, info) != photo_id:
            raise FileNotFoundError
        return path, info

    def _read(self, photo_id):
        path, info = self._checked_entry(photo_id)
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                raise FileNotFoundError
            return stream.read(MAX_BYTES + 1)

    def _item(self, photo_id):
        path, info = self._entries[photo_id]
        if photo_id not in self._sizes:
            self._sizes[photo_id] = _inspect(self._read(photo_id))[1:]
        width, height = self._sizes[photo_id]
        return dict(id=photo_id, name=path.name, time=info.st_mtime, size=info.st_size,
                    width=width, height=height)

    def list(self):
        with self._lock:
            self._refresh()
            photos = []
            for photo_id in reversed(tuple(self._entries)):
                try:
                    photos.append(self._item(photo_id))
                except (OSError, ValueError):
                    del self._entries[photo_id]
                if len(photos) == 12:
                    break
            self._update_summary()
            return photos

    def preview(self, photo_id, thumb=False):
        with self._lock:
            if not thumb:
                return _inspect(self._read(photo_id), edge=2000)
            if isinstance(photo_id, str) and photo_id in self._thumbnails:
                # Recheck the file identity, but don't reread a large original each time
                # the desktop refreshes its strip of recently captured photos.
                self._checked_entry(photo_id)
                self._thumbnails.move_to_end(photo_id)
                return self._thumbnails[photo_id]
            self._thumbnails[photo_id] = _inspect(self._read(photo_id), edge=320)
            if len(self._thumbnails) > 12:
                self._thumbnails.popitem(last=False)
            return self._thumbnails[photo_id]

    def save(self, data: bytes, name: str, upload_id: str):
        if not isinstance(upload_id, str) or not re.fullmatch("[0-9a-fA-F]{32}", upload_id):
            raise ValueError("无效的照片上传编号")
        if not isinstance(name, str) or re.search(r"[\u202a-\u202e\u2066-\u2069]", name):
            raise ValueError("无效的照片名称")
        upload_id = upload_id.lower()
        with self._lock:
            # Serialise decoding, duplicate checks and exclusive creation. Concurrent
            # retries after a lost HTTP reply must not write a second photo.
            if upload_id in self._uploads:
                photo_id = self._uploads[upload_id]
                if self._read(photo_id) != data:
                    raise ValueError("上传编号已用于另一张照片，请重新选择")
                return self._item(photo_id)
            extension, width, height = _inspect(data, decode=True)
            original_suffix = Path(name.strip()).suffix.lower()
            default = datetime.now().strftime("Phone_%Y%m%d_%H%M%S_%f")[:-3]
            stem = _stem(name, default, original_suffix if original_suffix in _SUFFIXES else extension)
            folder = self._directory(create=True)
            for n in count(1):
                suffix = "" if n == 1 else f" ({n})"
                path = folder / f"{stem}{suffix}{extension}"
                try:
                    stream = path.open("xb")
                except FileExistsError:
                    continue
                try:
                    with stream:
                        stream.write(data)
                except OSError:
                    path.unlink(missing_ok=True)
                    raise
                break
            info = _regular(path)
            photo_id = _identifier(path, info)
            self._entries[photo_id] = path, info
            self._sizes[photo_id] = width, height
            self._uploads[upload_id] = photo_id
            if len(self._uploads) > 256:
                self._uploads.popitem(last=False)
            self._update_summary()
            return self._item(photo_id)
