"""Stream instrument PNGs to a local, silent H.264 MP4 at wall-clock speed."""

import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

from screenshots import reserve_file


_MODELS = {'scope': 'ZDS3024Plus', 'dmm': 'DMM6500', 'both': 'BenchView'}
_FPS = 4


def _encoder():
    exe = shutil.which('ffmpeg')
    if not exe and os.name == 'nt' and os.getenv('LOCALAPPDATA'):
        root = Path(os.environ['LOCALAPPDATA']) / 'Microsoft/WinGet/Packages'
        exe = next(root.glob('Gyan.FFmpeg_*/ffmpeg-*/bin/ffmpeg.exe'), None)
    if not exe:
        raise ValueError('未找到 FFmpeg，请安装后重新启动工作台')
    return exe


def _frame(capture):
    data = capture()
    if (not isinstance(data, bytes) or not data.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR')
            or not data.endswith(b'IEND\xaeB`\x82') or b'IDAT' not in data):
        raise ValueError('未收到有效的录像画面')
    return data


class VideoRecorder:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._gate = threading.Lock()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = self._process = None
        self._state = dict(active=False, name='', started=0, frames=0, source='', error='')

    def status(self):
        with self._lock:
            return self._state.copy()

    def _check_space(self):
        if shutil.disk_usage(self.folder).free < 250_000_000:
            raise ValueError('录像目录可用空间不足 250 MB')

    def start(self, name, source, capture):
        with self._gate:
            if self.status()['active']:
                raise ValueError('录像正在进行')
            if not isinstance(source, str) or source not in _MODELS:
                raise ValueError('请选择录像来源')
            png = _frame(capture)
            exe = _encoder()
            if self.folder.is_symlink() or self.folder.is_junction():
                raise ValueError('录像文件夹不能指向其他目录')
            self.folder.mkdir(parents=True, exist_ok=True)
            self._check_space()
            default = _MODELS[source] + time.strftime('_%Y%m%d_%H%M%S')
            path, file = reserve_file(self.folder, name, default, extension='.mp4')
            # Write only to our exclusively reserved handle. Fragmented MP4
            # keeps earlier fragments playable if a long session is interrupted.
            args = [exe, '-hide_banner', '-loglevel', 'error', '-nostdin',
                    '-f', 'image2pipe', '-framerate', str(_FPS), '-c:v', 'png', '-i', 'pipe:0',
                    '-an', '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-pix_fmt', 'yuv420p',
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '15', '-tune', 'zerolatency',
                    '-g', str(2 * _FPS), '-movflags', '+frag_keyframe+empty_moov+default_base_moof',
                    '-f', 'mp4', 'pipe:1']
            proc = None
            try:
                with file:
                    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=file,
                                            stderr=subprocess.DEVNULL,
                                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                proc.stdin.write(png)
                proc.stdin.flush()
                self._process = proc
                self._stop.clear()
                with self._lock:
                    self._state.update(active=True, name=path.name, started=time.time(),
                                       frames=1, source=source, error='')
                self._thread = threading.Thread(target=self._encode, args=(capture, png, time.monotonic()),
                                                name='mp4', daemon=True)
                self._thread.start()
            except Exception as exc:
                if proc is not None:
                    proc.kill()
                    proc.wait()
                    proc.stdin.close()
                self._thread = self._process = None
                with self._lock:
                    self._state['active'] = False
                path.unlink(missing_ok=True)
                raise ValueError('无法启动 FFmpeg 录像，请检查编码器和目录权限') from exc
            return self.status()

    def _encode(self, capture, previous, start):
        proc, error, count = self._process, '', 1
        try:
            while not self._stop.wait(max(0, start + count / _FPS - time.monotonic())):
                if count % _FPS == 0:
                    self._check_space()
                png = _frame(capture)
                # If the PC was briefly busy, hold the last frame for the
                # missing ticks instead of repeatedly calling the instrument.
                target = max(count, int((time.monotonic() - start) * _FPS))
                if target - count > 5 * _FPS:
                    raise ValueError('录像画面延迟超过 5 秒')
                while count <= target:
                    proc.stdin.write(png if count == target else previous)
                    proc.stdin.flush()
                    count += 1
                previous = png
                with self._lock:
                    self._state['frames'] = count
        except Exception as exc:
            error = str(exc)[:160] or '读取录像画面失败'
        finally:
            try:
                proc.stdin.close()
                if proc.wait(timeout=5):
                    error = 'FFmpeg 编码失败，请检查磁盘和视频文件'
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
                error = '录像未正常结束，请检查视频文件'
            with self._lock:
                self._state.update(active=False, error=error)

    def stop(self):
        with self._gate:
            self._stop.set()
            if self._thread:
                self._thread.join(7)
                if self._thread.is_alive():
                    self._process.kill()
                    self._thread.join(1)
                    if self._thread.is_alive():
                        raise ValueError('录像仍在收尾，请稍后查看状态')
                self._thread = self._process = None
            return self.status()
