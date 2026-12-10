import io
import os
import tempfile
import unittest
from pathlib import Path

from zte_modem.storage import CardStorage


class CardStorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "card")
        os.mkdir(self.root)
        self.outside = os.path.join(self.tmp.name, "secret.txt")
        with open(self.outside, "w") as f:
            f.write("not on the card")
        self.st = CardStorage(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def up(self, folder, name, data, **kw):
        return self.st.upload(folder, name, io.BytesIO(data), len(data), **kw)

    def test_paths_cannot_leave_the_card(self):
        for bad in ("../secret.txt", "/../secret.txt", "a/../../secret.txt", "x\x00y"):
            with self.assertRaises(ValueError, msg=bad):
                self.st.resolve(bad)
        os.symlink(self.outside, os.path.join(self.root, "link"))
        with self.assertRaises(ValueError):
            self.st.file_for_download("/link")
        with self.assertRaises(ValueError):
            self.st.delete("/link")
        self.assertTrue(os.path.exists(self.outside))

    def test_upload_list_download(self):
        self.st.mkdir("/", "DCIM")
        self.assertEqual(self.up("/DCIM", "photo.jpg", b"jpegdata")["size"], 8)
        listing = self.st.list("/DCIM")
        self.assertEqual([(e["name"], e["size"]) for e in listing["entries"]], [("photo.jpg", 8)])
        path, size, name = self.st.file_for_download("/DCIM/photo.jpg")
        self.assertEqual((Path(path).read_bytes(), size, name), (b"jpegdata", 8, "photo.jpg"))

    def test_upload_refuses_overwrite_unless_asked(self):
        self.up("/", "a.txt", b"one")
        with self.assertRaises(FileExistsError):
            self.up("/", "a.txt", b"two")
        self.up("/", "a.txt", b"two", overwrite=True)
        self.assertEqual(Path(self.root, "a.txt").read_bytes(), b"two")

    def test_interrupted_upload_leaves_nothing(self):
        with self.assertRaises(ValueError):
            self.st.upload("/", "big.bin", io.BytesIO(b"short"), 100)
        self.assertEqual(os.listdir(self.root), [])

    def test_bad_names(self):
        for bad in ("", "..", "a/b", "what?", 'q"', "x" * 300):
            with self.assertRaises(ValueError, msg=bad):
                self.st.mkdir("/", bad)

    def test_hidden_files_and_folders_first(self):
        for n in ("._junk", ".DS_Store", "b.txt"):
            self.up("/", n, b"x")
        self.st.mkdir("/", "Zeta")
        self.assertEqual([e["name"] for e in self.st.list("/")["entries"]], ["Zeta", "b.txt"])
        self.assertEqual(len(self.st.list("/", show_hidden=True)["entries"]), 4)

    def test_rename_and_delete(self):
        self.st.mkdir("/", "old")
        self.up("/old", "f.txt", b"x")
        self.assertEqual(self.st.rename("/old", "new")["path"], "/new")
        with self.assertRaises(ValueError):
            self.st.delete("/")
        self.st.delete("/new")
        self.assertEqual(os.listdir(self.root), [])


if __name__ == "__main__":
    unittest.main()
