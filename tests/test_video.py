"""Local-only MP4 checks using generated PNGs, no instruments or user folders."""

import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import zlib

from video import VideoRecorder


def png():
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    head = struct.pack('>IIBBBBB', 63, 31, 8, 2, 0, 0, 0)
    pixels = (b'\0' + b'\x18\xab\x80' * 63) * 31
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', head)
            + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))


class VideoTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.rec = VideoRecorder(home / '录像')
        self.addCleanup(self.rec.stop)

    def test_bad_input_or_missing_encoder_does_not_start(self):
        for source, capture in [('unknown', png), ('scope', lambda: b'bad frame')]:
            with self.assertRaises(ValueError):
                self.rec.start('', source, capture)
        with patch('video._encoder', side_effect=ValueError('FFmpeg')):
            with self.assertRaisesRegex(ValueError, 'FFmpeg'):
                self.rec.start('', 'dmm', png)
        self.assertFalse(self.rec.status()['active'])
        self.assertFalse(self.rec.folder.exists())

    def test_no_space_does_not_create_file(self):
        with patch('video._encoder', return_value='ffmpeg'), patch('video.shutil.disk_usage') as usage:
            usage.return_value.free = 10
            with self.assertRaisesRegex(ValueError, '空间不足'):
                self.rec.start('示波器', 'scope', png)
        self.assertEqual(list(self.rec.folder.iterdir()), [])

    def probe(self, status):
        path = self.rec.folder / status['name']
        meta = subprocess.check_output([
            shutil.which('ffprobe'), '-v', 'error', '-count_frames', '-show_streams', '-of', 'json', str(path)
        ], timeout=8, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        stream, = json.loads(meta)['streams']
        self.assertEqual((stream['codec_name'], stream['pix_fmt']), ('h264', 'yuv420p'))
        self.assertEqual((stream['width'], stream['height']), (64, 32))
        self.assertEqual(int(stream['nb_read_frames']), status['frames'])
        self.assertAlmostEqual(float(stream['duration']), status['frames'] / 4, places=2)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg')
    def test_real_mp4_playable_no_overwrite_and_restart(self):
        self.rec.folder.mkdir()
        original = self.rec.folder / '台架.mp4'
        original.write_bytes(b'existing')
        start = self.rec.start('台架.mp4', 'both', png)
        self.assertEqual(start['name'], '台架 (2).mp4')
        self.assertTrue(start['active'])
        with self.assertRaises(ValueError):
            self.rec.start('second', 'scope', png)
        time.sleep(.82)
        status = self.rec.stop()
        self.assertFalse(status['active'])
        self.assertFalse(status['error'], status)
        self.assertGreaterEqual(status['frames'], 3)
        self.assertEqual(original.read_bytes(), b'existing')
        self.probe(status)
        self.rec.start('', 'dmm', png)
        status = self.rec.stop()
        self.assertTrue(status['name'].startswith('DMM6500_'))
        self.probe(status)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg')
    def test_lost_source_finalizes_already_encoded_frames(self):
        def capture():
            if self.rec.status()['frames'] >= 2:
                raise ValueError('无新画面')
            return png()
        self.rec.start('', 'scope', capture)
        end = time.monotonic() + 7
        while self.rec.status()['active'] and time.monotonic() < end:
            time.sleep(.04)
        status = self.rec.status()
        self.assertFalse(status['active'])
        self.assertEqual(status['error'], '无新画面')
        self.probe(status)
