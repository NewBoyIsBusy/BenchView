"""Select local workspace paths and migrate recognized BenchView files without data loss."""

import ctypes
from contextlib import ExitStack
import filecmp
from itertools import count
import json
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


def is_installed(program_dir: Path) -> bool:
    """Only the installed distribution carries a marker next to the executable."""
    marker = program_dir / 'BenchView.installed'
    return (_kind(marker) == 'file' and marker.stat().st_size <= 256 and
            marker.read_text('utf-8-sig', errors='replace').strip() == 'BenchView.UserInstall.v1')


def default_data_home(program_dir: Path) -> Path:
    return program_dir / '数据' if is_installed(program_dir) else program_dir


def data_home(program_dir: Path, local_app_data: Path | None = None) -> Path:
    """Read the location pointer beside the EXE before starting any instrument."""
    default = default_data_home(program_dir)
    pointer = program_dir / 'BenchView.data.json'
    if _kind(pointer) is not None:
        try:
            if _kind(pointer) != 'file' or pointer.stat().st_size > 16384:
                raise ValueError
            saved = json.loads(pointer.read_text('utf-8'))['folder']
            if saved is not None:
                target = Path(saved)
                _local(target)
                if target == Path(target.anchor) or _kind(target) != 'dir':
                    raise ValueError
                return target
        except (TypeError, OSError, ValueError, KeyError) as exc:
            raise ValueError('数据目录不可用。请接回原磁盘，或将程序旁的 BenchView.data.json 改名后重新启动。') from exc
    if default == program_dir:
        return default
    _local(default)
    default.mkdir(exist_ok=True)
    # Only an empty installation can inherit the old per-user layout. Never
    # re-import a screenshot or preset the user subsequently removed.
    if not any(default.iterdir()) and _kind(pointer) is None:
        old_root = local_app_data or Path(os.environ.get('LOCALAPPDATA', ''))
        if old_root.is_absolute():
            old = old_root / 'BenchView' / 'Data'
            _local(old)
            if _kind(old) == 'dir' and next(_files(old), None) is not None:
                import_portable(old, default, media_home=program_dir)
    return default


def _files(source: Path, *, with_media=True):
    for name in _CONFIG:
        if _kind(source / name) == 'file':
            yield source / name
    for name in _FOLDERS:
        if not with_media and name in _MEDIA:
            continue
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


def _copy_checked(path, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with path.open('rb') as src, target.open('xb') as dst:
        info = os.fstat(src.fileno())
        if info.st_nlink != 1 or not os.path.samestat(info, path.lstat()):
            raise ValueError('导入期间原文件发生变化，请退出旧版程序后重试')
        shutil.copyfileobj(src, dst, length=1024 * 1024)
        if dst.tell() != info.st_size or os.fstat(src.fileno()).st_mtime_ns != info.st_mtime_ns:
            raise ValueError('导入期间原文件发生变化，请退出旧版程序后重试')
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))


def _publish_media(stage: Path, root: Path):
    """Publish complete files without replacing an existing file, even on retry."""
    for name in _MEDIA:
        folder = root / name
        _local(folder)
        folder.mkdir(exist_ok=True)
        if _kind(stage / name) != 'dir':
            continue
        for path in (stage / name).iterdir():
            if _kind(path) != 'file':
                raise ValueError('暂存文件已变更，请重新导入')
            for number in count(1):
                target = folder / (path.name if number == 1 else
                                   f'{path.stem} ({number}){path.suffix}')
                kind = _kind(target)
                if kind == 'file' and filecmp.cmp(path, target, shallow=False):
                    break
                if kind is not None:
                    continue
                try:
                    if os.name == 'nt':
                        path.rename(target)  # Windows rename never replaces a file.
                    else:
                        target.hardlink_to(path)
                    break
                except FileExistsError:
                    continue


def prepare_media(program_dir: Path):
    if is_installed(program_dir):
        for name in _MEDIA:
            _local(program_dir / name)
            (program_dir / name).mkdir(exist_ok=True)


def switch_data_home(program: Path, source: Path, target: Path) -> Path:
    """Publish a copy, then switch the pointer last. Never remove source files."""
    for path in (program, source, target):
        _local(path)
    program, source, target = (p.resolve() for p in (program, source, target))
    default = default_data_home(program)
    if target == Path(target.anchor) or _kind(target) != 'dir':
        raise ValueError('请选择已有的本机文件夹')
    if target == source:
        return source
    if target != default and (source.is_relative_to(target) or program.is_relative_to(target)):
        raise ValueError('请不要选择程序或现有数据目录的上级目录')
    for root in (source, program):
        if any(target.is_relative_to(root / name) for name in _FOLDERS):
            raise ValueError('请不要把数据目录放在媒体、方案或记录文件夹中')
    if target == program and default != program:
        raise ValueError('请选择程序目录下的“数据”文件夹或其他独立目录')
    pointer = program / 'BenchView.data.json'
    if _kind(pointer) not in (None, 'file'):
        raise ValueError('程序目录中的数据路径配置不可用')
    stamp = '.benchview-data'
    if _kind(target / stamp) not in (None, 'file'):
        raise ValueError('目标数据目录标识不可用')
    owned = _kind(target / stamp) == 'file'
    if not owned and any(_kind(target / name) is not None for name in (*_CONFIG, '设置', 'records')):
        raise ValueError('此处已有其他设置或记录，请选择一个空文件夹')
    if _kind(source / stamp) is None:
        (source / stamp).touch(exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='.benchview-data-', dir=target) as tmp:
        stage = Path(tmp)
        changes = []
        for path in _files(source, with_media=False):
            rel = path.relative_to(source)
            out = target / rel
            _local(out.parent)
            if _kind(out) == 'file' and filecmp.cmp(path, out, shallow=False):
                continue
            if _kind(out) is not None and not (_kind(out) == 'file' and rel.as_posix() in _CONFIG):
                raise ValueError('目标已有不同的同名记录或方案，请选择空文件夹')
            _copy_checked(path, stage / rel)
            changes.append(rel)
        # Returning to a previous workspace may require newer display/device
        # preferences. Keep the previous versions in a separate backup folder.
        backup = None
        for rel in changes:
            out = target / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            _local(out.parent)
            if _kind(out) is not None:
                if rel.as_posix() not in _CONFIG or _kind(out) != 'file' or not owned:
                    raise ValueError('数据目录内容发生变化，请重试')
                if backup is None:
                    backup = Path(tempfile.mkdtemp(prefix='切换前备份-', dir=target))
                _copy_checked(out, backup / rel)
                (stage / rel).replace(out)
            elif os.name == 'nt':
                (stage / rel).rename(out)
            else:
                out.hardlink_to(stage / rel)
        if not owned:
            (target / stamp).touch(exist_ok=False)
    with tempfile.NamedTemporaryFile(dir=program, delete=False) as stream:
        tmp_path = Path(stream.name)
    try:
        tmp_path.write_text(json.dumps({'folder': None if target == default else str(target)},
                                       ensure_ascii=False), 'utf-8')
        tmp_path.replace(pointer)
    finally:
        tmp_path.unlink(missing_ok=True)
    return target


def import_portable(source: Path, destination: Path, *, media_home: Path | None = None) -> int:
    """Stage a first import beside its destination. Never modify the old copy."""
    try:
        _local(source)
        _local(destination)
        if _kind(source) != 'dir':
            raise ValueError('找不到便携版文件夹，请重新选择')
        source, destination = source.resolve(), destination.resolve()
        if media_home is not None:
            _local(media_home)
            media_home = media_home.resolve()
            if media_home.is_relative_to(destination) or (destination.is_relative_to(media_home)
                                                          and destination != media_home / '数据'):
                raise ValueError('安装目录和数据目录不能相同或互相包含')
        for root in (destination, media_home):
            if root is not None and (source.is_relative_to(root) or root.is_relative_to(source)):
                raise ValueError('便携版和安装版数据文件夹不能相同或互相包含')
        _empty_dirs(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with ExitStack() as stack:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix='.benchview-import-', dir=destination.parent))
            stage = Path(tmp) / 'Data'
            stage.mkdir()
            media_stage = stage
            if media_home is not None:
                media_stage = Path(stack.enter_context(
                    tempfile.TemporaryDirectory(prefix='.benchview-media-', dir=media_home)))
            count = 0
            for path in _files(source):
                relative = path.relative_to(source)
                target_root = media_stage if relative.parts[0] in _MEDIA else stage
                _copy_checked(path, target_root / relative)
                count += 1
            if not count:
                raise ValueError('没有找到可导入的 BenchView 数据，请选择原便携版所在文件夹')
            # Recheck after potentially long video copies. rmdir never removes data.
            empty = _empty_dirs(destination)
            if media_home is not None:
                _publish_media(media_stage, media_home)
                (stage / '.benchview-data').touch(exist_ok=False)
            for folder in reversed(empty):
                folder.rmdir()
            stage.rename(destination)
            return count
    except OSError as exc:
        raise ValueError('导入失败，请退出旧版程序，检查目录权限和磁盘空间后重试') from exc
