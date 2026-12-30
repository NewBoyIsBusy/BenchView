"""BenchView acquisition service. Only the desktop loopback interface is served."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import http.client
import io
import ipaddress
import json
import logging
import os
from pathlib import Path
import queue
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

from dmm import DMM, MeterScreen, probe_meter, trigger_idle
from scope import Scope
from screenshots import FolderPreference, ScreenshotFolders, save_png
from video import VideoRecorder
from video_frame import render_frame
from video_library import list_videos, video_folder, serve_video
import video_library
from measurements import Recorder, validate_interval
from presets import Presets, ui_settings, valid_name
from updates import VERSION, check_update, version_info
from phone_camera import PhoneCamera
from bench_storage import data_home, import_portable, is_installed, prepare_media, switch_data_home

HERE = Path(__file__).resolve().parent
PROGRAM = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else HERE
WWW = HERE / 'web'
DEFAULTS = {'scope': '', 'dmm': ''}
PORT = 17605
THEMES = ('light', 'navy', 'hybrid', 'contrast')
MEDIA_FOLDERS = {'photos': '照片', 'phone-videos': '手机录像', 'videos': '录像'}
FOLDER_ROUTES = {'/api/' + key + '/folder': key for key in (*MEDIA_FOLDERS, 'screenshots', 'data')}


def launch(func, *args):
    t = threading.Thread(target=func, args=args, daemon=True, name=func.__name__)
    t.start()
    return t


def check_addresses(data):
    result = {}
    for key in DEFAULTS:
        try:
            value = str(data[key]).strip()
            if not value:
                result[key] = ''
                continue
            addr = ipaddress.IPv4Address(value)
            if not any(addr in ipaddress.IPv4Network(net) for net in
                       ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise ValueError('请填写有效的局域网 IPv4 地址，未使用的仪器可留空') from None
        result[key] = str(addr)
    if result['scope'] and result['scope'] == result['dmm']:
        raise ValueError('两台仪器的 IP 地址不能相同')
    return result


def error_text(exc):
    if isinstance(exc, TimeoutError):
        return '仪器响应超时'
    if isinstance(exc, ConnectionRefusedError):
        return '连接被拒绝，请检查 5025 端口'
    if type(exc) is ConnectionError and str(exc):
        return str(exc)[:180]
    if isinstance(exc, (ConnectionError, OSError)):
        return '网络连接中断，请检查地址和仪器状态'
    return (str(exc).strip() or '仪器未响应')[:220]


class Instrument:
    """Serialise queries and controls on one instrument. Never retry a write."""
    def __init__(self, key, host, driver, interval, *, probe=None, auto=False):
        self.key, self.host = key, host
        self.driver, self.interval = driver, interval
        self.data = dict(online=False, updated=0, error='正在连接', host=host)
        self.history = deque(maxlen=780)
        self.last_mode = None
        self.last_verified = None
        self.probe = probe
        self.panel = MeterScreen(host) if key == 'dmm' else None
        self.remote = probe is None
        self.start_pending = auto and key == 'dmm' and bool(host)
        self.measurement_notice = ''
        self.stop = threading.Event()
        self.jobs = queue.Queue(2)
        self.thread = launch(self.polling)

    def polling(self):
        if not self.host:
            self.data = dict(online=False, updated=0, host='', error='请在连接设置中填写仪器地址')
            return
        inst = None
        delay = 0
        while not self.stop.is_set():
            job = None
            try:
                try:
                    job = self.jobs.get(timeout=delay)
                except queue.Empty:
                    pass
                if self.stop.is_set():
                    break
                start = time.monotonic()
                if inst is None and self.remote:
                    inst = self.driver(self.host)
                if job:
                    action, value, result, ready, deadline, task = job
                    if time.monotonic() > deadline:
                        raise ValueError('控制请求已过期，请重试')
                    if task == 'remote' and self.probe:
                        self.start_pending = False
                        if self.remote == value:
                            delay = 0
                            continue
                        if value:
                            inst = self.driver(self.host)
                        self.remote = value
                        self.measurement_notice = ''
                        if not value:
                            if inst:
                                inst.close()
                            inst = None
                            self.history = deque(maxlen=780)
                            self.last_mode = None
                            self.data = dict(online=False, host=self.host, updated=0,
                                             remote=False, error='正在识别万用表')
                            delay = 0
                            continue
                    elif not self.remote:
                        raise ValueError('请先在万用表面板启用远控')
                    elif not self.data['online']:
                        raise ValueError('控制请求已过期，请确认连接后重试')
                    if task == 'capture':
                        result['profile'] = inst.profile()
                    elif task == 'check':
                        inst.validate_profile(value)
                    elif task == 'apply':
                        inst.apply_profile(value)
                    elif task != 'remote':
                        inst.control(action, value)
                    if task in ('capture', 'check'):
                        delay = 0
                        continue
                reading = None
                if not self.remote:
                    info = self.probe(self.host)
                    if not self.start_pending:
                        self.data = dict(info, online=True, host=self.host, updated=time.time(),
                                         error='', remote=False, measurement_notice=self.measurement_notice)
                        delay = 6
                        continue
                    # Consume this once before opening TSP. Never automatically retry a
                    # failed measurement, override a pause, or resume after a disconnect.
                    self.start_pending = False
                    if self.stop.is_set():
                        break
                    self.remote = True
                    inst = self.driver(self.host)
                    reading = inst.poll()
                    if not trigger_idle(reading.get('trigger')):
                        self.measurement_notice = '万用表触发任务正在运行，仅跟踪缓存读数。任务结束后可手动开启连续测量。'
                    elif not reading.get('continuous') and not self.stop.is_set():
                        try:
                            inst.control('continuous', True)
                        except ValueError as exc:
                            self.measurement_notice = '未启动连续测量，仅跟踪缓存读数。' + error_text(exc)
                        else:
                            reading = None
                if reading is None:
                    reading = inst.poll()
                stamp = time.time()
                if self.key == 'dmm':
                    if reading.get('continuous') or (job and task is None):
                        self.measurement_notice = ''
                    reading = dict(reading, remote=True, measurement_notice=self.measurement_notice)
                    mode = (reading.get('function'), reading.get('unit'))
                    if self.last_mode != mode:
                        self.history = deque(maxlen=780)
                        self.last_mode = mode
                    if reading.get('fresh') and reading.get('value') is not None:
                        self.history.append((round(stamp, 3), reading['value']))
                self.data = dict(reading, online=True, host=self.host, updated=stamp, error='')
                if self.key == 'scope':
                    self.last_verified = time.monotonic()
                delay = max(0.055, self.interval - (time.monotonic() - start))
            except Exception as exc:
                if self.key == 'dmm' and self.data.get('continuous') and not job:
                    self.measurement_notice = '连续测量已停止，' + error_text(exc)
                if job:
                    job[2]['error'] = error_text(exc)
                if job and job[5] != 'remote' and isinstance(exc, ValueError):
                    delay = 0.05
                else:
                    if self.probe and self.remote:
                        # A reconnect must not take control of a newly local meter.
                        self.remote = False
                        self.history = deque(maxlen=780)
                        self.last_mode = None
                        self.measurement_notice = '万用表远控已断开，' + error_text(exc) + '。请按需重新启用远控'
                    self.data = dict(online=False, host=self.host, updated=0, error=error_text(exc))
                    if inst:
                        with contextlib.suppress(Exception):
                            inst.close()
                    inst = None
                    delay = 2.5
            finally:
                if job:
                    job[3].set()
        if inst:
            with contextlib.suppress(Exception):
                inst.close()

    def current(self):
        data = self.data
        stale = 10 if self.probe and not data.get('remote') else 5
        if data['online'] and time.time() - data['updated'] > stale:
            return dict(online=False, updated=0, host=self.host, error='等待仪器响应')
        return data

    def screen_allowed(self):
        # A short SCPI reconnect need not interrupt the separate HTTP stream.
        # Only fetch from a recently verified ZDS. Never infer control readiness
        # from an image, or serve a frame older than the normal freshness limit.
        return self.last_verified is not None and time.monotonic() - self.last_verified < 15

    def control(self, action, value, *, task=None):
        if not self.host:
            raise ValueError('请先填写仪器地址')
        if task != 'remote' and not self.current()['online']:
            raise ValueError('仪器尚未连接')
        ready, result = threading.Event(), {}
        try:
            self.jobs.put_nowait((action, value, result, ready, time.monotonic() + 4, task))
        except queue.Full:
            raise ValueError('上一条操作尚未完成') from None
        if not ready.wait(25 if task else 9):
            raise ValueError('等待超时，请在面板上核对状态')
        if result.get('error'):
            raise ValueError(result['error'])
        return result.get('profile')

    def close(self):
        self.stop.set()
        with contextlib.suppress(queue.Full):
            self.jobs.put_nowait(None)


def screen_image(host):
    # Same live screen resource as ZDS's built-in remote front panel.
    conn = http.client.HTTPConnection(host, 80, timeout=2.0)
    try:
        stamp = dt.datetime.now().strftime('%Y%m%d%H%M%S%f')[:-3]
        conn.request('GET', '/screen/screen-' + stamp + '.png', headers={'Connection': 'close'})
        response = conn.getresponse()
        buf = response.read(3_000_000)
        if response.status != 200 or not buf.startswith(b'\x89PNG\r\n\x1a\n') or b'IEND' not in buf[-16:]:
            raise ValueError('未收到完整屏幕图像')
        return buf
    finally:
        conn.close()


class Bench:
    def __init__(self, home=None, drivers=None, *, auto=None, media_home=None):
        if home is None:
            home = data_home(PROGRAM)
            media_home = media_home or PROGRAM
        self.home = home
        self.media_home = media_home or home
        prepare_media(self.media_home)
        self.settings = home / 'devices.json'
        self.display_file = home / 'display.json'
        self.wide = dict(scope=False, dmm=False)
        self.theme = THEMES[0]
        try:
            if not self.display_file.is_symlink() and self.display_file.stat().st_size <= 1024:
                values = json.loads(self.display_file.read_text('utf-8'))
                if isinstance(values, dict):
                    self.wide = {key: values.get(key) is True for key in self.wide}
                    if values.get('theme') in THEMES:
                        self.theme = values['theme']
        except (OSError, ValueError):
            pass
        hosts = DEFAULTS
        config = {}
        if self.settings.exists():
            config = json.loads(self.settings.read_text('utf-8'))
            hosts = check_addresses(config)
        self.auto_dmm = (config.get('auto_dmm', True) if auto is None else auto) is True
        self.drivers = drivers or (Scope, DMM)
        self.rec = Recorder(home / 'records')
        self.presets = Presets(home / '设置')
        self.lock = threading.RLock()
        self.write_lock = threading.Lock()
        self.meter_shot_lock = threading.Lock()
        self.pair_shot_lock = threading.Lock()
        self.quit = threading.Event()
        self.last_seen = time.monotonic()
        self.pending_shots = {}
        self.shot_folders = ScreenshotFolders(home, media_home=self.media_home)
        self.folders = {key: FolderPreference(home, name, key+'-folder.json', media_home=self.media_home)
                        for key, name in MEDIA_FOLDERS.items()}
        self.folders['screenshots'] = self.shot_folders
        default_name = '数据' if is_installed(self.media_home) else '.'
        self.folders['data'] = FolderPreference(self.media_home, default_name, 'BenchView.data.json')
        self.folders['data'].current = home
        self.camera = PhoneCamera(home, WWW, photos=self.folders['photos'].current,
                                  videos=self.folders['phone-videos'].current)
        self.desktop_open = False
        self.window = None
        self.video = VideoRecorder(self.folders['videos'].current)
        self.linked_meter = self.linked_video = False
        self.devices = {}
        self.connect(hosts)
        launch(self.capture_loop)
        launch(self.log_loop)

    def connect(self, hosts):
        with self.lock:
            for key, driver in zip(('scope', 'dmm'), self.drivers):
                old = self.devices.get(key)
                if old and old.host == hosts[key]:
                    continue
                if old:
                    old.close()
                if key == 'scope':
                    self.frame = (0, b'')
                    self.recent_frames = deque(maxlen=12)
                    self.devices[key] = Instrument(key, hosts[key], driver, 0.96)
                else:
                    self.meter_frames = deque(maxlen=8)
                    self.devices[key] = Instrument(key, hosts[key], driver, 0.33, probe=probe_meter,
                                                   auto=self.auto_dmm)

    def capture_loop(self):
        while not self.quit.is_set():
            device = self.devices['scope']
            if not device.screen_allowed():
                self.quit.wait(0.3)
                continue
            started = time.monotonic()
            try:
                png = screen_image(device.host)
                with self.lock:
                    if self.devices['scope'] is device:
                        self.frame = (time.time(), png)
                        self.recent_frames.append(self.frame)
                self.quit.wait(max(0.07, 0.34 - (time.monotonic() - started)))
            except Exception:
                self.quit.wait(1.25)

    def basic(self):
        return {k: d.current() for k, d in self.devices.items()}

    def state(self, since=0):
        self.last_seen = time.monotonic()
        with self.lock:
            data = self.basic()
            data['auto_dmm'] = self.auto_dmm
            data['wide'] = self.wide.copy()
            data['theme'] = self.theme
            history = self.devices['dmm'].history.copy()
            data['trend'] = [p for p in history if p[0] > since and p[0] > time.time() - 300]
            data['record'] = dict(self.rec.status(), linked_meter=self.linked_meter)
            data['video'] = dict(self.video.status(), linked=self.linked_video)
            data['screen'] = self.frame[0] if time.time()-self.frame[0] < 3 else 0
            data['camera'] = self.camera.summary()
            data['now'] = time.time()
            return data

    def start_video(self, options):
        if not isinstance(options, dict):
            raise ValueError('录像选项无效')
        source = options.get('source')
        if source not in ('scope', 'dmm', 'both'):
            raise ValueError('请选择录像来源')
        def capture():
            # Encoding never polls or controls either device. The image and
            # meter data are snapshots of our existing acquisition threads.
            with self.lock:
                frame = self.displayed_frame() if source != 'dmm' else None
                meter = self.devices['dmm'].current()
            if source != 'scope' and not meter.get('remote'):
                raise ValueError('万用表远控未连接，录像已停止')
            return render_frame(source, frame, meter, time.time())
        self.video.start(options.get('name',''), source, capture)

    def active_video(self):
        info = self.video.status()
        return info['name'] if info['active'] else ''

    def log_loop(self):
        while not self.quit.is_set():
            with self.lock:
                if self.rec.status()['active']:
                    self.rec.tick(self.basic())
                elif not self.desktop_open and not self.active_video() and time.monotonic() - self.last_seen > 120:
                    self.quit.set()
            if (self.linked_meter or self.linked_video) and not self.rec.status()['active']:
                with self.write_lock:
                    if not self.rec.status()['active']:
                        with contextlib.suppress(ValueError):
                            self.stop_linked()
            self.quit.wait(0.1)

    def stop_linked(self):
        if self.linked_video:
            self.linked_video = False
            self.video.stop()
        if self.linked_meter:
            self.linked_meter = False
            dmm = self.devices['dmm']
            if dmm.current().get('continuous'):
                dmm.control('continuous', False)

    def screenshot_folder(self):
        return self.shot_folders.directory()

    def displayed_frame(self, stamp=None):
        with self.lock:
            if stamp is None:
                ts, png = self.frame
            else:
                ts, png = next(((t, b) for t, b in self.recent_frames if t == stamp), (0, b''))
            if not png or time.time() - ts > 3:
                raise ValueError('屏幕已过期，请等待新画面')
            return png

    def meter_image(self, meter, stamp=None):
        if not meter.current()['online']:
            raise ValueError('万用表未连接')
        with self.lock:
            if self.devices['dmm'] is not meter:
                raise ValueError('万用表地址已变更，请重新截图')
            if stamp is not None:
                for t, image in self.meter_frames:
                    if str(t) == stamp and time.time() - t <= 4:
                        return t, image
                raise ValueError('万用表原屏已过期，请等待新画面')
        if not self.meter_shot_lock.acquire(timeout=8):
            raise ValueError('正在读取万用表原屏，请稍候')
        try:
            png = meter.panel.capture()
            with self.lock:
                if self.devices['dmm'] is not meter:
                    raise ValueError('万用表地址已变更，请重新截图')
                frame = time.time(), png
                self.meter_frames.append(frame)
                return frame
        finally:
            self.meter_shot_lock.release()

    def capture_screenshot(self, data):
        if data.get('device') == 'scope':
            png = self.displayed_frame(data.get('frame'))
            model = 'ZDS3024Plus'
        elif data.get('device') == 'dmm':
            meter = self.devices['dmm']
            if 'png' in data or data.get('host') != meter.host:
                raise ValueError('万用表地址或截图方式已变更，请刷新页面')
            _, png = self.meter_image(meter, data.get('frame'))
            model = 'DMM6500'
        else:
            raise ValueError('未知仪器')
        default = model + dt.datetime.now().strftime('_%Y%m%d_%H%M%S_%f')[:-3]
        return default, png

    def prepare_screenshot(self, data):
        # Keep the clicked frame in memory while the operator types the name.
        # The live display continues updating. Cancel never creates a file.
        default, png = self.capture_screenshot(data)
        token = uuid.uuid4().hex
        with self.lock:
            if len(self.pending_shots) >= 12:
                self.pending_shots.pop(next(iter(self.pending_shots)))
            folder = self.shot_folders.current
            self.pending_shots[token] = (default, png, folder)
        return {'id': token, 'name': default, 'folder': str(folder)}

    def save_paired_screenshots(self, data):
        """Freeze the displayed frames before any disk I/O or slow meter request."""
        if not self.pair_shot_lock.acquire(blocking=False):
            raise ValueError('正在保存双机截图，请稍候')
        try:
            stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]
            selection = self.shot_folders.current
            images, saved, errors = {}, {}, {}
            models = {'scope': 'ZDS3024Plus', 'dmm': 'DMM6500'}
            for key in models:
                try:
                    source = data.get(key)
                    instrument = self.devices[key]
                    if not isinstance(source, dict) or source.get('host') != instrument.host:
                        raise ValueError('设备地址已变更，请刷新')
                    if not instrument.current()['online']:
                        raise ValueError('设备离线')
                    frame = source.get('frame')
                    if key == 'scope':
                        if type(frame) not in (int, float) or frame <= 0:
                            raise ValueError('尚无可用画面')
                        images[key] = self.displayed_frame(frame)
                    elif source.get('latest') is True and 'frame' not in source:
                        # Digital view has no visible meter image. Request an original PNG.
                        _, images[key] = self.meter_image(instrument)
                    elif isinstance(frame, str) and frame:
                        _, images[key] = self.meter_image(instrument, frame)
                    else:
                        raise ValueError('尚无可用原屏')
                except (ValueError, OSError, RuntimeError, http.client.HTTPException) as exc:
                    errors[key] = error_text(exc)
            if images:
                folder = self.shot_folders.directory(selection)
                for key, png in images.items():
                    try:
                        saved[key] = save_png(folder, png, '', models[key]+'_'+stamp).name
                    except (ValueError, OSError) as exc:
                        errors[key] = str(exc)
            return {'folder': str(selection), 'saved': saved, 'errors': errors}
        finally:
            self.pair_shot_lock.release()

    def choose_screenshot_folder(self, data):
        token = data.get('id')
        default, png, folder = self.pending_screenshot(token)
        action = data.get('action')
        if action == 'choose':
            folder = self.shot_folders.pick(folder, self.window)
        elif action == 'reset':
            folder = self.shot_folders.default
        else:
            raise ValueError('请选择截图目录或恢复默认目录')
        with self.lock:
            if token not in self.pending_shots:
                raise ValueError('待保存画面已失效，请重新截图')
            self.pending_shots[token] = (default, png, folder)
        return {'folder': str(folder)}

    def pending_screenshot(self, token):
        with self.lock:
            if not isinstance(token, str) or token not in self.pending_shots:
                raise ValueError('待保存画面已失效，请重新截图')
            return self.pending_shots[token]

    def save_screenshot(self, data):
        if 'id' in data:
            default, png, selection = self.pending_screenshot(data['id'])
            folder = (self.shot_folders.from_text(data['folder']) if 'folder' in data
                      else self.shot_folders.directory(selection))
        else:
            default, png = self.capture_screenshot(data)
            folder = self.screenshot_folder()
        path = save_png(folder, png, data.get('name',''), default)
        result = {'name': path.name, 'folder': str(folder), 'size': len(png)}
        if 'id' in data:
            with self.lock:
                self.pending_shots.pop(data['id'], None)
            try:
                self.shot_folders.remember(folder)
            except OSError:
                result['warning'] = '此次目录未能记住，下次请重新选择'
        return result

    def capture_settings(self, names):
        values = {}
        for key in names:
            try:
                values[key] = self.devices[key].control(None, None, task='capture')
            except ValueError as exc:
                label = '示波器' if key == 'scope' else '万用表'
                raise ValueError(f'{label}设置未读取，{exc}') from exc
        return values

    def save_settings(self, data):
        name = valid_name(data.get('name'))
        ui = ui_settings(data.get('ui'))
        names = data.get('devices')
        if (not isinstance(names, list) or not names or len(names) > 2
                or any(key not in ('scope','dmm') for key in names) or len(set(names)) != len(names)):
            raise ValueError('请选择要保存的仪器')
        return self.presets.save(name, self.capture_settings(names), ui)

    def apply_settings(self, data):
        if self.rec.status()['active']:
            raise ValueError('请先停止数据记录，再应用设置')
        entry = self.presets.get(data.get('id'))
        ui = ui_settings(data.get('ui'))
        available = entry['devices']
        names = data.get('devices', list(available))
        if (not isinstance(names, list) or not names or len(names) > len(available)
                or any(type(key) is not str or key not in available for key in names)
                or len(set(names)) != len(names)):
            raise ValueError('所选仪器与设置不匹配')
        desired = {key: available[key] for key in names}
        if 'dmm' in desired and self.devices['dmm'].data.get('continuous'):
            raise ValueError('请先停止万用表连续测量，再应用万用表设置')
        # Applying part of a dual preset leaves shared recording options alone.
        target_ui = entry['ui'] if len(desired) == len(available) else ui
        # Only the selected instruments participate, including in the backup.
        for key, profile in desired.items():
            self.devices[key].control(None, profile, task='check')
        previous = self.capture_settings(desired)
        meter = desired.get('dmm')
        if meter:
            old = previous['dmm']
            if (old['function'] != meter['function'] or old['auto'] != meter['auto']
                    or (meter['auto'] is False and old['range'] != meter['range'])):
                if data.get('confirmed') is not True:
                    raise ValueError('万用表档位有变化，请核对端子、接线后再应用设置')
        if desired != previous or ui != target_ui:
            self.presets.save('应用前备份 · ' + entry['name'][:36], previous, ui, backup=True)
        try:
            for key in ('scope','dmm'):
                if key in desired and desired[key] != previous[key]:
                    self.devices[key].control(None, desired[key], task='apply')
        except ValueError as exc:
            raise ValueError(f'部分设置可能已生效，请核对面板或选择应用前备份。{exc}') from exc
        return {'ui':target_ui, 'name':entry['name']}

    def edit_media(self, operation, data):
        """Desktop-only operations on opaque, previously listed file identities."""
        kind = data.get('kind')
        items = data.get('items')
        if (kind not in MEDIA_FOLDERS or not isinstance(items, list) or not items
                or any(not isinstance(item, dict) or not isinstance(item.get('id'),str)
                       or not re.fullmatch('[a-f0-9]{32}', item['id']) for item in items)
                or len({item['id'] for item in items}) != len(items)):
            raise ValueError('请选择有效的媒体文件')
        if operation == 'trash' and data.get('confirmed') is not True:
            raise ValueError('请确认删除选中的文件')
        if operation == 'rename' and (len(items) != 1 or not isinstance(data.get('name'),str)
                                      or not data['name'].strip()):
            raise ValueError('请选择单个文件并填写新文件名')
        results, errors = [], []
        with self.write_lock, self.camera.lock:
            active = self.active_video()
            library = self.camera.library if kind == 'photos' else self.camera.videos
            folder = self.video.folder
            if kind == 'phone-videos' and active and not folder.samefile(library.folder):
                active = ''
            for item in items:
                key = item['id']
                name = item.get('name','')
                try:
                    if kind == 'videos':
                        if operation == 'restore':
                            result = video_library.restore_video(folder, key)
                        elif operation == 'trash':
                            result = video_library.trash_video(folder, name, active, key)
                        else:
                            result = video_library.rename_video(folder, name, active, key, data['name'])
                    elif operation == 'restore':
                        result = library.restore(key)
                    else:
                        extra = {'active': active} if kind == 'phone-videos' else {}
                        if operation == 'trash':
                            result = library.trash(key, **extra)
                        else:
                            result = library.rename(key, data['name'], **extra)
                    results.append(result)
                except (OSError, ValueError) as exc:
                    reason = '文件已变更或不存在，请刷新列表' if isinstance(exc, FileNotFoundError) else str(exc)
                    errors.append({'name':name,'error':reason or '操作失败，请检查目录权限'})
        if not results:
            raise ValueError(errors[0]['error'])
        return {'items':results, 'errors':errors}

    def change_data_folder(self, target):
        if self.rec.status()['active'] or self.active_video():
            raise ValueError('请先停止数据记录和仪器录像，再更改数据目录')
        folder = self.folders['data']
        target = folder.from_text(target)
        if target == self.home:
            return target
        if any(target == pref.current for key, pref in self.folders.items() if key != 'data'):
            raise ValueError('请为数据和媒体选择不同的文件夹')
        saved = switch_data_home(self.media_home, self.home, target)
        with self.lock:
            self.home = folder.current = saved
            self.settings = saved / 'devices.json'
            self.display_file = saved / 'display.json'
            self.rec = Recorder(saved / 'records')
            self.presets = Presets(saved / '设置')
            for key, pref in self.folders.items():
                if key != 'data':
                    pref.config = saved / pref.config.name
        return saved

    def post(self, path, data):
        self.last_seen = time.monotonic()
        if path == '/api/focus':
            if self.window:
                self.window.restore()
                self.window.show()
            return {'ok': self.window is not None}
        if path == '/api/data/open':
            os.startfile(str(self.home))
            return {'ok': True}
        if path == '/api/media/open':
            os.startfile(str(self.media_home))
            return {'ok': True}
        if path == '/api/camera/start':
            self.camera.start(data.get('host'))
            return self.camera.details()
        if path == '/api/camera/stop':
            self.camera.stop()
            return self.camera.details()
        if path == '/api/camera/open':
            self.camera.library.open_folder()
            return self.camera.details()
        if path == '/api/camera/videos/open':
            self.camera.videos.open_folder()
            return self.camera.details()
        if path == '/api/update/check':
            return check_update()
        if path in ('/api/media/trash', '/api/media/restore', '/api/media/rename'):
            return self.edit_media(path.rsplit('/', 1)[1], data)
        # Reading a web frame must not hold up scope controls or data logging.
        if path == '/api/screenshot/prepare':
            return self.prepare_screenshot(data)
        if path == '/api/screenshot/pair':
            return self.save_paired_screenshots(data)
        if path == '/api/screenshot/folder':
            return self.choose_screenshot_folder(data)
        if path in FOLDER_ROUTES:
            kind = FOLDER_ROUTES[path]
            folders = self.folders[kind]
            if data.get('action') == 'choose':
                initial = folders.current
                if 'folder' in data:
                    with contextlib.suppress(OSError, ValueError):
                        initial = folders.from_text(data['folder'])
                chosen = folders.pick(initial, self.window)
                return {'folder': str(chosen)}
            if data.get('action') == 'save':
                target = data.get('folder')
                with self.write_lock:
                    if kind == 'data':
                        saved = self.change_data_folder(target)
                    elif kind == 'videos':
                        if self.active_video():
                            raise ValueError('仪器正在录像，请先停止录像再更改保存目录')
                        saved = self.video.folder = folders.set_current(target)
                    elif kind in ('photos', 'phone-videos'):
                        saved = self.camera.set_folder(kind, folders, target)
                    else:
                        saved = folders.set_current(target)
                return {'folder': str(saved)}
            raise ValueError('请选择或保存目录')
        with self.write_lock:
            if path == '/api/control':
                dev = self.devices.get(data.get('device'))
                if dev is None or data.get('host') != dev.host:
                    raise ValueError('设备地址已变更，请刷新')
                if dev.key == 'scope' and data.get('action') == 'key':
                    self.displayed_frame()
                dev.control(data['action'], data.get('value'))
                if data.get('device') == 'dmm' and data['action'] == 'continuous':
                    self.linked_meter = False
            elif path == '/api/dmm/remote':
                meter = self.devices['dmm']
                enabled = data.get('enabled')
                if type(enabled) is not bool or data.get('host') != meter.host:
                    raise ValueError('万用表地址或控制请求无效')
                if self.rec.status()['active'] or meter.current().get('continuous'):
                    raise ValueError('请先停止记录和上位机连续采集')
                meter.control(None, enabled, task='remote')
            elif path == '/api/screenshot/cancel':
                with self.lock:
                    if isinstance(data.get('id'), str):
                        self.pending_shots.pop(data['id'], None)
                return {'ok': True}
            elif path == '/api/screenshot':
                return self.save_screenshot(data)
            elif path == '/api/presets/save':
                return self.save_settings(data)
            elif path == '/api/presets/apply':
                return self.apply_settings(data)
            elif path == '/api/presets/delete':
                if data.get('confirmed') is not True:
                    raise ValueError('请确认要删除的设置')
                return self.presets.discard(data.get('id'))
            elif path == '/api/presets/restore':
                return self.presets.restore(data.get('id'))
            elif path == '/api/screenshots/open':
                folder = self.screenshot_folder()
                os.startfile(str(folder))
                return {'folder': str(folder)}
            elif path == '/api/videos/open':
                folder = video_folder(self.video.folder)
                os.startfile(str(folder))
                return {'folder': str(folder)}
            elif path == '/api/video/start':
                self.start_video(data)
                self.linked_video = False
            elif path == '/api/video/stop':
                self.video.stop()
                self.linked_video = False
            elif path == '/api/record/start':
                validate_interval(data['interval'])
                if self.rec.status()['active']:
                    raise ValueError('正在记录，请先停止当前记录')
                meter = self.devices['dmm']
                if not self.devices['scope'].current()['online'] and not meter.current().get('remote'):
                    raise ValueError('请先连接示波器或启用万用表远控')
                if data.get('start_dmm') is True and not meter.current().get('remote'):
                    raise ValueError('请先启用万用表远控')
                link = data.get('start_dmm') is True and not meter.current().get('continuous')
                if link and (data.get('host') != meter.host or data.get('mode') != meter.current().get('function')):
                    raise ValueError('万用表连接或功能已变更，请重新确认')
                video = data.get('video')
                if video is not None:
                    self.start_video(video)
                try:
                    if link:
                        meter.control('continuous', True)
                    with self.lock:
                        self.rec.start(data['interval'])
                        self.linked_meter = link
                        self.linked_video = video is not None
                except Exception:
                    if video is not None:
                        self.video.stop()
                    if link and meter.current().get('continuous'):
                        meter.control('continuous', False)
                    raise
            elif path == '/api/record/stop':
                with self.lock:
                    self.rec.stop()
                self.stop_linked()
            elif path in ('/api/display/wide', '/api/display/theme'):
                values, theme = self.wide.copy(), self.theme
                if path == '/api/display/wide':
                    key, enabled = data.get('device'), data.get('enabled')
                    if key not in ('dmm', 'scope') or type(enabled) is not bool:
                        raise ValueError('无效的宽屏设置')
                    values[key] = enabled
                else:
                    theme = data.get('theme')
                    if theme not in THEMES:
                        raise ValueError('无效的界面主题')
                with tempfile.NamedTemporaryFile(dir=self.home, delete=False) as tmp:
                    tmp.write(json.dumps(dict(values, theme=theme)).encode())
                try:
                    Path(tmp.name).replace(self.display_file)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
                self.wide, self.theme = values, theme
            elif path == '/api/devices':
                hosts = check_addresses(data)
                auto = data.get('auto_dmm', self.auto_dmm)
                if type(auto) is not bool:
                    raise ValueError('启动选项必须是开关')
                preference_only = auto != self.auto_dmm and all(hosts[k] == self.devices[k].host for k in hosts)
                if not preference_only and self.active_video():
                    raise ValueError('录像中，请先停止录像再调整设备连接')
                if not preference_only and self.rec.status()['active']:
                    raise ValueError('请先结束记录，再调整设备连接')
                if hosts['dmm'] != self.devices['dmm'].host and self.devices['dmm'].data.get('continuous'):
                    raise ValueError('请先结束记录和连续测量，再调整设备连接')
                tmp = self.settings.with_suffix('.tmp')
                tmp.write_text(json.dumps(dict(hosts, auto_dmm=auto), indent=2), 'utf-8')
                tmp.replace(self.settings)
                self.auto_dmm = auto
                self.connect(hosts)
            elif path == '/api/exit':
                self.quit.set()
                return {'ok': True}
            else:
                raise ValueError('此操作不可用')
        return self.state()

    def list_files(self):
        files = self.rec.list_files()
        for entry in files:
            folder = self.rec.folder / Path(entry['name']).stem
            entry['frames'] = (folder.is_dir() and not folder.is_symlink() and
                               not folder.is_junction() and any(folder.glob('*.png')))
        return files

    def archive(self, name, target):
        folder = self.rec.path_for(name).with_suffix('')
        if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
            raise FileNotFoundError('未找到波形图像')
        with self.lock:
            data = self.rec.read_bytes(name)
            frames = sorted(p for p in folder.iterdir() if re.fullmatch(r'[0-9]{8,}_[0-9]{6}_[0-9]{3}\.png', p.name)
                            and not p.is_symlink() and p.is_file())
        with zipfile.ZipFile(target, 'w', allowZip64=True) as z:
            z.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
            for path in frames:
                z.write(path, 'screens/' + path.name)

    def close(self):
        self.quit.set()
        self.camera.stop()
        self.video.stop()
        with self.lock:
            self.rec.stop()
            for dev in self.devices.values():
                dev.close()
        for dev in self.devices.values():
            dev.thread.join(timeout=2)


ASSETS = {'/': ('index.html', 'text/html; charset=utf-8'),
          '/zds-case.svg': ('zds-case.svg', 'image/svg+xml'),
          '/media.js': ('media.js', 'text/javascript; charset=utf-8'),
          '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          '/style.css': ('style.css', 'text/css; charset=utf-8'),
          '/workbench.css': ('workbench.css', 'text/css; charset=utf-8'),
          '/icon.svg': ('icon.svg', 'image/svg+xml')}
for script in ('panels', 'zds', 'camera', 'meter-live', 'organize', 'window'):
    ASSETS['/'+script+'.js'] = (script+'.js', 'text/javascript; charset=utf-8')
    ASSETS['/'+script+'.css'] = (script+'.css', 'text/css; charset=utf-8')


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def headers_for(self, size, content_type, status, download=None, frame_id=None):
        self.send_response(status)
        if frame_id is not None:
            self.send_header('X-Frame-Id', str(frame_id))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(size))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        if download:
            self.send_header('Content-Disposition', f'attachment; filename="{download}"')
        self.end_headers()

    def send_bytes(self, data, mime, name=None, status=200):
        self.headers_for(len(data), mime, status, name)
        self.wfile.write(data)

    def respond(self, obj, status=200):
        self.send_bytes(json.dumps(obj, ensure_ascii=False, allow_nan=False).encode(),
                        'application/json; charset=utf-8', status=status)

    def dispatch(self):
        app = self.server.app
        local = '127.0.0.1:' + str(self.server.server_port)
        # Drain small rejected POST bodies as well. On Windows closing a socket
        # with unread bytes can discard the HTTP error response.
        body = None
        if self.command == 'POST':
            length = int(self.headers.get('Content-Length', 0))
            limit = 1024 * 1024 if self.path in ('/api/media/trash','/api/media/restore') else 4096
            if not 0 < length <= limit:
                raise ValueError('无效请求')
            self.connection.settimeout(5)
            body = self.rfile.read(length)
        if self.headers.get('Host') != local:
            return self.respond({'error': '仅供本机访问'}, 403)
        url = urlsplit(self.path)
        path = url.path
        if self.command == 'POST':
            if (self.headers.get('Origin') != 'http://' + local or
                    self.headers.get('X-BenchView') != '1' or
                    self.headers.get_content_type() != 'application/json'):
                return self.respond({'error': '仅允许来自本机面板的操作'}, 403)
            data = json.loads(body)
            if not isinstance(data, dict):
                raise ValueError('无效请求')
            return self.respond(app.post(path, data))
        params = parse_qs(url.query)
        name = params.get('name', [''])[0]
        stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S')
        csv = 'text/csv; charset=utf-8'
        if path in ASSETS:
            asset, mime = ASSETS[path]
            if path == '/':
                page = (WWW / asset).read_bytes()
                page = page.replace(b'data-theme="light"', b'data-theme="' + app.theme.encode('ascii') + b'"', 1)
                for part in ('dmm', 'zds'):
                    page = page.replace(('<!--'+part+'-->').encode(), (WWW / (part+'.html')).read_bytes())
                return self.send_bytes(page, mime)
            return self.send_bytes((WWW / asset).read_bytes(), mime)
        if path == '/api/health':
            return self.respond({'app': 'BenchView'})
        if path == '/api/version':
            return self.respond(version_info())
        if path in FOLDER_ROUTES:
            folders = app.folders[FOLDER_ROUTES[path]]
            return self.respond({'folder': str(folders.current), 'default': str(folders.default)})
        if path == '/api/state':
            return self.respond(app.state(float(params.get('since', [0])[0])))
        if path == '/api/camera':
            return self.respond(app.camera.details(int(params.get('photos', ['0'])[0]),
                                                   int(params.get('videos', ['0'])[0])))
        if path == '/api/camera/qr':
            return self.send_bytes(app.camera.qr(params.get('mode', ['live'])[0]), 'image/png')
        if path == '/api/camera/frame':
            return self.send_bytes(app.camera.image(), 'image/jpeg')
        if path == '/api/camera/video':
            return app.camera.videos.serve(self, params.get('id', [''])[0])
        if path == '/api/camera/photo':
            photo = app.camera.library.preview(params.get('id', [''])[0], params.get('thumb') == ['1'])
            return self.send_bytes(photo, 'image/jpeg')
        if path == '/api/dmm/screen':
            if self.headers.get('X-BenchView') != '1':
                return self.respond({'error':'请从本机面板查看原屏'}, 403)
            ts, png = app.meter_image(app.devices['dmm'])
            self.headers_for(len(png), 'image/png', 200, frame_id=ts)
            return self.wfile.write(png)
        if path == '/api/screen':
            try:
                png = app.displayed_frame(float(params['t'][0]) if 't' in params else None)
            except ValueError:
                raise FileNotFoundError() from None
            return self.send_bytes(png, 'image/png', 'ZDS3024Plus_' + stamp + '.png' if 'save' in params else None)
        if path == '/api/screenshot/preview':
            _, png, _ = app.pending_screenshot(params.get('id', [''])[0])
            return self.send_bytes(png, 'image/png')
        if path == '/api/videos':
            return self.respond(list_videos(app.video.folder, app.active_video()))
        if path == '/api/video':
            return serve_video(self, app.video.folder, name, app.active_video())
        if path == '/api/snapshot':
            return self.send_bytes(app.rec.snapshot(app.basic()), csv, 'snapshot_' + stamp + '.csv')
        if path == '/api/files':
            return self.respond(app.list_files())
        if path == '/api/presets':
            return self.respond(app.presets.entries())
        if path == '/api/csv':
            return self.send_bytes(app.rec.read_bytes(name), csv, name)
        if path == '/api/zip':
            with tempfile.TemporaryFile() as out:
                app.archive(name, out)
                self.headers_for(out.tell(), 'application/zip', 200, name[:-4]+'.zip')
                out.seek(0)
                shutil.copyfileobj(out, self.wfile)
            return
        raise FileNotFoundError()

    def do_GET(self):
        try:
            self.dispatch()
        except ConnectionError:
            pass
        except FileNotFoundError:
            self.respond({'error': '数据不可用'}, 404)
        except (TypeError, ValueError, KeyError, OSError) as e:
            self.respond({'error': str(e) or '操作未完成'}, 400)
        except Exception:
            logging.exception('Request failed')
            self.respond({'error': '请求失败，请重试'}, 500)

    do_POST = do_GET


class LocalServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR can bind another instance to the same port.
    allow_reuse_address = False


def desktop(app, url):
    import webview
    webview.settings['ALLOW_DOWNLOADS'] = True
    app.desktop_open = True
    integrated = os.name == 'nt'
    window = app.window = webview.create_window(
        f'BenchView  ·  v{VERSION}', url, width=1440, height=940, min_size=(880, 620),
        frameless=integrated, easy_drag=False, resizable=True, maximized=not integrated,
        background_color='#DFE5EB', text_select=True, zoomable=True)
    if integrated:
        from window_frame import attach
        attach(window)

    def close_service():
        app.quit.set()

    def check_close():
        if app.quit.is_set():
            return True
        if app.active_video() or app.rec.status()['active'] or app.devices['dmm'].current().get('continuous'):
            import ctypes
            return ctypes.windll.user32.MessageBoxW(
                None, '关闭窗口将停止上位机的连续采集、记录和录像。确定退出？',
                '退出 BenchView', 0x24 | 0x100 | 0x40000) == 6
        return True

    def wait_exit():
        app.quit.wait()
        if app.window:
            with contextlib.suppress(Exception):
                window.destroy()

    window.events.closing += check_close
    window.events.closed += close_service
    try:
        webview.start(wait_exit, gui='edgechromium', private_mode=True,
                      icon=str(WWW / 'bench.ico'))
    finally:
        app.window = None
        app.quit.set()


@contextlib.contextmanager
def installation_in_use(installed):
    """Let Setup and Uninstall detect the installed app without stopping acquisition."""
    if not installed or os.name != 'nt':
        yield
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    handle = create(None, False, r'Local\BenchView.UserInstall.Running')
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        close(handle)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--port', type=int, default=PORT)
    p.add_argument('--no-browser', action='store_true')
    p.add_argument('--open-data', action='store_true', help='打开当前数据目录，不启动仪器服务')
    p.add_argument('--import-portable', type=Path, metavar='DIRECTORY',
                   help='首次安装时复制便携版数据，不启动仪器服务')
    args = p.parse_args()
    installed = is_installed(PROGRAM)
    with installation_in_use(installed):
        home = data_home(PROGRAM)
        if args.open_data:
            os.startfile(str(home))
            return
        if args.import_portable is not None:
            if not installed:
                raise ValueError('请在安装版中导入便携版数据')
            import_portable(args.import_portable, home, media_home=PROGRAM)
            return
        serve(args, home)


def serve(args, home):
    addr = ('127.0.0.1', args.port)
    url = 'http://%s:%s/' % addr
    try:
        server = LocalServer(addr, Handler)
    except OSError:
        conn = http.client.HTTPConnection(*addr, timeout=2)
        try:
            conn.request('GET', '/api/health')
            if json.loads(conn.getresponse().read(512)) != {'app': 'BenchView'}:
                raise RuntimeError('端口已被占用')
            if not args.no_browser:
                conn.request('POST', '/api/focus', '{}', {
                    'Origin': url.rstrip('/'), 'Content-Type': 'application/json', 'X-BenchView': '1'})
                if not json.loads(conn.getresponse().read(512)).get('ok'):
                    raise RuntimeError('已有后台服务正在运行，请先退出旧版上位机。')
        finally:
            conn.close()
        return
    with server:
        app = server.app = Bench(home, media_home=PROGRAM)
        try:
            launch(server.serve_forever)
            if not args.no_browser:
                desktop(app, url)
            else:
                while not app.quit.wait(0.5):
                    pass
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            app.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        if not sys.stderr and os.name == 'nt':
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, str(e), 'BenchView', 16)
            sys.exit(1)
        raise
