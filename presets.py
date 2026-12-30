"""Named, immutable snapshots of front-panel settings on this PC."""
import json
import os
from pathlib import Path
import re
import time
import uuid

from measurements import validate_interval


def ui_settings(data):
    # Legacy "frames" settings still load but must never start a video.
    if not isinstance(data, dict) or set(data) not in ({'interval', 'frames', 'period'}, {'interval','video','period'}):
        raise ValueError('记录选项有误')
    validate_interval(data['interval'])
    if data['period'] not in (30, 60, 180) or type(data.get('video', data.get('frames'))) is not bool:
        raise ValueError('记录或趋势选项有误')
    return data


def valid_name(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 48 or not name.isprintable():
        raise ValueError('请输入 1 到 48 个字符作为设置名称')
    return name.strip()


class Presets:
    def __init__(self, folder):
        self.folder = Path(folder)

    def _check_folder(self):
        if self.folder.is_symlink() or self.folder.is_junction():
            raise ValueError('设置文件夹不能指向其他目录')

    def save(self, name, devices, ui, backup=False):
        self._check_folder()
        self.folder.mkdir(exist_ok=True, parents=True)
        item = dict(version=1, id=uuid.uuid4().hex, name=valid_name(name), backup=backup,
                    created=time.time(), devices=devices, ui=ui_settings(ui))
        payload = json.dumps(item, indent=2, ensure_ascii=False, allow_nan=False)
        path = self.folder / (item['id'] + '.json')
        tmp = path.with_suffix('.tmp')
        with tmp.open('x', encoding='utf-8') as handle:
            handle.write(payload)
        tmp.replace(path)
        return item

    def get(self, key):
        self._check_folder()
        if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{32}', key):
            raise ValueError('请选择已有设置')
        path = self.folder / (key + '.json')
        if path.is_symlink() or path.is_junction() or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError('设置文件不可用')
        item = json.loads(path.read_text(encoding='utf-8'))
        if (type(item) is not dict or item.get('id') != key or item.get('version') != 1
                or type(item.get('backup')) is not bool or type(item.get('created')) not in (int, float)
                or not 0 < item['created'] < 1e11 or type(item.get('devices')) is not dict
                or not item['devices'] or set(item['devices']) - {'scope', 'dmm'}
                or any(type(v) is not dict for v in item['devices'].values())):
            raise ValueError('设置文件格式有误')
        valid_name(item.get('name'))
        ui_settings(item.get('ui'))
        json.dumps(item, allow_nan=False)
        return item

    def _transfer(self, key, *, restore):
        self._check_folder()
        trash = Presets(self.folder / '已删除')
        trash._check_folder()
        source, target = (trash, self) if restore else (self, trash)
        item = source.get(key)  # Validate both the ID and the original file.
        name = key + '.json'
        src, dst = source.folder / name, target.folder / name
        target.folder.mkdir(exist_ok=True)
        if dst.is_symlink() or dst.is_junction() or dst.exists():
            raise ValueError('目标位置已有同一编号的设置，未覆盖')
        try:
            if os.name == 'nt':
                src.rename(dst)  # Windows rename fails if a file appeared.
            else:
                # POSIX rename would silently replace a concurrent destination.
                dst.hardlink_to(src)
                src.unlink()
        except FileExistsError as exc:
            raise ValueError('目标位置已有同一编号的设置，未覆盖') from exc
        return item

    def discard(self, key):
        return self._transfer(key, restore=False)

    def restore(self, key):
        return self._transfer(key, restore=True)

    def entries(self):
        self._check_folder()
        out = []
        for file in self.folder.glob('*.json'):
            try:
                out.append(self.get(file.stem))
            except (OSError, ValueError, RecursionError, TypeError):
                continue
        return sorted(out, key=lambda item: (item['backup'], -item['created']))

