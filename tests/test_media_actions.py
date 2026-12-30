"""Desktop media actions over loopback, with disposable files and no instruments."""

import socket
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bench
from bench_storage import data_home

if __package__:
    from . import test_bench, test_phone_video
else:
    import test_bench
    import test_phone_video


MEDIA = {
    'photos': ('.png', test_bench.PNG),
    'phone-videos': ('.mov', test_phone_video.movie(b'qt  ')),
    'videos': ('.mp4', test_phone_video.movie()),
}


class MediaActionTests(unittest.TestCase):
    request = test_bench.BenchHTTPTests.request

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(bench.DEFAULTS, scope='', dmm=''))
        self.enterContext(patch('phone_camera.lan_addresses', return_value={}))
        server = self.enterContext(bench.LocalServer(('127.0.0.1', 0), bench.Handler))
        self.addr = server.server_address
        self.origin = f'http://127.0.0.1:{server.server_port}'
        connect = socket.create_connection

        def loopback_only(address, *args, **kwargs):
            if address != self.addr:
                raise AssertionError('Only the temporary test server is allowed')
            return connect(address, *args, **kwargs)

        self.enterContext(patch('socket.create_connection', loopback_only))
        self.server = server
        server.app = bench.Bench(self.home, auto=False)
        self.addCleanup(lambda: server.app.close())
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

    def set_folder(self, kind, path, code=200):
        reply = self.request(f'/api/{kind}/folder', dict(action='save', folder=str(path)), code)
        if code == 200:
            self.assertEqual(reply['folder'], str(path))

    def create_files(self, kind):
        folder = self.home / ('本次测试 ' + kind)
        folder.mkdir()
        self.set_folder(kind, folder)
        ext, data = MEDIA[kind]
        for name in ('A', 'B'):
            (folder / (name + ext)).write_bytes(data)
        return folder

    def items(self, kind):
        if kind == 'videos':
            rows = self.request('/api/videos')
            return [dict(name=row['name'], id=row['identity']) for row in rows]
        rows = self.request('/api/camera')['photos' if kind == 'photos' else 'videos']
        return [dict(name=row['name'], id=row['id']) for row in rows]

    def edit(self, action, kind, items, code=200, **extra):
        return self.request('/api/media/' + action, dict(kind=kind, items=items, **extra), code)

    def test_folders_survive_restart_independently(self):
        defaults = {kind: self.request(f'/api/{kind}/folder') for kind in (*MEDIA, 'screenshots')}
        targets = {kind: self.create_files(kind) for kind in MEDIA}
        for kind in MEDIA:
            self.set_folder(kind, self.home / '不存在', 400)
        self.server.app.close()
        self.server.app = bench.Bench(self.home, auto=False)
        for kind, path in targets.items():
            with self.subTest(kind=kind):
                info = self.request(f'/api/{kind}/folder')
                self.assertEqual(info['folder'], str(path))
                self.assertEqual(info['default'], defaults[kind]['default'])
                self.assertEqual(len(self.items(kind)), 2)
                self.set_folder(kind, info['default'])
                self.assertEqual(self.items(kind), [])
                self.assertEqual(len(list(path.iterdir())), 2)
        self.assertEqual(self.request('/api/screenshots/folder'), defaults['screenshots'])

    def test_installed_paths_and_live_data_change(self):
        self.server.app.close()
        program = self.home.resolve() / 'BenchView'
        program.mkdir()
        (program / 'BenchView.installed').write_text('BenchView.UserInstall.v1')
        path = data_home(program, self.home / 'old')
        app = self.server.app = bench.Bench(path, auto=False, media_home=program)
        self.assertEqual(path, program / '数据')
        for key, name in dict(bench.MEDIA_FOLDERS, screenshots='截图').items():
            self.assertEqual(self.request(f'/api/{key}/folder')['default'], str(program / name))
        self.assertEqual(app.camera.library.folder, program / '照片')
        self.assertEqual(app.camera.videos.folder, program / '手机录像')
        self.assertEqual(app.video.folder, program / '录像')
        self.assertEqual(app.screenshot_folder(), program / '截图')
        destination = self.home.resolve() / '试验台 2'
        destination.mkdir()
        custom = self.create_files('photos')
        self.request('/api/display/theme', dict(theme='hybrid'))
        with patch.object(app, 'active_video', return_value='a.mp4'):
            self.set_folder('data', destination, 400)
        app.rec.start(1)
        self.set_folder('data', destination, 400)
        app.rec.stop()
        self.assertEqual(self.request('/api/data/folder')['folder'], str(path))
        self.set_folder('data', destination)
        self.assertEqual(app.rec.folder, destination / 'records')
        self.assertEqual(app.presets.folder, destination / '设置')
        self.assertTrue(list(app.rec.folder.glob('*.csv')))
        self.assertEqual(app.camera.library.folder, custom)
        self.assertEqual(data_home(program), destination)
        with patch('bench.os.startfile', create=True) as launch:
            self.request('/api/media/open', {'folder':'ignored'})
            launch.assert_called_once_with(str(program))
            self.request('/api/data/open', {})
            launch.assert_called_with(str(destination))
        self.request('/api/display/theme', dict(theme='navy'))
        self.set_folder('screenshots', str(custom))
        self.assertTrue((destination / 'screenshot-folder.json').is_file())
        self.assertFalse((path / 'screenshot-folder.json').exists())
        app.close()
        app = self.server.app = bench.Bench(data_home(program), auto=False, media_home=program)
        self.assertEqual(app.theme, 'navy')
        self.assertEqual(app.screenshot_folder(), custom)
        self.assertEqual(app.camera.library.folder, custom)
        self.set_folder('data', self.request('/api/data/folder')['default'])
        self.assertEqual(data_home(program), path)
        self.assertEqual(app.rec.folder, path / 'records')
        self.assertEqual(app.screenshot_folder(), custom)
        self.assertEqual(app.theme, 'navy')

    def test_rename_confirm_batch_delete_and_undo(self):
        for kind, (ext, data) in MEDIA.items():
            with self.subTest(kind=kind):
                folder = self.create_files(kind)
                original = self.items(kind)
                prior = original[0]
                renamed = '记录 1' + ext
                result = self.edit('rename', kind, [prior], name='记录 1')
                self.assertEqual(result['items'][0]['name'], renamed)
                self.assertFalse((folder / prior['name']).exists())
                self.assertEqual((folder / renamed).read_bytes(), data)
                current = self.items(kind)
                self.assertIn(renamed, [item['name'] for item in current])
                self.assertNotIn(prior['id'], [item['id'] for item in current])
                for options in ({}, {'confirmed': False}, {'confirmed': 1}):
                    response = self.edit('trash', kind, current, 400, **options)
                    self.assertIn('确认', response['error'])
                self.assertCountEqual(self.items(kind), current)
                deleted = self.edit('trash', kind, current, confirmed=True)
                self.assertEqual(deleted['errors'], [])
                self.assertEqual(self.items(kind), [])
                undo = deleted['items']
                self.assertEqual(len({row['id'] for row in undo}), 2)
                for row in undo:
                    self.assertRegex(row['id'], r'^[a-f0-9]{32}$')
                    self.assertEqual((folder / '已删除' / row['id'] / row['name']).read_bytes(), data)
                restored = self.edit('restore', kind, undo)
                self.assertEqual(restored['errors'], [])
                self.assertCountEqual([row['name'] for row in self.items(kind)], [row['name'] for row in current])
                for row in current:
                    self.assertEqual((folder / row['name']).read_bytes(), data)
                self.edit('restore', kind, undo, 400)

    def test_invalid_requests_and_partial_failures_never_overwrite_files(self):
        self.edit('trash', 'other', [{'id': 'a' * 32}], 400, confirmed=True)
        for kind, (_, data) in MEDIA.items():
            with self.subTest(kind=kind):
                folder = self.create_files(kind)
                first, second = self.items(kind)
                self.edit('rename', kind, [first, second], 400, name='两个文件')
                self.edit('rename', kind, [first], 400, name='../越界')
                self.edit('rename', kind, [first], 400, name=Path(second['name']).stem)
                self.edit('trash', kind, [first, first], 400, confirmed=True)
                self.assertEqual((folder / second['name']).read_bytes(), data)
                stale = folder / first['name']
                stale.write_bytes(b'replacement')
                result = self.edit('trash', kind, [first, second], confirmed=True)
                self.assertEqual([row['name'] for row in result['errors']], [first['name']])
                self.assertEqual([row['name'] for row in result['items']], [second['name']])
                self.assertEqual(stale.read_bytes(), b'replacement')
                target = folder / second['name']
                target.write_bytes(b'new file')
                self.edit('restore', kind, result['items'], 400)
                self.assertEqual(target.read_bytes(), b'new file')
                target.unlink()
                self.edit('restore', kind, result['items'])
                self.assertEqual(target.read_bytes(), data)

    def test_active_video_is_protected_in_both_lists_and_busy_folders_cannot_change(self):
        folder = self.create_files('videos')
        self.set_folder('phone-videos', folder)
        with patch.object(self.server.app, 'active_video', return_value='A.mp4'):
            self.set_folder('videos', self.home, 400)
            for kind in ('videos', 'phone-videos'):
                active = next(item for item in self.items(kind) if item['name'] == 'A.mp4')
                error = self.edit('rename', kind, [active], 400, name='录制中')
                self.assertIn('正在录制', error['error'])
                error = self.edit('trash', kind, [active], 400, confirmed=True)
                self.assertIn('正在录制', error['error'])
            self.assertEqual((folder / 'A.mp4').read_bytes(), MEDIA['videos'][1])
        session = SimpleNamespace(upload=threading.Lock())
        with patch.object(self.server.app.camera, 'session', session), session.upload:
            for kind in ('photos', 'phone-videos'):
                self.set_folder(kind, self.home, 400)
