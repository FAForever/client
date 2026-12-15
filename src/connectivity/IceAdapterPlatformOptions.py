import sys
from typing import NamedTuple

from src.config import Settings


class IceAdapterPlatformOptions(NamedTuple):
    prefix: str
    windows: str
    linux: str

    def suffix(self) -> str:
        return self.windows if sys.platform == "win32" else self.linux

    def filename(self, version: str) -> str:
        return f"{self.prefix}-{version}-{self.suffix()}"

    def matches(self, filename: str) -> bool:
        return filename.startswith(self.prefix) and filename.endswith(self.suffix())


ICE_ADAPTERS = {
    "java": IceAdapterPlatformOptions("faf-ice-adapter", "win.jar", "linux.jar"),
    "go": IceAdapterPlatformOptions("faf-pioneer", "windows-amd64.exe", "linux-amd64"),
    "cpp": IceAdapterPlatformOptions("juice-ice-adapter", "windows.exe", "linux"),
}


def forced_version(kind: str) -> str:
    if Settings.get(f"iceadapter/force_{kind}_version", False, type=bool):
        return Settings.get(f"iceadapter/{kind}_version", "")
    return ""
