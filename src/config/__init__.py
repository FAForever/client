import faulthandler
import locale
import logging
import os
import sys
import traceback
from collections.abc import Generator
from contextlib import contextmanager
from logging.handlers import MemoryHandler
from logging.handlers import RotatingFileHandler
from typing import Any
from typing import cast
from typing import overload

from PyQt6 import QtCore

from src import fafpath
from src.config import version
from src.config.develop import default_values as develop_defaults
from src.config.production import default_values as production_defaults
from src.config.testing import default_values as testing_defaults

if sys.platform == 'win32':
    import ctypes

    import win32api
    import win32con
    import win32security

    from . import admin

_settings = QtCore.QSettings(
    QtCore.QSettings.Format.IniFormat,
    QtCore.QSettings.Scope.UserScope,
    "ForgedAllianceForever",
    "FA Lobby",
)
_unpersisted_settings: dict[QtCore.QByteArray | bytes | memoryview | str | None, Any] = {}

CONFIG_PATH = os.path.dirname(_settings.fileName())


class SettingsCls(QtCore.QObject):
    changed = QtCore.pyqtSignal()
    """
    This wraps QSettings, fetching default values from the
    selected configuration module if the key isn't found.
    """

    @contextmanager
    def group(self, name: str) -> Generator[QtCore.QSettings]:
        try:
            _settings.beginGroup(name)
            yield _settings
        finally:
            _settings.endGroup()

    @staticmethod
    def get[T](key: str, default: T = None, type: type[T] = str) -> T:
        # Get from a local dict cache before hitting QSettings
        # this is for properties such as client.login which we
        # don't necessarily want to persist
        if key in _unpersisted_settings:
            return _unpersisted_settings[key]
        # Hit QSettings to see if the user has defined a value for the key
        if _settings.contains(key):
            return _settings.value(key, type=type)
        # Try out our defaults for the current environment
        return cast(T, defaults[environment].get(key, default))

    @overload
    @staticmethod
    def get_list[T](
        key: str,
        default: list[T],
        type: type[T] = str,
    ) -> list[T]: ...

    @overload
    @staticmethod
    def get_list[T](
        key: str,
        default: None = None,
        type: type[T] = str,
    ) -> list[T] | None: ...

    @staticmethod
    def get_list[T](
        key: str,
        default: list[T] | None = None,
        type: type[T] = str,
    ) -> list[T] | None:
        # separate function for lists because annotating common
        # case is impossible (or a skill issue)
        #
        # NB: PySide and PyQt behaviour for lists differ
        # (we don't use PySide, but one may want to read its
        # docs and apply them to PyQt)
        #
        # empirical behaviour for PyQt:
        # 1. get value -- if separated by commas -- it is a list
        # 2-1 (not list). return `type(value)`
        # 2-2 (list). map type over values of list
        # (e.g. `map(type, list_value)`) and return list[type]
        # but it will not map type `list` over values of list
        # conversion errors are thrown into your face (which is good)
        #
        # examples (s = QSettings object):
        # ```option=12```
        # s.value("option")  # "12"
        # s.value("option", type=float)  # 12.0
        # s.value("option", type=list)  # error!
        #
        # ```option=false```
        # s.value("option")  # "false"
        # s.value("option", type=int)  # error!
        # s.value("option", type=bool)  # False
        # s.value("option", type=list)  # ["f", "a", "l", "s", "e"]
        #
        # ```option=1, 2```
        # s.value("option")  # ["1", "2"]
        # s.value("option", type=float)  # [1.0, 2.0]
        #
        # while PySide tries to take value of type `type`
        # directly from settings and if it encounters any error
        # it falls back to default (e.g. `False` for bools,
        # `0` for int, `""` for str)
        # `list` handling is the following:
        # 1. separated by commas -- return list of strings
        # 2. single value -- return list with 1 element of value
        #
        # examples (s = QSettings object):
        # ```option=12```
        # s.value("option")  # "12"
        # s.value("option", type=float)  # 12.0
        # s.value("option", type=list)  # ["12"]
        #
        # ```option=false```
        # s.value("option")  # "false"
        # s.value("option", type=int)  # 0
        # s.value("option", type=bool)  # False
        # s.value("option", type=list)  # ["false"]
        #
        # ```option=1, 2```
        # s.value("option")  # ["1", "2"]
        # s.value("option", type=float)  # 0.0
        if key in _unpersisted_settings:
            return cast(list[T], _unpersisted_settings[key])
        if _settings.contains(key):
            return _settings.value(key, type=type)
        return cast(list[T], defaults[environment].get(key, default))

    @staticmethod
    def set(
        key: QtCore.QByteArray | bytes | memoryview | str | None,
        value: Any,
        persist: bool = True,
    ) -> None:
        _unpersisted_settings[key] = value
        if not persist:
            _settings.remove(key)
        else:
            _settings.setValue(key, value)

    @staticmethod
    def remove(key):
        if key in _unpersisted_settings:
            del _unpersisted_settings[key]
        if _settings.contains(key):
            _settings.remove(key)

    def persisted_property(
        self,
        key,
        default_value=None,
        persist_if=lambda self: True,
        type=str,
    ):
        """
        Create a magically persisted property

        :param key: QSettings key to persist with
        :param default_value: default value
        :param persist_if: Lambda predicate that gets self as a first argument.
                           Determines whether or not to persist the value
        :param type: Type of values for persisting
        :return: a property suitable for a class
        """
        return property(
            lambda s: self.get(key, default=default_value, type=type),
            lambda s, v: self.set(key, v, persist=persist_if(s)),
            doc='Persisted property: {}. Default: {}'.format(
                key, default_value,
            ),
        )

    @staticmethod
    def sync():
        _settings.sync()

    @staticmethod
    def fileName():
        return _settings.fileName()

    @staticmethod
    def contains(key: QtCore.QByteArray | bytes | memoryview | str | None) -> bool:
        return key in _unpersisted_settings or _settings.contains(key)

    def apply(self) -> None:
        self.changed.emit()


Settings = SettingsCls()


def set_data_path_permissions():
    """
    Set the owner of C:\\ProgramData\\FAForever recursively to the current user
    """
    if not admin.isUserAdmin():
        win32api.MessageBox(
            0,
            (
                "FA Forever needs to fix folder permissions due to user "
                "change. Please confirm the following two admin prompts."
            ),
            "User changed",
        )
    if sys.platform == 'win32' and ('CI' not in os.environ):
        data_path = Settings.get('client/data_path')
        if os.path.exists(data_path):
            my_user = win32api.GetUserNameEx(win32con.NameSamCompatible)
            admin.runAsAdmin(["icacls", data_path, "/setowner", my_user, "/T"])
            admin.runAsAdmin(["icacls", data_path, "/reset", "/T"])


def check_data_path_permissions():
    """
    Checks if the current user is owner of C:\\ProgramData\\FAForever
    Fixes the permissions in case that FAF was run as different user before
    """
    if sys.platform == 'win32' and ('CI' not in os.environ):
        data_path = Settings.get('client/data_path')
        if os.path.exists(data_path):
            try:
                my_user = win32api.GetUserNameEx(win32con.NameSamCompatible)
                sd = win32security.GetFileSecurity(
                    data_path, win32security.OWNER_SECURITY_INFORMATION,
                )
                owner_sid = sd.GetSecurityDescriptorOwner()
                name, domain, type = win32security.LookupAccountSid(
                    None, owner_sid,
                )
                data_path_owner = f"{domain}\\{name}"

                if my_user != data_path_owner:
                    set_data_path_permissions()
            except Exception as e:
                # we encountered error 1332 in win32security.LookupAccountSid
                # here: http://forums.faforever.com/viewtopic.php?f=3&t=13728
                # msdn.microsoft.com/en-us/library/windows/desktop/aa379166.aspx
                # states:
                # "It also occurs for SIDs that have no corresponding account
                # name, such as a logon SID that identifies a logon session."
                # so let's just fix permissions on every exception for now and
                # wait for someone stuck in a permission-loop
                win32api.MessageBox(
                    0,
                    "FA Forever ran into an exception "
                    "checking the data folder permissions: '{}'\n"
                    "If you get this popup more than one time, please report "
                    "a screenshot of this popup to tech support forum. "
                    "Full stacktrace:\n{}".format(e, traceback.format_exc()),
                    "Permission check exception",
                )
                set_data_path_permissions()


def make_dirs():
    check_data_path_permissions()
    for dir_ in [
        'client/data_path',
        'game/logs/path',
        'game/bin/path',
        'game/mods/path',
        'game/engine/path',
        'game/maps/path',
    ]:
        path = Settings.get(dir_)
        if path is None:
            raise Exception(f"Missing configured path for {dir_}")
        if not os.path.isdir(path):
            try:
                os.makedirs(path)
            except OSError:
                set_data_path_permissions()
                os.makedirs(path)


VERSION = version.get_release_version(
    dir=fafpath.get_resdir(),
    git_dir=fafpath.get_srcdir(),
)


def is_development_version():
    return version.is_development_version(VERSION)


# FIXME: Don't initialize proxy code that shows a dialogue box on import
no_dialogs = False

environment: str = _settings.value("lobby/env", "main", str)

SELECTABLE_ENVIRONMENTS = ("main", "test")
SERVER_OVERRIDE_KEYS = (
    "lobby/host",
    "lobby/port",
    "chat/host",
    "chat/port",
    "replay_server/host",
    "replay_server/port",
    "api",
)


def set_environment(env: str) -> None:
    global environment
    environment = env
    Settings.set("lobby/env", env)
    for key in SERVER_OVERRIDE_KEYS:
        Settings.remove(key)


def is_beta():
    return environment == 'development'

# TODO: move stuff below to Settings __init__ once we make it an actual object


class FormatDefault(dict):
    def __missing__(self, key: str) -> str:
        # if key wasn't formatted leave it to format later
        # "{foo}{bar}".format_map(FormatDefault(foo="FOO")) -> "FOO{bar}"
        return f"{{{key}}}"


for config_defaults in [production_defaults, develop_defaults, testing_defaults]:
    for key, value in config_defaults.items():
        if isinstance(value, str):
            config_defaults[key] = value.format_map(FormatDefault(host=config_defaults["host"]))

defaults = {
    "main": production_defaults,
    "test": testing_defaults,
    "development": develop_defaults,
}


def os_language():
    # locale is unreliable on Windows
    if sys.platform == 'win32':
        windll = ctypes.windll.kernel32
        locale_code = windll.GetUserDefaultUILanguage()
        os_locale = locale.windows_locale.get(locale_code, None)
    else:
        os_locale = locale.getlocale()[0]

    # sanity checks
    if os_locale is None:
        return None
    if len(os_locale) < 2:
        return None
    country = os_locale[:2].lower()
    if not country.isalpha():
        return None
    return country


if not Settings.contains('client/language'):
    Settings.set('client/language', os_language())


# Skip logs from uic module
class SkipLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return False


for name, logger in logging.root.manager.loggerDict.items():
    if isinstance(logger, logging.Logger) and "uic." in name:
        logger.addFilter(SkipLogFilter())

# Setup normal rotating log handler
make_dirs()


class SanitizedFormatter(logging.Formatter):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.user_profile = os.environ.get("USERPROFILE") or os.environ.get("HOME")
        if sys.platform == "win32" and self.user_profile:
            self.windows_things = self.user_profile.replace("\\", "\\\\")
        else:
            self.windows_things = ""

    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        if self.user_profile and self.user_profile in message:
            message = message.replace(self.user_profile, "%USERPROFILE%")
        elif self.windows_things and self.windows_things in message:
            message = message.replace(self.windows_things, "%USERPROFILE%")
        return message


def setup_file_handler(filename: str) -> MemoryHandler:
    # check permissions of writing the log file first
    # (which fails when changing users)
    log_file = os.path.join(Settings.get('client/logs/path'), filename)
    try:
        with open(log_file, "a"):
            pass
    except OSError:
        set_data_path_permissions()
    rotate = RotatingFileHandler(
        os.path.join(Settings.get('client/logs/path'), filename),
        maxBytes=int(Settings.get('client/logs/max_size')),
        backupCount=Settings.get("client/logs/backup_count", type=int),
        encoding="utf-8",
    )
    rotate.setFormatter(SanitizedFormatter("%(asctime)s %(levelname)-8s %(name)-30s %(message)s"))
    return MemoryHandler(
        int(Settings.get('client/logs/buffer_size')),
        target=rotate,
    )


client_handler = setup_file_handler('forever.log')

logging.addLevelName(9, "TRACE")
logging.addLevelName(5, "TRACE_PLUS")
logging.getLogger().addHandler(client_handler)
logging.getLogger().setLevel(Settings.get('client/logs/level', type=int))

if Settings.get('client/logs/console', False, type=bool):
    # Setup logging output to console
    devh = logging.StreamHandler()
    devh.setFormatter(
        logging.Formatter(
            '%(asctime)s %(levelname)-8s %(name)-30s %(message)s',
        ),
    )
    logging.getLogger().addHandler(devh)
    logging.getLogger().setLevel(Settings.get('client/logs/level', type=int))

logging.getLogger().info("FAF version: %s Environment: %s", VERSION, environment)


def qt_log_handler(type_, context, text):
    loglvl = None
    if type_ == QtCore.QtMsgType.QtDebugMsg:
        loglvl = logging.DEBUG
    elif type_ == QtCore.QtMsgType.QtInfoMsg:
        loglvl = logging.INFO
    elif type_ == QtCore.QtMsgType.QtWarningMsg:
        loglvl = logging.WARNING
    elif type_ == QtCore.QtMsgType.QtCriticalMsg:
        loglvl = logging.ERROR
    elif type_ == QtCore.QtMsgType.QtFatalMsg:
        loglvl = logging.CRITICAL
    if loglvl is None:
        return
    logging.getLogger().log(loglvl, "Qt: " + text)


QtCore.qInstallMessageHandler(qt_log_handler)

fault_handler_file = None


def setup_fault_handler():
    global fault_handler_file
    log_path = os.path.join(Settings.get('client/logs/path'), 'crash.log')
    try:
        max_sz = int(Settings.get('client/logs/max_size'))
        rotate = RotatingFileHandler(
            log_path,
            maxBytes=max_sz,
            backupCount=1,
            encoding="utf-8",
        )
        # Rollover does it unconditionally, not looking at max size,
        # so we need to check it manually
        try:
            finfo = os.stat(log_path)
            if finfo.st_size > max_sz:
                rotate.doRollover()
        except FileNotFoundError:
            pass
        rotate.close()

        # This file must be kept open so that faulthandler can write to the
        # same file descriptor no matter the circumstances
        fault_handler_file = open(log_path, 'a')
    except OSError as e:
        logging.getLogger().error(
            'Failed to setup crash.log for the fault handler: ' + e.strerror,
        )
        return

    faulthandler.enable(fault_handler_file)


setup_fault_handler()


def clear_logging_handlers():
    QtCore.qInstallMessageHandler(None)
    faulthandler.disable()
    if fault_handler_file is not None:
        fault_handler_file.close()
