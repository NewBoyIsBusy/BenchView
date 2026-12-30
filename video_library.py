"""Local video inventory and bounded byte-range playback for BenchView."""

import hashlib
import os
from pathlib import Path
import re
import stat
import struct
import threading
import uuid
from collections import OrderedDict

from screenshots import _stem


_BAD_VIDEO = '录像不完整或格式不支持，请选择 MP4、MOV、M4V 或 3GP 视频'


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


def _check_folder(folder):
    if folder.is_symlink() or folder.is_junction():
        raise ValueError('录像文件夹不能指向其他目录')


def _regular(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or path.is_symlink() or path.is_junction()
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise FileNotFoundError('录像文件不可用')
    return info


def _stamp(name, info):
    version = (name, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
               getattr(info, 'st_birthtime_ns', info.st_ctime_ns))
    return hashlib.blake2s(os.fsencode(repr(version)), digest_size=16).hexdigest()


def _move_unique(source, destination):
    if destination.is_symlink() or destination.is_junction() or destination.exists():
        raise ValueError('目标位置已有同名文件，未覆盖')
    try:
        if os.name == 'nt':
            source.rename(destination)
        else:
            destination.hardlink_to(source)
            source.unlink()
    except FileExistsError as exc:
        raise ValueError('目标位置已有同名文件，未覆盖') from exc
    except PermissionError as exc:
        raise ValueError('请关闭正在播放的录像，并检查目录写入权限') from exc


def _rename(path, info, active, new_name):
    if path.name.casefold() == active.casefold():
        raise ValueError('正在录制的录像不能重命名')
    if (not isinstance(new_name, str) or not new_name.strip()
            or re.search(r'[\u202a-\u202e\u2066-\u2069]', new_name)):
        raise ValueError('请输入有效的录像名称')
    stem = _stem(new_name, '', path.suffix.lower())
    target = path.with_name(stem + path.suffix)
    _check_folder(path.parent)
    with _open(path, info) as handle:
        _inspect(handle, info.st_size)
    if _stamp(path.name, _regular(path)) != _stamp(path.name, info):
        raise ValueError('录像已变化，请刷新列表')
    if target.name != path.name:
        _move_unique(path, target)
    return target


class VideoBin:
    """Undo tokens only refer to files moved by this running application."""

    def __init__(self):
        self._tokens = OrderedDict()
        self._lock = threading.Lock()

    def trash(self, path, info, active):
        if path.name.casefold() == active.casefold():
            raise ValueError('正在录制的录像不能删除')
        folder = path.parent
        with self._lock:
            _check_folder(folder)
            with _open(path, info) as handle:
                _inspect(handle, info.st_size)
            trash = video_folder(folder / '已删除')
            token = uuid.uuid4().hex
            slot = trash / token
            slot.mkdir()
            try:
                _check_folder(slot)
                if _stamp(path.name, _regular(path)) != _stamp(path.name, info):
                    raise ValueError('录像已变化，请刷新列表')
                _move_unique(path, slot / path.name)
            except Exception:
                try:
                    slot.rmdir()
                except OSError:
                    pass
                raise
            moved = _regular(slot / path.name)
            self._tokens[token] = folder.absolute(), path.name, _stamp(path.name, moved)
            if len(self._tokens) > 4096:
                self._tokens.popitem(last=False)
            return dict(id=token, name=path.name)

    def restore(self, folder, token):
        with self._lock:
            if not isinstance(token, str) or token not in self._tokens:
                raise ValueError('撤销凭据已失效，请查看已删除目录')
            root, name, stamp = self._tokens[token]
            if folder.absolute() != root:
                raise ValueError('录像目录已变更，请在原目录恢复')
            slot = folder / '已删除' / token
            for directory in (folder, slot.parent, slot):
                _check_folder(directory)
            source = slot / name
            info = _regular(source)
            if _stamp(name, info) != stamp:
                raise ValueError('已删除的录像发生变化，无法撤销')
            with _open(source, info) as handle:
                _inspect(handle, info.st_size)
            _move_unique(source, folder / name)
            del self._tokens[token]
            try:
                slot.rmdir()
            except OSError:
                pass  # Only remove an empty slot, never any extra files.
            return dict(name=name)


_instrument_bin = VideoBin()


def video_folder(folder: Path) -> Path:
    folder = Path(folder)
    _check_folder(folder)
    folder.mkdir(exist_ok=True, parents=True)
    _check_folder(folder)
    return folder


def _entries(folder):
    _check_folder(folder)
    if not folder.is_dir():
        return
    for path in folder.iterdir():
        if path.suffix.lower() != '.mp4' or re.search(r'[\\/:\x00-\x1f]', path.name):
            continue
        try:
            yield path, _regular(path)
        except OSError:
            continue  # A video may have been moved since the directory read.


def list_videos(folder: Path, active_name: str = '') -> list[dict]:
    files = [dict(name=p.name, bytes=s.st_size, modified=s.st_mtime,
                  active=p.name.casefold() == active_name.casefold(), identity=_stamp(p.name, s))
             for p, s in _entries(Path(folder))]
    return sorted(files, key=lambda item: item['modified'], reverse=True)


def _selected(folder, name, identity):
    for path, info in _entries(Path(folder)):
        if name == path.name:
            if identity != _stamp(name, info):
                raise ValueError('录像已变化，请刷新列表')
            return path, info
    raise FileNotFoundError('未找到录像')


def trash_video(folder: Path, name: str, active: str, identity: str):
    path, info = _selected(folder, name, identity)
    return _instrument_bin.trash(path, info, active)


def rename_video(folder: Path, name: str, active: str, identity: str, new_name: str):
    path, info = _selected(folder, name, identity)
    return dict(name=_rename(path, info, active, new_name).name)


def restore_video(folder: Path, token: str):
    return _instrument_bin.restore(Path(folder), token)


def _open_video(folder, name, active_name):
    if not isinstance(name, str) or name.casefold() == active_name.casefold():
        raise FileNotFoundError
    # Resolve through actual directory entries. Never append client input as
    # a path, including Windows drive paths, short aliases and alternate streams.
    try:
        for path, info in _entries(folder):
            if path.name == name:
                return _open(path, info), info.st_size
    except (OSError, ValueError) as exc:
        raise FileNotFoundError from exc
    raise FileNotFoundError


def _bounds(header, size):
    """Return a half-open range, or None for unsupported/unsatisfiable ranges."""
    if header is None:
        return 0, size
    match = re.fullmatch(r'bytes=([0-9]{0,24})-([0-9]{0,24})', header.strip(), re.I)
    if not match or not size:
        return None
    left, right = match.groups()
    if not left:
        suffix = int(right or 0)
        return (max(0, size - suffix), size) if suffix else None
    start = int(left)
    stop = min(size, int(right) + 1) if right else size
    return (start, stop) if start < stop else None


def serve_video(handler, folder: Path, name: str, active_name: str = ''):
    """Serve one regular MP4. Seeking and cancelling do not buffer the movie."""
    stream, size = _open_video(Path(folder), name, active_name)
    with stream:
        header = handler.headers.get('Range')
        bounds = _bounds(header, size)
        start, stop = bounds or (0, 0)
        remaining = stop - start
        stream.seek(start)
        try:
            handler.send_response(416 if bounds is None else 206 if header is not None else 200)
            handler.send_header('Content-Type', 'video/mp4')
            handler.send_header('Accept-Ranges', 'bytes')
            handler.send_header('Content-Length', str(remaining))
            handler.send_header('Cache-Control', 'no-store')
            handler.send_header('X-Content-Type-Options', 'nosniff')
            handler.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            if header is not None:
                part = '*' if bounds is None else f'{start}-{stop - 1}'
                handler.send_header('Content-Range', f'bytes {part}/{size}')
            handler.end_headers()
            if getattr(handler, 'command', 'GET') == 'HEAD':
                return
            while remaining:
                block = stream.read(min(remaining, 128 * 1024))
                if not block:
                    handler.close_connection = True
                    break
                handler.wfile.write(block)
                remaining -= len(block)
        except (ConnectionError, TimeoutError):
            handler.close_connection = True
