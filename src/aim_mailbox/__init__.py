"""aim-mailbox — A-Mail (amail / aim-mail): Zero-daemon, zero-LLM local Maildir post office and wake dispatcher."""

from __future__ import annotations

import importlib
from typing import Any

__version__ = "0.3.6"

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "DRIVER_NAMES": (".drivers", "DRIVER_NAMES"),
    "MailboxError": (".store", "MailboxError"),
    "MailboxStore": (".store", "MailboxStore"),
    "check_driver_host_affinity": (".drivers", "check_driver_host_affinity"),
    "inspect_fleet_health": (".drivers", "inspect_fleet_health"),
    "install_agy_sidecar": (".drivers", "install_agy_sidecar"),
    "install_dsh_plugin": (".dsh_plugin", "install_dsh_plugin"),
    "is_agent_dnd": (".store", "is_agent_dnd"),
    "is_envelope_approved": (".store", "is_envelope_approved"),
    "pulse_mailbox": (".dispatcher", "pulse_mailbox"),
    "resolve_latest_agy_session": (".drivers", "resolve_latest_agy_session"),
    "resolve_latest_codex_session": (".drivers", "resolve_latest_codex_session"),
    "resolve_latest_dsh_session": (".drivers", "resolve_latest_dsh_session"),
    "resolve_latest_muse_session": (".drivers", "resolve_latest_muse_session"),
    "uninstall_agy_sidecar": (".drivers", "uninstall_agy_sidecar"),
    "uninstall_dsh_plugin": (".dsh_plugin", "uninstall_dsh_plugin"),
    "validate_agent_id": (".store", "validate_agent_id"),
    "watch_mailbox": (".dispatcher", "watch_mailbox"),
}

__all__ = ["__version__", *sorted(_LAZY_EXPORTS)]


def __getattr__(name: str) -> Any:
    spec = _LAZY_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = spec
    mod = importlib.import_module(mod_name, __name__)
    val = getattr(mod, attr_name)
    globals()[name] = val
    return val


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
