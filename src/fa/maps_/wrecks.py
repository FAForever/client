import math
import re
from typing import NamedTuple

GROUP_LINE = re.compile(r"\['([^']+)'\]\s*=\s*GROUP\s*\{")
TYPE_LINE = re.compile(r"\btype\s*=\s*'([^']+)'")
NUMBER = r"(-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)"
POSITION_LINE = re.compile(rf"\bPosition\s*=\s*\{{\s*{NUMBER}\s*,\s*{NUMBER}\s*,\s*{NUMBER}")
# the game turns a group of this name into wrecks in every game, scripts spawn other wreck
# groups depending on lobby options
ALWAYS_SPAWNED_GROUP = "WRECKAGE"


class Wreck(NamedTuple):
    blueprint: str
    x: float
    z: float
    optional: bool


def read_map_wrecks(savefile: str) -> list[Wreck]:
    """Units of the save file's groups with "wreck" in their name."""
    wrecks = []
    depth = 0
    group_depth: int | None = None
    optional = False
    blueprint = None
    with open(savefile, errors="replace") as file:
        for line in file:
            if group_depth is None:
                if (match := GROUP_LINE.search(line)) and "wreck" in match[1].lower():
                    group_depth = depth
                    optional = match[1] != ALWAYS_SPAWNED_GROUP
            elif match := TYPE_LINE.search(line):
                blueprint = match[1].lower()
            elif (match := POSITION_LINE.search(line)) and blueprint is not None:
                x, z = float(match[1]), float(match[3])
                if math.isfinite(x) and math.isfinite(z):
                    wrecks.append(Wreck(blueprint, x, z, optional))
                blueprint = None
            depth += line.count("{") - line.count("}")
            if group_depth is not None and depth <= group_depth:
                group_depth = None
    return wrecks
