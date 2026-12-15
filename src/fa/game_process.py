import logging
import os
import re
import sys

from PyQt6 import QtCore
from PyQt6 import QtWidgets

from src import config
from src import util
from src.model.game import GameState

logger = logging.getLogger(__name__)

__author__ = 'Thygrrr'


class GameArguments:
    pass


class GameProcess(QtCore.QProcess):
    def __init__(self) -> None:
        super().__init__()
        self._info = None
        self._game = None
        self.gameset = None
        self.game_path = util.BIN_DIR

    # Game which we track to update game info
    @property
    def game(self):
        return self._game

    @game.setter
    def game(self, value):
        if self._game is not None:
            self._game.updated.disconnect(self._trackGameUpdate)
        self._game = value

        if self._game is not None:
            self._game.updated.connect(self._trackGameUpdate)
            self._trackGameUpdate()

    # Check new games from the server to find one matching our uid
    def newServerGame(self, game):
        if not self._info or self._info['complete']:
            return
        if self._info['uid'] != game.uid:
            return
        self.game = game

    def _clearGame(self, _=None):
        self.game = None

    def _trackGameUpdate(self, _=None):
        if self.game.state == GameState.CLOSED:
            self.game = None
            return
        if self.game.state != GameState.PLAYING:
            return

        self._info.update(self.game.to_dict())
        self._info['complete'] = True
        self.game = None
        logger.info("Game Info Complete: " + str(self._info))

    def run(
        self,
        info: dict[str, str | float] | None,
        arguments: list[str],
        detach: bool = False,
        init_file: str | None = None,
    ) -> bool:
        """
        Performs the actual running of ForgedAlliance.exe
        in an attached process.
        """

        if self._info is not None:  # Stop tracking current game
            self.game = None

        self._info = info    # This can be none if we're running a replay
        if self._info is not None:
            self._info.setdefault('complete', False)
            if not self._info['complete']:
                uid = self._info['uid']
                try:
                    self.game = self.gameset[uid]
                except KeyError:
                    pass

        exe_name = config.Settings.get("game/exe-name", "ForgedAlliance.exe")
        executable = os.path.join(self.game_path, exe_name)
        if sys.platform == 'win32':
            command = f'"{executable}" '
            command += " ".join(arguments)
        else:
            command = '{} {} "{}" '.format(
                util.wine_cmd_prefix, util.wine_exe, executable,
            )
            command += " ".join(arguments)
            if util.wine_prefix:
                wine_env = QtCore.QProcessEnvironment.systemEnvironment()
                wine_env.insert("WINEPREFIX", util.wine_prefix)
                QtCore.QProcess.setProcessEnvironment(self, wine_env)
        logger.info("Running FA with info: %s", info)
        logger.info("Running FA via command: %s", command)
        logger.info("Running FA via executable: %s", executable)

        # Launch the game as a stand alone process
        if not self.running():

            self.setWorkingDirectory(self.game_path)
            if not detach:
                self.startCommand(command)
            else:
                # Remove the wrapping " at the start and end of some
                # arguments as QT will double wrap when launching
                arguments = [
                    re.sub('(^"|"$)', '', element)
                    for element in arguments
                ]
                self.startDetached(executable, arguments, self.game_path)
            return True
        else:
            QtWidgets.QMessageBox.warning(
                None,
                "ForgedAlliance.exe",
                "Another instance of FA is already running.",
            )
            return False

    def running(self) -> bool:
        return self.state() == QtCore.QProcess.ProcessState.Running

    def available(self):
        if self.running():
            QtWidgets.QMessageBox.warning(
                QtWidgets.QApplication.activeWindow(),
                "ForgedAllianceForever.exe",
                (
                    "<b>Forged Alliance is already running.</b><br/>You can "
                    "only run one instance of the game."
                ),
            )
            return False
        return True

    def close(self):
        if self.running():
            progress = QtWidgets.QProgressDialog()
            progress.setCancelButtonText("Terminate")
            progress.setWindowFlags(
                QtCore.Qt.WindowType.CustomizeWindowHint | QtCore.Qt.WindowType.WindowTitleHint,
            )
            progress.setAutoClose(False)
            progress.setAutoReset(False)
            progress.setMinimum(0)
            progress.setMaximum(0)
            progress.setValue(0)
            progress.setModal(1)
            progress.setWindowTitle("Waiting for Game to Close")
            progress.setLabelText(
                "FA Forever exited, but ForgedAlliance.exe "
                "is still running.<p align='left'><ul><b> "
                "Are you still in a game?</b><br/><br/>You "
                "may choose to:<li>press <b>ALT+TAB</b> to "
                "return to the game</li><li>kill "
                "ForgedAlliance.exe byclicking <b>Terminate"
                "</b></li></ul></p>",
            )
            progress.show()

            while self.running() and progress.isVisible():
                QtWidgets.QApplication.processEvents()

            progress.close()

            self.kill_if_running()
            self.close()

    def kill_if_running(self) -> None:
        if self.state() != QtCore.QProcess.ProcessState.NotRunning:
            self.kill()


class ReplayProcess(GameProcess):
    def __init__(self) -> None:
        super().__init__()
        self.game_path = os.path.join(util.REPLAYDATA_DIR, "bin")


instance = GameProcess()
replay_instance = ReplayProcess()


def kill_all_if_running() -> None:
    instance.kill_if_running()
    replay_instance.kill_if_running()
