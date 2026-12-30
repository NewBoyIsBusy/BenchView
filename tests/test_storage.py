"""Installed and portable layouts, using only private temporary test files."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from bench_storage import data_home, import_portable


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.program = self.root / '旧版 程序'
        self.program.mkdir()
        self.local = self.root / '当前用户'
        self.data = self.local / 'BenchView' / 'Data'
        self.marker = self.program / 'BenchView.installed'

    def write(self, relative, content=b'test'):
        path = self.program / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(content)
        return path

    def test_only_installer_marker_selects_local_data(self):
        self.assertEqual(data_home(self.program, self.local), self.program)
        self.marker.mkdir()
        self.assertEqual(data_home(self.program, self.local), self.program)
        self.marker.rmdir()
        self.marker.write_bytes(b'wrong')
        self.assertEqual(data_home(self.program, self.local), self.program)
        self.assertFalse(self.local.exists())
        self.marker.write_text(' BenchView.UserInstall.v1\n', 'utf-8-sig')
        self.assertEqual(data_home(self.program, self.local), self.data)
        self.assertTrue(self.data.is_dir())
        with patch.dict(os.environ, LOCALAPPDATA=str(self.local)):
            self.assertEqual(data_home(self.program), self.data)
        self.assertEqual(list(self.program.iterdir()), [self.marker])

    def test_import_known_files_only_preserving_originals_and_timestamps(self):
        record = 'records/measurements_20261229_093011_000001_2'
        files = ['devices.json', 'display.json', 'screenshot-folder.json',
                 '设置/' + 'a'*32 + '.json', '设置/已删除/' + 'b'*32 + '.json',
                 record + '.csv', record + '/00001234_093011_001.png',
                 '截图/电源 3.3V.PNG', '照片/图片.HEIC', '录像/回放.mp4', '手机录像/手机.MOV']
        for name in files:
            self.write(name, name.encode())
        for name in ('BenchView.exe', 'setup.log', 'devices.tmp', '密钥.key', 'Camera/server.pem',
                     '设置/无关.json', 'records/其他.csv', record + '/其他.png', '照片/测试.exe',
                     '手机录像/.phone-x.part', '照片/内层/无关.jpg', '截图/未完成.png.tmp'):
            self.write(name)
        (self.data / '设置' / '已删除').mkdir(parents=True)
        self.assertEqual(import_portable(self.program, self.data), len(files))
        self.assertEqual({p.relative_to(self.data).as_posix() for p in self.data.rglob('*') if p.is_file()},
                         set(files))
        for name in files:
            src, dst = self.program / name, self.data / name
            self.assertEqual(dst.read_bytes(), src.read_bytes())
            self.assertEqual(dst.stat().st_mtime_ns, src.stat().st_mtime_ns)
            self.assertFalse(dst.samefile(src))
        self.write('devices.json', b'changed')
        with self.assertRaisesRegex(ValueError, '已有数据'):
            import_portable(self.program, self.data)
        self.assertEqual((self.data / 'devices.json').read_bytes(), b'devices.json')

    def test_disk_error_partial_copy_can_retry(self):
        self.write('devices.json')
        self.write('display.json')
        self.data.mkdir(parents=True)
        copy = shutil.copyfileobj
        def interrupted(src, dst, **kw):
            if Path(src.name).name == 'display.json':
                raise OSError('disk full')
            copy(src, dst, **kw)

        with patch('bench_storage.shutil.copyfileobj', side_effect=interrupted):
            with self.assertRaisesRegex(ValueError, '重试'):
                import_portable(self.program, self.data)
        self.assertEqual(list(self.data.iterdir()), [])
        self.assertEqual(list(self.data.parent.iterdir()), [self.data])
        self.assertEqual(import_portable(self.program, self.data), 2)

    def test_another_writer_during_copy_prevents_publication(self):
        self.write('display.json')
        copy = shutil.copyfileobj
        def concurrent(src, dst, **kw):
            self.data.mkdir()
            (self.data / 'display.json').write_bytes(b'existing')
            copy(src, dst, **kw)

        with patch('bench_storage.shutil.copyfileobj', side_effect=concurrent):
            with self.assertRaisesRegex(ValueError, '已有数据'):
                import_portable(self.program, self.data)
        self.assertEqual((self.data / 'display.json').read_bytes(), b'existing')

    def test_refuse_empty_source_and_same_or_nested_paths(self):
        with self.assertRaisesRegex(ValueError, '没有找到'):
            import_portable(self.program, self.data)
        self.write('devices.json')
        for dest in (self.program.resolve(), self.program.resolve() / 'child', self.root.resolve()):
            with self.assertRaisesRegex(ValueError, '互相包含'):
                import_portable(self.program, dest)
        self.assertFalse((self.program / 'child').exists())

    def test_exclude_linked_files(self):
        self.write('devices.json')
        target = self.root / 'separate'
        target.write_bytes(b'test')
        (self.program / 'display.json').hardlink_to(target)
        self.assertEqual(import_portable(self.program, self.data), 1)
        self.assertFalse((self.data / 'display.json').exists())

    def test_unc_source_refused_before_inspecting_files(self):
        with patch.object(Path, 'lstat', side_effect=AssertionError('remote lookup')):
            with self.assertRaisesRegex(ValueError, '本机'):
                import_portable(Path(r'\\server\share\folder'), self.data)
