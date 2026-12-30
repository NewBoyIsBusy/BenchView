"""File-only tests. No instrument or real preset storage is accessed."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from presets import Presets


class PresetTrashTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / '设置'
        self.store = Presets(self.root)
        self.trash = self.root / '已删除'
        self.ui = dict(interval=1, frames=False, period=60)
        self.item = self.store.save('测试', {'scope': {}, 'dmm': {}}, self.ui)
        self.key = self.item['id']
        self.path = self.root / (self.key + '.json')
        self.deleted = self.trash / self.path.name

    def test_exact_version_round_trip_across_restart(self):
        other = self.store.save('测试', {'dmm': {}}, self.ui)
        backup = self.store.save('测试', {'scope': {}}, self.ui, backup=True)
        original = self.path.read_bytes()
        self.assertEqual(self.store.discard(self.key), self.item)
        self.assertEqual(self.store.entries(), [other, backup])
        self.assertEqual(self.deleted.read_bytes(), original)
        with self.assertRaises(ValueError):
            self.store.get(self.key)
        reopened = Presets(self.root)
        self.assertEqual(reopened.restore(self.key), self.item)
        self.assertFalse(self.deleted.exists())
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(reopened.discard(backup['id']), backup)
        self.assertEqual(reopened.restore(backup['id']), backup)

    def test_never_overwrites_either_direction(self):
        self.trash.mkdir()
        self.deleted.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            self.store.discard(self.key)
        self.assertEqual(self.deleted.read_bytes(), b'keep')
        self.deleted.unlink()
        self.store.discard(self.key)
        self.path.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            self.store.restore(self.key)
        self.assertEqual(self.path.read_bytes(), b'keep')
        self.assertTrue(self.deleted.exists())

    def test_reject_path_or_missing_id(self):
        for key in (None, 'a' * 32, '../' + self.key, str(self.path), self.path.name):
            for operation in (self.store.discard, self.store.restore):
                with self.assertRaises(ValueError):
                    operation(key)
        self.assertTrue(self.path.exists())
        self.assertFalse(self.trash.exists())

    def test_reject_linked_folders_and_files(self):
        for method in ('is_symlink', 'is_junction'):
            for linked in (self.root, self.trash, self.path, self.deleted):
                with patch.object(Path, method, lambda path: path == linked):
                    with self.assertRaises(ValueError):
                        self.store.discard(self.key)
        self.store.discard(self.key)
        for method in ('is_symlink', 'is_junction'):
            for linked in (self.root, self.trash, self.path, self.deleted):
                with patch.object(Path, method, lambda path: path == linked):
                    with self.assertRaises(ValueError):
                        self.store.restore(self.key)
        self.assertEqual(self.store.restore(self.key), self.item)
