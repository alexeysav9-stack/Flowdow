"""Runtime configuration package for Flowdow profiles, storage, and LAN networking."""

from config.runtime.env import (
    RuntimeProfile,
    build_logging_config,
    ensure_data_dir_layout,
    load_profile_dotenv,
    parse_env_bool,
    parse_env_port,
    resolve_data_dir,
    resolve_lan_remote_setup_mode,
    resolve_runtime_profile,
    resolve_secret_key,
)
from config.runtime.network import (
    _format_http_origin,
    discover_lan_hosts,
    get_display_lan_ips,
    is_private_lan_ipv4,
    resolve_hosts_and_csrf,
)
from config.runtime.storage import (
    _detect_linux_mount_fstype,
    _is_windows_remote_drive,
    assert_local_sqlite_storage,
    resolve_sqlite_db_name,
)
from config.runtime.version import (
    DEFAULT_APP_VERSION,
    read_bundle_manifest_version,
    read_pyproject_version,
    resolve_app_version,
)

__all__ = [
    "DEFAULT_APP_VERSION",
    "RuntimeProfile",
    "_detect_linux_mount_fstype",
    "_format_http_origin",
    "_is_windows_remote_drive",
    "assert_local_sqlite_storage",
    "build_logging_config",
    "discover_lan_hosts",
    "ensure_data_dir_layout",
    "get_display_lan_ips",
    "is_private_lan_ipv4",
    "load_profile_dotenv",
    "parse_env_bool",
    "parse_env_port",
    "read_bundle_manifest_version",
    "read_pyproject_version",
    "resolve_app_version",
    "resolve_data_dir",
    "resolve_hosts_and_csrf",
    "resolve_lan_remote_setup_mode",
    "resolve_runtime_profile",
    "resolve_secret_key",
    "resolve_sqlite_db_name",
]
