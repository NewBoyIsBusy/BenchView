"""Use only temporary files and an in-memory HTTP response sink."""

import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from video_library import list_videos, serve_video, video_folder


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
