"""Installed and portable layouts, using only private temporary test files."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from bench_storage import data_home, import_portable, is_installed, prepare_media, switch_data_home


RECORD = 'records/measurements_20261229_093011_000001_2'
WORKSPACE = ('devices.json', 'display.json', 'screenshot-folder.json', 'photos-folder.json',
             'videos-folder.json', 'phone-videos-folder.json', '设置/' + 'a'*32 + '.json',
             '设置/已删除/' + 'b'*32 + '.json', RECORD + '.csv', RECORD + '/00001234_093011_001.png')
MEDIA = ('截图/电源 3.3V.PNG', '照片/图片.HEIC', '录像/回放.mp4', '手机录像/手机.MOV')


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.program = self.root / '旧版 程序'
        self.program.mkdir()
        self.local = self.root / '当前用户'
        self.data = self.local / 'BenchView' / 'Data'
        self.default = self.program / '数据'
        self.marker = self.program / 'BenchView.installed'
        self.pointer = self.program / 'BenchView.data.json'
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.local)))

    def write(self, relative, content=b'test', *, root=None):
        path = (root or self.program) / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(content)
        return path

    def install(self):
        self.marker.write_text(' BenchView.UserInstall.v1\n', 'utf-8-sig')
        self.assertTrue(is_installed(self.program))
        return data_home(self.program)

    def assert_copied(self, source, target, names):
        for name in names:
            src, dst = source / name, target / name
            self.assertEqual(dst.read_bytes(), src.read_bytes(), name)
            self.assertEqual(dst.stat().st_mtime_ns, src.stat().st_mtime_ns, name)
            self.assertFalse(dst.samefile(src), name)

    def test_only_installer_marker_selects_data_subdirectory(self):
        self.assertFalse(is_installed(self.program))
        self.assertEqual(data_home(self.program, self.local), self.program)
        self.marker.mkdir()
        self.assertFalse(is_installed(self.program))
        self.assertEqual(data_home(self.program, self.local), self.program)
        self.marker.rmdir()
        for content in (b'wrong', b'BenchView.UserInstall.v1' + b' ' * 256):
            self.marker.write_bytes(content)
            self.assertFalse(is_installed(self.program))
            self.assertEqual(data_home(self.program, self.local), self.program)
        self.assertEqual(self.install(), self.default)
        self.assertTrue(self.default.is_dir())
        self.assertEqual(data_home(self.program, self.local), self.default)
        prepare_media(self.program)
        for name in MEDIA:
            self.assertTrue((self.program / name).parent.is_dir())
            self.assertFalse((self.default / name).parent.exists())
        self.assertFalse(self.local.exists())

    def test_legacy_install_migrates_only_recognized_files_once(self):
        for name in (*WORKSPACE, *MEDIA):
            self.write(name, name.encode(), root=self.data)
        ignored = ('照片/已删除/token/旧图.jpg', '手机录像/.phone-x.part', '录像/未完成.tmp',
                   '截图/任意.txt', 'records/其他.csv', '设置/未识别.json')
        for name in ignored:
            self.write(name, root=self.data)
        self.assertEqual(self.install(), self.default)
        self.assert_copied(self.data, self.default, WORKSPACE)
        self.assert_copied(self.data, self.program, MEDIA)
        for name in (*MEDIA, *ignored):
            self.assertFalse((self.default / name).exists())
        for name in (*WORKSPACE, *ignored):
            self.assertFalse((self.program / name).exists())
        (self.program / MEDIA[0]).unlink()
        (self.default / WORKSPACE[0]).unlink()
        self.assertEqual(data_home(self.program), self.default)
        self.assertFalse((self.program / MEDIA[0]).exists())
        self.assertFalse((self.default / WORKSPACE[0]).exists())
        for name in (*WORKSPACE, *MEDIA, *ignored):
            self.assertTrue((self.data / name).is_file())

    def test_legacy_media_only_does_not_reappear_after_deletion(self):
        source = self.write('照片/首张.jpg', root=self.data)
        self.install()
        destination = self.program / '照片/首张.jpg'
        self.assertEqual(destination.read_bytes(), source.read_bytes())
        destination.unlink()
        self.assertEqual(data_home(self.program), self.default)
        self.assertFalse(destination.exists())
        self.assertTrue(source.is_file())

    def test_existing_installation_does_not_merge_legacy_data(self):
        current = self.write('devices.json', b'current', root=self.default)
        self.write('devices.json', b'legacy', root=self.data)
        self.write(MEDIA[0], root=self.data)
        self.assertEqual(self.install(), self.default)
        self.assertEqual(current.read_bytes(), b'current')
        self.assertFalse((self.program / MEDIA[0]).exists())

    def test_portable_import_splits_roots_and_preserves_conflicting_media(self):
        source = self.root / '便携版'
        for name in (*WORKSPACE, *MEDIA):
            self.write(name, name.encode(), root=source)
        self.install()
        same = self.write(MEDIA[0], MEDIA[0].encode())
        existing = self.write('录像/回放.mp4', b'newer clip')
        count = import_portable(source, self.default, media_home=self.program)
        self.assertEqual(count, len(WORKSPACE) + len(MEDIA))
        self.assert_copied(source, self.default, WORKSPACE)
        self.assert_copied(source, self.program, (MEDIA[1], MEDIA[3]))
        self.assertEqual(list(same.parent.iterdir()), [same])
        self.assertEqual(existing.read_bytes(), b'newer clip')
        self.assertEqual((existing.parent / '回放 (2).mp4').read_bytes(), (source / MEDIA[2]).read_bytes())
        self.assertFalse(any((self.default / name).exists() for name in MEDIA))
        with self.assertRaisesRegex(ValueError, '已有数据'):
            import_portable(source, self.default, media_home=self.program)
        self.assertEqual(len(list(existing.parent.iterdir())), 2)

    def test_switch_copy_persists_and_return_backs_up_previous_preferences(self):
        source = self.install()
        target = self.root / '新工作目录'
        target.mkdir()
        for name in (*WORKSPACE, *MEDIA, '无关.txt'):
            self.write(name, name.encode(), root=source)
        self.assertTrue(switch_data_home(self.program, source, target).samefile(target))
        self.assertTrue(data_home(self.program).samefile(target))
        self.assert_copied(source, target, WORKSPACE)
        for name in (*MEDIA, '无关.txt'):
            self.assertFalse((target / name).exists())
            self.assertTrue((source / name).is_file())
        self.write('display.json', b'new theme', root=target)
        second = 'records/measurements_20261230_093011_000001.csv'
        self.write(second, b'latest', root=target)
        self.assertTrue(switch_data_home(self.program, target, self.default).samefile(self.default))
        self.assertTrue(data_home(self.program).samefile(self.default))
        self.assertIsNone(json.loads(self.pointer.read_text('utf-8'))['folder'])
        self.assert_copied(target, self.default, (*WORKSPACE, second))
        backups = list(self.default.glob('切换前备份-*/display.json'))
        self.assertEqual([p.read_bytes() for p in backups], [b'display.json'])

    def test_portable_workspace_can_return_to_program_directory(self):
        target = self.program / '单独数据'
        target.mkdir()
        config = self.write('devices.json')
        photo = self.write(MEDIA[1])
        switch_data_home(self.program, self.program, target)
        self.assertTrue(data_home(self.program).samefile(target))
        self.assertEqual((target / config.name).read_bytes(), config.read_bytes())
        self.assertFalse((target / MEDIA[1]).exists())
        switch_data_home(self.program, target, self.program)
        self.assertEqual(data_home(self.program), self.program)
        self.assertTrue(photo.is_file())
        self.assertFalse(self.default.exists())

    def test_switch_protects_unmanaged_data_and_conflicting_records_or_presets(self):
        source = self.install()
        target = self.root / '既有工作区'
        unmanaged = self.write('devices.json', b'unrelated', root=target)
        with self.assertRaises(ValueError):
            switch_data_home(self.program, source, target)
        self.assertEqual(unmanaged.read_bytes(), b'unrelated')
        self.assertEqual(data_home(self.program), source)
        unmanaged.unlink()
        self.write('display.json', b'original', root=source)
        conflicts = (RECORD + '.csv', '设置/' + 'a'*32 + '.json')
        for name in conflicts:
            self.write(name, b'original', root=source)
        switch_data_home(self.program, source, target)
        self.write('display.json', b'changed', root=target)
        for name in conflicts:
            with self.subTest(file=name):
                changed = self.write(name, b'changed', root=target)
                with self.assertRaisesRegex(ValueError, '同名'):
                    switch_data_home(self.program, target, source)
                self.assertTrue(data_home(self.program).samefile(target))
                self.assertEqual((source / name).read_bytes(), b'original')
                self.assertEqual((source / 'display.json').read_bytes(), b'original')
                self.assertEqual(changed.read_bytes(), b'changed')
                changed.write_bytes(b'original')

    def test_switch_copy_failure_keeps_previous_location_and_allows_retry(self):
        source = self.install()
        target = self.root / '另一个数据目录'
        target.mkdir()
        self.write('devices.json', root=source)
        self.write('display.json', root=source)
        copy = shutil.copyfileobj

        def interrupted(src, dst, **kwargs):
            if Path(src.name).name == 'display.json':
                raise OSError('disk full')
            return copy(src, dst, **kwargs)

        with patch('bench_storage.shutil.copyfileobj', side_effect=interrupted):
            with self.assertRaises((OSError, ValueError)):
                switch_data_home(self.program, source, target)
        self.assertEqual(data_home(self.program), source)
        self.assertEqual(list(target.iterdir()), [])
        switch_data_home(self.program, source, target)
        self.assertTrue(data_home(self.program).samefile(target))
        self.assert_copied(source, target, ('devices.json', 'display.json'))

    def test_invalid_pointer_or_unsafe_target_cannot_silently_change_workspace(self):
        source = self.install()
        for path in (self.program, self.root, source / 'records', source / '设置',
                     self.program / '照片', self.program / '录像/子目录'):
            path.mkdir(exist_ok=True, parents=True)
            with self.subTest(path=path), self.assertRaises(ValueError):
                switch_data_home(self.program, source, path)
        self.assertEqual(data_home(self.program), source)
        for content in ('not JSON', '{"folder": "relative"}',
                        json.dumps({'folder': str(self.root / '未连接磁盘')})):
            self.pointer.write_text(content, 'utf-8')
            with self.assertRaisesRegex(ValueError, '数据目录不可用'):
                data_home(self.program)

    def test_import_known_files_only_preserving_originals_and_timestamps(self):
        files = (*WORKSPACE, *MEDIA)
        for name in files:
            self.write(name, name.encode())
        for name in ('BenchView.exe', 'setup.log', 'devices.tmp', '密钥.key', 'Camera/server.pem',
                     '设置/无关.json', 'records/其他.csv', RECORD + '/其他.png', '照片/测试.exe',
                     '手机录像/.phone-x.part', '照片/内层/无关.jpg', '截图/未完成.png.tmp'):
            self.write(name)
        (self.data / '设置' / '已删除').mkdir(parents=True)
        self.assertEqual(import_portable(self.program, self.data), len(files))
        self.assertEqual({p.relative_to(self.data).as_posix() for p in self.data.rglob('*') if p.is_file()},
                         set(files))
        self.assert_copied(self.program, self.data, files)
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
