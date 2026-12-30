"""Names and exclusive writes for manually captured PNG images."""

import ctypes
import json
import os
import re
import subprocess
import tempfile
import threading
from itertools import count
from pathlib import Path


_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f\ud800-\udfff]')
_RESERVED = re.compile(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]', re.I)


def _stem(name: str, default: str, extension: str = '.png') -> str:
    if not isinstance(name, str):
        raise ValueError('请输入文件名')
    raw = name if name.strip() else default
    if not isinstance(raw, str) or _INVALID.search(raw):
        raise ValueError('文件名不能包含路径、控制字符或 < > : " / \\ | ? *')
    stem = raw.strip()
    if stem.lower().endswith(extension):
        stem = stem[:-len(extension)].rstrip()
    if not stem or stem.endswith('.'):
        raise ValueError('请输入有效文件名，不能以句点结尾')
    if _RESERVED.fullmatch(stem.partition('.')[0].rstrip()):
        raise ValueError('这是 Windows 保留的设备名称，请换一个文件名')
    # Match the browser's maxlength in UTF-16 code units.
    if len(stem.encode('utf-16-le')) > 256:
        raise ValueError('文件名不能超过 128 个字符')
    return stem


def reserve_file(folder: Path, name: str, default: str, extension: str):
    """Claim an unused name for local media, even across concurrent calls."""
    if extension not in ('.png', '.mp4'):
        raise ValueError('不支持此文件类型')
    stem = _stem(name, default, extension)
    for number in count(1):
        suffix = '' if number == 1 else f' ({number})'
        path = folder / f'{stem}{suffix}{extension}'
        try:
            handle = path.open('xb')
        except FileExistsError:
            continue
        return path, handle


def save_png(folder: Path, png: bytes, name: str, default: str) -> Path:
    path, handle = reserve_file(folder, name, default, '.png')
    with handle:
        handle.write(png)
    return path


def _local_folder(path: Path, *, create=False) -> Path:
    """Reject network shares, mapped drives and redirects before writing."""
    if (not path.is_absolute() or path.parent == path or '..' in path.parts
            or (os.name == 'nt' and (not re.fullmatch(r'[A-Za-z]:', path.drive)
                or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6)))):
        raise ValueError('请选择本机磁盘中的文件夹')
    for part in (*reversed(path.parents), path):
        if part.is_symlink() or part.is_junction():
            raise ValueError('保存目录不能是链接或重定向目录')
    if create:
        path.mkdir(exist_ok=True)
    if not path.is_dir():
        raise ValueError('保存目录已不可用，请重新选择或恢复默认目录')
    return path


def _choose_folder(current: Path, window=None) -> str:
    """Show the picker on the desktop window's STA. Keep the web-only fallback."""
    if window is not None:
        import webview
        result = None

        def select():
            nonlocal result
            result = window.create_file_dialog(
                webview.FileDialog.FOLDER, directory=str(current), allow_multiple=False)

        try:
            if window.native.InvokeRequired:
                from System import Action
                window.native.Invoke(Action(select))
            else:
                select()
        except Exception as exc:
            raise ValueError('无法打开文件夹选择器，请直接粘贴本机文件夹路径') from exc
        return str(result[0]) if result else ''
    if os.name != 'nt':
        raise ValueError('请选择 Windows 电脑上的本地目录')
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Windows.Forms
$dialog = [Windows.Forms.FolderBrowserDialog]::new()
$owner = [Windows.Forms.Form]::new()
try {
    $owner.TopMost = $true
    $dialog.Description = '选择 BenchView 保存目录'
    $dialog.SelectedPath = $env:BENCHVIEW_SHOT_DIR
    if ($dialog.ShowDialog($owner) -eq [Windows.Forms.DialogResult]::OK) {
        [Console]::Write($dialog.SelectedPath)
    }
} finally {
    $dialog.Dispose()
    $owner.Dispose()
}
"""
    try:
        result = subprocess.run(
            [str(powershell), '-NoProfile', '-NonInteractive', '-STA', '-WindowStyle',
             'Hidden', '-Command', script],
            env=dict(os.environ, BENCHVIEW_SHOT_DIR=str(current)),
            capture_output=True, timeout=300, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('目录选择已超时，请重新选择') from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError('无法打开 Windows 文件夹选择窗口') from exc
    return result.stdout.decode('utf-8-sig').strip()


class FolderPreference:
    """One remembered local directory, selected by a desktop user."""

    def __init__(self, home: Path, default_name: str, filename: str, *, media_home=None):
        self.default = (media_home or home) / default_name
        self.config = home / filename
        self.current = self.default
        self._picker = threading.Lock()
        self._config_lock = threading.Lock()
        try:
            if not self.config.is_symlink() and self.config.stat().st_size <= 8192:
                saved = json.loads(self.config.read_text('utf-8'))['folder']
                if isinstance(saved, str) and saved:
                    self.current = _local_folder(Path(saved))
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def pick(self, current: Path, window=None) -> Path:
        if not self._picker.acquire(blocking=False):
            raise ValueError('已有目录选择窗口，请先完成选择')
        try:
            try:
                start = _local_folder(current)
            except (ValueError, OSError):
                start = self.default.parent
            chosen = _choose_folder(start, window) if window is not None else _choose_folder(start)
            return _local_folder(Path(chosen)) if chosen else current
        finally:
            self._picker.release()

    def directory(self, selection=None) -> Path:
        path = selection or self.current
        return _local_folder(path, create=path == self.default)

    def from_text(self, value) -> Path:
        if not isinstance(value, str) or not value.strip() or len(value) > 2048:
            raise ValueError('请输入已有文件夹的完整路径')
        raw = value.strip()
        if raw.startswith('"') and raw.endswith('"'):
            raw = raw[1:-1]
        if re.search(r'[\x00-\x1f\ud800-\udfff]', raw):
            raise ValueError('文件夹路径含有无效字符')
        return self.directory(Path(raw))

    def set_current(self, value) -> Path:
        folder = self.from_text(value)
        try:
            with tempfile.NamedTemporaryFile(prefix='.benchview-', dir=folder):
                pass
        except OSError as exc:
            raise ValueError('这个文件夹无法写入，请选择其他目录') from exc
        self.remember(folder)
        return folder

    def remember(self, folder: Path):
        with self._config_lock:
            self._write_config(folder)

    def _write_config(self, folder: Path):
        if folder == self.current:
            return
        info = {'folder': str(folder) if folder != self.default else None}
        with tempfile.NamedTemporaryFile(dir=self.config.parent, delete=False) as out:
            tmp = Path(out.name)
        try:
            tmp.write_text(json.dumps(info, ensure_ascii=False), 'utf-8')
            tmp.replace(self.config)
        finally:
            tmp.unlink(missing_ok=True)
        self.current = folder


class ScreenshotFolders(FolderPreference):
    """Shared preference for individual and paired screenshots."""

    def __init__(self, home: Path, *, media_home=None):
        super().__init__(home, '截图', 'screenshot-folder.json', media_home=media_home)
