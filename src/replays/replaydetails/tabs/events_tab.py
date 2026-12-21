import enum
import re
from collections.abc import Generator
from collections.abc import Sequence
from dataclasses import dataclass
from operator import attrgetter
from operator import itemgetter
from typing import Self
from typing import cast

from PyQt6.QtCore import QModelIndex
from PyQt6.QtCore import QPoint
from PyQt6.QtCore import QRect
from PyQt6.QtCore import QRectF
from PyQt6.QtCore import QSize
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QIcon
from PyQt6.QtGui import QPainter
from PyQt6.QtGui import QPainterPath
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QButtonGroup
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QListView
from PyQt6.QtWidgets import QStyleOptionViewItem
from PyQt6.QtWidgets import QTabWidget
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget

from src import util
from src.config import Settings
from src.fa.factions import Factions
from src.qt.itemviews.styleditemdelegate import StyledItemDelegate
from src.qt.models.qtlistmodel import QtListModel
from src.qt.models.qtlistmodel import QtListModelItem
from src.qt.utils import block_signals
from src.qt.utils import qpainter
from src.replays.replaydetails.chatnotifiers import ACU_BLUEPRINTS
from src.replays.replaydetails.chatnotifiers import ACU_UPGRADE_NOTIFIERS
from src.replays.replaydetails.chatnotifiers import UNIT_NOTIFIERS
from src.replays.replaydetails.helpers import ping_description
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.pixmaps import action_pixmaps
from src.replays.replaydetails.pixmaps import color_square
from src.replays.replaydetails.pixmaps import enhancement_pixmap
from src.replays.replaydetails.pixmaps import units_pixmaps
from src.replays.replaydetails.replayformat import EUnitCommandType
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.types import GameResult
from src.replays.replaydetails.types import OrderPoint
from src.replays.replaydetails.types import PauseRequest
from src.replays.replaydetails.types import Ping
from src.replays.replaydetails.types import ResourceGift
from src.replays.replaydetails.types import SiloBuild
from src.replays.replaydetails.types import UnitGift
from src.replays.replaydetails.utils import army_color


class EventType(enum.Enum):
    ACU_UPGRADE = enum.auto()
    HQ_UPGRADE = enum.auto()
    UNIT = enum.auto()
    LAST_COMMAND = enum.auto()
    GAME_RESULT = enum.auto()
    PING = enum.auto()
    SILO_BUILD = enum.auto()
    RESOURCES_GIVEN = enum.auto()
    UNITS_GIVEN = enum.auto()
    PAUSE = enum.auto()
    LEFT_GAME = enum.auto()
    LAUNCH = enum.auto()


PING_ICONS = {
    "Attack": "attack_pix",
    "Move": "move_pix",
    "Marker": "vision_pix",
    "nuke": "nuke_pix",
}
LEAVING_AT_END = 100
LAUNCHES = {
    EUnitCommandType.Nuke.value: ("launch_nuke_pix", "Ordered a nuke launch"),
    EUnitCommandType.Tactical.value: ("launch_tactical_pix", "Ordered a tactical missile launch"),
}
SILO_BUILDS = {
    "nuke": ("silo_build_nuke_pix", "Nuke queued"),
    "tactical": ("silo_build_tactical_pix", "Tactical missile queued"),
}


@dataclass(frozen=True)
class EventNotice:
    typ: EventType
    picture_name: str


@dataclass(frozen=True)
class ReplayEvent(EventNotice):
    tick: int
    login: str
    description: str
    faction: str
    color: str
    team: float
    sender: int


class EventModelItem(QtListModelItem):
    def __init__(self, replay_event: ReplayEvent) -> None:
        super().__init__()
        self.replay_event = replay_event

    @classmethod
    def make(cls, replay_event: ReplayEvent) -> Self:
        return cls(replay_event)

    def pixmap(self) -> QPixmap:
        match self.replay_event.typ:
            case EventType.ACU_UPGRADE:
                return enhancement_pixmap(self.replay_event.faction, self.replay_event.picture_name)
            case (
                EventType.PING | EventType.SILO_BUILD | EventType.RESOURCES_GIVEN
                | EventType.UNITS_GIVEN | EventType.PAUSE | EventType.LEFT_GAME
                | EventType.LAUNCH
            ):
                return action_pixmaps()[self.replay_event.picture_name]
            case _:
                return units_pixmaps()[self.replay_event.picture_name]

    def tooltip(self) -> str:
        return f"{self.replay_event.description}\n[{self.replay_event.login}]"


class ReplayEventModel(QtListModel[ReplayEvent, EventModelItem]):
    def __init__(self) -> None:
        super().__init__(EventModelItem.make)
        self._id_counter = 0

    def add_replay_event(self, data: ReplayEvent) -> None:
        self._add_item(data, self._id_counter)
        self._id_counter += 1

    def clear_replay_events(self) -> None:
        self._clear_items()
        self._id_counter = 0


class EventItemDelegate(StyledItemDelegate):
    TEXT_RECT_COLOR = QColor(
        util.THEME.find_stylesheet_attribute(
            "EventItemDelegate::custom",
            "text-rect-color",
        ),
    )
    TEAM_RECT_COLOR = QColor(
        util.THEME.find_stylesheet_attribute(
            "EventItemDelegate::custom",
            "team-rect-color",
        ),
    )

    def __init__(self, *, render_teams: bool) -> None:
        super().__init__()
        self.render_teams = render_teams

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(76, 100)

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        if painter is None:
            return
        event_item: EventModelItem = index.data()
        with qpainter(painter) as p:
            self._draw_background(p, option.rect, event_item)
            self._draw_clear_option(p, option)
            self._draw_icon(p, option.rect, event_item)
            self._draw_text(p, option.rect, event_item)

            if self.render_teams:
                self._draw_team(p, option.rect, event_item)

    def _draw_background(
        self,
        painter: QPainter,
        item_rect: QRect,
        model_item: EventModelItem,
    ) -> None:
        path = QPainterPath()
        path.addRoundedRect(QRectF(item_rect), 3, 3)
        painter.fillPath(path, QColor(model_item.replay_event.color))

    def _draw_icon(
        self,
        painter: QPainter,
        item_rect: QRect,
        model_item: EventModelItem,
    ) -> None:
        pix_size = 64
        icon = QIcon(model_item.pixmap())
        icon_rect = QRect(item_rect)
        icon_rect.setSize(QSize(pix_size, pix_size))
        item_center = item_rect.center()
        icon_rect.moveCenter(QPoint(item_center.x(), item_rect.top() + pix_size // 2 + 6))
        icon.paint(painter, icon_rect)

    def _draw_text(
        self,
        painter: QPainter,
        item_rect: QRect,
        model_item: EventModelItem,
    ) -> None:
        text_rect = QRect(item_rect)
        text_rect.setHeight(20)
        text_rect.setWidth(56)
        text_rect.moveCenter(QPoint(item_rect.center().x(), item_rect.bottom() - 16))
        path = QPainterPath()
        path.addRoundedRect(QRectF(text_rect), 4, 4)
        painter.fillPath(path, self.TEXT_RECT_COLOR)

        text = str(seconds_to_human(model_item.replay_event.tick // 10))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_team(
        self,
        painter: QPainter,
        item_rect: QRect,
        model_item: EventModelItem,
    ) -> None:
        team_rect = QRect(item_rect.right() - 11, item_rect.y() + 1, 10, 10)

        path = QPainterPath()
        path.addRoundedRect(QRectF(team_rect), 2, 2)

        font = painter.font()
        font.setPointSize(font.pointSize() - 2)
        painter.setFont(font)
        painter.fillPath(path, self.TEAM_RECT_COLOR)
        text = f"{model_item.replay_event.team - 1:.0f}"
        painter.drawText(team_rect, Qt.AlignmentFlag.AlignCenter, text)


class EventsTabUI:
    def setupUi(self, widget: QWidget) -> None:
        self.showTeamsCheckBox = QCheckBox("Render team numbers")

        layout = QHBoxLayout(widget)
        self.eventsList = QListView()
        self.eventsList.setSpacing(2)
        self.eventsList.setObjectName("replayEvents")
        self.eventsList.setFlow(QListView.Flow.LeftToRight)
        self.eventsList.setResizeMode(QListView.ResizeMode.Adjust)
        self.eventsList.setWrapping(True)
        self.eventsList.setUniformItemSizes(True)
        self.eventsList.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        layout.addWidget(self.eventsList, 3)

        settings_layout = QVBoxLayout()
        self.filter_tab_widget = QTabWidget(widget)

        self.filter_upgrades_widget = QWidget()
        self.filter_upgrades_widget.setObjectName("overview_widget")

        self.filter_players_widget = QWidget()
        self.filter_players_widget.setObjectName("overview_widget")

        self.filter_tab_widget.addTab(self.filter_upgrades_widget, "Upgrades")
        self.filter_tab_widget.addTab(self.filter_players_widget, "Players")

        self.filterUpgradesLayout = QVBoxLayout(self.filter_upgrades_widget)

        self.selectAllUpgradesCheckBox = QCheckBox("Select All")

        self.acuUpgradesCheckBox = QCheckBox("ACU Upgrade")
        self.factoryUpgradesCheckBox = QCheckBox("HQ Upgrade")
        self.expCheckBox = QCheckBox("Experimental / Arty / Nuke")
        self.lastCommandCheckBox = QCheckBox("Approximate Death (Last Command)")
        self.gameResultCheckBox = QCheckBox("Defeat / Victory")
        self.pingCheckBox = QCheckBox("Pings / Markers")
        self.siloBuildCheckBox = QCheckBox("Nuke / Missile Queued")
        self.resourcesGivenCheckBox = QCheckBox("Resources Given")
        self.unitsGivenCheckBox = QCheckBox("Units Given")
        self.pauseCheckBox = QCheckBox("Pauses")
        self.leftGameCheckBox = QCheckBox("Left While Playing")
        self.launchCheckBox = QCheckBox("Nuke / Missile Launch Orders")
        self.event_checkboxes = (
            self.selectAllUpgradesCheckBox,
            self.acuUpgradesCheckBox,
            self.factoryUpgradesCheckBox,
            self.expCheckBox,
            self.lastCommandCheckBox,
            self.gameResultCheckBox,
            self.pingCheckBox,
            self.siloBuildCheckBox,
            self.resourcesGivenCheckBox,
            self.unitsGivenCheckBox,
            self.pauseCheckBox,
            self.leftGameCheckBox,
            self.launchCheckBox,
        )

        for btn in self.event_checkboxes:
            btn.setChecked(True)

        self.filterUpgradesLayout.addWidget(self.selectAllUpgradesCheckBox)
        self.filterUpgradesLayout.addSpacing(6)
        for btn in self.event_checkboxes[1:]:
            self.filterUpgradesLayout.addWidget(btn)
        self.filterUpgradesLayout.addStretch()

        self.filterPlayersLayout = QVBoxLayout(self.filter_players_widget)

        self.selectAllPlayersCheckBox = QCheckBox("Select All")
        self.selectAllPlayersCheckBox.setChecked(True)

        self.filterPlayersLayout.addWidget(self.selectAllPlayersCheckBox)
        self.filterPlayersLayout.addSpacing(6)

        settings_layout.addWidget(self.showTeamsCheckBox)
        settings_layout.addWidget(self.filter_tab_widget)
        layout.addLayout(settings_layout, 1)


class EventsTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.ui = EventsTabUI()
        self.ui.setupUi(self)
        self.finished_pattern = re.compile(r"(.+) (done!|готов!)(.+\(.+\))?")

        self.visible_upgrades = Settings.get_list(
            "replaycard.events/visible_upgrades",
            default=[True] * (len(tuple(EventType)) + 1),  # +1 for 'Select All' checkbox
            type=bool,
        )
        missing = len(self.ui.event_checkboxes) - len(self.visible_upgrades)
        self.visible_upgrades += [True] * missing
        self.ui.selectAllUpgradesCheckBox.setChecked(all(self.visible_upgrades[1:]))

        self.upgrade_filter_group = QButtonGroup()
        self.upgrade_filter_group.setExclusive(False)
        for i, btn in enumerate(self.ui.event_checkboxes):
            self.upgrade_filter_group.addButton(btn, i)
            if i != 0:
                btn.setChecked(self.visible_upgrades[i])
        self.upgrade_filter_group.buttonToggled.connect(self.on_upgrade_filter_changed)

        self.players_filter_group = QButtonGroup()
        self.players_filter_group.setExclusive(False)
        self.players_filter_group.addButton(self.ui.selectAllPlayersCheckBox)
        self.players_filter_group.buttonToggled.connect(self.on_player_filter_changed)

        self.armies: dict[int, dict[str, str | float]] = {}
        self.players: dict[int, str] = {}
        self.chat_lines: Sequence[tuple[int, str, str, str, int]] = ()
        self.last_activity: dict[int, int] = {}
        self.game_results: Sequence[GameResult] = ()
        self.pings: Sequence[Ping] = ()
        self.silo_builds: Sequence[SiloBuild] = ()
        self.resource_gifts: Sequence[ResourceGift] = ()
        self.unit_gifts: Sequence[UnitGift] = ()
        self.pauses: Sequence[PauseRequest] = ()
        self.left_ticks: dict[int, int] = {}
        self.order_points: Sequence[OrderPoint] = ()
        self.end_tick = 0

        render_teams = Settings.get("replaycard.events/render_teams", default=False, type=bool)
        self.ui.showTeamsCheckBox.setChecked(render_teams)
        self.ui.showTeamsCheckBox.checkStateChanged.connect(self.on_show_teams_changed)

        self.events_model = ReplayEventModel()
        self.events_item_delegate = EventItemDelegate(render_teams=render_teams)
        self.ui.eventsList.setModel(self.events_model)
        self.ui.eventsList.setItemDelegate(self.events_item_delegate)

    def on_upgrade_filter_changed(self, button: QCheckBox) -> None:
        if button is self.ui.selectAllUpgradesCheckBox:
            with block_signals(self.upgrade_filter_group) as group:
                for btn in group.buttons():
                    btn.setChecked(button.isChecked())
        elif self.ui.selectAllUpgradesCheckBox.isChecked():
            with block_signals(self.upgrade_filter_group):
                self.ui.selectAllUpgradesCheckBox.setChecked(False)

        self.visible_upgrades = [btn.isChecked() for btn in self.upgrade_filter_group.buttons()]
        self.update_visibility()

    def on_player_filter_changed(self, button: QCheckBox) -> None:
        if button is self.ui.selectAllPlayersCheckBox:
            with block_signals(self.players_filter_group) as group:
                for btn in group.buttons():
                    btn.setChecked(button.isChecked())
        elif self.ui.selectAllPlayersCheckBox.isChecked():
            with block_signals(self.players_filter_group):
                self.ui.selectAllPlayersCheckBox.setChecked(False)

        self.update_visibility()

    def update_visibility(self) -> None:
        for row in range(self.events_model.rowCount()):
            model_index = self.events_model.index(row)
            model_item = cast(
                EventModelItem,
                self.events_model.data(model_index, Qt.ItemDataRole.DisplayRole),
            )
            # armies without a checkbox (e.g. AI ones) are always shown
            player_btn = self.players_filter_group.button(model_item.replay_event.sender)
            event_btn = self.upgrade_filter_group.button(model_item.replay_event.typ.value)
            assert event_btn is not None

            player_hidden = player_btn is not None and not player_btn.isChecked()
            self.ui.eventsList.setRowHidden(row, player_hidden or not event_btn.isChecked())

    def identify_notice(self, faction: str, desc: str) -> EventNotice | None:
        try:
            ret, _ = ACU_UPGRADE_NOTIFIERS[faction][desc]
            return EventNotice(EventType.ACU_UPGRADE, ret)
        except KeyError:
            pass
        try:
            ret = UNIT_NOTIFIERS[faction][desc]
            return EventNotice(EventType.UNIT if "230" in ret else EventType.HQ_UPGRADE, ret)
        except KeyError:
            pass
        try:
            return EventNotice(EventType.UNIT, UNIT_NOTIFIERS["experimentals"][desc])
        except KeyError:
            return None

    def initialize(self, parser: ReplayParser) -> None:
        self.armies = parser.army
        self.players = parser.players
        self.chat_lines = parser.chatLine
        self.last_activity = parser.last_activity
        self.game_results = parser.game_results
        self.pings = parser.pings
        self.silo_builds = parser.silo_builds
        self.resource_gifts = parser.resource_gifts
        self.unit_gifts = parser.unit_gifts
        self.pauses = parser.pauses
        self.left_ticks = parser.lasttick
        self.order_points = parser.pts
        self.end_tick = parser.ticks
        self.teams = parser.teams

        self.clear()
        self.add_events()
        self.add_player_checkboxes()
        self.update_visibility()

    def clear(self) -> None:
        self.events_model.clear_replay_events()
        while (layout_item := self.ui.filterPlayersLayout.takeAt(2)) is not None:
            if (player_line_layout := layout_item.layout()) is None:
                continue
            while (line_item := player_line_layout.takeAt(0)) is not None:
                if (widget := line_item.widget()) is not None:
                    widget.deleteLater()
        for button in self.players_filter_group.buttons():
            if button is self.ui.selectAllPlayersCheckBox:
                continue
            self.players_filter_group.removeButton(button)

    def _army_event(
        self, notice: EventNotice, tick: int, army: int, description: str,
    ) -> ReplayEvent:
        data = self.armies[army]
        return ReplayEvent(
            notice.typ,
            notice.picture_name,
            tick,
            cast(str, data["PlayerName"]),
            description,
            Factions(data["Faction"]).name.lower(),
            army_color(data),
            cast(float, data["Team"]),
            army,
        )

    def _acu_notice(self, typ: EventType, army: int) -> EventNotice:
        faction = Factions(self.armies[army]["Faction"]).name.lower()
        return EventNotice(typ, ACU_BLUEPRINTS[faction])

    def _chat_events(self) -> Generator[ReplayEvent]:
        sorted_last_coms = sorted(self.last_activity.items(), key=itemgetter(1))
        armies_with_result = {result["army"] for result in self.game_results}

        events_gen = (line for line in self.chat_lines if line[2] == "notify")
        for tick, *_, text, sender in events_gen:
            if not (found := self.finished_pattern.match(text)):
                continue

            # ACU death/last command is not present in chat notifications
            if sorted_last_coms and sorted_last_coms[0][1] <= tick:
                dead_army, death_tick = sorted_last_coms.pop(0)
                if dead_army not in armies_with_result:
                    notice = self._acu_notice(EventType.LAST_COMMAND, dead_army)
                    yield self._army_event(notice, death_tick, dead_army, "Last Command")

            faction = Factions(self.armies[sender]["Faction"]).name.lower()
            enh_name = found[1].strip()

            notice = self.identify_notice(faction, enh_name.replace("upgrade", "").strip())
            if notice is not None:
                yield self._army_event(notice, tick, sender, f"{enh_name}{found[3] or ''}")

    def _game_result_events(self) -> Generator[ReplayEvent]:
        for result in self.game_results:
            notice = self._acu_notice(EventType.GAME_RESULT, result["army"])
            description = result["result"].capitalize()
            yield self._army_event(notice, result["tick"], result["army"], description)

    def _ping_events(self) -> Generator[ReplayEvent]:
        for ping in self.pings:
            notice = EventNotice(EventType.PING, PING_ICONS.get(ping["kind"], "intel_pix"))
            yield self._army_event(notice, ping["tick"], ping["army"], ping_description(ping))

    def _silo_build_events(self) -> Generator[ReplayEvent]:
        for build in self.silo_builds:
            picture_name, description = SILO_BUILDS[build["kind"]]
            notice = EventNotice(EventType.SILO_BUILD, picture_name)
            yield self._army_event(notice, build["tick"], build["army"], description)

    def _resource_gift_events(self) -> Generator[ReplayEvent]:
        notice = EventNotice(EventType.RESOURCES_GIVEN, "production_pix")
        for gift in self.resource_gifts:
            shares = " and ".join(
                f"{share:.0%} of stored {resource}"
                for resource, share in (("mass", gift["mass"]), ("energy", gift["energy"]))
                if share > 0
            )
            description = f"Gave {shares} to {self.armies[gift['to']]['PlayerName']}"
            yield self._army_event(notice, gift["tick"], gift["army"], description)

    def _unit_gift_events(self) -> Generator[ReplayEvent]:
        notice = EventNotice(EventType.UNITS_GIVEN, "capture_pix")
        for gift in self.unit_gifts:
            units = f"{gift['units']} unit{'s' if gift['units'] != 1 else ''}"
            description = f"Gave {units} to {self.armies[gift['to']]['PlayerName']}"
            yield self._army_event(notice, gift["tick"], gift["army"], description)

    def _pause_events(self) -> Generator[ReplayEvent]:
        # the game doesn't advance while paused, so how long a pause took isn't recorded,
        # and every client resumes the game as it starts
        notice = EventNotice(EventType.PAUSE, "pause_pix")
        paused: PauseRequest | None = None
        for request in self.pauses:
            if request["pause"] and paused is None:
                paused = request
            elif not request["pause"] and paused is not None:
                if paused["source"] in self.armies:
                    resumer = request["source"]
                    description = "Paused the game"
                    if resumer != paused["source"] and resumer in self.armies:
                        description += f", {self.armies[resumer]['PlayerName']} resumed it"
                    yield self._army_event(notice, paused["tick"], paused["source"], description)
                paused = None
        if paused is not None and paused["source"] in self.armies:
            description = "Paused the game, which wasn't resumed before the replay ended"
            yield self._army_event(notice, paused["tick"], paused["source"], description)

    def _left_game_events(self) -> Generator[ReplayEvent]:
        notice = EventNotice(EventType.LEFT_GAME, "stop_pix")
        results = {result["army"]: result for result in self.game_results}
        for army, tick in self.left_ticks.items():
            if army not in self.armies or tick >= self.end_tick - LEAVING_AT_END:
                continue
            if (result := results.get(army)) is not None:
                won_soon = result["result"].startswith("victory") and (
                    tick >= result["tick"] - LEAVING_AT_END
                )
                if tick >= result["tick"] or won_soon:
                    continue
            yield self._army_event(notice, tick, army, "Left the game while still playing")

    def _launch_events(self) -> Generator[ReplayEvent]:
        for tick, _, _, cmd_type, source, _ in self.order_points:
            if (launch := LAUNCHES.get(cmd_type)) is not None and source in self.armies:
                picture_name, description = launch
                notice = EventNotice(EventType.LAUNCH, picture_name)
                yield self._army_event(notice, tick, source, description)

    def add_events(self) -> None:
        events = [
            *self._chat_events(),
            *self._game_result_events(),
            *self._ping_events(),
            *self._silo_build_events(),
            *self._resource_gift_events(),
            *self._unit_gift_events(),
            *self._pause_events(),
            *self._left_game_events(),
            *self._launch_events(),
        ]
        for event in sorted(events, key=attrgetter("tick")):
            self.events_model.add_replay_event(event)

    def add_player_checkboxes(self) -> None:
        if len(self.players) == len(self.teams):
            for army_id in self.players:
                self._add_player_checkbox(army_id)
        else:
            for _, players in self.teams.items():
                for army_id in players:
                    self._add_player_checkbox(army_id)
                self.ui.filterPlayersLayout.addSpacing(12)

        self.ui.filterPlayersLayout.addStretch()

    def _add_player_checkbox(self, army_id: int) -> None:
        line = QHBoxLayout()

        checkbox = QCheckBox(cast(str, self.armies[army_id]["PlayerName"]))
        checkbox.setChecked(True)

        color_label = QLabel()
        color_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        color_label.setMaximumSize(10, 10)

        color_label.setPixmap(color_square(army_color(self.armies[army_id])))

        line.addWidget(checkbox)
        line.addWidget(color_label)
        line.addStretch()

        self.ui.filterPlayersLayout.addLayout(line)
        self.players_filter_group.addButton(checkbox, army_id)

    def save_settings(self) -> None:
        Settings.set(
            "replaycard.events/visible_upgrades",
            self.visible_upgrades,
        )
        Settings.set("replaycard.events/render_teams", self.events_item_delegate.render_teams)

    def on_show_teams_changed(self, state: Qt.CheckState) -> None:
        self.events_item_delegate.render_teams = state == Qt.CheckState.Checked
        self.ui.eventsList.update()
