import logging
import os
import zipfile
from functools import cache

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


@cache
def _archive_index(archives: tuple[str, ...]) -> dict[str, tuple[str, str]]:
    index: dict[str, tuple[str, str]] = {}
    for archive in archives:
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
        self._archives = tuple(archives)
        self._open: dict[str, zipfile.ZipFile] = {}

    def _map_file(self, name: str) -> str | None:
        folder, _, rest = name.partition("/")
        if folder not in self._folders:
            own = folder == self._map_name
            path = self._map_dir if own else os.path.join(os.path.dirname(self._map_dir), folder)
            self._folders[folder] = _folder_index(path) if os.path.isdir(path) else {}
        return self._folders[folder].get(rest)

    def scope(self, path: str) -> tuple:
        if _name(path).startswith("maps/"):
            return (self._map_dir,)
        return self._archives

    def read(self, path: str) -> bytes | None:
        name = _name(path)
        if not name:
            return None
        if name.startswith("maps/") and (file := self._map_file(name[5:])) is not None:
            with open(file, "rb") as f:
                return f.read()
        if (entry := _archive_index(self._archives).get(name)) is None:
            return None
        archive, member = entry
        if archive not in self._open:
            self._open[archive] = zipfile.ZipFile(archive)
        return self._open[archive].read(member)

    def close(self) -> None:
        for archive in self._open.values():
            archive.close()
        self._open.clear()
