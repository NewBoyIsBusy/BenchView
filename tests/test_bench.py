"""Exercise the HTTP service on loopback with simulated instruments only."""

import base64
import csv
import http.client
import io
import json
import socket
import tempfile
import threading
import time
import unittest
from copy import deepcopy
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import bench


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8A"
    "AQUBAScY42YAAAAASUVORK5CYII="
)


class FakeInstrument:
    def __init__(self, **state):
        self.state = state
        self.commands = []
        self.fail_next = False
        self.connections = 0

    def connect(self, host):
        self.connections += 1
        return self

    def poll(self):
        return self.state.copy()

    def control(self, action, value):
        self.commands.append((action, value))
        if self.fail_next:
            self.fail_next = False
            raise TimeoutError()
        if action not in self.state:
            raise ValueError("无效操作")
        self.state[action] = value

    def close(self):
        pass

    def profile(self):
        fields = ('model', 'timebase', 'channels', 'function', 'auto', 'range')
        return deepcopy({key: self.state[key] for key in fields if key in self.state})

    def validate_profile(self, saved):
        if self.state.get('invalid'):
            raise ValueError('端子不匹配')

    def apply_profile(self, saved):
        self.commands.append(('apply',saved))
        self.state.update(saved)


def decode_csv(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


class BenchHTTPTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(bench.DEFAULTS, scope='192.168.10.10', dmm='192.168.10.11'))
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        native_connect = socket.create_connection

        def loopback_only(address, *args, **kwargs):
            if address[0] != "127.0.0.1":
                raise AssertionError("Tests must not connect to an instrument")
            return native_connect(address, *args, **kwargs)

        self.enterContext(patch("socket.create_connection", loopback_only))
        self.enterContext(patch("bench.screen_image", return_value=PNG))
        self.scope = FakeInstrument(model="ZDS3024 Plus", run="Run", timebase=.1, channels=[
            dict(id=2, enabled=True, unit="V", scale=10, min=-1.2, max=2.0, vpp=3.2),
        ])
        self.dmm = FakeInstrument(model="DMM6500", function="VOLT:DC", auto=True,
                                  unit="V", value=1.25, fresh=True, sample_id="001")
        self.probe = self.enterContext(patch('bench.probe_meter',return_value=dict(
            model='DMM6500', firmware='1.7',status='仅识别设备')))
        self.app = bench.Bench(home, (self.scope.connect, self.dmm.connect), auto=False)
        self.addCleanup(self.app.close)
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), bench.Handler))
        server.app = self.app
        self.addr = server.server_address
        self.origin = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        self.wait_for(lambda: self.app.frame[0] and self.app.basic()["dmm"]["online"])

        self.remote(True)

    def remote(self, enabled, code=200):
        return self.request('/api/dmm/remote', dict(enabled=enabled,
                            host=self.app.devices['dmm'].host),code)

    def wait_for(self, condition, timeout=4):
        end = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > end:
                self.fail(f"Timed out waiting for Bench. State: {self.app.state()!r}")
            time.sleep(.02)

    def request(self, url, payload=None, code=200, headers=None):
        conn = http.client.HTTPConnection(*self.addr, timeout=4)
        h = {}
        body = None
        if payload is not None:
            h = {"Content-Type": "application/json", "Origin": self.origin, "X-BenchView": "1"}
            body = json.dumps(payload).encode()
        h.update(headers or {})
        try:
            conn.request("POST" if body else "GET", url, body, h)
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(response.status, code, data[:200])
            self.assertEqual(int(response.getheader("Content-Length")), len(data))
            if response.getheader("Content-Type").startswith("application/json"):
                return json.loads(data)
            return data
        finally:
            conn.close()

    def control(self, key, action, value, code=200):
        return self.request("/api/control", dict(device=key, action=action, value=value,
                                                host=self.app.devices[key].host), code)

    def test_optional_background_update_setting_is_independent_and_local(self):
        self.assertTrue(self.request('/api/state')['auto_update'])
        path = '/api/update/preference'
        with patch('bench.check_update') as network:
            self.request(path, dict(enabled='false'), 400)
            self.assertFalse(self.request(path, dict(enabled=False))['auto_update'])
            self.request('/api/display/theme', dict(theme='hybrid'))
            self.request('/api/display/wide', dict(device='scope', enabled=True))
            other = bench.Bench(self.app.home, (self.scope.connect, self.dmm.connect), auto=False)
            self.addCleanup(other.close)
            self.assertFalse(other.state()['auto_update'])
            self.assertEqual(other.theme, 'hybrid')
            self.assertTrue(other.wide['scope'])
            self.assertTrue(self.request(path, dict(enabled=True))['auto_update'])
            network.assert_not_called()
        self.assertFalse(self.scope.commands or self.dmm.commands)

    def test_theme_and_wide_settings_survive_each_other(self):
        route = '/api/display/theme'
        self.assertEqual(self.request('/api/state')['theme'], 'light')
        for theme in bench.THEMES:
            self.assertEqual(self.request(route, dict(theme=theme))['theme'], theme)
            self.assertIn(f'data-theme="{theme}"'.encode(), self.request('/'))
        self.request('/api/display/wide', dict(device='dmm', enabled=True))
        self.request(route, dict(theme='unknown'), 400)
        other = bench.Bench(self.app.home, (self.scope.connect, self.dmm.connect), auto=False)
        self.addCleanup(other.close)
        self.assertEqual(other.theme, 'contrast')
        self.assertEqual(other.wide, dict(scope=False, dmm=True))
        self.assertFalse(self.scope.commands or self.dmm.commands)

    def test_open_data_is_fixed_to_this_bench(self):
        with patch('bench.os.startfile', create=True) as launch:
            self.request('/api/data/open', {'folder': 'unexpected'})
            launch.assert_called_once_with(str(self.app.home))

    def test_wide_view_remembers_each_instrument_without_controlling_it(self):
        route = '/api/display/wide'
        self.assertEqual(self.request('/api/state')['wide'], dict(scope=False, dmm=False))
        self.request(route, dict(device='scope', enabled=True))
        self.request(route, dict(device='dmm', enabled=True))
        self.request(route, dict(device='scope', enabled=False))
        self.request(route, dict(device='dmm', enabled=0), 400)
        self.request(route, dict(device='camera', enabled=True), 400)
        self.assertEqual(self.request('/api/state')['wide'], dict(scope=False, dmm=True))
        other = bench.Bench(self.app.home, (self.scope.connect, self.dmm.connect), auto=False)
        self.addCleanup(other.close)
        self.assertEqual(other.state()['wide'], dict(scope=False, dmm=True))
        self.assertFalse(self.scope.commands or self.dmm.commands)

    def test_snapshot_live_frame_and_trend(self):
        self.assertEqual(self.request("/api/health"), {"app": "BenchView"})
        state = self.request("/api/state")
        self.assertEqual(state["trend"][-1][1], 1.25)
        self.assertEqual(self.request("/api/state?since=9999999999")["trend"], [])
        data = self.request("/api/snapshot")
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        row, = decode_csv(data)
        self.assertEqual((row["读数"], row["CH2_峰峰值"]), ("1.25", "3.2"))
        self.assertEqual(self.request("/api/screen?save=1"), PNG)
        self.assertFalse(self.request("/api/files"))

    def test_launch_preserves_meter_even_if_old_file_has_start_flag(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (home/'devices.json').write_text(json.dumps(dict(bench.DEFAULTS, start_voltage=True, auto_dmm=False)))
        dev = FakeInstrument(function='RES',continuous=False)
        app = bench.Bench(home, (self.scope.connect,dev.connect))
        self.addCleanup(app.close)
        self.wait_for(lambda: app.state()['dmm']['online'])
        self.assertFalse(app.state()['dmm']['remote'])
        self.assertNotIn('function',app.state()['dmm'])
        self.assertEqual(dev.connections,0)
        self.assertEqual(dev.commands,[])
        self.assertEqual(dev.state,dict(function='RES', continuous=False))
        self.assertFalse(app.state()['record']['active'])
        self.assertFalse(app.state()['trend'])

    def startup(self, meter, **settings):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        hosts = dict(bench.DEFAULTS, scope='')
        hosts.update(settings)
        (home/'devices.json').write_text(json.dumps(hosts))
        app = bench.Bench(home, (self.scope.connect, meter.connect))
        self.addCleanup(app.close)
        return app

    def test_startup_measures_in_current_mode_and_honors_pause_and_disconnect(self):
        meter = FakeInstrument(function='RES', auto=False, range=1000., continuous=False,
                               trigger='trigger.STATE_IDLE', terminals='rear')
        app = self.startup(meter)
        self.wait_for(lambda: app.state()['dmm'].get('continuous'))
        self.assertTrue(app.state()['auto_dmm'])
        self.assertTrue(app.state()['dmm']['remote'])
        self.assertEqual(meter.commands, [('continuous', True)])
        self.assertEqual((meter.state['function'], meter.state['auto'], meter.state['range']),
                         ('RES', False, 1000.))
        app.post('/api/devices', dict(scope='', dmm=bench.DEFAULTS['dmm'], auto_dmm=False))
        self.assertFalse(json.loads(app.settings.read_text())['auto_dmm'])
        self.assertTrue(app.state()['dmm']['continuous'])
        self.assertFalse(app.state()['scope']['online'])
        dev = app.devices['dmm']
        dev.control('continuous', False)
        paused = dev.current()['updated']
        self.wait_for(lambda: dev.current()['updated'] > paused)
        self.assertFalse(dev.current()['continuous'])
        dev.control(None, False, task='remote')
        self.wait_for(lambda: dev.current()['online'])
        self.assertFalse(dev.current()['remote'])
        self.assertEqual(meter.commands, [('continuous', True), ('continuous', False)])

    def test_startup_does_not_take_over_active_trigger(self):
        meter = FakeInstrument(function='VOLT:DC', continuous=False, trigger='trigger.STATE_RUNNING')
        app = self.startup(meter)
        self.wait_for(lambda: app.state()['dmm'].get('remote'))
        self.assertIn('缓存', app.state()['dmm']['measurement_notice'])
        meter.state['trigger'] = 'trigger.STATE_IDLE'
        self.wait_for(lambda: app.state()['dmm']['trigger'] == 'trigger.STATE_IDLE')
        self.assertEqual(meter.commands, [])

    def test_failed_auto_measurement_is_not_retried(self):
        meter = FakeInstrument(function='VOLT:AC', continuous=False, trigger='trigger.STATE_EMPTY')
        meter.fail_next = True
        app = self.startup(meter)
        self.wait_for(lambda: app.state()['dmm']['online'], timeout=5)
        self.assertFalse(app.state()['dmm']['remote'])
        self.assertIn('远控', app.state()['dmm']['measurement_notice'])
        self.assertEqual(meter.commands, [('continuous', True)])
        app.devices['dmm'].control(None, True, task='remote')
        self.assertTrue(app.state()['dmm']['remote'])
        self.assertFalse(app.state()['dmm']['continuous'])

    def test_empty_meter_address_skips_all_connections(self):
        meter = FakeInstrument()
        app = self.startup(meter, dmm='')
        app.devices['dmm'].thread.join(1)
        self.assertEqual(meter.connections, 0)
        self.assertFalse(app.state()['dmm']['online'])
        self.request('/api/devices',dict(bench.DEFAULTS, dmm='', auto_dmm='yes'),400)
        self.request('/api/devices',dict(bench.DEFAULTS, dmm='', auto_dmm=True))
        self.assertEqual(self.app.state()['dmm']['host'],'')

    def test_readonly_meter_blocks_commands_presets_and_linked_recording(self):
        ui = dict(period=60, frames=False, interval=1)
        saved = self.request('/api/presets/save',dict(name='双机',devices=['dmm','scope'],ui=ui))
        self.remote(False)
        self.wait_for(lambda: self.app.state()['dmm']['online'])
        self.assertFalse(self.app.state()['dmm']['remote'])
        self.control('dmm','function','RES',400)
        self.control('dmm','single',None,400)
        self.request('/api/presets/save',dict(name='台架',devices=['dmm'],ui=ui),400)
        self.request('/api/presets/apply',dict(id=saved['id'],ui=ui),400)
        self.request('/api/presets/apply',dict(id=saved['id'],ui=ui,devices=['scope']))
        self.request('/api/record/start',dict(interval=1,start_dmm=True,host=bench.DEFAULTS['dmm']),400)
        self.request('/api/dmm/remote',dict(enabled=True,host='192.168.2.139'),400)
        self.remote('yes',400)
        self.assertEqual(self.dmm.connections,1)
        self.assertFalse(self.dmm.commands)
        self.assertTrue(self.remote(True)['dmm']['remote'])
        self.assertEqual(self.dmm.connections,2)
        self.assertFalse(self.dmm.commands)

    def test_ip_change_releases_remote_and_only_replaces_changed_device(self):
        self.request('/api/devices',dict(bench.DEFAULTS,scope='192.168.2.240'))
        self.assertEqual(self.dmm.connections,1)
        self.assertTrue(self.app.state()['dmm']['remote'])
        self.request('/api/devices',dict(bench.DEFAULTS,scope='192.168.2.240',dmm='192.168.2.139'))
        self.wait_for(lambda:self.app.state()['dmm']['online'])
        self.assertEqual(self.dmm.connections,1)
        self.assertEqual(self.scope.connections,2)
        self.assertFalse(self.app.state()['dmm']['remote'])
        self.assertFalse(self.dmm.commands)

    def test_record_and_export_active_csv_and_zip(self):
        start = self.request("/api/record/start", dict(interval=.5, frames=True))
        name = start["record"]["name"]
        self.wait_for(lambda: self.app.rec.status()['rows'] >= 2)
        folder = self.app.rec.path_for(name).with_suffix('')
        self.assertFalse(folder.exists())  # Even legacy clients no longer generate automatic PNGs.
        folder.mkdir()
        (folder / '00000001_123456_123.png').write_bytes(PNG)  # Existing legacy archive
        self.request("/api/devices", bench.DEFAULTS, 400)
        data = self.request("/api/csv?name=" + name)
        self.assertGreaterEqual(len(decode_csv(data)), 2)
        end = self.request("/api/record/stop", {})
        self.assertFalse(end["record"]["active"])
        item, = self.request("/api/files")
        self.assertTrue(item["frames"])
        self.assertEqual(item["name"], name)
        csv_bytes = self.request("/api/csv?name=" + name)
        self.assertTrue(csv_bytes.startswith(data))
        self.assertEqual(len(decode_csv(csv_bytes)), end["record"]["rows"])
        archive = self.request("/api/zip?name=" + name)
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            self.assertEqual(z.read(name), csv_bytes)
            frames = [item for item in z.namelist() if item.startswith("screens/")]
            self.assertEqual(len(frames), 1)
            for filename in frames:
                self.assertEqual(z.read(filename), PNG)
        self.request("/api/csv?name=../devices.json", code=404)

    def test_scope_png_saved_directly_to_pc(self):
        state = self.request("/api/state")
        body = {"device": "scope", "frame": state["screen"]}
        first = self.request("/api/screenshot", body)
        second = self.request("/api/screenshot", body)
        self.assertNotEqual(first["name"], second["name"])
        self.assertTrue(first["name"].startswith("ZDS3024Plus_"))
        for entry in (first, second):
            p = self.app.home / "截图" / entry["name"]
            self.assertEqual(p.read_bytes(), PNG)
        self.request("/api/screenshot", {"device": "scope", "frame": -1}, 400)
        self.request("/api/screenshot", {"device": "dmm", "png": "aGVsbG8="}, 400)
        self.request("/api/screenshot", {"device": "../file"}, 400)
        self.assertEqual(len(list((self.app.home / "截图").iterdir())), 2)
        with patch('bench.os.startfile',create=True) as opened:
            self.request('/api/screenshots/open', {})
            opened.assert_called_once_with(str(self.app.home / '截图'))

    def test_meter_screenshot_works_in_identification_mode_and_freezes_preview(self):
        self.remote(False)
        self.wait_for(lambda: self.app.basic()["dmm"]["online"])
        host = self.app.devices["dmm"].host
        request = dict(device="dmm", host=host)
        connections = self.dmm.connections
        with patch.object(self.app.devices["dmm"].panel, "capture", return_value=PNG) as capture:
            self.request("/api/screenshot/prepare", dict(request, host="192.168.1.2"), 400)
            self.request("/api/screenshot/prepare", dict(request, png="aGVsbG8="), 400)
            capture.assert_not_called()
            pending = self.request("/api/screenshot/prepare", request)
            self.assertTrue(pending["name"].startswith("DMM6500_"))
            original = self.request("/api/screenshot/preview?id=" + pending["id"])
            self.assertEqual(original, PNG)
            capture.side_effect = ValueError("虚拟面板拒绝登录")
            saved = self.request("/api/screenshot", dict(id=pending["id"], name="原屏"))
            self.assertEqual((Path(saved["folder"]) / "原屏.png").read_bytes(), original)
            capture.assert_called_once_with()
            error = self.request("/api/screenshot/prepare", request, 400)
            self.assertIn("拒绝登录", error["error"])
        self.assertFalse(self.app.pending_shots)
        self.assertFalse(self.app.basic()["dmm"]["remote"])
        self.assertEqual(self.dmm.connections, connections)
        self.assertEqual(self.dmm.commands, [])

    def test_paired_screenshots_use_frozen_frames_and_one_timestamp(self):
        app = self.app
        folder = app.home/'双机原屏'
        folder.mkdir()
        app.shot_folders.remember(folder)
        now = time.time()
        with app.lock:
            app.recent_frames.append((now, b'scope-at-keypress'))
            app.meter_frames.append((now, b'meter-at-keypress'))
            app.meter_frames.append((now+.001,b'newer-meter'))
        body = dict(scope=dict(host=app.devices['scope'].host,frame=now),
                    dmm=dict(host=app.devices['dmm'].host,frame=str(now)))
        with patch.object(app.devices['dmm'].panel,'capture') as capture:
            result = self.request('/api/screenshot/pair',body)
            capture.assert_not_called()
        self.assertFalse(result['errors'])
        names = result['saved']
        self.assertEqual(names['scope'].split('_',1)[1], names['dmm'].split('_',1)[1])
        self.assertEqual((folder/names['scope']).read_bytes(),b'scope-at-keypress')
        self.assertEqual((folder/names['dmm']).read_bytes(),b'meter-at-keypress')
        self.assertFalse(app.pending_shots)

    def test_pair_never_substitutes_stale_images_and_reports_partial_result(self):
        app=self.app
        meter=app.devices['dmm']
        scope=dict(host=app.devices['scope'].host,frame=app.frame[0])
        dmm=dict(host=meter.host,frame='stale')
        with patch.object(meter.panel,'capture') as capture:
            result = self.request('/api/screenshot/pair',dict(scope=scope,dmm=dmm))
            self.assertEqual(list(result['saved']),['scope'])
            self.assertIn('过期',result['errors']['dmm'])
            both = self.request('/api/screenshot/pair',dict(scope=dict(scope,frame=None),dmm=dmm))
            self.assertFalse(both['saved'])
            self.assertEqual(set(both['errors']),{'scope','dmm'})
            capture.assert_not_called()
        def fresh():
            self.assertFalse(app.write_lock.locked())
            return PNG
        with patch.object(meter.panel,'capture',side_effect=fresh) as capture:
            only_meter = self.request('/api/screenshot/pair',dict(
                scope=dict(scope,frame=-1),dmm=dict(host=meter.host,latest=True)))
            capture.assert_called_once_with()
            self.assertEqual(list(only_meter['saved']),['dmm'])
            self.assertIn('scope',only_meter['errors'])
            with patch.object(meter,'current',return_value={'online':False}):
                offline = self.request('/api/screenshot/pair',dict(
                    scope=scope,dmm=dict(host=meter.host,latest=True)))
                self.assertEqual(list(offline['saved']),['scope'])
                self.assertIn('离线',offline['errors']['dmm'])
            capture.assert_called_once_with()

    def test_global_screenshot_folder_before_any_capture_and_reset(self):
        from screenshots import ScreenshotFolders
        endpoint = '/api/screenshots/folder'
        home = self.app.home
        default = home / '截图'
        custom = home / '测试台 2'
        custom.mkdir()
        initial = self.request(endpoint)
        self.assertEqual(initial['folder'], str(default))
        self.assertEqual(initial['default'], str(default))
        with patch('screenshots._choose_folder', return_value=str(custom)) as picker:
            proposed = self.request(endpoint, {'action': 'choose'})
            picker.assert_called_once()
        self.assertEqual(proposed['folder'], str(custom))
        self.assertEqual(self.request(endpoint), initial)
        self.assertEqual(ScreenshotFolders(home).current, default)
        self.request(endpoint, dict(action='save', folder=proposed['folder']))
        self.assertEqual(self.request(endpoint)['folder'], str(custom))
        self.assertEqual(ScreenshotFolders(home).current, custom)
        with patch('screenshots._choose_folder', return_value=''):
            cancelled = self.request(endpoint, dict(action='choose'))
        self.assertEqual(cancelled['folder'], str(custom))
        self.assertEqual(self.request(endpoint)['folder'], str(custom))
        self.assertFalse(self.app.pending_shots)
        self.assertFalse(list(custom.iterdir()))
        with patch('bench.os.startfile', create=True) as opened:
            self.request('/api/screenshots/open', {})
            opened.assert_called_once_with(str(custom))
        scope = dict(host=self.app.devices['scope'].host, frame=self.app.frame[0])
        dmm = dict(host=self.app.devices['dmm'].host, latest=True)
        with patch.object(self.app.devices['dmm'].panel, 'capture', return_value=PNG):
            pair = self.request('/api/screenshot/pair', dict(scope=scope, dmm=dmm))
        self.assertEqual(pair['folder'], str(custom))
        self.assertEqual(set(pair['saved']), {'scope', 'dmm'})
        for name in pair['saved'].values():
            self.assertEqual((custom / name).read_bytes(), PNG)
        self.request(endpoint, dict(action='save', folder=initial['default']))
        self.assertEqual(self.request(endpoint), initial)
        self.assertEqual(ScreenshotFolders(home).current, default)
        self.assertEqual(len(list(custom.glob('*.png'))), 2)

    def test_global_screenshot_folder_rejects_invalid_input_and_preserves_choice(self):
        from screenshots import ScreenshotFolders
        endpoint = '/api/screenshots/folder'
        home = self.app.home
        folder = home / '自选目录'
        folder.mkdir()
        self.request(endpoint, dict(action='save', folder=str(folder)))
        config = home / 'screenshot-folder.json'
        before = config.read_bytes()
        missing = home / '不存在的目录'
        for path in ('', '相对路径', str(missing), str(config)):
            with self.subTest(path=path):
                self.request(endpoint, dict(action='save', folder=path), 400)
                self.assertEqual(self.request(endpoint)['folder'], str(folder))
                self.assertEqual(ScreenshotFolders(home).current, folder)
                self.assertEqual(config.read_bytes(), before)
        self.assertFalse(missing.exists())

    def test_screenshot_folder_can_be_typed_at_save_and_retried(self):
        from screenshots import ScreenshotFolders
        home = self.app.home
        custom = home / '手工指定路径'
        custom.mkdir()
        shot = self.request('/api/screenshot/prepare', dict(device='scope', frame=self.app.frame[0]))
        request = dict(id=shot['id'], name='试验波形')
        self.request('/api/screenshot', dict(request, folder=str(home/'无此路径')), 400)
        self.assertEqual(ScreenshotFolders(home).current, home/'截图')
        self.assertEqual(self.request('/api/screenshot/preview?id='+shot['id']), PNG)
        saved = self.request('/api/screenshot', dict(request, folder=str(custom)))
        self.assertEqual(saved['folder'], str(custom))
        self.assertEqual((custom / '试验波形.png').read_bytes(), PNG)
        self.assertEqual(ScreenshotFolders(home).current, custom)
        self.assertEqual(self.request('/api/screenshots/folder')['folder'], str(custom))
        self.assertFalse(self.app.pending_shots)

    def test_screenshot_folder_is_picked_outside_locks_and_saved_only_with_png(self):
        from screenshots import ScreenshotFolders
        home = self.app.home
        default, custom = home/'截图', home/'实验 台'
        custom.mkdir()
        config = home/'screenshot-folder.json'

        def prepare():
            return self.request('/api/screenshot/prepare', dict(
                device='scope', frame=self.request('/api/state')['screen']))

        def pick(folder):
            self.assertFalse(self.app.write_lock.locked())
            self.assertTrue(self.app.lock.acquire(blocking=False))
            self.app.lock.release()
            return str(custom)

        def change(shot, action='choose'):
            return self.request('/api/screenshot/folder',dict(id=shot['id'],action=action))['folder']

        first = prepare()
        with patch('screenshots._choose_folder',side_effect=pick):
            self.assertEqual(change(first),str(custom))
            self.request('/api/screenshot/cancel',dict(id=first['id']))
            self.assertFalse(config.exists())
            second = prepare()
            self.assertEqual(second['folder'],str(default))
            self.assertEqual(change(second),str(custom))
        with patch('screenshots._choose_folder',return_value=''):
            self.assertEqual(change(second),str(custom))
        self.assertFalse(config.exists())
        saved = self.request('/api/screenshot', dict(id=second['id'],name='波形'))
        self.assertEqual(saved['folder'],str(custom))
        self.assertEqual((custom/'波形.png').read_bytes(),PNG)
        self.assertEqual(ScreenshotFolders(home).current,custom)
        with patch('bench.os.startfile',create=True) as opened:
            self.request('/api/screenshots/open',{})
            opened.assert_called_once_with(str(custom))
        third = prepare()
        self.assertEqual(third['folder'],str(custom))
        self.assertEqual(change(third,'reset'),str(default))
        self.request('/api/screenshot',dict(id=third['id'],name='回到默认'))
        self.assertEqual((default/'回到默认.png').read_bytes(),PNG)
        self.assertEqual(ScreenshotFolders(home).current,default)

    def test_delayed_screenshot_keeps_frame_handles_invalid_names_and_cancel(self):
        req = dict(device='scope',frame=self.request('/api/state')['screen'])
        first = self.request('/api/screenshot/prepare',req)
        second = self.request('/api/screenshot/prepare',req)
        with self.app.lock:
            self.app.recent_frames.clear()
        self.assertEqual(self.request('/api/screenshot/preview?id='+first['id']),PNG)
        self.request('/api/screenshot/cancel',dict(id=second['id']))
        self.request('/api/screenshot',second,400)
        self.request('/api/screenshot',dict(first,name='../bad'),400)
        self.assertFalse(list((self.app.home/'截图').glob('*.png')))
        result = self.request('/api/screenshot',dict(first,name='上电瞬间'))
        self.assertEqual(result['name'],'上电瞬间.png')
        self.assertEqual((self.app.home/'截图'/result['name']).read_bytes(),PNG)
        self.request('/api/screenshot',first,400)
        self.assertFalse(self.app.pending_shots)

    def test_linked_and_independent_video_lifetimes(self):
        class FakeVideo:
            active=False
            def status(self):
                return dict(active=self.active,name="example.mp4")
            def start(self,name,source,capture):
                self.active=True
                self.image=capture()
            def stop(self):
                self.active=False
        video=self.app.video=FakeVideo()
        opts=dict(source='scope',name='test')
        s=self.request('/api/record/start',dict(interval=1,video=opts))
        self.assertEqual(video.image,PNG)
        self.assertTrue(s['video']['active'] and s['video']['linked'])
        self.assertFalse(self.request('/api/record/stop',{})['video']['active'])
        self.request('/api/video/start',opts)
        self.request('/api/record/start',dict(interval=1))
        self.assertTrue(self.request('/api/record/stop',{})['video']['active'])
        self.assertFalse(self.request('/api/video/stop',{})['video']['active'])
        self.assertFalse(self.dmm.commands or self.scope.commands)

    def test_continuous_linked_to_recording(self):
        self.dmm.state['continuous'] = False
        settings = dict(interval=1, start_dmm=True, host=self.app.devices["dmm"].host,
                        mode="VOLT:DC")
        self.request("/api/record/start", dict(settings, interval=0), 400)
        self.request("/api/record/start", dict(settings, mode="RES"), 400)
        self.assertEqual(self.dmm.commands, [])
        start = self.request("/api/record/start", settings)
        self.assertTrue(start["record"]["linked_meter"])
        self.assertTrue(start["dmm"]["continuous"])
        end = self.request("/api/record/stop", {})
        self.assertFalse(end["dmm"]["continuous"])
        self.assertEqual(self.dmm.commands, [("continuous", True), ("continuous", False)])

    def test_profiles_persistent_preflight_undo_and_apply(self):
        ui = dict(period=60, frames=True, interval=.5)
        body = dict(name='纹波检测', devices=['scope', 'dmm'], ui=ui)
        entry = self.request('/api/presets/save', body)
        self.assertEqual(self.request('/api/presets'), [entry])
        self.assertEqual(bench.Presets(self.app.home/'设置').get(entry['id']),entry)
        self.assertFalse(self.scope.commands or self.dmm.commands)
        action = dict(id=entry['id'],ui=ui)
        self.scope.state['timebase']=.5
        self.dmm.state.update(invalid=True, function='RES')
        self.request('/api/presets/apply',action,400)
        self.dmm.state['invalid']=False
        self.request('/api/presets/apply',action,400)
        self.assertFalse(self.scope.commands or self.dmm.commands)
        applied=self.request('/api/presets/apply',dict(action,confirmed=True))
        self.assertEqual(applied,dict(name='纹波检测',ui=ui))
        self.assertEqual(self.scope.state['timebase'],.1)
        self.assertEqual(self.dmm.state['function'],'VOLT:DC')
        first,backup=self.request('/api/presets')
        self.assertTrue(backup['backup'])
        self.assertEqual(backup['devices']['scope']['timebase'],.5)
        self.assertEqual(backup['devices']['dmm']['function'],'RES')
        self.assertEqual(first,entry)
        self.request('/api/presets/apply',dict(action,id='../devices'),400)
        self.request('/api/record/start',dict(interval=1))
        self.request('/api/presets/apply',action,400)

    def test_profile_independent_and_repeated_names(self):
        ui = dict(period=30, frames=False, interval=1)
        body = dict(name='双路测试', devices=['scope'], ui=ui)
        first=self.request('/api/presets/save', body)
        second=self.request('/api/presets/save', body)
        self.assertNotEqual(first['id'],second['id'])
        self.assertNotIn('dmm',first['devices'])
        self.request('/api/presets/save',dict(body,devices=[]),400)
        self.request('/api/presets/save',dict(body,name=''),400)
        self.request('/api/presets/save',dict(body,devices=['invalid']),400)
        (self.app.home/'设置'/('a'*32+'.json')).write_text('broken')
        self.assertEqual(len(self.request('/api/presets')),2)

    def test_delete_restores_one_preset_without_hardware_access(self):
        ui = dict(period=60, frames=False, interval=1)
        body = dict(name='同名方案',devices=['scope','dmm'],ui=ui)
        first = self.request('/api/presets/save',body)
        second = self.request('/api/presets/save',body)
        self.remote(False)
        self.request('/api/presets/delete',dict(id=first['id']),400)
        self.assertEqual(len(self.request('/api/presets')),2)
        req = dict(id=first['id'],confirmed=True)
        self.assertEqual(self.request('/api/presets/delete',req),first)
        self.assertEqual(self.request('/api/presets'),[second])
        self.request('/api/presets/apply',dict(id=first['id'],ui=ui),400)
        self.assertEqual(self.request('/api/presets/restore',dict(id=first['id'])),first)
        self.assertEqual(len(self.request('/api/presets')),2)
        self.assertEqual(self.dmm.connections,1)
        self.assertFalse(self.dmm.commands or self.scope.commands)

    def test_partial_apply_only_touches_selected_instrument_and_its_backup(self):
        saved = dict(period=30, frames=True, interval=2)
        current = dict(period=60, frames=False, interval=1)
        both = self.request('/api/presets/save', dict(name='台架',devices=['scope','dmm'],ui=saved))
        self.scope.state['timebase'] = .5
        self.dmm.state.update(function='RES',continuous=True,invalid=True)
        self.wait_for(lambda: self.app.state()['dmm'].get('continuous'))
        action = dict(id=both['id'], ui=current, devices=['scope'])
        self.request('/api/presets/apply',dict(action,devices=['dmm']),400)
        result = self.request('/api/presets/apply',action)
        self.assertEqual(result['ui'], current)
        self.assertEqual(self.scope.state['timebase'],.1)
        self.assertEqual(self.dmm.commands, [])
        self.assertTrue(self.dmm.state['continuous'])
        self.assertEqual(set(self.request('/api/presets')[1]['devices']), {'scope'})
        self.dmm.state.update(continuous=False,invalid=False)
        self.wait_for(lambda: not self.app.state()['dmm'].get('continuous'))
        self.scope.state.update(timebase=.25,invalid=True)
        action['devices'] = ['dmm']
        self.request('/api/presets/apply',action,400)
        self.request('/api/presets/apply',dict(action, confirmed=True))
        self.assertEqual(self.scope.state['timebase'],.25)
        self.assertEqual(self.dmm.state['function'],'VOLT:DC')
        self.assertEqual(set(self.request('/api/presets')[1]['devices']), {'dmm'})

    def test_reject_mismatched_or_duplicate_devices_before_applying(self):
        ui = dict(period=60, frames=False, interval=1)
        body = dict(name='CH2',devices=['scope'],ui=ui)
        entry = self.request('/api/presets/save',body)
        self.request('/api/presets/save',dict(body,devices=['dmm','dmm']),400)
        for names in (None,[],['dmm'],'scope',['scope','dmm'],['scope','scope'],[{}]):
            self.request('/api/presets/apply',dict(id=entry['id'],ui=ui,devices=names),400)
        self.assertFalse(self.scope.commands or self.dmm.commands)

    def test_independent_continuous_keeps_running_after_recording(self):
        self.dmm.state['continuous'] = False
        self.control('dmm', 'continuous', True)
        self.request('/api/record/start', dict(interval=1))
        stop = self.request('/api/record/stop', {})
        self.assertTrue(stop['dmm']['continuous'])
        self.assertEqual(self.dmm.commands, [('continuous', True)])

    def test_host_origin_and_invalid_requests_cannot_change_state(self):
        self.request("/api/state", headers={"Host": "other.invalid"}, code=403)
        for h in ({"Origin": "http://other.invalid"}, {"Origin": "null"},
                  {"X-BenchView": "0"}, {"Content-Type": "text/plain"}):
            self.request("/api/record/start", dict(interval=1), 403, h)
        self.request("/api/record/start", dict(interval=.01), 400)
        self.request("/api/devices", dict(scope="127.0.0.1", dmm="192.168.2.30"), 400)
        self.request("/api/control", dict(device="scope", host="192.168.2.30",
                                          action="run", value="Stop"), 400)
        self.assertFalse(self.scope.commands)
        self.assertFalse(self.app.rec.status()["active"])

    def test_controls_use_independent_instruments(self):
        state = self.control("scope", "run", "Stop")
        self.assertEqual(state["scope"]["run"], "Stop")
        state = self.control("dmm", "auto", False)
        self.assertFalse(state["dmm"]["auto"])
        self.assertEqual(self.scope.commands, [("run", "Stop")])
        self.assertEqual(self.dmm.commands, [("auto", False)])
        self.control("scope", "unknown", 1, 400)
        self.assertTrue(self.request("/api/state")["scope"]["online"])

    def test_timeout_marks_offline_and_recovers_without_replaying_write(self):
        self.dmm.fail_next = True
        error = self.control("dmm", "auto", False, 400)
        self.assertIn("超时", error["error"])
        self.assertFalse(self.request("/api/state")["dmm"]["online"])
        self.control("dmm", "auto", True, 400)
        self.control("scope", "run", "Stop")
        row, = decode_csv(self.request("/api/snapshot"))
        self.assertEqual((row["万用表连接"], row["读数"], row["采集状态"]), ("离线", "", "Stop"))
        self.wait_for(lambda: self.app.basic()["dmm"]["online"], timeout=5)
        self.assertEqual(self.dmm.connections, 1)
        self.assertFalse(self.app.state()['dmm']['remote'])
        self.remote(True)
        self.assertEqual(self.dmm.connections, 2)
        self.assertEqual(self.dmm.commands, [("auto", False)])
        self.assertFalse(self.control("dmm", "auto", False)["dmm"]["auto"])

    def test_scope_uncertain_run_status_keeps_live_image_and_control_session(self):
        result = self.control("scope", "run", "Unknown")
        self.assertTrue(result["scope"]["online"])
        self.assertEqual(result["scope"]["run"], "Unknown")
        self.assertTrue(result["screen"])
        self.assertEqual(self.request("/api/screen"), PNG)
        self.assertEqual(self.scope.connections, 1)

    def test_scope_timeout_keeps_fresh_http_images_while_controls_are_offline(self):
        initial = self.request("/api/state")["screen"]
        self.scope.fail_next = True
        self.control("scope", "timebase", .05, 400)
        self.wait_for(lambda: self.app.state()["screen"] > initial, timeout=2)
        self.assertFalse(self.app.state()["scope"]["online"])
        self.assertEqual(self.request("/api/screen"), PNG)
        self.control("scope", "run", "Run", 400)
        self.assertEqual(self.scope.commands, [("timebase", .05)])
        self.assertTrue(self.app.state()["dmm"]["online"])
        with self.app.lock:
            self.app.frame = (time.time() - 4, PNG)
            self.assertFalse(self.app.state()["screen"])
            with self.assertRaises(ValueError):
                self.app.displayed_frame()
