import json
import logging
import os
import time

from src import util

logger = logging.getLogger(__name__)

RACY_WINDOW_NS = 2_000_000_000

type Entry = tuple[list[int], str]


class Md5Cache:
    def __init__(self, path: str) -> None:
        self.path = path
        self.entries = self._load()
        self.dirty = False

    def _load(self) -> dict[str, Entry]:
        try:
            with open(self.path) as f:
                entries = json.load(f)
        except (OSError, ValueError):
            return {}
        return entries if isinstance(entries, dict) else {}

    def md5(self, filepath: str) -> str:
        key = os.path.normcase(os.path.abspath(filepath))
        try:
            st = os.stat(filepath)
        except OSError:
            self._drop(key)
            return ""
        now = time.time_ns()

        fingerprint = [st.st_size, st.st_mtime_ns, st.st_ino, st.st_ctime_ns]
        if (entry := self.entries.get(key)) and entry[0] == fingerprint:
            return entry[1]

        md5 = util.md5(filepath)
        if now - st.st_mtime_ns < RACY_WINDOW_NS:
            self._drop(key)
        else:
            self.entries[key] = (fingerprint, md5)
            self.dirty = True
        return md5

    def _drop(self, key: str) -> None:
        if self.entries.pop(key, None) is not None:
            self.dirty = True

    def save(self) -> None:
        if not self.dirty:
            return
        tmp_path = f"{self.path}.{os.getpid()}.tmp"
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(tmp_path, "w") as f:
                json.dump(self.entries, f)
            os.replace(tmp_path, self.path)
        except OSError:
            logger.exception("Could not save md5 cache to %s", self.path)
        else:
            self.dirty = False
