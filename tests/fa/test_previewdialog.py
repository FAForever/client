from PyQt6.QtGui import QPixmap

from src import config
from src.fa.maps_.previewdialog import HILLSHADE_SETTING
from src.fa.maps_.previewdialog import MapPreviewDialog


def test_hillshade_checkbox_rerenders_and_persists(application, mocker):
    mocker.patch.object(config.Settings, "get", return_value=True)
    set_setting = mocker.patch.object(config.Settings, "set")
    render = mocker.Mock(return_value=QPixmap(8, 8))

    dialog = MapPreviewDialog(render, None)
    assert dialog.hillshade_checkbox.isChecked()
    render.assert_called_once_with(hillshade=True)

    dialog.hillshade_checkbox.setChecked(False)
    render.assert_called_with(hillshade=False)
    set_setting.assert_called_once_with(HILLSHADE_SETTING, False)


def test_3d_view_button_needs_scmap(application, mocker, tmp_path):
    mocker.patch.object(config.Settings, "get", return_value=True)
    render = mocker.Mock(return_value=QPixmap(8, 8))
    assert MapPreviewDialog(render, None).view_3d_button.isHidden()
    assert MapPreviewDialog(render, str(tmp_path / "missing")).view_3d_button.isHidden()
    assert MapPreviewDialog(render, str(tmp_path)).view_3d_button.isHidden()
    (tmp_path / "map.scmap").touch()
    assert not MapPreviewDialog(render, str(tmp_path)).view_3d_button.isHidden()
