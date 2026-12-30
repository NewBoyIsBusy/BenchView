"""Bounded local test streams; no phone, server or user recording is needed."""

import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from phone_video import MAX_VIDEO_BYTES, PhoneVideos


def box(kind, payload):
    return struct.pack('>I4s', len(payload) + 8, kind) + payload


def movie(brand=b'isom', track=b'vide', data=b'frame'):
    handler = box(b'hdlr', b'\0' * 8 + track + b'\0' * 16)
    return (box(b'ftyp', brand + b'\0' * 4) + box(b'mdat', data)
            + box(b'moov', box(b'trak', box(b'mdia', handler))))


class BoundedStream(io.BytesIO):
    def read(self, size=-1):
        assert 0 < size <= 256 * 1024
        return super().read(min(size, 31_337))


class PhoneVideoTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = root / '手机录像'
        self.videos = PhoneVideos(self.folder)

    def save(self, data, name='', serial=1):
        return self.videos.save(io.BytesIO(data), len(data), name, f'{serial:032x}', lambda: False)

    def test_bounded_stream_exact_length_idempotent_and_unique(self):
        self.assertFalse(self.folder.exists())
        video = movie(data=b'x' * (2 * 1024 * 1024))
        stream = BoundedStream(video + b'untouched')
        item = self.videos.save(stream, len(video), '台架.MOV', f'{1:032x}', lambda: False)
        self.assertEqual(stream.read(12), b'untouched')
        self.assertEqual(item['name'], '台架.mp4')
        self.assertEqual(item['size'], len(video))
        self.assertRegex(item['id'], r'^[a-f0-9]{32}$')
        self.assertEqual((self.folder / item['name']).read_bytes(), video)
        self.assertEqual(self.save(video), item)
        with self.assertRaises(ValueError):
            self.save(movie())
        newer = self.save(video, '台架.mp4', 2)
        self.assertEqual(newer['name'], '台架 (2).mp4')
        self.assertEqual(self.videos.summary(), (2, newer['id']))
        self.assertEqual(PhoneVideos(self.folder).list(), [newer, item])
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_reject_images_audio_and_incomplete_files(self):
        for data in (b'not a movie', movie(b'heic'), movie(b'HEIF'), movie(b'avif'),
                     movie(track=b'soun'), movie(data=b''), movie()[:-1],
                     movie().replace(b'trak', b'free'), movie().replace(b'mdat', b'free'),
                     movie().replace(b'ftyp', b'free'), box(b'ftyp', b'qt  ')):
            with self.assertRaises(ValueError):
                self.save(data, 'video.mp4')
        for name in ('../clip', 'NUL.mp4', 'x:bad', 'a\\b', '\u202ebad.mov'):
            with self.assertRaises(ValueError):
                self.save(movie(), name)
        self.assertEqual(self.videos.summary(), (0, ''))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_cancellation_short_reads_and_space_do_not_leave_parts(self):
        video = movie(data=b'X' * 500000)
        for size in (0, MAX_VIDEO_BYTES + 1, len(video) + 1):
            with self.assertRaises(ValueError):
                self.videos.save(io.BytesIO(video), size, 'a', 'f' * 32, lambda: False)
        for cancel_after in (0, 1, 2):
            with self.assertRaisesRegex(ValueError, '取消'):
                self.videos.save(io.BytesIO(video), len(video), 'a', 'f' * 32,
                                 Mock(side_effect=[False] * cancel_after + [True]))
        with self.assertRaises(TimeoutError):
            self.videos.save(Mock(read=Mock(side_effect=TimeoutError)), len(video),
                             'a', 'f' * 32, lambda: False)
        with patch('phone_video.shutil.disk_usage') as disk:
            disk.return_value.free = 10
            with self.assertRaisesRegex(ValueError, '空间不足'):
                self.save(video)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_list_summary_no_disk_and_changed_file(self):
        for i in range(15):
            item = self.save(movie(), f'{i}', i)
            os.utime(self.folder / item['name'], (1000 + i, 1000 + i))
        recent = self.videos.list()
        self.assertEqual(len(recent), 12)
        self.assertEqual(recent[0]['name'], '14.mp4')
        self.assertEqual([f['name'] for f in self.videos.list(12)], ['2.mp4', '1.mp4', '0.mp4'])
        self.assertEqual(self.videos.list(15), [])
        with self.assertRaises(ValueError):
            self.videos.list(-1)
        with patch.object(Path, 'iterdir', side_effect=AssertionError):
            self.assertEqual(self.videos.summary(), (15, recent[0]['id']))
        (self.folder / recent[0]['name']).write_bytes(b'bad')
        for key in (recent[0]['id'], '../file.mp4', None):
            with self.assertRaises(FileNotFoundError):
                self.videos.serve(Mock(), key)
        self.videos.list()
        self.assertEqual(self.videos.summary(), (14, recent[1]['id']))
        with patch.object(os, 'startfile', create=True) as opened:
            self.videos.open_folder()
            opened.assert_called_once_with(str(self.folder))

    def test_range_playback_for_each_type(self):
        for serial, (brand, ext, mime) in enumerate([
                (b'qt  ', '.mov', 'video/quicktime'), (b'M4V ', '.m4v', 'video/mp4'),
                (b'3gp6', '.3gp', 'video/3gpp'), (b'mp42', '.mp4', 'video/mp4')]):
            data = movie(brand)
            item = self.save(data, '录像', serial)
            self.assertEqual(item['name'], '录像' + ext)
            for header, status, part in [(None, 200, data), ('bytes=4-7', 206, data[4:8]),
                                         ('bytes=-6', 206, data[-6:]), ('bytes=9999-', 416, b'')]:
                handler = Mock(headers={'Range': header}, command='GET', wfile=io.BytesIO())
                self.videos.serve(handler, item['id'])
                handler.send_response.assert_called_once_with(status)
                handler.send_header.assert_any_call('Content-Type', mime)
                handler.send_header.assert_any_call('Content-Length', str(len(part)))
                self.assertEqual(handler.wfile.getvalue(), part)

    def test_rename_trash_restore_updates_inventory_and_retry_id(self):
        payload = movie(b'qt  ')
        item = self.save(payload, '台架')
        with self.assertRaises(ValueError):
            self.videos.trash(item['id'], active='台架.MOV')
        with self.assertRaises(ValueError):
            self.videos.rename(item['id'], '新文件', active='台架.mov')
        for name in ('../escape', 'AUX', None, '', 'a:b'):
            with self.assertRaises(ValueError):
                self.videos.rename(item['id'], name)
        renamed = self.videos.rename(item['id'], '调试')
        self.assertEqual(renamed['name'], '调试.mov')
        self.assertNotEqual(item['id'], renamed['id'])
        self.assertEqual(self.videos.summary(), (1, renamed['id']))
        self.assertEqual(self.save(payload)['name'], renamed['name'])
        with self.assertRaises(FileNotFoundError):
            self.videos.trash(item['id'])
        trashed = self.videos.trash(renamed['id'])
        self.assertEqual(self.videos.summary(), (0, ''))
        self.assertFalse(self.videos.list())
        moved = self.folder / '已删除' / trashed['id'] / renamed['name']
        self.assertEqual(moved.read_bytes(), payload)
        self.assertEqual(self.videos.restore(trashed['id']), {'name': '调试.mov'})
        self.assertEqual(self.save(payload), self.videos.list()[0])
        self.assertEqual(self.videos.summary()[0], 1)
        with self.assertRaises(ValueError):
            self.videos.restore(trashed['id'])

    def test_restore_never_overwrites_new_upload(self):
        item = self.save(movie(), '台架')
        token = self.videos.trash(item['id'])['id']
        another = self.save(movie(data=b'new'), '台架')
        with self.assertRaises(ValueError):
            self.videos.restore(token)
        self.assertEqual(self.videos.list(), [another])
        self.assertEqual((self.folder / '台架.mp4').read_bytes(), movie(data=b'new'))
        self.assertEqual((self.folder / '已删除' / token / '台架.mp4').read_bytes(), movie())

    @unittest.skipUnless(shutil.which('ffmpeg'), 'requires FFmpeg for sample generation only')
    def test_real_mp4_and_quicktime(self):
        for i, ext in enumerate(('.mp4', '.mov')):
            sample = self.folder.parent / ('example' + ext)
            subprocess.run([shutil.which('ffmpeg'), '-loglevel', 'error', '-nostdin', '-f', 'lavfi',
                            '-i', 'color=s=96x64:r=4:d=0.5', '-an', '-c:v', 'libx264', str(sample)],
                           check=True, timeout=8, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            item = self.save(sample.read_bytes(), '测试', i)
            self.assertEqual(item['name'], '测试' + ext)
            self.assertEqual((self.folder / item['name']).read_bytes(), sample.read_bytes())
