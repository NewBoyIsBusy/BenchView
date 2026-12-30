"""Offline filename and collision tests. All files live in a temporary folder."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from screenshots import save_png, ScreenshotFolders


class ScreenshotNamesTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_blank_name_uses_default(self):
        for i, name in enumerate(('', '   ', ' \t ')):
            default = f'DMM6500_20261229_160000_{i}'
            path = save_png(self.folder, b'png', name, default)
            self.assertEqual(path, self.folder / f'{default}.png')
            self.assertEqual(path.read_bytes(), b'png')

    def test_optional_extension_and_collisions(self):
        for i, name in enumerate((' 电源 3.3V ', '电源 3.3V.PNG', '电源 3.3V.png')):
            path = save_png(self.folder, bytes([i]), name, 'unused')
            suffix = '' if not i else f' ({i+1})'
            self.assertEqual(path.name, f'电源 3.3V{suffix}.png')
        self.assertEqual((self.folder / '电源 3.3V.png').read_bytes(), b'\x00')
        self.assertEqual((self.folder / '电源 3.3V (2).png').read_bytes(), b'\x01')

    def test_invalid_names_never_write(self):
        for name in (None, 5, '.', '..', '../x', r'..\x', r'C:\x', 'x:abc', '.PNG',
                     'x.', 'x..png', 'x?y', 'x\x00y', 'a\tb', 'x\ud800', 'a|b', 'x<y',
                     'NUL', 'PrN.png', 'con.txt', 'aux .png', 'conout$', 'COM1',
                     'lpt9.txt.png', 'com²', 'x' * 129, '📷' * 65):
            with self.subTest(name=name), self.assertRaises(ValueError):
                save_png(self.folder, b'bad', name, 'unused')
        with self.assertRaises(ValueError):
            save_png(self.folder, b'bad', '', '../bad')
        self.assertEqual(list(self.folder.iterdir()), [])
        name = '图' * 128
        self.assertEqual(save_png(self.folder, b'ok', name, 'unused').name, name + '.png')

    def test_concurrent_saves_are_exclusive(self):
        def capture(i):
            return save_png(self.folder, bytes([i]), '同名', 'unused')

        with ThreadPoolExecutor(max_workers=4) as pool:
            paths = list(pool.map(capture, range(10)))
        self.assertEqual(len(set(paths)), 10)
        for i, path in enumerate(paths):
            self.assertEqual(path.read_bytes(), bytes([i]))

    def test_picker_rejects_unsafe_or_missing_folders_and_does_not_create_them(self):
        dirs = ScreenshotFolders(self.folder)
        missing = self.folder / 'missing'
        for name in (str(missing), '..', str(self.folder.parent/'..'), r'\\host\share\folder',
                     r'\\?\C:\Windows', self.folder.anchor):
            with patch('screenshots._choose_folder',return_value=name), self.assertRaises(ValueError):
                dirs.pick(dirs.default)
        self.assertFalse(missing.exists())
        self.assertFalse(dirs.config.exists())
        self.assertFalse(dirs.default.exists())
        with patch.object(Path, 'is_junction', lambda p:p == self.folder):
            with self.assertRaises(ValueError):
                dirs.directory()
