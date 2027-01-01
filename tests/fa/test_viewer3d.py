import numpy as np
import pytest
from PyQt6.QtCore import QPointF
from PyQt6.QtCore import QSize
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QImage
from PyQt6.QtGui import QVector3D

from src import config
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.props import MapProp
from src.fa.maps_.terrainmesh import COARSE_GRID_SIZE
from src.fa.maps_.terrainmesh import FINE_GRID_SIZE
from src.fa.maps_.terrainmesh import TerrainGeometry
from src.fa.maps_.terrainmesh import grid_strip
from src.fa.maps_.terrainmesh import grid_triangles
from src.fa.maps_.terrainmesh import mesh_bytes
from src.fa.maps_.terrainmesh import terrain_mesh
from src.fa.maps_.viewer3d import AXES_SETTING
from src.fa.maps_.viewer3d import DETAIL_SETTING
from src.fa.maps_.viewer3d import FROM_WATER_SETTING
from src.fa.maps_.viewer3d import GRID_STEP_SETTING
from src.fa.maps_.viewer3d import HEIGHT_SCALE_SETTING
from src.fa.maps_.viewer3d import MAX_LATTICE_LEVELS
from src.fa.maps_.viewer3d import PROPS_SETTING
from src.fa.maps_.viewer3d import TEXTURE_SIZE_SETTING
from src.fa.maps_.viewer3d import WRECKS_SETTING
from src.fa.maps_.viewer3d import MapViewer3D
from src.fa.maps_.viewer3d import PropMarkers
from src.fa.maps_.viewer3d import ViewerOptions
from src.fa.maps_.viewer3d import lattice
from src.fa.maps_.viewer3d import light_rotation
from src.fa.maps_.viewer3d import map_markers
from src.fa.maps_.viewer3d import prop_kind
from src.fa.maps_.viewer3d import prop_name
from src.fa.maps_.viewer3d import terrain_hit
from src.fa.maps_.viewer3d import tick_step
from src.fa.maps_.viewer3d import ticks
from src.fa.maps_.viewer3d import wreck_markers
from src.fa.maps_.wrecks import Wreck

FLOATS_PER_VERTEX = 8


def vertices(geometry: TerrainGeometry) -> np.ndarray:
    data = np.frombuffer(bytes(geometry.vertexData()), np.float32)
    return data.reshape(-1, FLOATS_PER_VERTEX)


def test_terrain_geometry_small_map(application):
    heights = np.arange(9, dtype=np.float32).reshape(3, 3)
    geometry = TerrainGeometry(mesh_bytes(*terrain_mesh(heights, COARSE_GRID_SIZE)[:2]))
    verts = vertices(geometry)
    assert len(verts) == 9
    assert len(bytes(geometry.indexData())) == (2 * (2 * 3 + 2) - 2) * 4
    # position (x, height, z) and texture coordinates of the far corner
    np.testing.assert_allclose(verts[-1][[0, 1, 2, 6, 7]], [2, 8, 2, 1, 1])
    np.testing.assert_allclose(np.linalg.norm(verts[:, 3:6], axis=1), 1, rtol=1e-6)


@pytest.mark.parametrize(("size", "side"), [(COARSE_GRID_SIZE, 257), (FINE_GRID_SIZE, 1025)])
def test_terrain_geometry_downsamples_large_maps(application, size, side):
    mesh = terrain_mesh(np.zeros((2049, 2049), np.float32), size)
    geometry = TerrainGeometry(mesh_bytes(mesh.vertices, mesh.indices))
    verts = vertices(geometry)
    assert len(verts) == side * side
    # the far edge of the map is kept
    assert verts[:, 0].max() == 2048
    assert verts[:, 2].max() == 2048


def triangles(indices: np.ndarray, strip: bool) -> set[tuple[int, ...]]:
    if not strip:
        corners = indices.reshape(-1, 3).tolist()
    else:
        corners = [
            indices[[k + 1, k, k + 2] if k % 2 else [k, k + 1, k + 2]].tolist()
            for k in range(len(indices) - 2)
        ]
    return {
        min(tuple(t[i:] + t[:i]) for i in range(3)) for t in corners if len(set(t)) == 3
    }


def test_grid_strip_has_the_grid_triangles():
    strip = triangles(grid_strip(4, 5), True)
    assert strip == triangles(grid_triangles(4, 5), False)


def test_terrain_hit():
    heights = np.zeros((11, 11), np.float32)
    heights[:, 6:] = 4
    assert terrain_hit(heights, (2, 10, 3), (0, -1, 0)) == pytest.approx((2, 0, 3))
    assert terrain_hit(heights, (8, 10, 3), (0, -1, 0)) == pytest.approx((8, 4, 3))
    assert terrain_hit(heights, (0, 2, 3), (1, 0, 0)) == pytest.approx((5.5, 2, 3))
    assert terrain_hit(heights, (2, 10, 3), (0, 1, 0)) is None
    assert terrain_hit(heights, (20, 10, 3), (1, -1, 0)) is None


def test_terrain_hit_edge_cases():
    flat = np.full((513, 513), 3, np.float32)
    assert terrain_hit(flat, (512, 10, 256), (0, -1, 0)) == pytest.approx((512, 3, 256))
    hit = terrain_hit(flat, (256, 64, 512), (0, -28, -96))
    assert hit == pytest.approx((256, 3, 512 - 61 * 96 / 28))
    ridge = np.zeros((129, 129), np.float32)
    ridge[:, 64] = 10
    assert terrain_hit(ridge, (0, 9, 32), (1, 0, 0)) == pytest.approx((63.9, 9, 32))
    steep = np.full((129, 129), 10, np.float32)
    steep[1, 0] = 0
    for scale in (0.5, 1, 2):
        direction = (2**-20 * scale, -100 * scale, -(2**-20) * scale)
        assert terrain_hit(steep, (2**-10, 4096, 1 - 2**-10), direction) is not None


def test_terrain_point_takes_the_scaled_scene(application):
    terrain = Terrain(np.full((5, 5), 3, np.float32), None, (0, 1, 0))
    options = ViewerOptions(terrain, False, 2.0, 0)
    point = options.terrainPoint(QVector3D(1, 20, 2), QVector3D(1, 10, 2))
    assert (point.x(), point.y(), point.z()) == pytest.approx((1, 3, 2))
    assert options.terrainPoint(QVector3D(1, 20, 2), QVector3D(1, 30, 2)) is None


def test_light_shines_away_from_sun():
    light = light_rotation((0.0, 2.0, 0.0)).rotatedVector(QVector3D(0, 0, -1))
    assert light.distanceToPoint(QVector3D(0, -1, 0)) < 1e-6
    light = light_rotation((0.6, 0.8, 0.0)).rotatedVector(QVector3D(0, 0, -1))
    assert light.distanceToPoint(QVector3D(-0.6, -0.8, 0)) < 1e-6


@pytest.mark.parametrize(
    ("span", "count", "step"), [
        (94, 6, 20), (1024, 6, 200), (50, 6, 10), (3, 6, 0.5), (14, 6, 2.5),
    ],
)
def test_tick_step(span, count, step):
    assert tick_step(span, count) == pytest.approx(step)


def test_ticks():
    assert ticks(0, 1024, 200) == [0, 200, 400, 600, 800, 1000]
    assert ticks(10, 104, 20) == [20, 40, 60, 80, 100]
    assert ticks(0, 40, 20) == [0, 20, 40]


def lattice_labels(result, axis: str) -> list[str]:
    side = {"height": lambda label: label["x"] < 0, "x": lambda label: label["z"] > 1024}
    return [label["text"] for label in result.labels if side[axis](label)]


@pytest.mark.parametrize(
    ("height_scale", "levels"), [
        (1, ["0", "100", "200"]),
        (2, ["0", "50", "100", "150"]),
        (5, ["0", "20", "40", "60", "80", "100", "120"]),
    ],
)
def test_lattice_cells_are_cubes_once_scaled(height_scale, levels):
    heights = np.full((1025, 1025), 30, np.float32)
    heights[100, 100] = 104
    result = lattice(Terrain(heights, 12.0, (0, 1, 0)), height_scale)
    assert lattice_labels(result, "height") == levels
    # 100 units wide at every scale, the height step times the scale
    assert lattice_labels(result, "x") == [str(x) for x in range(0, 1001, 100)]
    points = result.segments.reshape(-1, 3)
    np.testing.assert_allclose(points.min(axis=0), [0, 0, 0])
    np.testing.assert_allclose(points.max(axis=0), [1024, float(levels[-1]), 1024])


def test_lattice_with_chosen_step():
    heights = np.full((1025, 1025), 30, np.float32)
    heights[100, 100] = 104
    result = lattice(Terrain(heights, None, (0, 1, 0)), 5, 10)
    levels = lattice_labels(result, "height")
    # 30 to 104 in steps of 10, labels thinned to at most 12
    assert levels[0] == "30" and levels[-1] == "110" and len(levels) <= 12
    # cubes 10 * 5 = 50 wide, every other one labelled
    assert lattice_labels(result, "x") == [str(x) for x in range(0, 1001, 100)]


def map_options(height_scale: float, grid_step: float) -> ViewerOptions:
    return ViewerOptions(
        Terrain(np.zeros((1025, 1025), np.float32), None, (0, 1, 0)),
        True, height_scale, grid_step,
    )


def test_grid_steps_too_dense_are_disabled(application):
    steps = {step["text"]: step["enabled"] for step in map_options(2, 0).gridSteps}
    # 1024 / (20 * 2) is more than 24 cubes along a side
    assert steps == {
        "Auto": True, "5": False, "10": False, "20": False,
        "25": True, "50": True, "100": True, "200": True,
    }


def test_disabled_grid_step_is_refused(application):
    options = map_options(2, 0)
    options.gridStep = 10
    assert options.gridStep == 0
    options.gridStep = 25
    assert options.gridStep == 25


def test_grid_step_coarsens_with_height_scale(application):
    options = map_options(5, 10)
    assert options.gridStep == 10
    options.heightScale = 2
    assert options.gridStep == 25
    options.heightScale = 1
    assert options.gridStep == 50


def test_grid_steps_with_too_many_levels_are_disabled(application):
    heights = np.zeros((257, 257), np.float32)
    heights[0, 0] = 2000
    options = ViewerOptions(Terrain(heights, None, (0, 1, 0)), True, 5, 5)
    # 2000 / 5 is more than MAX_LATTICE_LEVELS levels
    assert options.gridStep == 10
    assert [step["enabled"] for step in options.gridSteps[1:3]] == [False, True]


def test_unknown_saved_grid_step_falls_back_to_auto(application):
    assert map_options(2, 7).gridStep == 0


def test_lattice_counted_from_water():
    heights = np.full((1025, 1025), 30, np.float32)
    heights[0, 0] = 10
    heights[100, 100] = 104
    result = lattice(Terrain(heights, 24.0, (0, 1, 0)), 5, 20, origin=24.0)
    assert lattice_labels(result, "height") == ["-20", "0", "20", "40", "60", "80"]
    # the water surface is one of the levels
    assert 24.0 in result.segments[:, :, 1]
    assert (result.bottom, result.top) == (4.0, 104.0)


def test_from_water_needs_water(application):
    options = ViewerOptions(
        Terrain(np.zeros((17, 17), np.float32), None, (0, 1, 0)), True, 1, 0, from_water=True,
    )
    assert options.fromWater is False
    options.fromWater = True
    assert options.fromWater is False
    assert options.heightOrigin == 0


def test_from_water_rebuilds_lattice(application):
    options = ViewerOptions(
        Terrain(np.full((17, 17), 30, np.float32), 24.0, (0, 1, 0)), True, 1, 0,
    )
    absolute = options.latticeLabels
    options.fromWater = True
    assert options.heightOrigin == 24.0
    assert options.latticeLabels != absolute


def test_lattice_covers_water():
    heights = np.full((513, 513), 30, np.float32)
    result = lattice(Terrain(heights, 2.0, (0, 1, 0)), 5)
    assert result.bottom <= 2 < 30 <= result.top


def test_lattice_on_flat_map():
    result = lattice(Terrain(np.full((17, 17), 7, np.float32), None, (0, 1, 0)), 1)
    assert result.top > result.bottom


def test_lattice_levels_are_bounded():
    heights = np.array([[0, 0], [0, 65535]], np.float32)
    result = lattice(Terrain(heights, None, (0, 1, 0)), 1)
    assert np.unique(result.segments[:, :, 1]).size <= MAX_LATTICE_LEVELS + 1


@pytest.fixture
def settings(mocker):
    mocker.patch.object(
        config.Settings, "get", side_effect=lambda key, default=None, type=str: default,
    )
    return mocker.patch.object(config.Settings, "set")


PROPS = [
    MapProp("/env/evergreen/props/rocks/Rock01_prop.bp", 4.0, 4.0),
    MapProp("/env/evergreen/props/trees/groups/Pine06_GroupA_prop.bp", 12.0, 8.0),
]


WRECKS = [Wreck("uel0202", 8.0, 4.0, optional=False), Wreck("xxx0000", 2.0, 2.0, optional=True)]


class PreviewOnlySource:
    textures_available = False

    def __init__(self, preview: QImage) -> None:
        self.preview = preview


def make_viewer(
    props: list[MapProp] | None = None,
    wrecks: list[Wreck] | None = None,
    detail: bool = False,
    markers: list[dict] | None = None,
) -> MapViewer3D:
    texture = QImage(16, 16, QImage.Format.Format_RGBA8888)
    texture.fill(QColor("green"))
    terrain = Terrain(np.zeros((17, 17), np.float32), 5.0, (0.6, 0.8, 0.0))
    source = PreviewOnlySource(texture) if detail else None
    return MapViewer3D(terrain, texture, None, props, wrecks, source, markers)


def test_wreck_markers(application):
    heights = np.arange(17 * 17, dtype=np.float32).reshape(17, 17)
    pillar, unknown = wreck_markers(WRECKS, heights)
    assert (pillar["x"], pillar["y"], pillar["z"]) == (8.0, 4 * 17 + 8, 4.0)
    assert pillar["icon"] == "image://units/uel0202"
    assert pillar["text"] == "x 8   z 4   wreck: T2 Heavy Tank: Pillar"
    assert not pillar["optional"]
    assert unknown["icon"] == ""
    assert unknown["text"] == "x 2   z 2   wreck: xxx0000   (only with some lobby options)"


POSITIONS = {
    "army": {"ARMY_1": QPointF(4, 5), "ARMY_2": QPointF(12, 12)},
    "mass": {1: QPointF(2, 3)},
    "hydro": {1: QPointF(6, 7)},
}


def test_map_markers_without_armies():
    heights = np.arange(17 * 17, dtype=np.float32).reshape(17, 17)
    hydro, mass, army, _ = map_markers(POSITIONS, None, heights)
    assert (mass["x"], mass["y"], mass["z"]) == (2, 3 * 17 + 2, 3)
    assert mass["icon"] == "image://mapicons/mass"
    assert mass["text"] == "x 2   z 3   mass"
    assert hydro["icon"] == "image://mapicons/hydro"
    assert army["icon"] == "image://mapicons/army"
    assert army["label"] == ""


def test_map_markers_of_game_armies():
    armies = {"ARMY_2": {"PlayerName": "Bob", "hexcolor": "#2060ff"}}
    *_, army = map_markers(POSITIONS, armies, np.zeros((17, 17), np.float32))
    assert army["icon"] == "image://mapicons/army/2060ff"
    assert army["label"] == "Bob"
    assert army["text"] == "x 12   z 12   ARMY_2: Bob"


def test_map_viewer_loads_wreck_icons(application, settings, caplog):
    viewer = make_viewer(wrecks=WRECKS)
    assert viewer.loaded()
    icons = [
        item for item in viewer.rootObject().childItems()
        if item.property("source") is not None and not item.property("source").isEmpty()
    ]
    assert len(icons) == 1
    assert icons[0].property("implicitWidth") == 64
    assert not caplog.records
    viewer.deleteLater()


@pytest.mark.parametrize(
    ("blueprint", "kind", "name"), [
        ("/env/evergreen/props/rocks/Rock01_prop.bp", "rock", "rock01"),
        ("/env/tundra/props/IceRockSm01_prop.bp", "rock", "icerocksm01"),
        ("/env/evergreen/props/trees/groups/Pine06_GroupA_prop.bp", "tree", "pine06_groupa"),
        ("/env/evergreen/props/logs/Log01_prop.bp", "tree", "log01"),
        ("/env/tundra/props/Iceberg01_prop.bp", "other", "iceberg01"),
    ],
)
def test_prop_kind_and_name(blueprint, kind, name):
    assert prop_kind(blueprint) == kind
    assert prop_name(blueprint) == name


def test_prop_markers(application):
    heights = np.full((17, 17), 3.0, np.float32)
    markers = PropMarkers(PROPS, heights)
    # 4 faces of 3 vertices with position and colour per prop
    data = np.frombuffer(bytes(markers.geometry.vertexData()), np.float32).reshape(-1, 7)
    assert len(data) == len(PROPS) * 12
    assert data[:, 1].min() == 3.0
    assert markers.nameAt(4.0, 4.05) == "rock: rock01"
    assert markers.nameAt(12.0, 8.0) == "tree: pine06_groupa"
    assert markers.nameAt(8.0, 15.0) == ""
    markers.set_props([])
    assert markers.empty and not markers.geometry.vertexData() and markers.nameAt(4.0, 4.0) == ""


def test_map_viewer_loads_with_props(application, settings, caplog):
    viewer = make_viewer(PROPS)
    assert viewer.loaded()
    assert viewer.props is not None
    assert not caplog.records
    viewer.deleteLater()


def test_map_viewer_without_props(application, settings, qtlog):
    for props in (None, []):
        viewer = make_viewer(props)
        assert viewer.props is None
        assert viewer.rootObject().property("props") is None
        viewer.deleteLater()
    assert not [record.message for record in qtlog.records]


def test_map_viewer_loads_marker_icons(application, settings, qtlog):
    armies = {"ARMY_1": {"PlayerName": "Alice", "hexcolor": "#e01010"}}
    markers = map_markers(POSITIONS, armies, np.zeros((17, 17), np.float32))
    viewer = make_viewer(markers=markers)
    assert viewer.loaded()
    assert len(viewer.rootObject().property("markers")) == 3
    for kind in ("mass", "hydro", "army/e01010"):
        pixmap, _ = viewer._map_icon_provider.requestPixmap(kind, QSize())
        assert not pixmap.isNull()
    assert not [record.message for record in qtlog.records]
    viewer.deleteLater()


def test_map_viewer_loads(application, settings, caplog):
    viewer = make_viewer()
    assert viewer.loaded()
    assert not caplog.records
    viewer.deleteLater()


def test_map_viewer_loads_with_detail(application, settings, qtlog):
    viewer = make_viewer(detail=True)
    assert viewer.loaded()
    assert viewer.rootObject().property("detail") is viewer.detail
    assert not viewer.rootObject().property("gameLighting")
    viewer.detail.textureSize = 4096
    viewer.show()
    viewer.close()
    settings.assert_any_call(DETAIL_SETTING, 0)
    settings.assert_any_call(TEXTURE_SIZE_SETTING, 4096)
    assert not [record.message for record in qtlog.records]
    viewer.deleteLater()


def test_height_scale_rebuilds_lattice(application, settings):
    viewer = make_viewer()
    before = viewer.options.latticeLabels
    viewer.options.heightScale = 5.0
    assert viewer.options.latticeLabels != before
    assert viewer.rootObject().property("heightScale") == 5.0
    viewer.deleteLater()


def test_map_viewer_saves_settings_on_close(application, settings):
    viewer = make_viewer()
    assert viewer.options.showAxes is True
    assert viewer.options.heightScale == 1.0
    viewer.options.showAxes = False
    viewer.options.heightScale = 3.5
    viewer.options.gridStep = 5
    viewer.options.fromWater = True
    viewer.options.showProps = False
    viewer.options.showWrecks = False
    # only a shown window gets a close event
    viewer.show()
    viewer.close()
    settings.assert_any_call(AXES_SETTING, False)
    settings.assert_any_call(HEIGHT_SCALE_SETTING, 3.5)
    settings.assert_any_call(GRID_STEP_SETTING, 5)
    settings.assert_any_call(FROM_WATER_SETTING, True)
    settings.assert_any_call(PROPS_SETTING, False)
    settings.assert_any_call(WRECKS_SETTING, False)
    viewer.deleteLater()
