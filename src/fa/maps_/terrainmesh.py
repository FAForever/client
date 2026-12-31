import math
from typing import NamedTuple

from PyQt6.QtCore import QByteArray
from PyQt6.QtGui import QVector3D
from PyQt6.QtQuick3D import QQuick3DGeometry
lazy import numpy as np

COARSE_GRID_SIZE = 257
FINE_GRID_SIZE = 1025
DECAL_VERTEX_FLOATS = 5
PROP_VERTEX_FLOATS = 8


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


def grid_strip(rows: int, cols: int) -> np.ndarray:
    index = np.arange(rows * cols, dtype=np.uint32).reshape(rows, cols)
    pairs = np.stack((index[:-1], index[1:]), axis=-1).reshape(rows - 1, 2 * cols)
    joined = np.concatenate((pairs[:, :1], pairs, pairs[:, -1:]), axis=1)
    return joined.ravel()[1:-1]


def terrain_mesh(heights: np.ndarray, max_size: int, lit: bool = True) -> TerrainMesh:
    step = grid_step(heights, max_size)
    heights = heights[::step, ::step]
    rows, cols = heights.shape
    z, x = np.mgrid[0:rows, 0:cols].astype(np.float32)
    columns = [x * step, heights, z * step]
    if lit:
        dz, dx = np.gradient(heights, step)
        normals = np.dstack((-dx, np.ones_like(heights), -dz))
        normals /= np.linalg.norm(normals, axis=2, keepdims=True)
        columns += [normals, x / (cols - 1), z / (rows - 1)]
    vertices = np.dstack(columns).astype(np.float32).reshape(rows * cols, -1)
    return TerrainMesh(vertices, grid_strip(rows, cols), step)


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
    def __init__(self, mesh: MeshBytes, lit: bool = True) -> None:
        super().__init__()
        attribute = QQuick3DGeometry.Attribute
        f32 = attribute.ComponentType.F32Type
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.TriangleStrip)
        self.setStride((8 if lit else 3) * 4)
        self.addAttribute(attribute.Semantic.PositionSemantic, 0, f32)
        if lit:
            self.addAttribute(attribute.Semantic.NormalSemantic, 12, f32)
            self.addAttribute(attribute.Semantic.TexCoord0Semantic, 24, f32)
        self.addAttribute(attribute.Semantic.IndexSemantic, 0, attribute.ComponentType.U32Type)
        self.set_mesh(mesh)


class DecalGeometry(_MeshGeometry):
    def __init__(self, mesh: MeshBytes | None = None) -> None:
        super().__init__()
        attribute = QQuick3DGeometry.Attribute
        f32 = attribute.ComponentType.F32Type
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(DECAL_VERTEX_FLOATS * 4)
        self.addAttribute(attribute.Semantic.PositionSemantic, 0, f32)
        self.addAttribute(attribute.Semantic.TexCoord0Semantic, 12, f32)
        self.addAttribute(attribute.Semantic.IndexSemantic, 0, attribute.ComponentType.U32Type)
        if mesh is not None:
            self.set_mesh(mesh)


class PropGeometry(_MeshGeometry):
    def __init__(self, mesh: MeshBytes) -> None:
        super().__init__()
        attribute = QQuick3DGeometry.Attribute
        f32 = attribute.ComponentType.F32Type
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(PROP_VERTEX_FLOATS * 4)
        self.addAttribute(attribute.Semantic.PositionSemantic, 0, f32)
        self.addAttribute(attribute.Semantic.NormalSemantic, 12, f32)
        self.addAttribute(attribute.Semantic.TexCoord0Semantic, 24, f32)
        self.addAttribute(attribute.Semantic.IndexSemantic, 0, attribute.ComponentType.U32Type)
        self.set_mesh(mesh)
