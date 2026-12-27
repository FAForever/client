import math
from typing import NamedTuple

from PyQt6.QtCore import QByteArray
from PyQt6.QtGui import QVector3D
from PyQt6.QtQuick3D import QQuick3DGeometry
lazy import numpy as np

COARSE_GRID_SIZE = 257
FINE_GRID_SIZE = 1025
DECAL_VERTEX_FLOATS = 11


class TerrainMesh(NamedTuple):
    vertices: np.ndarray
    indices: np.ndarray
    step: int


def grid_step(heights: np.ndarray, max_size: int) -> int:
    cells = max(heights.shape) - 1
    return 1 << max(0, math.ceil(math.log2(cells / (max_size - 1))))


def grid_triangles(rows: int, cols: int, first: int = 0) -> np.ndarray:
    """Two triangles per cell of a grid of vertices, split the same way everywhere."""
    index = np.arange(first, first + rows * cols, dtype=np.uint32).reshape(rows, cols)
    top_left, top_right = index[:-1, :-1], index[:-1, 1:]
    bottom_left, bottom_right = index[1:, :-1], index[1:, 1:]
    return np.stack(
        (top_left, bottom_left, top_right, top_right, bottom_left, bottom_right),
        axis=-1,
    ).ravel()


def terrain_mesh(heights: np.ndarray, max_size: int) -> TerrainMesh:
    step = grid_step(heights, max_size)
    heights = heights[::step, ::step]
    rows, cols = heights.shape
    z, x = np.mgrid[0:rows, 0:cols].astype(np.float32)
    dz, dx = np.gradient(heights, step)
    normals = np.dstack((-dx, np.ones_like(heights), -dz))
    normals /= np.linalg.norm(normals, axis=2, keepdims=True)
    vertices = np.dstack((
        x * step, heights, z * step,
        normals,
        x / (cols - 1), z / (rows - 1),
    )).astype(np.float32).reshape(-1, 8)
    return TerrainMesh(vertices, grid_triangles(rows, cols), step)


class MeshBytes(NamedTuple):
    vertices: QByteArray
    indices: QByteArray
    low: tuple[float, float, float]
    high: tuple[float, float, float]


def qbytes(array: np.ndarray) -> QByteArray:
    if not array.size:
        return QByteArray()
    return QByteArray(memoryview(np.ascontiguousarray(array)).cast("B"))


def mesh_bytes(vertices: np.ndarray, indices: np.ndarray) -> MeshBytes:
    positions = vertices[:, :3]
    low = positions.min(axis=0) if len(positions) else np.zeros(3)
    high = positions.max(axis=0) if len(positions) else np.zeros(3)
    return MeshBytes(
        qbytes(vertices.astype(np.float32, copy=False)),
        qbytes(indices.astype(np.uint32, copy=False)),
        tuple(low.tolist()),
        tuple(high.tolist()),
    )


class _MeshGeometry(QQuick3DGeometry):
    def set_mesh(self, mesh: MeshBytes) -> None:
        self.setVertexData(mesh.vertices)
        self.setIndexData(mesh.indices)
        self.setBounds(QVector3D(*mesh.low), QVector3D(*mesh.high))
        self.update()


class TerrainGeometry(_MeshGeometry):
    def __init__(self, mesh: MeshBytes) -> None:
        super().__init__()
        attribute = QQuick3DGeometry.Attribute
        f32 = attribute.ComponentType.F32Type
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(8 * 4)
        self.addAttribute(attribute.Semantic.PositionSemantic, 0, f32)
        self.addAttribute(attribute.Semantic.NormalSemantic, 12, f32)
        self.addAttribute(attribute.Semantic.TexCoord0Semantic, 24, f32)
        self.addAttribute(attribute.Semantic.IndexSemantic, 0, attribute.ComponentType.U32Type)
        self.set_mesh(mesh)


class DecalGeometry(_MeshGeometry):
    """
    Vertices with their position, place on their decal (UV0), its tile in an atlas (color)
    and its cut-off and near cut-off (UV1).
    """

    def __init__(self, mesh: MeshBytes | None = None) -> None:
        super().__init__()
        attribute = QQuick3DGeometry.Attribute
        f32 = attribute.ComponentType.F32Type
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(DECAL_VERTEX_FLOATS * 4)
        self.addAttribute(attribute.Semantic.PositionSemantic, 0, f32)
        self.addAttribute(attribute.Semantic.TexCoord0Semantic, 12, f32)
        self.addAttribute(attribute.Semantic.ColorSemantic, 20, f32)
        self.addAttribute(attribute.Semantic.TexCoord1Semantic, 36, f32)
        self.addAttribute(attribute.Semantic.IndexSemantic, 0, attribute.ComponentType.U32Type)
        if mesh is not None:
            self.set_mesh(mesh)
