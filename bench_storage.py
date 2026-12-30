"""Keep Windows user data outside the managed installation directory."""

import ctypes
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile


_CONFIG = ('devices.json', 'display.json', 'screenshot-folder.json',
           'photos-folder.json', 'phone-videos-folder.json', 'videos-folder.json')
_MEDIA = {
    '截图': {'.png'},
    '录像': {'.mp4'},
    '照片': {'.jpg', '.jpeg', '.png', '.webp', '.heic', '.heif', '.avif'},
    '手机录像': {'.mp4', '.mov', '.m4v', '.3gp'},
}
_FOLDERS = (*_MEDIA, '设置', '设置/已删除', 'records')
_RECORD = re.compile(r'measurements_[0-9]{8}_[0-9]{6}_[0-9]{6}(?:_[0-9]+)?')


def _kind(path: Path):
    """Do not follow links, junctions or cloud placeholders during migration."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return 'skip'
    if stat.S_ISDIR(info.st_mode):
        return 'dir'
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        return 'file'
    return 'skip'


def _local(path: Path):
    # Check the drive before resolving Windows short names or looking at files.
    if (not path.is_absolute() or '..' in path.parts or
            (os.name == 'nt' and (not re.fullmatch('[A-Za-z]:', path.drive)
             or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6)))):
        raise ValueError('请选择本机磁盘中的完整文件夹路径')
    for item in (*reversed(path.parents), path):
        if _kind(item) not in (None, 'dir'):
            raise ValueError(f'数据目录不能是文件、链接或重定向目录：{item}')


def data_home(program_dir: Path, local_app_data: Path | None = None) -> Path:
    """Only the installed distribution carries a marker next to the executable."""
    marker = program_dir / 'BenchView.installed'
    try:
        if _kind(marker) != 'file' or marker.stat().st_size > 256:
            return program_dir
        if marker.read_text('utf-8-sig', errors='replace').strip() != 'BenchView.UserInstall.v1':
            return program_dir
        if local_app_data is None:
            local_app_data = Path(os.environ.get('LOCALAPPDATA', ''))
        home = local_app_data / 'BenchView' / 'Data'
        _local(home)
        home.mkdir(parents=True, exist_ok=True)
        return home
    except OSError as exc:
        raise ValueError('无法读取安装标志或创建 BenchView 数据文件夹，请检查目录权限') from exc


def _files(source: Path):
    for name in _CONFIG:
        if _kind(source / name) == 'file':
            yield source / name
    for name in _FOLDERS:
        folder = source / name
        if _kind(folder.parent) != 'dir' or _kind(folder) != 'dir':
            continue
        for path in folder.iterdir():
            if _kind(path) != 'file' or path.name.startswith(('.', '~$')):
                continue
            if name in _MEDIA:
                if path.suffix.lower() in _MEDIA[name]:
                    yield path
            elif name == 'records':
                if path.suffix != '.csv' or not _RECORD.fullmatch(path.stem):
                    continue
                yield path
                # Older releases stored PNG frames alongside each CSV.
                frames = path.with_suffix('')
                if _kind(frames) == 'dir':
                    for frame in frames.iterdir():
                        if (_kind(frame) == 'file' and
                                re.fullmatch(r'[0-9]{8,}_[0-9]{6}_[0-9]{3}\.png', frame.name)):
                            yield frame
            elif re.fullmatch(r'[a-f0-9]{32}\.json', path.name):
                yield path


def _empty_dirs(root: Path):
    """Only empty default folders may predate a first import."""
    if _kind(root) is None:
        return []
    dirs = [root]
    for folder in dirs:
        if _kind(folder) != 'dir':
            raise ValueError('安装版数据目录不可用，请检查文件夹权限和链接')
        for child in folder.iterdir():
            if _kind(child) != 'dir' or child.relative_to(root).as_posix() not in _FOLDERS:
                raise ValueError('安装版已有数据，为防止覆盖，不能重复导入')
            dirs.append(child)
    return dirs


def import_portable(source: Path, destination: Path) -> int:
    """Stage a first import beside its destination. Never modify the old copy."""
    try:
        _local(source)
        _local(destination)
        if _kind(source) != 'dir':
            raise ValueError('找不到便携版文件夹，请重新选择')
        source, destination = source.resolve(), destination.resolve()
        if source.is_relative_to(destination) or destination.is_relative_to(source):
            raise ValueError('便携版和安装版数据文件夹不能相同或互相包含')
        _empty_dirs(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.benchview-import-', dir=destination.parent) as tmp:
            stage = Path(tmp) / 'Data'
            count = 0
            for path in _files(source):
                target = stage / path.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                with path.open('rb') as src, target.open('xb') as dst:
                    info = os.fstat(src.fileno())
                    if info.st_nlink != 1 or not os.path.samestat(info, path.lstat()):
                        raise ValueError('导入期间原文件发生变化，请退出旧版程序后重试')
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                    if dst.tell() != info.st_size or os.fstat(src.fileno()).st_mtime_ns != info.st_mtime_ns:
                        raise ValueError('导入期间原文件发生变化，请退出旧版程序后重试')
                os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
                count += 1
            if not count:
                raise ValueError('没有找到可导入的 BenchView 数据，请选择原便携版所在文件夹')
            # Recheck after potentially long video copies. rmdir never removes data.
            for folder in reversed(_empty_dirs(destination)):
                folder.rmdir()
            stage.rename(destination)
            return count
    except OSError as exc:
        raise ValueError('导入失败，请退出旧版程序，检查目录权限和磁盘空间后重试') from exc
