"""Use only temporary files and an in-memory HTTP response sink."""

import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from video_library import (list_videos, serve_video, video_folder, rename_video,
                           restore_video, trash_video)


def _video():
    def box(name, data):
        return (len(data) + 8).to_bytes(4, 'big') + name + data
    handler = box(b'hdlr', b'\0' * 8 + b'vide' + b'\0' * 16)
    return (box(b'ftyp', b'isom' + b'\0' * 4) + box(b'mdat', b'payload')
            + box(b'moov', box(b'trak', box(b'mdia', handler))))


class Sink:
    def __init__(self, requested=None):
        self.headers = {} if requested is None else {'Range': requested}
        self.wfile = io.BytesIO()
        self.response = {}

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.response[name] = value

    def end_headers(self):
        pass


class LibraryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = root / '录像'
        self.assertEqual(list_videos(self.folder), [])
        self.assertFalse(self.folder.exists())
        self.path = video_folder(self.folder) / '台架 (2).mp4'
        self.path.write_bytes(b'0123456789')

    def test_listing_and_selection(self):
        older = self.folder / 'older.MP4'
        older.write_bytes(b'abc')
        os.utime(older, (1234567890, 1234567890))
        (self.folder / 'other.mp4.txt').write_bytes(b'ignored')
        (self.folder / 'folder.mp4').mkdir()
        current, previous = list_videos(self.folder, self.path.name)
        self.assertEqual(current['name'], self.path.name)
        self.assertTrue(current['active'])
        self.assertRegex(previous.pop('identity'), r'^[a-f0-9]{32}$')
        self.assertEqual(previous, dict(name=older.name, bytes=3, modified=1234567890, active=False))
        for invalid in ('../other.mp4', None, 'other.mp4.txt', 'folder.mp4', str(older),
                        'x.mp4:older.MP4', 'gone.mp4', self.path.name):
            with self.assertRaises(FileNotFoundError):
                serve_video(Sink(), self.folder, invalid, self.path.name)

    def test_no_links(self):
        alias = self.folder / 'alias.mp4'
        alias.hardlink_to(self.path)
        self.assertFalse(list_videos(self.folder))
        with self.assertRaises(FileNotFoundError):
            serve_video(Sink(), self.folder, alias.name)
        alias.unlink()
        for kind in ('is_symlink', 'is_junction'):
            with patch.object(Path, kind, lambda p: p == self.path):
                self.assertFalse(list_videos(self.folder))
                with self.assertRaises(FileNotFoundError):
                    serve_video(Sink(), self.folder, self.path.name)
            with patch.object(Path, kind, lambda p: p == self.folder):
                with self.assertRaises(ValueError):
                    video_folder(self.folder)
                with self.assertRaises(FileNotFoundError):
                    serve_video(Sink(), self.folder, self.path.name)

    def test_get_and_seek(self):
        for header, data, interval in [(None, b'0123456789', None),
                                      ('bytes=0-0', b'0', '0-0'),
                                      ('bytes=4-6', b'456', '4-6'),
                                      ('bytes=6-', b'6789', '6-9'),
                                      ('bytes=-3', b'789', '7-9'),
                                      ('bytes=-30', b'0123456789', '0-9'),
                                      ('bytes=9-40', b'9', '9-9')]:
            sink = Sink(header)
            serve_video(sink, self.folder, self.path.name)
            self.assertEqual(sink.status, 206 if header else 200)
            self.assertEqual(sink.response['Accept-Ranges'], 'bytes')
            self.assertEqual(sink.response['Content-Type'], 'video/mp4')
            self.assertEqual(sink.response['Content-Length'], str(len(data)))
            self.assertEqual(sink.response.get('Content-Range'), f'bytes {interval}/10' if interval else None)
            self.assertEqual(sink.wfile.getvalue(), data)

    def test_unsatisfiable_ranges(self):
        for bad in ('bytes=10-', 'bytes=3-2', 'bytes=-', 'bytes=-0', 'bytes=0-1,3-4', 'bytes=oops'):
            sink = Sink(bad)
            serve_video(sink, self.folder, self.path.name)
            self.assertEqual(sink.status, 416)
            self.assertEqual(sink.response['Content-Range'], 'bytes */10')
            self.assertEqual(sink.response['Content-Length'], '0')
            self.assertFalse(sink.wfile.getvalue())

    def test_large_file_and_cancel(self):
        with self.path.open('wb') as stream:
            stream.seek(1024 * 1024)
            stream.write(b'last')
        sink = Sink()
        with patch.object(sink.wfile, 'write', side_effect=BrokenPipeError) as send:
            serve_video(sink, self.folder, self.path.name)
            self.assertTrue(sink.close_connection)
            self.assertLessEqual(len(send.call_args.args[0]), 128 * 1024)
        sink = Sink('bytes=-4')
        serve_video(sink, self.folder, self.path.name)
        self.assertEqual(sink.wfile.getvalue(), b'last')

    def test_trash_and_restore_exact_video(self):
        self.path.write_bytes(_video())
        key = list_videos(self.folder)[0]['identity']
        item = trash_video(self.folder, self.path.name, '', key)
        self.assertRegex(item['id'], r'^[a-f0-9]{32}$')
        self.assertEqual(item['name'], self.path.name)
        self.assertEqual(list_videos(self.folder), [])
        moved = self.folder / '已删除' / item['id'] / self.path.name
        self.assertEqual(moved.read_bytes(), _video())
        self.path.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            restore_video(self.folder, item['id'])
        self.assertEqual(self.path.read_bytes(), b'keep')
        self.path.unlink()
        with self.assertRaises(ValueError):
            restore_video(self.folder, '../../')
        for kind in ('is_symlink', 'is_junction'):
            with patch.object(Path, kind, lambda p: p == moved.parent):
                with self.assertRaises(ValueError):
                    restore_video(self.folder, item['id'])
        self.assertEqual(restore_video(self.folder, item['id']), {'name': self.path.name})
        self.assertEqual(self.path.read_bytes(), _video())
        self.assertFalse(moved.parent.exists())
        with self.assertRaises(ValueError):
            restore_video(self.folder, item['id'])

    def test_wrong_identity_active_link_and_impostor_are_blocked(self):
        args = (self.folder, self.path.name, '')
        key = list_videos(self.folder)[0]['identity']
        with self.assertRaises(ValueError):
            trash_video(*args, key)  # renamed arbitrary data is not a movie
        self.path.write_bytes(_video())
        with self.assertRaises(ValueError):
            trash_video(*args, key)
        key = list_videos(self.folder)[0]['identity']
        active = self.path.name.upper()
        for operation, extra in [(trash_video, ()), (rename_video, ('新名字',))]:
            with self.assertRaises(ValueError):
                operation(self.folder, self.path.name, active, key, *extra)
            with self.assertRaises(FileNotFoundError):
                operation(self.folder, '../' + self.path.name, '', key, *extra)
        alias = self.folder / 'link.mp4'
        alias.hardlink_to(self.path)
        with self.assertRaises(FileNotFoundError):
            trash_video(*args, key)
        self.assertEqual(self.path.read_bytes(), _video())

    def test_rename_no_overwrite_and_keeps_extension(self):
        self.path.write_bytes(_video())
        args = self.folder, self.path.name, '', list_videos(self.folder)[0]['identity']
        collision = self.folder / 'existing.mp4'
        collision.write_bytes(b'keep')
        for invalid in ('', 'NUL', 'x:y', 'existing', '../escape', 'a\\b', None):
            with self.assertRaises(ValueError):
                rename_video(*args, invalid)
        self.assertEqual(collision.read_bytes(), b'keep')
        self.assertEqual(rename_video(*args, '新录像.mp4'), {'name': '新录像.mp4'})
        self.assertFalse(self.path.exists())
        self.assertEqual((self.folder / '新录像.mp4').read_bytes(), _video())
