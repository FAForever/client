import logging
import sys
from os import environ
from os.path import join

# These directories are in Appdata (e.g. C:\ProgramData on some Win7 versions)
if 'ALLUSERSPROFILE' in environ:
    APPDATA_DIR = join(environ['ALLUSERSPROFILE'], "FAForever")
else:
    APPDATA_DIR = join(environ['HOME'], "FAForever")


default_values = {
    'display_name': 'Main Server (recommended)',
    'api': 'https://api.{host}',
    'user_api': 'https://user.{host}',
    'github_api': 'https://api.github.com',
    'chat/host': 'chat.{host}',
    'chat/port': 443,
    'client/data_path': APPDATA_DIR,
    'client/logs/path': join(APPDATA_DIR, 'logs'),
    'client/logs/level': logging.INFO,
    'client/logs/max_size': 512 * 1024,
    'client/logs/buffer_size': 8 * 1024,
    'client/logs/backup_count': 1,
    'client/logs/console': False,
    'content/host': 'https://content.{host}',
    'chat/enabled': True,
    'game/bin/path': join(APPDATA_DIR, 'bin'),
    'game/engine/path': join(join(APPDATA_DIR, 'repo'), 'binary-patch'),
    'game/logs/path': join(APPDATA_DIR, 'logs'),
    'game/mods/path': join(join(APPDATA_DIR, 'repo'), 'mods'),
    'game/maps/path': join(join(APPDATA_DIR, 'repo'), 'maps'),
    'game/exe-url': 'https://content.{host}/faf/updaterNew/updates_faf_files/ForgedAlliance.exe',
    'game/exe-name': "ForgedAlliance.exe",
    'host': 'faforever.com',
    'proxy/host': 'proxy.{host}',
    'proxy/port': 9124,
    'lobby/host': 'ws.{host}',
    'lobby/port': 443,
    'updater/host': 'lobby.{host}',
    'mordor/host': 'http://mordor.{host}',
    'news/host': 'https://direct.{host}',
    'turn/host': '{host}',
    'turn/port': 3478,
    'oauth/client_id': '95ecec08-29c1-4c48-ae0a-b000ff349cb8',
    'oauth/host': "https://hydra.{host}",
    'oauth/redirect_uri': "http://localhost",
    'oauth/scope': ["openid", "offline", "public_profile", "lobby", "upload_map", "upload_mod"],
    'oauth/token': None,
    'oauth/auth_endpoint': '/oauth2/auth',
    'oauth/token_endpoint': '/oauth2/token',
    'replay_vault/host': 'https://replay.{host}',
    'replay_server/host': 'lobby.{host}',
    'replay_server/port': 15000,
    'relay_server/host': 'lobby.{host}',
    'relay_server/port': 8000,
    'replay_stream/pipe_path': ('/tmp/fafreplay', r'\\.\pipe\fafreplay')[sys.platform == 'win32'],
    'vault/map_preview_url': 'https://content.{host}/maps/previews/{size}/{name}.png',
    'vault/map_download_url': "https://content.{host}/maps/{name}.zip",
    'vault/map_validation_url': 'https://api.{host}/maps/validate',
    'vault/rules_url': 'https://wiki.{host}/en/Development/Vault/Rules',
    'JAVA_ICE_ADAPTER_RELEASE_URL': 'https://api.github.com/repos/faforever/java-ice-adapter/releases',  # noqa: E501
    'GO_ICE_ADAPTER_RELEASE_URL': 'https://api.github.com/repos/faforever/faf-pioneer/releases',
    'CPP_ICE_ADAPTER_RELEASE_URL': 'https://api.github.com/repos/faforever/juice-ice-adapter/releases',  # noqa: E501
    'FORUMS_URL': 'https://forums.faforever.com/',
    'WEBSITE_URL': 'https://www.{host}',
    # FIXME - temporary address below
    # The base64 settings string disables expensive loading of all previews
    'UNITDB_URL': 'https://unitdb.faforever.com?settings64=eyJwcmV2aWV3Q29ybmVyIjoiTm9uZSJ9',
    'UNITDB_SPOOKY_URL': 'https://spooky.github.io/unitdb/',
    'MAPPOOL_URL': 'https://forum.faforever.com/topic/148/matchmaker-pools-thread',
    'GITHUB_URL': 'https://www.github.com/FAForever',
    'WIKI_URL': 'https://wiki.faforever.com',
    'SUPPORT_URL': 'https://forum.faforever.com/category/9/faf-support-client-and-account-issues',
    'TICKET_URL': 'https://forum.faforever.com/category/9/faf-support-client-and-account-issues',
    'CREATE_ACCOUNT_URL': 'https://faforever.com/account/register',
    'STEAMLINK_URL': 'https://faforever.com/account/link',
    'PASSWORD_RECOVERY_URL': 'https://faforever.com/account/password/reset',
    'NAME_CHANGE_URL': 'https://faforever.com/account/username/change',
}
