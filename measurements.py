"""Local, append-only dual-instrument recordings, readable by Excel."""

import csv
import io
import math
import os
import re
import threading
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path


_INTERVALS = (0.5, 1, 2, 5, 10, 30, 60)


def validate_interval(interval):
    if type(interval) not in (float, int) or interval not in _INTERVALS:
        raise ValueError("请选择有效的记录间隔")


_NAME = re.compile(r"measurements_[0-9]{8}_[0-9]{6}_[0-9]{6}(?:_[0-9]+)?\.csv")
_HEADER = (
    "记录时间(本地)", "万用表连接", "万用表更新时间", "万用表型号", "测量功能",
    "读数", "单位", "量程", "自动量程", "连续测量", "样本编号", "仪器采样时间(表内时钟)",
    "读数来源", "万用表状态",
    "示波器连接", "示波器更新时间", "示波器型号", "采集状态", "时基(s/div)", "采样率(Sa/s)",
    *(f"CH{n}_{title}" for n in range(1, 5) for title in
      ("开启", "单位", "垂直档位(单位/div)", "探头(衰减倍数或V/A)",
       "最小值", "最大值", "平均值", "峰峰值")),
)


def _timestamp(stamp):
    if not stamp:
        return ""
    return datetime.fromtimestamp(stamp).isoformat(sep=" ", timespec="milliseconds")


def _cell(value):
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    if isinstance(value, str):
        # Make status text from the LAN safe to open in a spreadsheet.
        value = value.replace("\r", " ").replace("\n", " ").replace("\x00", "")
        if value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
    return value


def _csv_line(values):
    buf = io.StringIO(newline="")
    csv.writer(buf).writerow(map(_cell, values))
    return buf.getvalue().encode("utf-8")


_PREFIX = b"\xef\xbb\xbf" + _csv_line(_HEADER)


def _sample(state, *, cached=None):
    meter = state.get("dmm") or {}
    scope = state.get("scope") or {}
    # A disconnected instrument may still have a cached last reading.
    d = meter if meter.get("online") else {}
    s = scope if scope.get("online") else {}
    # Snapshots may show a cached value, but a time series must never repeat it.
    snapshot = cached is None
    if snapshot:
        cached = d.get("fresh") is False
    value = d.get("value")
    source = ("缓存" if cached else "当前") if value is not None else ""
    row = [
        _timestamp(time.time()), "在线" if d else "离线", _timestamp(d.get("updated")),
        meter.get("model"), d.get("function"), value if snapshot or not cached else None,
        d.get("unit"), d.get("range"), d.get("auto"), d.get("continuous"),
        d.get("sample_id"), _timestamp(d.get("sample_time")), source,
        d.get("status") if d else meter.get("error"),
        "在线" if s else "离线", _timestamp(s.get("updated")), scope.get("model"),
        s.get("run"), s.get("timebase"), s.get("sample_rate"),
    ]
    channels = {c["id"]: c for c in s.get("channels") or []}
    for number in range(1, 5):
        ch = channels.get(number, {})
        data = ch if ch.get("enabled") else {}
        row.extend((ch.get("enabled"), data.get("unit"), data.get("scale"),
                    data.get("probe"), data.get("min"), data.get("max"),
                    data.get("avg"), data.get("vpp")))
    return _csv_line(row)


class Recorder:
    """One recording at a time. Only an explicit start creates a new session."""

    def __init__(self, folder: Path):
        self.folder = Path(folder).absolute()
        self._lock = threading.RLock()
        self._file = None
        self._name = ""
        self._rows = 0
        self._interval = 1.0
        self._started = 0.0
        self._due = 0.0
        self._error = ""

    def status(self):
        with self._lock:
            return dict(active=self._file is not None, name=self._name,
                        rows=self._rows, interval=self._interval,
                        started=self._started, error=self._error)

    def _check_folder(self):
        if self.folder.is_symlink() or self.folder.is_junction():
            raise OSError("记录目录不能是链接")

    def _create(self, stamp):
        self.folder.mkdir(parents=True, exist_ok=True)
        self._check_folder()
        stem = datetime.fromtimestamp(stamp).strftime("measurements_%Y%m%d_%H%M%S_%f")
        index = 0
        while True:
            name = f"{stem}_{index}.csv" if index else f"{stem}.csv"
            try:
                handle = (self.folder / name).open("xb", buffering=0)
                break
            except FileExistsError:
                index += 1
        try:
            self._append(handle, _PREFIX)
        except OSError:
            with suppress(OSError):
                handle.close()
                (self.folder / name).unlink()
            raise
        return handle, name

    @staticmethod
    def _append(handle, data):
        # Unbuffered writes make the latest row visible during recording.
        offset = handle.tell()
        try:
            if handle.write(data) != len(data):
                raise OSError("磁盘写入不完整")
            os.fsync(handle.fileno())
        except OSError:
            with suppress(OSError):
                handle.truncate(offset)
            raise

    def start(self, interval: float):
        with self._lock:
            if self._file is not None:
                raise ValueError("正在记录，请先停止当前记录")
            validate_interval(interval)
            started = time.time()
            try:
                self._file, self._name = self._create(started)
            except OSError as exc:
                self._error = f"无法创建记录文件，{exc}"
                raise
            self._started = started
            self._interval = float(interval)
            self._due = time.monotonic()
            self._last_id = None
            self._rows = 0
            self._error = ""
            return self.status()

    def tick(self, state):
        with self._lock:
            now = time.monotonic()
            if self._file is None or now < self._due:
                return
            try:
                d = state.get("dmm") or {}
                sample_id = d.get("sample_id") if d.get("online") else None
                # A fresh poll can fall between two recording ticks. In that case
                # a changed sample ID still identifies an unrecorded live sample.
                cached = d.get("fresh") is False
                if sample_id not in (None, ""):
                    if sample_id == self._last_id:
                        cached = True
                    elif self._last_id is not None and d.get("live"):
                        cached = False
                    self._last_id = sample_id
                self._append(self._file, _sample(state, cached=cached))
            except (OSError, TypeError, ValueError, OverflowError, KeyError, csv.Error) as exc:
                self._error = f"记录中断，{exc}"
                self.stop()
                return
            self._rows += 1
            # Preserve cadence after a delayed poll without inventing missed readings.
            self._due += (1 + (now - self._due) // self._interval) * self._interval

    def stop(self):
        with self._lock:
            handle, self._file = self._file, None
            if handle is not None:
                try:
                    handle.close()
                except OSError as exc:
                    self._error = f"关闭记录文件失败，{exc}"
            return self.status()

    def list_files(self):
        with self._lock:
            if not self.folder.is_dir():
                return []
            self._check_folder()
            files = []
            for item in self.folder.iterdir():
                if not _NAME.fullmatch(item.name) or item.is_symlink() or not item.is_file():
                    continue
                try:
                    stat = item.stat()
                except FileNotFoundError:
                    continue
                files.append(dict(name=item.name, bytes=stat.st_size, modified=stat.st_mtime))
            return sorted(files, key=lambda entry: entry["modified"], reverse=True)

    def path_for(self, name: str) -> Path:
        with self._lock:
            if not isinstance(name, str) or not _NAME.fullmatch(name):
                raise FileNotFoundError("未找到记录文件")
            item = self.folder / name
            if (self.folder.is_symlink() or self.folder.is_junction()
                    or item.is_symlink() or not item.is_file()):
                raise FileNotFoundError("未找到记录文件")
            return item

    def read_bytes(self, name: str) -> bytes:
        with self._lock:
            return self.path_for(name).read_bytes()

    @staticmethod
    def snapshot(state) -> bytes:
        return _PREFIX + _sample(state)
