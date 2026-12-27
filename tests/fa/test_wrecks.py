import time

from src.fa.maps_.wrecks import POSITION_LINE
from src.fa.maps_.wrecks import Wreck
from src.fa.maps_.wrecks import read_map_wrecks

SAVE = """
Scenario = {
    Armies = {
        ['ARMY_17'] = {
            Units = GROUP {
                Units = {
                    ['INITIAL'] = GROUP {
                        Units = {
                            ['UNIT_1'] = {
                                type = 'ueb2104',
                                Position = { 511.5, 38.0, 521.5 },
                            },
                        },
                    },
                    ['WRECKAGE'] = GROUP {
                        orders = '',
                        Units = {
                            ['UNIT_2'] = {
                                type = 'UEL0202',
                                orders = '',
                                Position = { 514.5, 37.5, 497.5 },
                                Orientation = { 0.0, 1.8, 0.0 },
                            },
                            ['Nested'] = GROUP {
                                Units = {
                                    ['UNIT_3'] = {
                                        type = 'url0203',
                                        Position = { 1, 2, 3 },
                                    },
                                },
                            },
                        },
                    },
                    ['Optional_Wreckage_Middle_2'] = GROUP {
                        Units = {
                            ['UNIT_4'] = {
                                type = 'ues0103',
                                Position = { 600.25, 17.5, 476.0 },
                            },
                        },
                    },
                    ['Civilians'] = GROUP {
                        Units = {
                            ['UNIT_5'] = {
                                type = 'uec1101',
                                Position = { 10, 20, 30 },
                            },
                        },
                    },
                },
            },
        },
    },
}
"""


def test_read_map_wrecks(tmp_path):
    savefile = tmp_path / "map_save.lua"
    savefile.write_text(SAVE)
    assert read_map_wrecks(str(savefile)) == [
        Wreck("uel0202", 514.5, 497.5, optional=False),
        Wreck("url0203", 1.0, 3.0, optional=False),
        Wreck("ues0103", 600.25, 476.0, optional=True),
    ]


def test_save_without_wrecks(tmp_path):
    savefile = tmp_path / "map_save.lua"
    savefile.write_text("Scenario = { Armies = {} }\n")
    assert read_map_wrecks(str(savefile)) == []


def test_position_accepts_lua_numerals(tmp_path):
    savefile = tmp_path / "map_save.lua"
    savefile.write_text("""
        ['Wreckage'] = GROUP {
            Units = {
                ['UNIT_1'] = {
                    type = 'uel0202',
                    Position = { 3e+02, 1, -2.5E-1 },
                },
                ['UNIT_2'] = {
                    type = 'uel0202',
                    Position = { .5, 1, 7. },
                },
            },
        },
    """)
    assert read_map_wrecks(str(savefile)) == [
        Wreck("uel0202", 300.0, -0.25, optional=True),
        Wreck("uel0202", 0.5, 7.0, optional=True),
    ]


def test_wrecks_with_infinite_coordinates_are_skipped(tmp_path):
    savefile = tmp_path / "map_save.lua"
    savefile.write_text("""
        ['Wreckage'] = GROUP {
            Units = {
                ['UNIT_1'] = {
                    type = 'uel0202',
                    Position = { 1e999, 1, 2 },
                },
                ['UNIT_2'] = {
                    type = 'uel0202',
                    Position = { 4, 1, -1e999 },
                },
                ['UNIT_3'] = {
                    type = 'uel0202',
                    Position = { 4, 1e999, 2 },
                },
            },
        },
    """)
    assert read_map_wrecks(str(savefile)) == [Wreck("uel0202", 4.0, 2.0, optional=True)]


def test_position_matches_in_linear_time():
    line = "Position = { " + "1" * 20_000 + "x, 2, 3 }"
    start = time.perf_counter()
    assert POSITION_LINE.search(line) is None
    assert time.perf_counter() - start < 1
