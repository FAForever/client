import logging
import os
import zipfile
from functools import lru_cache

from src import config
from src import util

logger = logging.getLogger(__name__)

FAF_ARCHIVES = (".nx2",)
FA_ARCHIVES = (".scd",)


def game_archives() -> list[str]:
    """FAF's archives first, they override the game's."""
    folders = [(util.GAMEDATA_DIR, FAF_ARCHIVES)]
    if game_path := config.Settings.get("ForgedAlliance/app/path", "", type=str):
        folders.append((os.path.join(game_path, "gamedata"), FA_ARCHIVES))
    archives = []
    for folder, extensions in folders:
        if os.path.isdir(folder):
            archives.extend(
                sorted(
                    entry.path for entry in os.scandir(folder)
                    if entry.is_file() and entry.name.lower().endswith(extensions)
                ),
            )
    return archives


def _stamp(archive: str) -> tuple[str, int, int]:
    try:
        stat = os.stat(archive)
    except OSError:
        return archive, 0, 0
    return archive, stat.st_mtime_ns, stat.st_size


@lru_cache(1)
def _archive_index(stamps: tuple[tuple[str, int, int], ...]) -> dict[str, tuple[str, str]]:
    index: dict[str, tuple[str, str]] = {}
    for archive, _, _ in stamps:
        try:
            with zipfile.ZipFile(archive) as file:
                for name in file.namelist():
                    index.setdefault(name.lower().replace("\\", "/"), (archive, name))
        except (OSError, zipfile.BadZipFile) as e:
            logger.warning("Could not read game archive %s: %s", archive, e)
    return index


def _folder_index(folder: str) -> dict[str, str]:
    index = {}
    for root, _, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            index[os.path.relpath(path, folder).lower().replace(os.sep, "/")] = path
    return index


def _name(path: str) -> str:
    return path.lower().replace("\\", "/").lstrip("/")


class GameFiles:
    """Reads game paths like /env/layers/x.dds from a map's folder or the game's archives."""

    def __init__(self, map_dir: str, archives: list[str]) -> None:
        self._map_dir = map_dir
        self._map_name = os.path.basename(map_dir).lower()
        self._folders: dict[str, dict[str, str]] = {}
        self._stamps = tuple(_stamp(archive) for archive in archives)
        self._open: dict[str, zipfile.ZipFile] = {}

    def _map_file(self, name: str) -> str | None:
        folder, _, rest = name.partition("/")
        if folder not in self._folders:
            path = self._map_dir if folder == self._map_name else self._sibling(folder)
            self._folders[folder] = _folder_index(path) if path else {}
        return self._folders[folder].get(rest)

    def _sibling(self, folder: str) -> str | None:
        try:
            with os.scandir(os.path.dirname(self._map_dir)) as entries:
                return next(
                    (e.path for e in entries if e.name.lower() == folder and e.is_dir()), None,
                )
        except OSError:
            return None

    def read(self, path: str) -> bytes | None:
        name = _name(path)
        if not name:
            return None
        if name.startswith("maps/") and (file := self._map_file(name[5:])) is not None:
            with open(file, "rb") as f:
                return f.read()
        if (entry := _archive_index(self._stamps).get(name)) is None:
            return None
        archive, member = entry
        if archive not in self._open:
            self._open[archive] = zipfile.ZipFile(archive)
        return self._open[archive].read(member)

    def close(self) -> None:
        for archive in self._open.values():
            archive.close()
        self._open.clear()
