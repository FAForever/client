import math
import struct
import zipfile

import numpy as np
import pytest
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QImage
from PyQt6.QtGui import QQuaternion
from PyQt6.QtGui import QVector3D

from src import config
from src.fa.maps_.gamefiles import GameFiles
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.propmodels import CUT
from src.fa.maps_.propmodels import LodFiles
from src.fa.maps_.propmodels import PropModelLayer
from src.fa.maps_.propmodels import euler_angles
from src.fa.maps_.propmodels import load_prop_models
from src.fa.maps_.propmodels import parse_lua_table
from src.fa.maps_.propmodels import prop_lods
from src.fa.maps_.propmodels import read_scm
from src.fa.maps_.props import MapProp
from src.fa.maps_.props import read_map_props
from src.fa.maps_.scmap import Surface
from src.fa.maps_.surfacebake import Detail
from src.fa.maps_.viewer3d import DETAIL_SETTING
from src.fa.maps_.viewer3d import PROPS_SETTING
from src.fa.maps_.viewer3d import MapViewer3D

TREE = "/env/trees/pine_prop.bp"
TREE_BLUEPRINT = b"""
PropBlueprint {
    -- a comment
    # another one
    Display = {
        Mesh = {
            LODs = {
                { LODCutoff = 40, ShaderName = 'NormalMappedAlpha' },
                {
                    LODCutoff = 200,
                    ShaderName = "VertexNormal",
                    AlbedoName = "../card_albedo.dds",
                    MeshName = '/meshes/card.scm',
                },
                { ShaderName = 'Shield' },
            },
        },
        UniformScale = 0.5,
    },
    Audio = { Destroyed = Sound { Bank = 'Explosions', Cue = "Tree" } },
    Categories = { "RECLAIMABLE", 'OBSTRUCTSBUILDING' },
    ["Odd key"] = -1.5e1,
    Ready = true,
}
"""


def test_parse_lua_table():
    table = parse_lua_table(TREE_BLUEPRINT.decode())
    assert table["Display"]["UniformScale"] == 0.5
    assert table["Display"]["Mesh"]["LODs"][2]["MeshName"] == "/meshes/card.scm"
    assert table["Audio"]["Destroyed"] == {"Bank": "Explosions", "Cue": "Tree"}
    assert table["Categories"] == {1: "RECLAIMABLE", 2: "OBSTRUCTSBUILDING"}
    assert table["Odd key"] == -15
    assert table["Ready"] is True


def test_parse_lua_table_integral_keys():
    table = parse_lua_table("Bp { LODs = { [1] = { ShaderName = 'Unit' } }, [2.5] = 3 }")
    assert table == {"LODs": {1: {"ShaderName": "Unit"}}, 2.5: 3}
    files = Files({"/a/x_prop.bp": b"Bp { Display = { Mesh = { LODs = { [1] = {} } } } }"})
    assert len(prop_lods(files, "/a/x_prop.bp")[1]) == 1


@pytest.mark.parametrize("text", ["Bp { A = }", "Bp { A = 1 B = 2 }", "Bp { A = 1 ~ }"])
def test_parse_lua_table_rejects_broken_text(text):
    with pytest.raises(ValueError):
        parse_lua_table(text)


class Files:
    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = {path.lower(): data for path, data in files.items()}

    def read(self, path: str) -> bytes | None:
        return self._files.get(path.lower())


def test_prop_lods_names_missing_files_like_the_engine():
    scale, lods = prop_lods(Files({TREE: TREE_BLUEPRINT}), TREE)
    assert scale == 0.5
    assert lods == [
        LodFiles("/env/trees/pine_lod0.scm", "/env/trees/pine_albedo.dds", "NormalMappedAlpha", 40),
        LodFiles("/meshes/card.scm", "/env/card_albedo.dds", "VertexNormal", 200),
        LodFiles("/env/trees/pine_lod2.scm", "/env/trees/pine_albedo.dds", "Shield", 1000),
    ]


def test_prop_lods_of_a_mesh_blueprint():
    files = Files({
        "/env/rocks/rock_prop.bp": b"Bp { Display = { MeshBlueprint = 'rock_mesh.bp' } }",
        "/env/rocks/rock_mesh.bp": b"MeshBlueprint { LODs = { { ShaderName = 'Unit' } } }",
    })
    scale, lods = prop_lods(files, "/env/rocks/rock_prop.bp")
    assert scale == 1.0
    rock = "/env/rocks/rock"
    assert lods == [LodFiles(f"{rock}_lod0.scm", f"{rock}_albedo.dds", "Unit", 1000)]


def test_prop_lods_with_broken_numbers():
    blueprint = b"Bp { Display = { UniformScale = 'x', Mesh = { LODs = { { LODCutoff = {} } } } } }"
    scale, lods = prop_lods(Files({TREE: blueprint}), TREE)
    assert scale == 1.0 and lods[0].cut_off == 1000


def test_prop_lods_without_blueprint():
    assert prop_lods(Files({}), TREE) == (1.0, [])


def scm_bytes(positions: list[tuple[float, float, float]], indices: list[int]) -> bytes:
    vertices = b"".join(
        struct.pack("<16f4B", *position, 0, 1, 0, *[0] * 6, i / 4, 0.5, 0, 0, 0, 0, 0, 0)
        for i, position in enumerate(positions)
    )
    header = struct.pack(
        "<4s11I", b"MODL", 5, 0, 0, 48, 0, len(positions), 48 + len(vertices),
        len(indices), 0, 0, 0,
    )
    return header + vertices + struct.pack(f"<{len(indices)}H", *indices)


TRIANGLE = scm_bytes([(0, 0, 0), (1, 0, 0), (0, 2, 1)], [0, 1, 2])


def test_read_scm():
    vertices, indices = read_scm(TRIANGLE)
    assert vertices.tolist()[2] == [0, 2, 1, 0, 1, 0, 0.5, 0.5]
    assert indices.tolist() == [0, 1, 2]


@pytest.mark.parametrize(
    "data", [
        b"", TRIANGLE[:-2], b"MODX" + TRIANGLE[4:], scm_bytes([(0, 0, 0)], [0, 1, 0]),
        scm_bytes([(0, 0, 0)], [0, 0]),
    ],
)
def test_read_scm_rejects_broken_meshes(data):
    assert read_scm(data) is None


def test_euler_angles_are_qts():
    angles = [(10, 20, 30), (-40, 170, 5), (80, -60, -120), (90, 30, 20), (-90, 10, 50)]
    rotations = np.array([
        np.array(QQuaternion.fromEulerAngles(*a).toRotationMatrix().data()).reshape(3, 3).T
        for a in angles
    ])
    for got, rotation in zip(euler_angles(rotations), rotations):
        turned = QQuaternion.fromEulerAngles(*got).toRotationMatrix().data()
        np.testing.assert_allclose(np.array(turned).reshape(3, 3).T, rotation, atol=1e-3)


def dds_bytes(color: tuple[int, int, int, int]) -> bytes:
    header = bytearray(128)
    header[:4] = b"DDS "
    struct.pack_into("<IIII", header, 4, 124, 0, 4, 4)
    struct.pack_into("<I", header, 28, 1)
    struct.pack_into("<II", header, 76, 32, 0x41)
    struct.pack_into("<5I", header, 88, 32, 0xFF0000, 0xFF00, 0xFF, 0xFF000000)
    pixel = bytes((color[2], color[1], color[0], color[3]))
    return bytes(header) + pixel * 16


GAME_FILES = {
    TREE: TREE_BLUEPRINT,
    "/env/trees/pine_lod0.scm": TRIANGLE,
    "/env/trees/pine_albedo.dds": dds_bytes((0, 200, 0, 255)),
    "/env/trees/pine_lod2.scm": TRIANGLE,
    "/meshes/card.scm": b"broken",
}


def tree(x: float, z: float, angle: float = 0, mirrored: bool = False) -> MapProp:
    cos, sin = math.cos(angle), math.sin(angle)
    x_axis = (-cos, 0.0, sin) if mirrored else (cos, 0.0, -sin)
    return MapProp(TREE, x, z, 3.0, (x_axis, (0.0, 2.0, 0.0), (sin, 0.0, cos)), (1.0, 1.0, 2.0))


def test_load_prop_models():
    props = [tree(1, 2), tree(5, 6, math.pi / 2, mirrored=True)]
    models = load_prop_models(props, Files(GAME_FILES))
    kind, = models.kinds
    assert kind.blueprint == TREE.lower()
    assert [(lod.alpha_ref, lod.blend, lod.cut_off) for lod in kind.lods] == [(CUT, False, 40)]
    assert models.textures["/env/trees/pine_albedo.dds"][0, 0].tolist() == [0, 200, 0, 255]
    assert kind.positions.tolist() == [[1, 3, 2], [5, 3, 6]]
    np.testing.assert_allclose(kind.scales, [[0.5, 1, 1], [-0.5, 1, 1]])
    assert (np.linalg.det(kind.rotations) > 0).all()
    np.testing.assert_allclose(kind.rotations[0], np.eye(3), atol=1e-6)
    assert kind.low.tolist() == [0, 0, 0] and kind.high.tolist() == [1, 2, 1]


def test_load_prop_models_bound_every_detail_level():
    lods = b"{ ShaderName = 'Unit' }, { ShaderName = 'Unit' }"
    blueprint = b"Bp { Display = { Mesh = { LODs = { " + lods + b" } } } }"
    wide = scm_bytes([(0, 0, 0), (3, 0, 0), (0, 1, 1)], [0, 1, 2])
    files = Files({
        TREE: blueprint, "/env/trees/pine_lod0.scm": TRIANGLE, "/env/trees/pine_lod1.scm": wide,
    })
    kind, = load_prop_models([tree(1, 2)], files).kinds
    assert kind.low.tolist() == [0, 0, 0] and kind.high.tolist() == [3, 2, 1]


def test_load_prop_models_can_be_cancelled():
    assert load_prop_models([tree(1, 2)], Files(GAME_FILES), lambda: True) is None


def test_read_map_props_takes_their_place(tmp_path):
    path = tmp_path / "map.scmap"
    values = (1, 2, 3, 0, 0, -1, 0, 1, 0, 1, 0, 0, 0.5, 0.5, 0.5)
    record = b"/env/a/rock_prop.bp\x00" + struct.pack("<15f", *values)
    path.write_bytes(b"header" + struct.pack("<I", 1) + record)
    prop, = read_map_props(str(path))
    assert (prop.x, prop.y, prop.z) == (1, 2, 3)
    assert prop.axes == ((0, 0, -1), (0, 1, 0), (1, 0, 0)) and prop.scale == (0.5, 0.5, 0.5)


class Source:
    textures_available = True

    def __init__(self, archive: str) -> None:
        self._archive = archive
        self.preview = QImage(4, 4, QImage.Format.Format_RGBA8888)
        self.preview.fill(QColor("green"))

    def files(self) -> GameFiles:
        return GameFiles("", [self._archive])

    def surface(self) -> Surface:
        black = (0, 0, 0)
        return Surface("", 1.2, (0, 2, 0), black, (1, 1, 1), black, [], [], (None, None))

    def bake(self, detail, size, cancelled):
        return np.full((8, 8, 4), 255, np.uint8)


@pytest.fixture
def source(tmp_path) -> Source:
    archive = tmp_path / "env.nx2"
    with zipfile.ZipFile(archive, "w") as file:
        for path, data in GAME_FILES.items():
            file.writestr(path.lstrip("/"), data)
    return Source(str(archive))


def test_prop_model_layer(application, qtbot, source):
    layer = PropModelLayer([tree(1, 2), tree(5, 6)], source)
    qtbot.waitUntil(lambda: layer.ready)
    model, = layer.models
    assert model["nearest"] == 0 and model["farthest"] > 1e6 and model["alphaRef"] == CUT
    assert model["instances"].toLocalFile().endswith(".xml")
    assert layer.sunDirection == QVector3D(0, 1, 0) and layer.lightingMultiplier == 1.2
    hit = layer.propAt(QVector3D(1.25, 50, 2.5), QVector3D(1.25, 40, 2.5), 1.0)
    assert hit["text"] == "tree: pine" and (hit["x"], hit["z"]) == (1, 2)
    assert hit["distance"] == pytest.approx(50 - 5)
    hit = layer.propAt(QVector3D(1.25, 50, 2.5), QVector3D(1.25, 40, 2.5), 3.0)
    assert hit["distance"] == pytest.approx(50 - 11)
    assert layer.propAt(QVector3D(3, 50, 4), QVector3D(3, 40, 4), 1.0) is None
    edge = layer.propAt(QVector3D(1.5, 50, 2.5), QVector3D(1.5, 40, 2.5), 1.0)
    assert edge["distance"] == pytest.approx(45)


def test_prop_model_layer_without_models(application, qtbot, source):
    layer = PropModelLayer([MapProp("/env/missing_prop.bp", 1, 2)], source)
    qtbot.waitUntil(lambda: layer._future is None)
    assert not layer.ready and layer.propAt(QVector3D(), QVector3D(0, -1, 0), 1.0) is None


def test_viewer_draws_prop_models(application, qtbot, qtlog, mocker, source):
    def setting(key, default=None, type=str):
        return {DETAIL_SETTING: Detail.RELIEF, PROPS_SETTING: True}.get(key, default)

    mocker.patch.object(config.Settings, "get", side_effect=setting)
    mocker.patch.object(config.Settings, "set")
    terrain = Terrain(np.zeros((9, 9), np.float32), None, (0, 1, 0))
    rock = MapProp("/env/rocks/missing_prop.bp", 6, 6)
    viewer = MapViewer3D(terrain, source.preview, None, [tree(4, 4), rock], None, source)
    qtbot.waitUntil(lambda: viewer.prop_models.ready)
    viewer.show()
    assert viewer.rootObject().property("propModelsShown")
    assert viewer.prop_models.without_models == [rock] and not viewer.props.empty
    assert viewer.props.nameAt(6, 6) == "rock: missing" and viewer.props.nameAt(4, 4) == ""
    assert not viewer.grabWindow().isNull()
    assert not [record.message for record in qtlog.records]
    viewer.close()
    viewer.deleteLater()
