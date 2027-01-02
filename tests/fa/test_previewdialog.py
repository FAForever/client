import struct
from functools import partial

import numpy as np
import pytest
from PyQt6.QtCore import QPointF
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWidgets import QWidget

from src import config
from src.fa.maps_ import heightmap
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.preview import create_large_preview
from src.fa.maps_.previewdialog import COORDINATES_SETTING
from src.fa.maps_.previewdialog import FROM_WATER_SETTING
from src.fa.maps_.previewdialog import HILLSHADE_SETTING
from src.fa.maps_.previewdialog import OPEN_3D_SETTING
from src.fa.maps_.previewdialog import MapPreviewDialog
from src.fa.maps_.previewdialog import levels_text
from src.fa.maps_.previewdialog import show_map_preview


def hillshade_enabled(key, default=None, type=str):
    return True if key == HILLSHADE_SETTING else default


TERRAIN = Terrain(np.zeros((5, 5), np.float32), None, (0, 1, 0))


def test_hillshade_checkbox_rerenders_and_persists(application, mocker, tmp_path):
    mocker.patch.object(config.Settings, "get", side_effect=hillshade_enabled)
    set_setting = mocker.patch.object(config.Settings, "set")
    mocker.patch("src.fa.maps_.previewdialog.read_terrain", return_value=TERRAIN)
    (tmp_path / "map.scmap").touch()
    render = mocker.Mock(return_value=QPixmap(8, 8))

    dialog = MapPreviewDialog(render, str(tmp_path))
    assert dialog.hillshade_checkbox.isChecked()
    render.assert_called_once()
    assert render.call_args.kwargs["relief"] is TERRAIN.heights

    dialog.hillshade_checkbox.setChecked(False)
    assert render.call_args.kwargs["relief"] is None
    set_setting.assert_called_once_with(HILLSHADE_SETTING, False)


@pytest.mark.parametrize("size", [4, 0], ids=["valid", "malformed"])
def test_terrain_is_read_once(application, mocker, tmp_path, size):
    mocker.patch.object(config.Settings, "get", side_effect=hillshade_enabled)
    mocker.patch.object(config.Settings, "set")
    (tmp_path / "map.scmap").write_bytes(
        bytes(30) + struct.pack("<iiiif", 0, 53, size, size, 1 / 128) + bytes(25 * 2),
    )
    read_heights = mocker.spy(heightmap, "_read_heights")
    dialog = MapPreviewDialog(partial(create_large_preview, str(tmp_path)), str(tmp_path))
    dialog.hillshade_checkbox.setChecked(False)
    dialog.hillshade_checkbox.setChecked(True)
    dialog.coordinates_checkbox.toggle()
    read_heights.assert_called_once()


def test_3d_view_button_needs_scmap(application, mocker, tmp_path):
    mocker.patch.object(config.Settings, "get", side_effect=hillshade_enabled)
    render = mocker.Mock(return_value=QPixmap(8, 8))
    assert MapPreviewDialog(render, None).view_3d_button.isHidden()
    assert MapPreviewDialog(render, str(tmp_path / "missing")).view_3d_button.isHidden()
    assert MapPreviewDialog(render, str(tmp_path)).view_3d_button.isHidden()
    (tmp_path / "map.scmap").touch()
    assert not MapPreviewDialog(render, str(tmp_path)).view_3d_button.isHidden()


def test_unreadable_wrecks_are_skipped(application, mocker, tmp_path):
    mocker.patch.object(config.Settings, "get", side_effect=hillshade_enabled)
    mocker.patch("src.fa.maps_.previewdialog.read_map_wrecks", side_effect=ValueError)
    (tmp_path / "map_save.lua").touch()
    dialog = MapPreviewDialog(mocker.Mock(return_value=QPixmap(8, 8)), str(tmp_path))
    assert dialog.load_wrecks() == []


def test_unreadable_markers_are_skipped(application, mocker, tmp_path):
    mocker.patch.object(config.Settings, "get", side_effect=hillshade_enabled)
    (tmp_path / "map_save.lua").write_text("['ARMY_1'] = {\n['position'] = VECTOR3( x, y )\n")
    dialog = MapPreviewDialog(mocker.Mock(return_value=QPixmap(8, 8)), str(tmp_path))
    assert dialog.load_positions() == {}


@pytest.mark.parametrize(
    ("height", "water", "from_water", "text"), [
        (30.0, None, False, "height 30.0"),
        (30.0, None, True, "height 30.0"),
        (14.7, 24.0, False, "height 14.7   depth 9.3"),
        (14.7, 24.0, True, "depth 9.3"),
        (36.3, 24.0, True, "height +12.3"),
        (24.0, 24.0, True, "height +0.0"),
    ],
)
def test_levels_text(height, water, from_water, text):
    assert levels_text(height, water, from_water) == text


@pytest.fixture
def map_dialog(application, mocker, tmp_path):
    def make(water: float | None = 24.0, coordinates: bool = True) -> MapPreviewDialog:
        stored = {COORDINATES_SETTING: coordinates, FROM_WATER_SETTING: False}
        mocker.patch.object(
            config.Settings, "get",
            side_effect=lambda key, default=None, type=str: stored.get(key, default),
        )
        mocker.patch.object(config.Settings, "set")
        heights = np.arange(17 * 17, dtype=np.float32).reshape(17, 17)
        mocker.patch(
            "src.fa.maps_.previewdialog.read_terrain",
            return_value=Terrain(heights, water, (0, 1, 0)),
        )
        (tmp_path / "map.scmap").touch()
        return MapPreviewDialog(mocker.Mock(return_value=QPixmap(160, 160)), str(tmp_path))
    return make


def test_readout_maps_preview_pixels_to_map(map_dialog):
    dialog = map_dialog(water=None)
    origin = QPointF(dialog.preview_label.contentsRect().topLeft())
    # a 160 px preview of a 16 unit map: 10 px per unit, height = 17 * z + x
    assert dialog.readout_at(origin + QPointF(80, 40)) == "x 8   z 4   height 76.0"
    assert dialog.readout_at(origin + QPointF(160, 160)) == "x 16   z 16   height 288.0"
    assert dialog.readout_at(origin + QPointF(161, 40)) == ""
    assert not dialog.from_water_checkbox.isEnabled()


def test_readout_from_water(map_dialog):
    dialog = map_dialog(water=24.0)
    origin = QPointF(dialog.preview_label.contentsRect().topLeft())
    assert dialog.readout_at(origin + QPointF(10, 10)) == "x 1   z 1   height 18.0   depth 6.0"
    dialog.from_water_checkbox.setChecked(True)
    assert dialog.readout_at(origin + QPointF(10, 10)) == "x 1   z 1   depth 6.0"
    assert dialog.readout_at(origin + QPointF(10, 20)) == "x 1   z 2   height +11.0"


def test_coordinates_can_be_disabled(map_dialog):
    dialog = map_dialog(coordinates=False)
    origin = QPointF(dialog.preview_label.contentsRect().topLeft())
    assert dialog.readout_at(origin + QPointF(80, 40)) == ""
    assert not dialog.from_water_checkbox.isEnabled()
    dialog.coordinates_checkbox.setChecked(True)
    assert dialog.readout_at(origin + QPointF(80, 40)) == "x 8   z 4   height 76.0"
    config.Settings.set.assert_called_with(COORDINATES_SETTING, True)


@pytest.fixture
def open_3d(mocker):
    def setup(prefer_3d: bool, error: str | None = None):
        stored = {OPEN_3D_SETTING: prefer_3d}
        mocker.patch.object(
            config.Settings, "get",
            side_effect=lambda key, default=None, type=str: stored.get(key, default),
        )
        exec_ = mocker.patch.object(MapPreviewDialog, "exec")
        open_view = mocker.patch.object(MapPreviewDialog, "open_3d_view", return_value=error)
        return exec_, open_view
    return setup


def test_map_preview_opens_2d_by_default(application, mocker, open_3d):
    exec_, open_view = open_3d(prefer_3d=False)
    show_map_preview(mocker.Mock(return_value=QPixmap(8, 8)), None)
    exec_.assert_called_once()
    open_view.assert_not_called()


def test_map_preview_opens_3d_directly(application, mocker, open_3d):
    exec_, open_view = open_3d(prefer_3d=True)
    parent = QWidget()
    show_map_preview(mocker.Mock(return_value=QPixmap(8, 8)), None, parent)
    open_view.assert_called_once_with(None)
    exec_.assert_not_called()


def test_map_preview_falls_back_to_2d(application, mocker, open_3d):
    exec_, open_view = open_3d(prefer_3d=True, error="Could not read this map's terrain.")
    show_map_preview(mocker.Mock(return_value=QPixmap(8, 8)), None)
    open_view.assert_called_once()
    exec_.assert_called_once()


def test_map_preview_3d_belongs_to_open_modal_window(application, mocker, open_3d):
    exec_, open_view = open_3d(prefer_3d=True)
    modal = QWidget()
    modal.winId()
    assert (handle := modal.windowHandle()) is not None
    mocker.patch.object(QApplication, "activeModalWidget", return_value=modal)
    show_map_preview(mocker.Mock(return_value=QPixmap(8, 8)), None, QWidget())
    open_view.assert_called_once_with(handle)
    exec_.assert_not_called()
