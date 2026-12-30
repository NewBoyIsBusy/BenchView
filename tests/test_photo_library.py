"""Photo storage tests using generated fixtures and a disposable folder only."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import photo_library as library


@unittest.skipUnless(find_spec("PIL"), "Pillow is required for camera storage tests")
class PhotoLibraryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "手机照片"
        self.lib = library.PhotoLibrary(self.folder)
        self.Image = library._pillow()

    def fixture(self, fmt="JPEG", size=(128, 96), rotate=False):
        output = BytesIO()
        exif = self.Image.Exif()
        if rotate:
            exif[274] = 6
        self.Image.new("RGB", size, "teal").save(output, fmt, exif=exif.tobytes())
        return output.getvalue()

    def test_detect_format_and_preserve_every_byte(self):
        expected = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "AVIF": ".avif", "HEIF": ".heic"}
        for n, (fmt, ext) in enumerate(expected.items()):
            if fmt not in self.Image.SAVE:
                continue
            with self.subTest(format=fmt):
                raw = self.fixture(fmt)
                result = self.lib.save(raw, "实物.jpeg", str(n) * 32)
                self.assertEqual(result["name"], "实物" + ext)
                self.assertEqual((self.folder / result["name"]).read_bytes(), raw)
                self.assertEqual(result["size"], len(raw))
                self.assertEqual((result["width"], result["height"]), (128, 96))
                self.assertRegex(result["id"], r"^[0-9a-f]{32}$")
                with self.Image.open(BytesIO(self.lib.preview(result["id"]))) as preview:
                    self.assertEqual(preview.format, "JPEG")
        self.assertEqual(library.PhotoLibrary(self.folder).list(), self.lib.list())

    def test_rotated_original_thumbnail_and_preview(self):
        raw = self.fixture(size=(2400, 1200), rotate=True)
        result = self.lib.save(raw, "", "a" * 32)
        self.assertRegex(result["name"], r"^Phone_\d{8}_\d{6}_\d{3}\.jpg$")
        self.assertEqual((result["width"], result["height"]), (1200, 2400))
        for thumb, size in [(False, (1000, 2000)), (True, (160, 320))]:
            with self.Image.open(BytesIO(self.lib.preview(result["id"], thumb))) as preview:
                self.assertEqual(preview.size, size)
                self.assertNotIn(274, preview.getexif())
        self.assertEqual((self.folder / result["name"]).read_bytes(), raw)

    def test_retry_and_name_collisions(self):
        data = self.fixture()
        with ThreadPoolExecutor(max_workers=4) as workers:
            replies = list(workers.map(lambda i: self.lib.save(data, "接线", str(i) * 32), [1, 1, 1, 1]))
        self.assertTrue(all(item == replies[0] for item in replies))
        second = self.lib.save(data, "接线", "2" * 32)
        self.assertEqual(second["name"], "接线 (2).jpg")
        self.assertEqual(self.lib.summary(), (2, second["id"]))
        self.assertEqual(len(list(self.folder.iterdir())), 2)
        with self.assertRaises(ValueError):
            self.lib.save(self.fixture("PNG"), "接线", "1" * 32)

    def test_recent_list_and_fast_summary(self):
        data = self.fixture()
        results = [self.lib.save(data, str(i), f"{i:032x}") for i in range(15)]
        for index, item in enumerate(results):
            stamp = 1_700_000_000 + index
            os.utime(self.folder / item["name"], (stamp, stamp))
        reopened = library.PhotoLibrary(self.folder)
        listing = reopened.list()
        self.assertEqual([p["name"] for p in listing], [p["name"] for p in results[:-13:-1]])
        self.assertEqual([p["name"] for p in reopened.list(offset=12)], ["2.jpg", "1.jpg", "0.jpg"])
        self.assertEqual(reopened.list(15), [])
        for offset in (-1, True, "12", 1.5):
            with self.assertRaises(ValueError):
                reopened.list(offset)
        (self.folder / "broken.jpg").write_bytes(b"not an image")
        self.assertEqual(reopened.list(), listing)
        self.assertEqual([p["name"] for p in reopened.list(12)], ["2.jpg", "1.jpg", "0.jpg"])
        with patch.object(Path, "iterdir", side_effect=AssertionError("unexpected disk scan")):
            self.assertEqual(reopened.summary(), (15, listing[0]["id"]))

    def test_trash_restore_and_rename_preserve_original_and_upload_id(self):
        data = self.fixture(rotate=True)
        upload_id = "a" * 32
        item = self.lib.save(data, "接线", upload_id)
        old_id = item["id"]
        thumb = self.lib.preview(old_id, thumb=True)
        self.assertEqual(self.lib.rename(old_id, "接线"), dict(id=old_id, name=item["name"]))
        changed = self.lib.rename(old_id, "工位 1")
        self.assertEqual(changed["name"], "工位 1.jpg")
        self.assertNotEqual(changed["id"], old_id)
        self.assertEqual(self.lib.summary(), (1, changed["id"]))
        self.assertEqual(self.lib.save(data, "接线", upload_id)["id"], changed["id"])
        self.assertEqual(self.lib.preview(changed["id"], thumb=True), thumb)
        with self.assertRaises(FileNotFoundError):
            self.lib.preview(old_id, thumb=True)
        with self.assertRaises(FileNotFoundError):
            self.lib.trash(old_id)
        receipt = self.lib.trash(changed["id"])
        self.assertRegex(receipt["id"], r"^[0-9a-f]{32}$")
        self.assertNotEqual(receipt["id"], changed["id"])
        self.assertEqual(receipt["name"], changed["name"])
        slot = self.folder / "已删除" / receipt["id"]
        self.assertEqual((slot / receipt["name"]).read_bytes(), data)
        self.assertEqual(self.lib.summary(), (0, ""))
        self.assertEqual(self.lib.list(), [])
        with self.assertRaises(FileNotFoundError):
            self.lib.preview(changed["id"], thumb=True)
        with self.assertRaises(ValueError):
            self.lib.save(data, "接线", upload_id)
        self.assertEqual(self.lib.restore(receipt["id"]), dict(name=changed["name"]))
        self.assertFalse(slot.exists())
        self.assertEqual(self.lib.summary(), (1, changed["id"]))
        self.assertEqual(self.lib.list(), [self.lib.save(data, "接线", upload_id)])
        self.assertEqual((self.folder / changed["name"]).read_bytes(), data)
        self.assertEqual(self.lib.preview(changed["id"], thumb=True), thumb)
        with self.assertRaises(ValueError):
            self.lib.restore(receipt["id"])

    def test_restore_and_rename_never_overwrite_an_existing_file(self):
        data = self.fixture("PNG")
        first = self.lib.save(data, "测试", "1" * 32)
        token = self.lib.trash(first["id"])["id"]
        other = self.fixture("PNG", size=(200, 50))
        second = self.lib.save(other, "测试", "2" * 32)
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            self.lib.restore(token)
        self.assertEqual((self.folder / first["name"]).read_bytes(), other)
        self.assertEqual(self.lib.summary(), (1, second["id"]))
        renamed = self.lib.rename(second["id"], "新测试")
        self.lib.restore(token)
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            self.lib.rename(first["id"], "新测试")
        self.assertEqual((self.folder / first["name"]).read_bytes(), data)
        self.assertEqual((self.folder / renamed["name"]).read_bytes(), other)
        self.assertEqual(self.lib.save(data, "测试", "1" * 32)["id"], first["id"])
        self.assertEqual(self.lib.save(other, "测试", "2" * 32)["id"], renamed["id"])
        self.assertEqual(len(self.lib.list()), 2)

    def test_reject_invalid_edit_requests_and_unrelated_files(self):
        data = self.fixture()
        item = self.lib.save(data, "A", "1" * 32)
        for bad in ("", "../x", "a\\b", "C:\\x", "nul", "x:ads", "con.png", "a\u202eb", "x" * 129, None):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                self.lib.rename(item["id"], bad)
        for bad in ("A.jpg", "../A.jpg", "a" * 32, None, []):
            with self.assertRaises(FileNotFoundError):
                self.lib.trash(bad)
            with self.assertRaises(ValueError):
                self.lib.restore(bad)
        unrelated = self.folder / "manual.jpg"
        unrelated.write_bytes(b"unrelated file")
        reopened = library.PhotoLibrary(self.folder)
        invalid_id = library._identifier(unrelated, unrelated.stat())
        with self.assertRaises(ValueError):
            reopened.trash(invalid_id)
        self.assertEqual(unrelated.read_bytes(), b"unrelated file")
        self.assertEqual((self.folder / item["name"]).read_bytes(), data)
        self.assertFalse((self.folder / "已删除").exists())

    def test_reject_swapped_original_or_tampered_trash(self):
        data = self.fixture()
        item = self.lib.save(data, "A", "1" * 32)
        path = self.folder / item["name"]
        original = path.stat()
        modified = data[:-3] + b"x" + data[-2:]
        path.write_bytes(modified)
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        for edit in (self.lib.trash, lambda key: self.lib.rename(key, "B")):
            with self.assertRaises((FileNotFoundError, ValueError)):
                edit(item["id"])
        self.assertEqual(path.read_bytes(), modified)
        other = self.folder / "other.jpg"
        other.write_bytes(data)
        os.utime(other, ns=(original.st_atime_ns, original.st_mtime_ns))
        other.replace(path)
        with self.assertRaises(FileNotFoundError):
            self.lib.trash(item["id"])
        token = self.lib.trash(self.lib.list()[0]["id"])["id"]
        path = self.folder / "已删除" / token / item["name"]
        path.write_bytes(modified)
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        with self.assertRaises(ValueError):
            self.lib.restore(token)
        self.assertEqual(path.read_bytes(), modified)
        self.assertEqual(self.lib.summary(), (0, ""))

    def test_reject_links_and_unknown_restore_tokens(self):
        data = self.fixture()
        item = self.lib.save(data, "A", "1" * 32)
        path = self.folder / item["name"]
        external = self.folder.parent / "other.jpg"
        os.link(path, external)
        with self.assertRaises(FileNotFoundError):
            self.lib.trash(item["id"])
        with self.assertRaises(FileNotFoundError):
            self.lib.rename(item["id"], "B")
        external.unlink()
        trash = self.folder / "已删除"
        for bad in (self.folder.parent, self.folder, trash):
            with patch.object(Path, "is_junction", lambda p: p == bad), self.assertRaises(ValueError):
                self.lib.trash(item["id"])
        token = self.lib.trash(item["id"])["id"]
        slot = trash / token
        with self.assertRaises(ValueError):
            library.PhotoLibrary(self.folder).restore(token)
        for bad in (self.folder, trash, slot):
            with patch.object(Path, "is_symlink", lambda p: p == bad), self.assertRaises(ValueError):
                self.lib.restore(token)
        os.link(slot / item["name"], external)
        with self.assertRaises(FileNotFoundError):
            self.lib.restore(token)
        self.assertEqual(external.read_bytes(), data)
        self.assertFalse(path.exists())
        external.unlink()
        self.lib.restore(token)
        self.assertEqual(path.read_bytes(), data)

    def test_reject_invalid_container_dimensions_size_and_paths(self):
        data = self.fixture()
        for bad in (b"", b"<svg/>", data[:50], self.fixture("BMP")):
            with self.assertRaises(ValueError):
                self.lib.save(bad, "", "a" * 32)
        for name in ("../x", "a\\b", "C:\\x", "nul", "x:ads", "con.png", "a\u202eb", "x" * 129):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.lib.save(data, name, "b" * 32)
        for limit in ("MAX_BYTES", "MAX_PIXELS"):
            with patch.object(library, limit, 32), self.assertRaises(ValueError):
                self.lib.save(data, "", "c" * 32)
        with self.assertRaises(ValueError):
            self.lib.save(data, "", "invalid")
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.lib.summary(), (0, ""))

    def test_stale_previews_and_unsafe_folders_are_not_served(self):
        data = self.fixture()
        item = self.lib.save(data, "", "f" * 32)
        thumb = self.lib.preview(item["id"], thumb=True)
        with patch.object(self.lib, "_read", side_effect=AssertionError("unexpected disk read")):
            self.assertEqual(self.lib.preview(item["id"], thumb=True), thumb)
        path = self.folder / item["name"]
        with self.assertRaises(FileNotFoundError):
            self.lib.preview("../" + path.name)
        os.link(path, self.folder.parent / "other.jpg")
        with self.assertRaises(FileNotFoundError):
            self.lib.preview(item["id"], thumb=True)
        self.assertEqual(self.lib.list(), [])
        with patch.object(Path, "is_junction", return_value=True):
            with self.assertRaises(ValueError):
                self.lib.save(data, "", "a" * 32)
            with self.assertRaises(ValueError):
                self.lib.open_folder()

    def test_open_folder_is_local_only(self):
        with patch.object(os, "startfile", create=True) as open_path:
            self.lib.open_folder()
            self.assertTrue(self.folder.is_dir())
            open_path.assert_called_once_with(str(self.folder))
