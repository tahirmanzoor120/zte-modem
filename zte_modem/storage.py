"""The stick's microSD card: find it, and list, download, upload, rename and delete files on it.

macOS's own USB mass-storage driver handles the card reader (interface 3) and mounts the card like any
disk, so this module only locates that volume under the stick and works inside it. Every path from
the API is resolved against the card's mount point and refused if it would leave it.
"""
import errno
import os
import plistlib
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone

from . import modeswitch

HIDDEN = {".Spotlight-V100", ".fseventsd", ".Trashes", ".TemporaryItems", "System Volume Information", ".DS_Store"}
BAD_CHARS = set('<>:"\\|?*') | {chr(c) for c in range(32)}  # not allowed in FAT/exFAT names
CHUNK = 1024 * 1024


class StorageUnavailable(Exception):
    pass


def _diskutil_info(dev):
    r = subprocess.run(["diskutil", "info", "-plist", dev], capture_output=True, timeout=15)
    return plistlib.loads(r.stdout) if r.returncode == 0 and r.stdout else {}


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).astimezone().isoformat(timespec="seconds")


def check_name(name):
    name = (name or "").strip()
    if not name or name in (".", "..") or "/" in name:
        raise ValueError("enter a file or folder name")
    if any(c in BAD_CHARS for c in name):
        raise ValueError('names on a memory card can\'t contain < > : " \\ | ? *')
    if len(name.encode()) > 255:
        raise ValueError("that name is too long")
    return name


class CardStorage:
    def __init__(self, override_dir=None):
        self.override = os.path.realpath(override_dir) if override_dir else None
        self._cache, self._cache_at = None, 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------ the card
    def info(self, fresh=False):
        with self._lock:
            if fresh or self._cache is None or time.monotonic() - self._cache_at > 3:
                self._cache, self._cache_at = self._detect(), time.monotonic()
            return dict(self._cache)

    def _detect(self):
        if self.override:
            return self._volume_info({"state": "ready", "device": None, "test_folder": True}, self.override)
        units = [u for u in modeswitch.storage_units() if u["type"] == modeswitch.DISK]
        if not units:
            return {"state": "no_reader", "message": "The modem isn't connected, or it has no card reader"}
        disks = units[0]["disks"]
        if not disks:
            return {"state": "no_card", "message": "No memory card in the stick"}
        parts = [d for d in disks if re.fullmatch(r"disk\d+s\d+", d)] or disks[:1]
        best = None
        for dev in parts:
            info = _diskutil_info(dev)
            if info.get("MountPoint"):
                return self._volume_info({"state": "ready", "device": dev, "filesystem": info.get("FilesystemName")},
                                         info["MountPoint"], info)
            if info.get("FilesystemType") and best is None:
                best = (dev, info)
        if best:
            dev, info = best
            return {"state": "unmounted", "device": dev, "name": info.get("VolumeName") or None,
                    "filesystem": info.get("FilesystemName"), "message": "The card isn't mounted"}
        size = _diskutil_info(disks[0]).get("TotalSize")
        return {"state": "unreadable", "device": disks[0], "total": size,
                "message": "The card has no file system macOS can read (it may need formatting)"}

    @staticmethod
    def _volume_info(base, mount, info=None):
        st = shutil.disk_usage(mount)
        info = info or {}
        return {**base, "mount": mount, "name": info.get("VolumeName") or os.path.basename(mount),
                "total": st.total, "free": st.free, "used": st.total - st.free,
                "writable": info.get("WritableVolume", os.access(mount, os.W_OK)) and os.access(mount, os.W_OK)}

    def _root(self):
        info = self.info()
        if info["state"] != "ready":
            raise StorageUnavailable(info.get("message") or "no memory card")
        return os.path.realpath(info["mount"])

    def mount(self):
        info = self.info(fresh=True)
        if info["state"] != "unmounted":
            raise ValueError("there's no unmounted card to mount")
        r = subprocess.run(["diskutil", "mount", info["device"]], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise OSError((r.stderr or r.stdout).strip() or "mount failed")
        return self.info(fresh=True)

    def eject(self):
        """Unmount the card so it can be removed safely (the modem and its CD stay as they are)."""
        info = self.info(fresh=True)
        if info["state"] != "ready" or not info.get("device"):
            raise ValueError("there's no mounted card to eject")
        r = subprocess.run(["diskutil", "unmount", info["device"]], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise OSError((r.stderr or r.stdout).strip() or "eject failed (is a file on the card still open?)")
        return self.info(fresh=True)

    # ------------------------------------------------------------ paths
    def resolve(self, rel):
        """Absolute path for a card path such as "/DCIM/100MEDIA". Never leaves the card."""
        root = self._root()
        parts = [p for p in str(rel or "").replace("\\", "/").split("/") if p not in ("", ".")]
        if ".." in parts or any("\x00" in p for p in parts):
            raise ValueError("invalid path")
        path = os.path.realpath(os.path.join(root, *parts))
        if os.path.commonpath([root, path]) != root:
            raise ValueError("invalid path")
        return root, path

    @staticmethod
    def _rel(root, path):
        r = os.path.relpath(path, root)
        return "/" if r == "." else "/" + r.replace(os.sep, "/")

    # ------------------------------------------------------------ operations
    def list(self, rel, show_hidden=False):
        root, path = self.resolve(rel)
        if not os.path.isdir(path):
            raise FileNotFoundError("folder not found")
        entries = []
        with os.scandir(path) as it:
            for e in it:
                if not show_hidden and (e.name in HIDDEN or e.name.startswith("._") or e.name.startswith(".")):
                    continue
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                is_dir = e.is_dir(follow_symlinks=False)
                entries.append({"name": e.name, "dir": is_dir, "size": None if is_dir else st.st_size,
                                "modified": _iso(st.st_mtime)})
        entries.sort(key=lambda x: (not x["dir"], x["name"].casefold()))
        return {"path": self._rel(root, path), "entries": entries, "card": self.info()}

    def file_for_download(self, rel):
        root, path = self.resolve(rel)
        if not os.path.isfile(path):
            raise FileNotFoundError("file not found")
        return path, os.path.getsize(path), os.path.basename(path)

    def upload(self, rel_dir, name, stream, length, overwrite=False):
        root, folder = self.resolve(rel_dir)
        name = check_name(name)
        if not os.path.isdir(folder):
            raise FileNotFoundError("folder not found")
        dest = os.path.join(folder, name)
        if os.path.isdir(dest):
            raise FileExistsError(f"a folder called {name} already exists")
        if os.path.exists(dest) and not overwrite:
            raise FileExistsError(f"{name} already exists")
        if length > shutil.disk_usage(folder).free - 1024 * 1024:
            raise OSError(errno.ENOSPC, "not enough free space on the card")
        tmp = os.path.join(folder, f".{name}.uploading")
        done = 0
        try:
            with open(tmp, "wb") as f:
                while done < length:
                    chunk = stream.read(min(CHUNK, length - done))
                    if not chunk:
                        raise ValueError("the upload was interrupted")
                    f.write(chunk)
                    done += len(chunk)
            os.replace(tmp, dest)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        self._cache = None
        return {"path": self._rel(root, dest), "size": done}

    def mkdir(self, rel_dir, name):
        root, folder = self.resolve(rel_dir)
        path = os.path.join(folder, check_name(name))
        os.mkdir(path)
        return {"path": self._rel(root, path)}

    def rename(self, rel, new_name):
        root, path = self.resolve(rel)
        if path == root:
            raise ValueError("can't rename the card itself")
        if not os.path.lexists(path):
            raise FileNotFoundError("not found")
        dest = os.path.join(os.path.dirname(path), check_name(new_name))
        if os.path.lexists(dest) and os.path.normcase(dest) != os.path.normcase(path):
            raise FileExistsError(f"{os.path.basename(dest)} already exists")
        os.rename(path, dest)
        return {"path": self._rel(root, dest)}

    def delete(self, rel):
        root, path = self.resolve(rel)
        if path == root:
            raise ValueError("can't delete the whole card")
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.unlink(path)
        else:
            raise FileNotFoundError("not found")
        self._cache = None
        return {"deleted": self._rel(root, path)}
