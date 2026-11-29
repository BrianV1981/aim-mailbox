"""aim-mailbox — A-Mail (amail / aim-mail): Zero-daemon, zero-LLM local Maildir post office and wake dispatcher."""

from __future__ import annotations

__version__ = "0.3.1"

from .dispatcher import pulse_mailbox, watch_mailbox
from .drivers import (
    DRIVER_NAMES,
    check_driver_host_affinity,
    inspect_fleet_health,
    install_agy_sidecar,
    uninstall_agy_sidecar,
)
from .store import MailboxError, MailboxStore, is_agent_dnd, validate_agent_id

__all__ = [
    "__version__",
    "DRIVER_NAMES",
    "MailboxError",
    "MailboxStore",
    "check_driver_host_affinity",
    "inspect_fleet_health",
    "install_agy_sidecar",
    "is_agent_dnd",
    "pulse_mailbox",
    "uninstall_agy_sidecar",
    "validate_agent_id",
    "watch_mailbox",
]
