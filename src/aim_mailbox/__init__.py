"""aim-mailbox — A-Mail (amail / aim-mail): Zero-daemon, zero-LLM local Maildir post office and wake dispatcher."""

from __future__ import annotations

__version__ = "0.3.5"

from .dispatcher import pulse_mailbox, watch_mailbox
from .drivers import (
    DRIVER_NAMES,
    check_driver_host_affinity,
    inspect_fleet_health,
    install_agy_sidecar,
    resolve_latest_codex_session,
    resolve_latest_dsh_session,
    uninstall_agy_sidecar,
)
from .dsh_plugin import install_dsh_plugin, uninstall_dsh_plugin
from .store import MailboxError, MailboxStore, is_agent_dnd, validate_agent_id

__all__ = [
    "__version__",
    "DRIVER_NAMES",
    "MailboxError",
    "MailboxStore",
    "check_driver_host_affinity",
    "inspect_fleet_health",
    "install_agy_sidecar",
    "install_dsh_plugin",
    "is_agent_dnd",
    "pulse_mailbox",
    "resolve_latest_codex_session",
    "resolve_latest_dsh_session",
    "uninstall_agy_sidecar",
    "uninstall_dsh_plugin",
    "validate_agent_id",
    "watch_mailbox",
]
