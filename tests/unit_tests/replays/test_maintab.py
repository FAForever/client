import numpy as np

from src.replays.replaydetails.tabs import maintab
from src.replays.replaydetails.tabs.maintab import ReplayInfoTab


def replay(mocker, map_folder: str):
    return mocker.Mock(map_folder_name=mocker.Mock(return_value=map_folder), army={})


def test_map_preview_renders_clicked_replay(application, mocker, tmp_path):
    show_map_preview = mocker.patch.object(maintab, "show_map_preview")
    create_large_preview = mocker.patch.object(maintab, "create_large_preview")
    mocker.patch.object(maintab, "folderForMap", side_effect=lambda name: str(tmp_path / name))
    (tmp_path / "clicked").mkdir()
    (tmp_path / "loaded_later").mkdir()
    tab = ReplayInfoTab(mocker.Mock())
    tab.replay = replay(mocker, "clicked")
    tab.on_map_clicked(mocker.Mock())
    render = show_map_preview.call_args.args[0]

    tab.replay = replay(mocker, "loaded_later")
    relief = np.zeros((2, 2), np.float32)
    render(relief=relief)
    assert create_large_preview.call_args.args[0] == str(tmp_path / "clicked")
    assert create_large_preview.call_args.kwargs["relief"] is relief
