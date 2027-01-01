from __future__ import annotations

import base64
import hashlib
import http.client
import json
import math
import os
import platform
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .store import (
    MailboxError,
    MailboxStore,
    is_agent_dnd,
    utc_iso,
    utc_now,
    validate_agent_id,
    validate_http_url,
    validate_message_id,
    validate_session_id,
    validate_webhook_url,
    redact_webhook_url,
    write_json_atomic,
    write_text_atomic,
)

_MAX_HTTP_RESPONSE_BYTES = 65536
_MAX_RECEIPT_OUTPUT_CHARS = 8192
_NEGATIVE_CACHE_TTL_SEC = 60.0


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"HTTP redirect ({code}) blocked for wake driver security",
            headers,
            fp,
        )


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _urlopen_no_redirect(req: urllib.request.Request, *, timeout: float):
    return _NO_REDIRECT_OPENER.open(req, timeout=timeout)

DRIVER_NAMES = (
    "none",
    "agy-desktop-sidecar",
    "dsh-desktop",
    "codex-desktop",
    "grokbot-webhook",
    "agy-cli",
    "opencode-http",
    "grok-cli",
    "muse-cli",
    "codex-cli",
    "vscode-chat",
    "tmux",
    "command",
)
ASYNC_WAKE_DRIVERS = frozenset(
    {
        "agy-desktop-sidecar",
        "dsh-desktop",
        "codex-desktop",
        "grokbot-webhook",
        "tmux",
        "vscode-chat",
        "command",
    }
)


def build_wake_prompt(
    agent_id: str,
    envelopes: list[dict[str, Any]],
    mailbox_dir: Path,
    *,
    driver: str | None = None,
) -> str:
    safe_agent = validate_agent_id(agent_id)
    safe_ids = [validate_message_id(str(e["id"]), allow_json_ext=False) for e in envelopes]
    safe_senders = sorted({validate_agent_id(str(e.get("from") or "unknown")) for e in envelopes})
    ids = ", ".join(safe_ids)
    senders = ", ".join(safe_senders)
    count = len(envelopes)
    urgent_tag = "[URGENT]" if any(str(e.get("priority") or "normal").lower() == "urgent" for e in envelopes) else ""
    if driver == "dsh-desktop":
        return (
            f"[AIM-MAILBOX WAKEUP]{urgent_tag} Agent '{safe_agent}' has {count} pending message(s) "
            f"from {senders} (id: {ids}). "
            f"Call the `aim_mail` tool (`{{\"subcommand\": \"inbox\", \"args\": [\"{safe_agent}\", \"--state\", \"active\"]}}`), "
            f"read each message (`{{\"subcommand\": \"read\", \"args\": [\"{safe_agent}\", \"<id>\"]}}`), "
            f"complete authorized tasks, and acknowledge (`reply` or `ack`)."
        )
    if driver == "codex-desktop":
        first_id = safe_ids[0]
        return (
            f"[AIM-MAILBOX WAKEUP]{urgent_tag} Agent '{safe_agent}' has {count} pending message(s) "
            f"from {senders} (id: {ids}). "
            f"Call the `aim_mail` MCP tool with subcommand 'inbox' and args ['{safe_agent}', '--state', 'active'], "
            f"read each message with subcommand 'read' and args ['{safe_agent}', '{first_id}'], "
            f"complete authorized tasks, and acknowledge via 'reply' or 'ack'."
        )
    if driver == "grokbot-webhook":
        first_id = safe_ids[0]
        return (
            f"[AIM-MAILBOX WAKEUP]{urgent_tag} Agent '{safe_agent}' has {count} pending message(s) "
            f"from {senders} (id: {ids}). "
            f"On the local computer, run `amail inbox {safe_agent} --state active` and "
            f"`amail read {safe_agent} {first_id}`, process each authorized task, "
            f"and reply/acknowledge with `amail reply {safe_agent} {first_id} --body '...'` or `amail ack {safe_agent} {first_id}`."
        )
    first_id = safe_ids[0]
    return (
        f"[AIM-MAILBOX WAKEUP]{urgent_tag} Agent '{safe_agent}' has {count} pending message(s) "
        f"from {senders} (id: {ids}). "
        f"Run `aim-mail --mailbox-dir '{mailbox_dir}' inbox {safe_agent} --state active`, "
        f"read each message (`aim-mail read {safe_agent} {first_id}`), complete authorized tasks, "
        f"and acknowledge (`aim-mail reply` or `aim-mail ack {safe_agent} {first_id}`)."
    )


def build_grokbot_webhook_payload(
    agent_id: str,
    envelopes: list[dict[str, Any]],
    mailbox_dir: Path,
    *,
    prompt: str | None = None,
) -> dict[str, Any]:
    """Build the JSON body POSTed to a Grok Bot routine webhook trigger."""
    safe_agent = validate_agent_id(agent_id)
    safe_ids = [validate_message_id(str(e["id"]), allow_json_ext=False) for e in envelopes]
    effective_prompt = (
        prompt if prompt is not None else build_wake_prompt(agent_id, envelopes, mailbox_dir, driver="grokbot-webhook")
    )
    enriched_envelopes: list[dict[str, Any]] = []
    for env in envelopes:
        item = dict(env)
        body_bytes = str(item.get("body") or "").encode("utf-8")
        item["body_bytes"] = len(body_bytes)
        item["body_sha256"] = hashlib.sha256(body_bytes).hexdigest()
        enriched_envelopes.append(item)
    return {
        "event": "aim-mail.wake",
        "agent_id": safe_agent,
        "message_ids": safe_ids,
        "count": len(envelopes),
        "bodies_complete": True,
        "prompt": effective_prompt,
        "mailbox_dir": str(mailbox_dir),
        "envelopes": enriched_envelopes,
    }


def build_tmux_doorbell(
    agent_id: str,
    envelope_or_envelopes: dict[str, Any] | list[dict[str, Any]],
    mailbox_dir: Path,
    *,
    mailbox_dir_override: str | None = None,
) -> str:
    safe_agent = validate_agent_id(agent_id)
    envelopes = envelope_or_envelopes if isinstance(envelope_or_envelopes, list) else [envelope_or_envelopes]
    safe_ids = [validate_message_id(str(e["id"]), allow_json_ext=False) for e in envelopes]
    senders = sorted({validate_agent_id(str(e.get("from") or "peer")) for e in envelopes})
    urgent_tag = " [URGENT]" if any(str(e.get("priority") or "normal").lower() == "urgent" for e in envelopes) else ""
    mb_str = mailbox_dir_override if mailbox_dir_override is not None else str(mailbox_dir)
    if "$" in mb_str or "`" in mb_str or "\n" in mb_str or "\r" in mb_str:
        raise MailboxError(f"Unsafe mailbox_dir for tmux doorbell: {mb_str!r}")
    if len(envelopes) == 1:
        msg_id = safe_ids[0]
        sender = senders[0]
        reply_to = validate_agent_id(str(envelopes[0].get("reply_to") or sender))
        return (
            f"[AIM-MAIL{urgent_tag} from:{sender} reply_to:{reply_to} id:{msg_id}] "
            f"Pending mail waiting — run: aim-mail --mailbox-dir \"{mb_str}\" read {safe_agent} {msg_id}"
        )
    return (
        f"[AIM-MAIL{urgent_tag} ({len(envelopes)} msgs) from:{','.join(senders)} ids:{','.join(safe_ids)}] "
        f"Pending mail waiting — run: aim-mail --mailbox-dir \"{mb_str}\" inbox {safe_agent} --state active"
    )


def _to_wsl_mnt_path(raw_path: str) -> str:
    """Convert a Windows `<Drive>:\\...` path to POSIX `/mnt/<drive>/...` without instantiating `pathlib.Path`."""
    text = (raw_path or "").strip()
    m_win = re.match(r"^([A-Za-z]):[\\/](.*)$", text)
    if not m_win:
        return text
    rest = m_win.group(2).replace("\\", "/").rstrip("/")
    return f"/mnt/{m_win.group(1).lower()}/{rest}" if rest else f"/mnt/{m_win.group(1).lower()}"


def _strip_win32_extended_prefix(raw: str) -> str:
    """Strip Win32 extended-length `\\\\?\\` / `//?/` prefixes (`\\\\?\\C:\\...`, `\\\\?\\UNC\\...`)."""
    text = (raw or "").strip()
    m_unc = re.match(r"^(?:\\\\\?\\|//\?/)UNC[\\/](.*)$", text, re.IGNORECASE)
    if m_unc:
        return "\\\\" + m_unc.group(1)
    m_drv = re.match(r"^(?:\\\\\?\\|//\?/)([A-Za-z]:.*)$", text)
    if m_drv:
        return m_drv.group(1)
    return text


def _normalize_workspace_key(raw: str) -> str:
    """Normalize a local path, extended `\\\\?\\` path, WSL /mnt/<drive> path, or file:// URI into a canonical key."""
    text = _strip_win32_extended_prefix(raw)
    if not text:
        return ""
    if text.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(text)
        path_part = urllib.parse.unquote(parsed.path or "")
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            path_part = f"//{parsed.netloc}{path_part}"
        text = path_part
    else:
        text = os.path.expanduser(text)

    text = text.replace("\\", "/")
    if re.match(r"^/[A-Za-z]:(?:/|$)", text):
        text = text[1:]
    m_wsl = re.match(r"^/mnt/([A-Za-z])(?:/(.*))?$", text)
    if m_wsl:
        rest = m_wsl.group(2) or ""
        text = f"{m_wsl.group(1)}:/{rest}" if rest else f"{m_wsl.group(1)}:/"

    if text.startswith("//"):
        text = "//" + re.sub(r"/+", "/", text[2:])
    else:
        text = re.sub(r"/+", "/", text)

    if len(text) > 1 and not re.match(r"^[A-Za-z]:/$", text):
        text = text.rstrip("/")

    if re.match(r"^[A-Za-z]:(?:/|$)", text):
        text = text.lower()
    return text


def _is_wsl_mnt_path(raw: str) -> bool:
    """Return True when `raw` is a WSL `/mnt/<drive>` path (valid on WSL2 POSIX, invalid as native Win32 path)."""
    text = (raw or "").strip()
    return bool(re.match(r"^/mnt/[A-Za-z](?:/|$)", text))


def _is_pure_posix_path(raw: str) -> bool:
    """Return True when `raw` is a pure POSIX absolute path (`/opt/...`), excluding UNC and WSL `/mnt/<drive>`."""
    text = (raw or "").strip()
    if not text.startswith("/") or text.startswith("//"):
        return False
    if re.match(r"^/[A-Za-z]:(?:/|$)", text):
        return False
    if _is_wsl_mnt_path(text):
        return False
    return True


def _is_windows_drive_path(raw: str) -> bool:
    """Return True when `raw` is a Windows drive path (`C:\\...`, `\\\\?\\C:\\...`, `C:/...`) or UNC path."""
    text = _strip_win32_extended_prefix(raw)
    if not text:
        return False
    return bool(re.match(r"^[A-Za-z]:(?:[\\/]|$)", text) or re.match(r"^\\\\[^\\]+", text))


def _translate_local_bridge_path(raw_path: str) -> str:
    """Translate Windows `<drive>:\\...` <-> WSL2 `/mnt/<drive>/...` paths without instantiating `pathlib.Path`."""
    text = (raw_path or "").strip()
    if not text or os.path.isfile(text) or os.path.islink(text):
        return text
    if os.name != "nt":
        m_win = re.match(r"^([A-Za-z]):[\\/](.*)$", text)
        if m_win:
            cand = f"/mnt/{m_win.group(1).lower()}/{m_win.group(2).replace(chr(92), '/')}"
            if os.path.isfile(cand) or os.path.islink(cand):
                return cand
    else:
        m_wsl = re.match(r"^/mnt/([A-Za-z])(?:/(.*))?$", text.replace("\\", "/"))
        if m_wsl:
            rest = (m_wsl.group(2) or "").replace("/", "\\")
            cand = f"{m_wsl.group(1).upper()}:\\{rest}"
            if os.path.isfile(cand) or os.path.islink(cand):
                return cand
    return text


_IPV4_LOOPBACK_RE = re.compile(r"^127(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}$")


def _is_loopback_http_url(raw_url: str) -> bool:
    """Return True iff `raw_url` is an http(s) URL bound strictly to a loopback authority with an explicit port."""
    text = (raw_url or "").strip()
    if not text:
        return False
    try:
        parsed = urllib.parse.urlparse(text)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or port is None or port <= 0:
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").strip().lower()
    return host in ("localhost", "::1") or bool(_IPV4_LOOPBACK_RE.match(host))


def _validate_dsh_heartbeat_confinement(dsh_hb: dict[str, Any] | None) -> tuple[bool, str]:
    """Validate that a `_dsh_heartbeat.json` payload points strictly to loopback and `aim-mailbox-bridge.token`."""
    if not dsh_hb:
        return False, "DeepSeek Harness heartbeat is missing."
    raw_url = str(dsh_hb.get("http_url") or "").strip()
    if not _is_loopback_http_url(raw_url):
        return (
            False,
            f"DeepSeek Harness heartbeat http_url {raw_url!r} must target a loopback authority (127.0.0.1, localhost, or [::1]).",
        )
    tok_raw = str(dsh_hb.get("token_file") or "").strip()
    tok_norm = tok_raw.replace("\\", "/")
    if not tok_raw or ".." in tok_norm.split("/") or os.path.basename(tok_norm) != "aim-mailbox-bridge.token":
        return (
            False,
            f"DeepSeek Harness heartbeat token_file {tok_raw!r} must have confined basename 'aim-mailbox-bridge.token'.",
        )
    tok_local = _translate_local_bridge_path(tok_raw)
    if os.path.islink(tok_raw) or os.path.islink(tok_local):
        return (
            False,
            f"DeepSeek Harness heartbeat token_file {tok_raw!r} ('aim-mailbox-bridge.token') must not be a symlink.",
        )
    raw_dsh_home = str(dsh_hb.get("dsh_home") or "").strip()
    if raw_dsh_home:
        home_local = _translate_local_bridge_path(raw_dsh_home)
        if os.path.exists(tok_local) and os.path.isdir(home_local):
            try:
                real_tok = os.path.realpath(tok_local)
                real_home = os.path.realpath(home_local)
                if not Path(real_tok).is_relative_to(Path(real_home)):
                    return (
                        False,
                        f"DeepSeek Harness heartbeat token_file {tok_raw!r} escapes dsh_home {raw_dsh_home!r}.",
                    )
            except (OSError, ValueError):
                return False, f"DeepSeek Harness heartbeat token_file {tok_raw!r} failed confinement check."
    return True, ""


_WSL_TMUX_CACHE: dict[str, Any] = {}


def _probe_wsl_tmux_available(wsl_bin: str) -> bool:
    """Return True if `wsl_bin --exec tmux -V` succeeds (negative results expire after TTL)."""
    cached = _WSL_TMUX_CACHE.get(wsl_bin)
    if cached is not None:
        if isinstance(cached, tuple) and len(cached) == 2:
            val, ts = cached
            if val or (time.monotonic() - float(ts)) < _NEGATIVE_CACHE_TTL_SEC:
                return bool(val)
        else:
            return bool(cached)
    try:
        res = _run_capture([wsl_bin, "--exec", "tmux", "-V"], timeout=5.0)
        ok = res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    _WSL_TMUX_CACHE[wsl_bin] = (ok, time.monotonic())
    return ok


def _resolve_tmux_prefix(
    explicit_bin: str = "",
    *,
    host_os: str | None = None,
) -> tuple[list[str] | None, bool]:
    """Resolve `(argv_prefix, via_wsl)` for `tmux`, bridging via `wsl.exe --exec tmux` on Windows when available."""
    eff_os = host_os or os.name
    clean_bin = (explicit_bin or "").strip()
    if clean_bin:
        if eff_os == "nt" and _is_pure_posix_path(clean_bin) and not os.path.isfile(clean_bin):
            return None, False
        return [clean_bin], False

    native_tmux = shutil.which("tmux")
    if native_tmux:
        return [native_tmux], False

    if eff_os == "nt":
        wsl_bin = shutil.which("wsl")
        if wsl_bin and _probe_wsl_tmux_available(wsl_bin):
            return [wsl_bin, "--exec", "tmux"], True
    return None, False


def check_driver_host_affinity(
    agent_cfg: dict[str, Any],
    *,
    host_os: str | None = None,
    store: MailboxStore | None = None,
    now: Any = None,
) -> dict[str, str] | None:
    """
    Check whether `agent_cfg`'s wake driver can execute on the current OS/runtime host.
    Returns `None` when compatible, or `{"reason": <code_str>, "detail": <human_str>}` when
    a global watcher/pulse must skip the target without claiming unread files or burning attempts.
    """
    driver = str(agent_cfg.get("driver") or "none").strip()
    if driver in ("none", "opencode-http", "grokbot-webhook"):
        return None

    eff_os = host_os or os.name
    explicit_host_os = str(agent_cfg.get("host_os") or "").strip().lower()
    if explicit_host_os in ("nt", "posix") and explicit_host_os != eff_os:
        return {
            "reason": "HOST_MISMATCH",
            "detail": f"agent explicitly pinned to host_os={explicit_host_os!r} (current host is {eff_os!r})",
        }
    raw_cwd = str(agent_cfg.get("cwd") or "").strip()
    explicit_bin = str(agent_cfg.get("binary") or "").strip()
    has_local_explicit_bin = bool(explicit_bin and os.path.isfile(explicit_bin))

    if driver == "dsh-desktop":
        explicit_url = str(agent_cfg.get("http_url") or "").strip()
        if explicit_url:
            return None
        if store is not None:
            dsh_hb = store.read_dsh_heartbeat(now=now)
            if not dsh_hb or not dsh_hb.get("fresh"):
                return {
                    "reason": "DSH_BRIDGE_UNAVAILABLE",
                    "detail": (
                        "DeepSeek Harness plugin heartbeat is not active "
                        "(open DeepSeek Harness Desktop and run `amail install-hooks --harness dsh`)"
                    ),
                }
            ok_hb, hb_err = _validate_dsh_heartbeat_confinement(dsh_hb)
            if not ok_hb:
                return {
                    "reason": "DSH_BRIDGE_UNAVAILABLE",
                    "detail": hb_err,
                }
            hb_os = str(dsh_hb.get("host_os") or "")
            if raw_cwd and _is_pure_posix_path(raw_cwd) and hb_os == "nt":
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"cwd {raw_cwd!r} is a POSIX path while DeepSeek Harness bridge runs on Windows",
                }
            if raw_cwd and _is_windows_drive_path(raw_cwd) and hb_os and hb_os != "nt":
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"cwd {raw_cwd!r} is a Windows path while DeepSeek Harness bridge runs on POSIX",
                }
            tok_raw = str(dsh_hb.get("token_file") or "").strip()
            tok_local = _translate_local_bridge_path(tok_raw)
            if tok_raw and (not os.path.isfile(tok_local) or os.path.islink(tok_local)):
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"DeepSeek Harness bridge token file {tok_raw!r} is inaccessible from this host",
                }
            return None

        if eff_os == "nt" and raw_cwd and _is_pure_posix_path(raw_cwd):
            return {
                "reason": "HOST_MISMATCH",
                "detail": f"driver 'dsh-desktop' cwd {raw_cwd!r} is a POSIX path on Windows host",
            }
        if eff_os != "nt" and raw_cwd and _is_windows_drive_path(raw_cwd) and not os.path.isdir("/mnt/c"):
            return {
                "reason": "HOST_MISMATCH",
                "detail": f"driver 'dsh-desktop' cwd {raw_cwd!r} is a Windows path on POSIX host",
            }
        return None

    if driver == "agy-desktop-sidecar":
        if not os.environ.get("ANTIGRAVITY_LS_ADDRESS"):
            return {
                "reason": "SIDECAR_CONTEXT_REQUIRED",
                "detail": "ANTIGRAVITY_LS_ADDRESS is unset (requires Antigravity Desktop Sidecar watch)",
            }
        if eff_os == "nt":
            if explicit_bin and _is_pure_posix_path(explicit_bin) and not has_local_explicit_bin:
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"binary {explicit_bin!r} is a POSIX path on Windows host",
                }
            if raw_cwd and _is_pure_posix_path(raw_cwd) and not has_local_explicit_bin:
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"cwd {raw_cwd!r} is a POSIX path on Windows host",
                }
        else:
            if explicit_bin and _is_windows_drive_path(explicit_bin) and not has_local_explicit_bin:
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"binary {explicit_bin!r} is a Windows path on POSIX host",
                }
            if raw_cwd and _is_windows_drive_path(raw_cwd) and not has_local_explicit_bin:
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"cwd {raw_cwd!r} is a Windows path on POSIX host",
                }
        return None

    if eff_os == "nt":
        if driver == "tmux":
            tmux_prefix, via_wsl = _resolve_tmux_prefix(explicit_bin, host_os=eff_os)
            if tmux_prefix is None:
                detail = (
                    f"POSIX tmux binary {explicit_bin!r} is inaccessible on Windows host"
                    if explicit_bin
                    else "POSIX 'tmux' driver requires tmux or WSL2 tmux (unavailable on Windows host)"
                )
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": detail,
                }
            if via_wsl and store is not None:
                aid_raw = str(agent_cfg.get("agent_id") or "").strip()
                if aid_raw:
                    q_counts = store.count_box_states(aid_raw)
                    if q_counts["unread"] == 0 and q_counts["claimed"] == 0:
                        return None
                raw_sess = str(agent_cfg.get("tmux_session") or aid_raw).strip().lstrip("=")
                clean_sess = raw_sess.split(":", 1)[0]
                if clean_sess:
                    try:
                        chk_sess = _run_capture([*tmux_prefix, "has-session", "-t", f"={clean_sess}"], timeout=5.0)
                        sess_live = chk_sess.returncode == 0
                    except (OSError, subprocess.SubprocessError):
                        sess_live = False
                    if not sess_live:
                        return {
                            "reason": "WSL_TMUX_SESSION_OFFLINE",
                            "detail": f"WSL2 tmux session '{clean_sess}' is not running",
                        }
            return None

        if driver in ("agy-cli", "grok-cli", "muse-cli", "codex-cli", "codex-desktop", "vscode-chat"):
            is_posix_bin = bool(explicit_bin and (_is_pure_posix_path(explicit_bin) or _is_wsl_mnt_path(explicit_bin)))
            is_posix_cwd = bool(
                raw_cwd
                and (
                    _is_pure_posix_path(raw_cwd)
                    or (driver != "codex-desktop" and _is_wsl_mnt_path(raw_cwd))
                )
            )
            if is_posix_bin and not has_local_explicit_bin:
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"driver '{driver}' binary {explicit_bin!r} is a POSIX path on Windows host",
                }
            if is_posix_cwd and not has_local_explicit_bin:
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"driver '{driver}' cwd {raw_cwd!r} is a POSIX path on Windows host",
                }
            if driver == "codex-desktop" and store is not None:
                return _check_codex_desktop_preclaim_ready(agent_cfg, store=store, host_os=eff_os)
            return None

        if driver == "command":
            raw_cmd = agent_cfg.get("command")
            cmd0 = str(raw_cmd[0]).strip() if isinstance(raw_cmd, list) and raw_cmd else ""
            has_local_cmd0 = bool(cmd0 and os.path.isfile(cmd0))
            if cmd0 and (_is_pure_posix_path(cmd0) or _is_wsl_mnt_path(cmd0)) and not has_local_cmd0:
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"command executable {cmd0!r} is a POSIX path on Windows host",
                }
            if raw_cwd and (_is_pure_posix_path(raw_cwd) or _is_wsl_mnt_path(raw_cwd)) and not has_local_cmd0:
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"command cwd {raw_cwd!r} is a POSIX path on Windows host",
                }
        return None

    # eff_os != "nt" (POSIX: Linux, WSL2, macOS)
    if driver == "tmux":
        if explicit_bin and _is_windows_drive_path(explicit_bin) and not has_local_explicit_bin:
            return {
                "reason": "HOST_MISMATCH",
                "detail": f"binary {explicit_bin!r} is a Windows path on POSIX host",
            }
        if store is not None:
            aid_raw = str(agent_cfg.get("agent_id") or "").strip()
            if aid_raw:
                q_counts = store.count_box_states(aid_raw)
                if q_counts["unread"] == 0:
                    return None
            tmux_prefix, _ = _resolve_tmux_prefix(explicit_bin, host_os=eff_os)
            raw_sess = str(agent_cfg.get("tmux_session") or aid_raw).strip().lstrip("=")
            clean_sess = raw_sess.split(":", 1)[0]
            if tmux_prefix and clean_sess:
                try:
                    chk_sess = _run_capture([*tmux_prefix, "has-session", "-t", f"={clean_sess}"], timeout=5.0)
                    sess_live = chk_sess.returncode == 0
                except (OSError, subprocess.SubprocessError):
                    sess_live = False
                if not sess_live:
                    return {
                        "reason": "TMUX_SESSION_OFFLINE",
                        "detail": f"tmux session '{clean_sess}' is not running",
                    }
        return None

    if driver == "codex-desktop":
        win_target = bool(
            (explicit_bin and _is_windows_drive_path(explicit_bin))
            or (raw_cwd and _is_windows_drive_path(raw_cwd))
        )
        if win_target and not has_local_explicit_bin:
            wsl_cmd_exe = "/mnt/c/Windows/System32/cmd.exe"
            if not os.path.isfile(wsl_cmd_exe):
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": f"driver 'codex-desktop' cwd {raw_cwd or explicit_bin!r} is a Windows path on POSIX host",
                }
            c_homes = _discover_codex_home_candidates(
                raw_cwd,
                summary_db=agent_cfg.get("summary_db"),
                mailbox_dir=store.root if store is not None else None,
                host_os=eff_os,
            )
            c_bin = _resolve_codex_binary(explicit_bin or None, codex_homes=c_homes, host_os=eff_os)
            if not c_bin or not os.path.isfile(c_bin):
                return {
                    "reason": "HOST_MISMATCH",
                    "detail": "Windows Codex Desktop binary is inaccessible from this POSIX host",
                }
        if store is not None:
            return _check_codex_desktop_preclaim_ready(agent_cfg, store=store, host_os=eff_os)
        return None

    if driver in ("agy-cli", "grok-cli", "muse-cli", "codex-cli", "vscode-chat"):
        if explicit_bin and _is_windows_drive_path(explicit_bin) and not has_local_explicit_bin:
            return {
                "reason": "HOST_MISMATCH",
                "detail": f"driver '{driver}' binary {explicit_bin!r} is a Windows path on POSIX host",
                }
        if raw_cwd and _is_windows_drive_path(raw_cwd) and not has_local_explicit_bin:
            return {
                "reason": "HOST_MISMATCH",
                "detail": f"driver '{driver}' cwd {raw_cwd!r} is a Windows path on POSIX host",
            }
        return None

    if driver == "command":
        raw_cmd = agent_cfg.get("command")
        cmd0 = str(raw_cmd[0]).strip() if isinstance(raw_cmd, list) and raw_cmd else ""
        has_local_cmd0 = bool(cmd0 and os.path.isfile(cmd0))
        if cmd0 and _is_windows_drive_path(cmd0) and not has_local_cmd0:
            return {
                "reason": "HOST_MISMATCH",
                "detail": f"command executable {cmd0!r} is a Windows path on POSIX host",
            }
        if raw_cwd and _is_windows_drive_path(raw_cwd) and not has_local_cmd0:
            return {
                "reason": "HOST_MISMATCH",
                "detail": f"command cwd {raw_cwd!r} is a Windows path on POSIX host",
            }
    return None


_UUID_STRICT_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_WIN_USER_ROOT_RE = re.compile(r"^([A-Za-z]):[\\/](?:[Uu]sers)[\\/]([^\\/]+)(?:[\\/]|$)")
_WSL_USER_ROOT_RE = re.compile(r"^/mnt/([A-Za-z])/(?:[Uu]sers)/([^/]+)(?:/|$)")
_CODEX_CLI_TOML_RE = re.compile(r"""CODEX_CLI_PATH\s*=\s*['"]([^'"]+)['"]""")
_CODEX_APP_RES_RE = re.compile(r"""([A-Za-z]:\\+Program Files\\+WindowsApps\\+OpenAI\.Codex_[^'"]+\\+app\\+resources)""")
_CODEX_APPX_CACHE: dict[str, Any] = {}


def _to_sqlite_ro_uri(db_file: str | Path, *, immutable: bool = False) -> str:
    norm = os.path.abspath(str(db_file)).replace("\\", "/")
    uri_path = f"/{urllib.parse.quote(norm, safe='/:')}" if re.match(r"^[A-Za-z]:/", norm) else urllib.parse.quote(norm, safe="/:")
    query = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    return f"file://{uri_path}{query}"


def _connect_sqlite_ro(db_file: str | Path, *, immutable: bool = False) -> sqlite3.Connection:
    return sqlite3.connect(_to_sqlite_ro_uri(db_file, immutable=immutable), uri=True, timeout=3.0)


def _discover_codex_home_candidates(
    cwd: str | None = None,
    *,
    summary_db: str | None = None,
    mailbox_dir: str | Path | None = None,
    home_dir: str | Path | None = None,
    host_os: str | None = None,
) -> list[str]:
    eff_os = host_os or os.name
    seen: set[str] = set()
    out: list[str] = []

    def _add(cand: str | None) -> None:
        if not cand:
            return
        clean = cand.strip()
        if not clean or clean in seen:
            return
        seen.add(clean)
        out.append(clean)

    if summary_db:
        s_local = _translate_local_bridge_path(os.path.expanduser(str(summary_db).strip()))
        _add(os.path.dirname(s_local))
        return out

    env_codex = os.environ.get("CODEX_HOME", "").strip()
    if env_codex:
        _add(_translate_local_bridge_path(os.path.expanduser(env_codex)))

    for hint in (cwd, str(mailbox_dir) if mailbox_dir is not None else ""):
        clean_hint = _strip_win32_extended_prefix(hint or "")
        if not clean_hint:
            continue
        m_win = _WIN_USER_ROOT_RE.match(clean_hint)
        if m_win:
            drv, uname = m_win.group(1), m_win.group(2)
            if eff_os == "nt":
                _add(f"{drv.upper()}:\\Users\\{uname}\\.codex")
            else:
                _add(f"/mnt/{drv.lower()}/Users/{uname}/.codex")
            continue
        m_wsl = _WSL_USER_ROOT_RE.match(clean_hint.replace("\\", "/"))
        if m_wsl:
            drv, uname = m_wsl.group(1), m_wsl.group(2)
            if eff_os == "nt":
                _add(f"{drv.upper()}:\\Users\\{uname}\\.codex")
            else:
                _add(f"/mnt/{drv.lower()}/Users/{uname}/.codex")

    base_home = str(home_dir) if home_dir is not None else os.path.expanduser("~")
    sep = "\\" if eff_os == "nt" else "/"
    base_clean = base_home.rstrip("/\\")
    _add(f"{base_clean}{sep}.codex")
    return out


def _discover_codex_state_dbs(
    codex_homes: list[str],
    *,
    summary_db: str | None = None,
) -> list[str]:
    if summary_db:
        s_local = _translate_local_bridge_path(os.path.expanduser(str(summary_db).strip()))
        return [s_local] if os.path.isfile(s_local) else []

    dbs: list[str] = []
    for c_home in codex_homes:
        if not os.path.isdir(c_home):
            continue
        preferred = os.path.join(c_home, "state_5.sqlite")
        if os.path.isfile(preferred):
            dbs.append(preferred)
        try:
            extra_states: list[tuple[int, str]] = []
            with os.scandir(c_home) as it:
                for entry in it:
                    m = re.match(r"^state_(\d+)\.sqlite$", entry.name)
                    if m and entry.name != "state_5.sqlite" and entry.is_file():
                        extra_states.append((int(m.group(1)), entry.path))
            for _, p in sorted(extra_states, key=lambda x: x[0], reverse=True):
                dbs.append(p)
        except OSError:
            pass
    return dbs


def _query_codex_db_threads(
    db_file: str,
) -> tuple[list[tuple[str, str, str, str, str, int]], dict[str, set[str]], set[str]]:
    """
    Read `(non_archived_rows, proj_roots, archived_ids)` from a Codex `state_*.sqlite` file.
    Falls back to `?mode=ro&immutable=1` when `conn.execute()` hits WSL2 `9P` `-shm` `disk I/O error`.
    """
    last_err: Exception | None = None
    for immutable in (False, True):
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(_to_sqlite_ro_uri(db_file, immutable=immutable), uri=True, timeout=3.0)
            t_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(threads)").fetchall()}
            if "id" not in t_cols or "cwd" not in t_cols:
                return [], {}, set()

            proj_roots: dict[str, set[str]] = {}
            pr_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(project_roots)").fetchall()}
            if "project_id" in pr_cols and "path" in pr_cols:
                for pid, ppath in conn.execute("SELECT project_id, path FROM project_roots").fetchall():
                    if pid and ppath:
                        proj_roots.setdefault(str(pid), set()).add(_normalize_workspace_key(str(ppath)))

            sel_name = "name" if "name" in t_cols else "NULL"
            sel_title = "title" if "title" in t_cols else "NULL"
            sel_proj = "project_id" if "project_id" in t_cols else "NULL"
            sel_arch = "COALESCE(archived, 0)" if "archived" in t_cols else "0"
            if "updated_at_ms" in t_cols and "updated_at" in t_cols:
                ts_expr = "COALESCE(updated_at_ms, updated_at * 1000, 0)"
            elif "updated_at_ms" in t_cols:
                ts_expr = "COALESCE(updated_at_ms, 0)"
            elif "updated_at" in t_cols:
                ts_expr = "COALESCE(updated_at * 1000, 0)"
            else:
                ts_expr = "0"

            raw_rows = conn.execute(
                f"SELECT id, cwd, {sel_name}, {sel_title}, {sel_proj}, {sel_arch}, {ts_expr} "
                f"FROM threads ORDER BY {ts_expr} DESC, rowid DESC"
            ).fetchall()

            active_rows: list[tuple[str, str, str, str, str, int]] = []
            archived_ids: set[str] = set()
            for r in raw_rows:
                rid = str(r[0] or "").strip()
                if not rid:
                    continue
                if int(r[5] or 0) != 0:
                    archived_ids.add(rid.lower())
                    continue
                active_rows.append(
                    (
                        rid,
                        str(r[1] or "").strip(),
                        str(r[2] or "").strip(),
                        str(r[3] or "").strip(),
                        str(r[4] or "").strip(),
                        int(r[6] or 0),
                    )
                )
            return active_rows, proj_roots, archived_ids
        except sqlite3.OperationalError as exc:
            last_err = exc
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    if last_err is not None:
        raise last_err
    return [], {}, set()


def _scan_codex_rollout_sessions(
    codex_homes: list[str],
    *,
    archived_ids: set[str],
    max_files: int = 60,
) -> list[tuple[str, set[str], int]]:
    """
    Scan `<codex_home>/sessions/YYYY/MM/DD/rollout-*.jsonl` first-line `session_meta` headers.
    Bypasses SQLite WAL completely when reading uncheckpointed Windows sessions across WSL2 `/mnt/c` (`9P`).
    """
    results: list[tuple[str, set[str], int]] = []
    inspected = 0
    for c_home in codex_homes:
        sess_root = os.path.join(c_home, "sessions")
        if not os.path.isdir(sess_root):
            continue
        try:
            years = sorted((e.name for e in os.scandir(sess_root) if e.is_dir()), reverse=True)
        except OSError:
            continue
        for yr in years:
            yr_dir = os.path.join(sess_root, yr)
            try:
                months = sorted((e.name for e in os.scandir(yr_dir) if e.is_dir()), reverse=True)
            except OSError:
                continue
            for mo in months:
                mo_dir = os.path.join(yr_dir, mo)
                try:
                    days = sorted((e.name for e in os.scandir(mo_dir) if e.is_dir()), reverse=True)
                except OSError:
                    continue
                for dy in days:
                    dy_dir = os.path.join(mo_dir, dy)
                    file_entries: list[tuple[int, str]] = []
                    try:
                        with os.scandir(dy_dir) as it:
                            for entry in it:
                                if entry.name.endswith(".jsonl") and entry.is_file():
                                    st = entry.stat()
                                    file_entries.append((int(st.st_mtime_ns // 1_000_000), entry.path))
                    except OSError:
                        continue
                    for mtime_ms, fpath in sorted(file_entries, key=lambda x: (x[0], x[1]), reverse=True):
                        inspected += 1
                        if inspected > max_files:
                            return results
                        try:
                            with open(fpath, "r", encoding="utf-8", errors="replace") as fh:
                                first_line = fh.readline(16384).strip()
                            if not first_line.startswith("{"):
                                continue
                            meta = json.loads(first_line)
                            payload = meta.get("payload") if isinstance(meta.get("payload"), dict) else meta
                            if not isinstance(payload, dict):
                                continue
                            sid = str(payload.get("id") or payload.get("session_id") or "").strip()
                            if not sid or sid.lower() in archived_ids:
                                continue
                            ws_keys: set[str] = set()
                            raw_cwd = str(payload.get("cwd") or "").strip()
                            if raw_cwd:
                                ws_keys.add(_normalize_workspace_key(raw_cwd))
                            roots = payload.get("runtime_workspace_roots")
                            if isinstance(roots, list):
                                for rt in roots:
                                    if isinstance(rt, str) and rt.strip():
                                        ws_keys.add(_normalize_workspace_key(rt))
                            ws_keys.discard("")
                            results.append((sid, ws_keys, mtime_ms))
                        except (OSError, json.JSONDecodeError):
                            continue
    return results


def resolve_latest_codex_session(
    cwd: str,
    *,
    session_id: str | None = None,
    summary_db: str | None = None,
    mailbox_dir: str | Path | None = None,
    home_dir: str | Path | None = None,
) -> str | None:
    """Resolve the latest non-archived OpenAI Codex thread UUID matching `session_id` (UUID/name) or `cwd`."""
    clean_sid = (session_id or "").strip()
    target_key = _normalize_workspace_key(cwd) if cwd else ""
    if not clean_sid and not target_key:
        return None

    codex_homes = _discover_codex_home_candidates(
        cwd,
        summary_db=summary_db,
        mailbox_dir=mailbox_dir,
        home_dir=home_dir,
    )
    db_candidates = _discover_codex_state_dbs(codex_homes, summary_db=summary_db)

    archived_ids: set[str] = set()
    best_match: tuple[int, str] | None = None

    for db_file in db_candidates:
        for attempt in range(2):
            try:
                rows, proj_roots, db_archived = _query_codex_db_threads(db_file)
                archived_ids.update(db_archived)
                if clean_sid:
                    sid_low = clean_sid.lower()
                    for r_id, _, r_name, r_title, _, r_ts in rows:
                        if r_id.lower() == sid_low or (r_name and r_name.lower() == sid_low) or (r_title and r_title.lower() == sid_low):
                            valid_id = validate_session_id(r_id)
                            if best_match is None or r_ts > best_match[0]:
                                best_match = (r_ts, valid_id)
                            break
                elif target_key:
                    for r_id, r_cwd, _, _, r_proj, r_ts in rows:
                        if (r_cwd and _normalize_workspace_key(r_cwd) == target_key) or (
                            r_proj and target_key in proj_roots.get(r_proj, set())
                        ):
                            valid_id = validate_session_id(r_id)
                            if best_match is None or r_ts > best_match[0]:
                                best_match = (r_ts, valid_id)
                            break
                break
            except sqlite3.OperationalError:
                if attempt == 0:
                    time.sleep(0.02)
                    continue
                break
            except (sqlite3.Error, MailboxError):
                break

    # Also check append-only `sessions/YYYY/MM/DD/rollout-*.jsonl` headers so uncheckpointed
    # Windows SQLite WAL sessions resolve over WSL2 `/mnt/<drive>` (`9P`) with zero WAL locks.
    rollout_sessions = _scan_codex_rollout_sessions(codex_homes, archived_ids=archived_ids)
    if clean_sid:
        sid_low = clean_sid.lower()
        for r_sid, _, mtime_ms in rollout_sessions:
            if r_sid.lower() == sid_low:
                try:
                    valid_id = validate_session_id(r_sid)
                except MailboxError:
                    continue
                if best_match is None or mtime_ms > best_match[0]:
                    best_match = (mtime_ms, valid_id)
                break
    elif target_key:
        for r_sid, ws_keys, mtime_ms in rollout_sessions:
            if target_key in ws_keys:
                try:
                    valid_id = validate_session_id(r_sid)
                except MailboxError:
                    continue
                if best_match is None or mtime_ms > best_match[0]:
                    best_match = (mtime_ms, valid_id)
                break

    if best_match is not None:
        return best_match[1]
    if clean_sid and clean_sid.lower() not in archived_ids and _UUID_STRICT_RE.match(clean_sid) and not db_candidates:
        return validate_session_id(clean_sid)
    return None


def _resolve_codex_binary(
    explicit_bin: str | None = None,
    *,
    codex_homes: list[str] | tuple[str, ...] = (),
    host_os: str | None = None,
) -> str | None:
    eff_os = host_os or os.name
    clean_exp = (explicit_bin or "").strip()
    if clean_exp:
        local_exp = _translate_local_bridge_path(clean_exp)
        if os.path.isfile(local_exp):
            return local_exp
        found_exp = shutil.which(clean_exp)
        return found_exp or clean_exp

    for c_home in codex_homes:
        cfg_file = os.path.join(c_home, "config.toml")
        if not os.path.isfile(cfg_file):
            continue
        try:
            with open(cfg_file, "r", encoding="utf-8", errors="replace") as fh:
                raw_toml = fh.read(262144)
        except OSError:
            continue
        m_cli = _CODEX_CLI_TOML_RE.search(raw_toml)
        if m_cli:
            raw_cand = m_cli.group(1).replace("\\\\", "\\")
            local_cand = _translate_local_bridge_path(raw_cand)
            if os.path.isfile(local_cand):
                return local_cand
        m_res = _CODEX_APP_RES_RE.search(raw_toml)
        if m_res:
            raw_res = re.sub(r"\\+", r"\\", m_res.group(1))
            local_cand = _translate_local_bridge_path(f"{raw_res}\\codex.exe")
            if os.path.isfile(local_cand):
                return local_cand

    which_bin = shutil.which("codex")
    if which_bin:
        return which_bin

    if eff_os == "nt":
        if "msix" in _CODEX_APPX_CACHE:
            cached_msix = _CODEX_APPX_CACHE["msix"]
            if isinstance(cached_msix, tuple) and len(cached_msix) == 2:
                val, ts = cached_msix
                if val is not None or (time.monotonic() - float(ts)) < _NEGATIVE_CACHE_TTL_SEC:
                    return val
            else:
                return cached_msix
        ps_exe = shutil.which("powershell") or r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        found_msix: str | None = None
        if os.path.isfile(ps_exe) or shutil.which("powershell"):
            try:
                res = _run_capture(
                    [
                        ps_exe,
                        "-NoLogo",
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        "(Get-AppxPackage -Name 'OpenAI.Codex' | Sort-Object Version -Descending | Select-Object -First 1).InstallLocation",
                    ],
                    timeout=5.0,
                )
                loc = (res.stdout or "").strip()
                if res.returncode == 0 and loc:
                    cand_exe = os.path.join(loc, "app", "resources", "codex.exe")
                    if os.path.isfile(cand_exe):
                        found_msix = cand_exe
            except (OSError, subprocess.SubprocessError):
                found_msix = None
        _CODEX_APPX_CACHE["msix"] = (found_msix, time.monotonic())
        return found_msix
    return None


def _check_codex_desktop_preclaim_ready(
    agent_cfg: dict[str, Any],
    *,
    store: MailboxStore,
    host_os: str | None = None,
) -> dict[str, str] | None:
    eff_os = host_os or os.name
    aid_raw = str(agent_cfg.get("agent_id") or "").strip()
    if aid_raw:
        q_counts = store.count_box_states(aid_raw)
        if q_counts["unread"] == 0 and q_counts["claimed"] == 0:
            return None

    raw_cwd = str(agent_cfg.get("cwd") or "").strip()
    raw_sid = str(agent_cfg.get("session_id") or "").strip()
    explicit_bin = str(agent_cfg.get("binary") or "").strip()
    c_homes = _discover_codex_home_candidates(
        raw_cwd,
        summary_db=agent_cfg.get("summary_db"),
        mailbox_dir=store.root,
        host_os=eff_os,
    )
    c_bin = _resolve_codex_binary(explicit_bin or None, codex_homes=c_homes, host_os=eff_os)
    if not c_bin or not (os.path.isfile(c_bin) or shutil.which(c_bin) is not None):
        return {
            "reason": "CODEX_DESKTOP_UNAVAILABLE",
            "detail": "OpenAI Codex binary ('codex.exe' / 'codex') was not found",
        }
    resolved_sid = resolve_latest_codex_session(
        raw_cwd,
        session_id=raw_sid or None,
        summary_db=agent_cfg.get("summary_db"),
        mailbox_dir=store.root,
    )
    if not resolved_sid:
        return {
            "reason": "CODEX_DESKTOP_UNAVAILABLE",
            "detail": (
                f"no active Codex Desktop thread found for workspace {raw_cwd!r} "
                "(send one initial message in Codex Desktop to materialize the thread)"
                if raw_cwd
                else "driver 'codex-desktop' requires --cwd or --session-id"
            ),
        }
    return None


def _trigger_codex_desktop_wake(
    thread_uuid: str,
    *,
    has_explicit_binary: bool = False,
) -> dict[str, Any]:
    if not _UUID_STRICT_RE.match(thread_uuid):
        return {"invoked": False, "reason": "non-uuid-session"}

    wake_uri = f"codex://threads/wake/{thread_uuid.lower()}"
    custom_waker = os.environ.get("AIM_CODEX_WAKE_BIN", "").strip()
    if custom_waker:
        w_res = _run_capture([custom_waker, wake_uri], timeout=10.0)
        return {"invoked": True, "uri": wake_uri, "returncode": w_res.returncode}

    # Keep unit tests passing custom --binary hermetic (never pop open host Desktop protocol handlers)
    if has_explicit_binary:
        return {"invoked": False, "uri": wake_uri, "reason": "hermetic-explicit-binary"}

    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            alias_exe = os.path.join(local_app, "Microsoft", "WindowsApps", "chatgpt-desktop.exe")
            if os.path.exists(alias_exe):
                try:
                    w_res = _run_capture([alias_exe, "--single-argument", wake_uri], timeout=10.0)
                    return {"invoked": True, "uri": wake_uri, "returncode": w_res.returncode}
                except (OSError, subprocess.SubprocessError):
                    pass
        cmd_exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
        w_res = _run_capture([cmd_exe, "/d", "/c", "start", "", wake_uri], timeout=10.0)
        return {"invoked": True, "uri": wake_uri, "returncode": w_res.returncode}

    wsl_cmd = "/mnt/c/Windows/System32/cmd.exe"
    if os.path.isfile(wsl_cmd):
        w_res = _run_capture([wsl_cmd, "/d", "/c", "start", "", wake_uri], cwd="/mnt/c", timeout=10.0)
        return {"invoked": True, "uri": wake_uri, "returncode": w_res.returncode}

    if sys.platform == "darwin" and shutil.which("open"):
        w_res = _run_capture(["open", "-g", wake_uri], timeout=10.0)
        return {"invoked": True, "uri": wake_uri, "returncode": w_res.returncode}

    xdg_open = shutil.which("xdg-open")
    if xdg_open:
        w_res = _run_capture([xdg_open, wake_uri], timeout=10.0)
        return {"invoked": True, "uri": wake_uri, "returncode": w_res.returncode}

    return {"invoked": False, "uri": wake_uri, "reason": "no-protocol-launcher"}


def resolve_latest_dsh_session(
    cwd: str,
    *,
    dsh_home: str | Path | None = None,
    home_dir: Path | None = None,
) -> str | None:
    """Resolve the latest non-archived DeepSeek Harness `session-*` matching `cwd` from `storages/workspace.json`."""
    target_key = _normalize_workspace_key(cwd)
    if not target_key:
        return None

    base_home = home_dir or Path.home()
    root = Path(dsh_home).expanduser() if dsh_home is not None else Path(os.environ.get("DSH_HOME") or (base_home / ".dsh"))
    ws_json = root / "storages" / "workspace.json"
    if not ws_json.is_file():
        return None

    try:
        data = json.loads(ws_json.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        global_cfg = data.get("global") if isinstance(data.get("global"), dict) else {}
        archived_raw = global_cfg.get("archivedSessionIds")
        archived = {str(x) for x in archived_raw} if isinstance(archived_raw, list) else set()
        tables = data.get("tables") if isinstance(data.get("tables"), dict) else {}
        workspaces = tables.get("workspaces") if isinstance(tables.get("workspaces"), dict) else {}

        for ws in workspaces.values():
            if not isinstance(ws, dict):
                continue
            ws_path = str(ws.get("path") or "").strip()
            if not ws_path or _normalize_workspace_key(ws_path) != target_key:
                continue
            sids = ws.get("sessionIds")
            if not isinstance(sids, list):
                continue
            eligible = [str(s).strip() for s in sids if str(s).strip() and str(s).strip() not in archived]
            if eligible:
                return validate_session_id(eligible[-1])
    except (OSError, json.JSONDecodeError, MailboxError):
        return None
    return None


def resolve_latest_agy_session(
    cwd: str,
    *,
    driver: str = "agy-desktop-sidecar",
    summary_db: str | None = None,
    home_dir: Path | None = None,
) -> str | None:
    """Resolve the most recently modified top-level Antigravity conversation_id matching `cwd`."""
    target_key = _normalize_workspace_key(cwd)
    if not target_key:
        return None

    home = home_dir or Path.home()
    if summary_db:
        candidates = [Path(summary_db).expanduser()]
    elif driver == "agy-desktop-sidecar":
        candidates = [
            home / ".gemini" / "antigravity" / "conversation_summaries.db",
            home / ".gemini" / "antigravity-ide" / "conversation_summaries.db",
        ]
    else:
        candidates = [
            home / ".gemini" / "antigravity-cli" / "conversation_summaries.db",
            home / ".gemini" / "antigravity" / "conversation_summaries.db",
        ]

    for db_path in candidates:
        if not db_path.is_file():
            continue
        for attempt in range(2):
            try:
                conn = _connect_sqlite_ro(db_path, immutable=(attempt > 0))
                try:
                    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
                    if "conversation_id" not in cols or "workspace_uris" not in cols:
                        break
                    where_parts: list[str] = []
                    if "nesting_depth" in cols:
                        where_parts.append("COALESCE(nesting_depth, 0) = 0")
                    if "killed" in cols:
                        where_parts.append("COALESCE(killed, 0) = 0")
                    where_sql = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""
                    order_sql = "last_modified_time DESC" if "last_modified_time" in cols else "rowid DESC"
                    rows = conn.execute(
                        f"SELECT conversation_id, workspace_uris FROM conversation_summaries{where_sql} ORDER BY {order_sql}"
                    ).fetchall()
                finally:
                    conn.close()

                for row in rows:
                    raw_cid = str(row[0] or "").strip()
                    raw_uris = str(row[1] or "").strip()
                    if not raw_cid or not raw_uris:
                        continue
                    try:
                        parsed_uris = json.loads(raw_uris)
                        uri_list = [str(u) for u in parsed_uris] if isinstance(parsed_uris, list) else [raw_uris]
                    except json.JSONDecodeError:
                        uri_list = [raw_uris]
                    if any(_normalize_workspace_key(u) == target_key for u in uri_list):
                        return validate_session_id(raw_cid)
                break
            except sqlite3.OperationalError:
                if attempt == 0:
                    time.sleep(0.03)
                    continue
                break
            except (sqlite3.Error, MailboxError):
                break
    return None


def _extract_muse_session_id(raw: str) -> str | None:
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        stream = obj.get("stream")
        if isinstance(stream, dict) and str(stream.get("kind") or "") == "session":
            sid = str(stream.get("id") or "").strip()
            if sid:
                try:
                    return validate_session_id(sid)
                except MailboxError:
                    continue
        for key in ("session_id", "conversation_id"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                try:
                    return validate_session_id(val)
                except MailboxError:
                    continue
    return None


def resolve_latest_muse_session(
    cwd: str,
    *,
    session_db: str | None = None,
    home_dir: Path | None = None,
) -> str | None:
    """Resolve the most recently updated Muse Code session UUID matching `cwd` via read-only `session-index.db`."""
    target_key = _normalize_workspace_key(cwd)
    if not target_key:
        return None

    if session_db:
        candidates = [Path(session_db).expanduser()]
    else:
        home = home_dir or Path.home()
        data_home_env = os.environ.get("XDG_DATA_HOME")
        candidates = []
        if data_home_env:
            candidates.append(Path(data_home_env).expanduser() / "muse" / "session-index.db")
        candidates.append(home / ".local" / "share" / "muse" / "session-index.db")

    for db_path in candidates:
        if not db_path.is_file():
            continue
        for attempt in range(2):
            try:
                uri = f"{db_path.resolve().as_uri()}?mode=ro{'' if attempt == 0 else '&immutable=1'}"
                conn = sqlite3.connect(uri, uri=True, timeout=3.0)
                try:
                    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
                    if "session_id" not in cols or "workspace_root" not in cols:
                        break
                    order_parts: list[str] = []
                    if "msp_updated_at_us" in cols and "updated_at_us" in cols:
                        order_parts.append("COALESCE(msp_updated_at_us, updated_at_us) DESC")
                    elif "msp_updated_at_us" in cols:
                        order_parts.append("msp_updated_at_us DESC")
                    elif "updated_at_us" in cols:
                        order_parts.append("updated_at_us DESC")
                    order_parts.append("rowid DESC")
                    select_cols = ["session_id", "workspace_root"]
                    if "workspace_key" in cols:
                        select_cols.append("workspace_key")
                    if "status" in cols:
                        select_cols.append("status")
                    rows = conn.execute(
                        f"SELECT {', '.join(select_cols)} FROM sessions ORDER BY {', '.join(order_parts)}"
                    ).fetchall()
                finally:
                    conn.close()

                ws_key_idx = select_cols.index("workspace_key") if "workspace_key" in select_cols else None
                status_idx = select_cols.index("status") if "status" in select_cols else None
                for row in rows:
                    raw_sid = str(row[0] or "").strip()
                    raw_ws = str(row[1] or "").strip()
                    raw_key = str(row[ws_key_idx] or "").strip() if ws_key_idx is not None else ""
                    raw_status = str(row[status_idx] or "").strip().lower() if status_idx is not None else ""
                    if not raw_sid or raw_status in ("corrupt", "invalid", "failed", "error"):
                        continue
                    if not (
                        (raw_ws and _normalize_workspace_key(raw_ws) == target_key)
                        or (raw_key and _normalize_workspace_key(raw_key) == target_key)
                    ):
                        continue
                    try:
                        return validate_session_id(raw_sid)
                    except MailboxError:
                        continue
                break
            except sqlite3.OperationalError:
                if attempt == 0:
                    time.sleep(0.02)
                    continue
                break
            except (sqlite3.Error, OSError):
                break
    return None


def is_agy_session_idle(session_id: str, summary_db: str | None = None, home_dir: Path | None = None) -> bool:
    clean_sid = validate_session_id(session_id)
    home = home_dir or Path.home()
    candidates: list[Path] = []
    presence_dirs: list[Path] = []
    if summary_db:
        db_p = Path(summary_db).expanduser()
        candidates.append(db_p)
        presence_dirs.append(db_p.parent / "presence")
    else:
        for base in (home / ".gemini" / "antigravity-cli", home / ".gemini" / "antigravity"):
            candidates.append(base / "conversation_summaries.db")
            presence_dirs.append(base / "presence")

    for p_dir in presence_dirs:
        if (p_dir / f"{clean_sid}.lock").exists():
            return False

    for db_path in candidates:
        if not db_path.is_file():
            continue
        for attempt in range(2):
            try:
                conn = _connect_sqlite_ro(db_path, immutable=(attempt > 0))
                try:
                    row = conn.execute(
                        "SELECT status, not_fully_idle FROM conversation_summaries WHERE conversation_id = ?",
                        (clean_sid,),
                    ).fetchone()
                finally:
                    conn.close()
                if row is not None:
                    status_val = str(row[0] or "")
                    busy_flag = int(row[1] or 0)
                    return status_val == "CASCADE_RUN_STATUS_IDLE" and busy_flag == 0
                break
            except sqlite3.OperationalError:
                if attempt == 0:
                    time.sleep(0.02)
                    continue
                return False
            except sqlite3.Error:
                # Fail closed on unexpected SQLite schema/corruption errors when the DB file exists
                return False
    return True


def _is_healthy_agentapi_wrapper(path: Path | str) -> bool:
    raw = os.fspath(path)
    if not os.path.isfile(raw):
        return False
    _, ext = os.path.splitext(raw)
    if ext.lower() in (".exe", ".bat", ".cmd"):
        return True
    try:
        with open(raw, "rb") as fh:
            head = fh.read(512)
    except OSError:
        return False
    if not head.startswith(b"#!"):
        return True
    if os.name == "nt":
        return False
    text = head.decode("utf-8", errors="ignore")
    m = re.search(r"""exec\s+["']?([^"'\s]+)["']?""", text)
    if m:
        raw_target = m.group(1)
        if (os.path.isabs(raw_target) or raw_target.startswith("/")) and not os.path.isfile(raw_target):
            return False
    return True


def _resolve_agentapi_prefix(binary_override: str | None = None, home_dir: Path | str | None = None) -> list[str]:
    if binary_override:
        if binary_override.lower().endswith("language_server.exe") or binary_override.endswith("agy.real"):
            return [binary_override, "agentapi"]
        if not os.path.isfile(binary_override) or _is_healthy_agentapi_wrapper(binary_override):
            return [binary_override]

    home = os.fspath(home_dir) if home_dir is not None else os.path.expanduser("~")
    win_ls = os.path.join(
        home,
        "AppData",
        "Local",
        "Programs",
        "Antigravity",
        "resources",
        "bin",
        "language_server.exe",
    )
    if os.path.isfile(win_ls):
        return [win_ls, "agentapi"]

    which_bin = shutil.which("agentapi")
    if which_bin and not which_bin.lower().endswith((".bat", ".cmd")) and _is_healthy_agentapi_wrapper(which_bin):
        return [which_bin]

    for cand in (
        os.path.join(home, ".gemini", "antigravity", "bin", "agentapi.exe"),
        os.path.join(home, ".gemini", "antigravity", "bin", "agentapi"),
        os.path.join(home, ".gemini", "antigravity-cli", "bin", "agentapi"),
    ):
        if os.path.isfile(cand) and _is_healthy_agentapi_wrapper(cand):
            return [cand]

    for agy_real in (
        os.path.join(home, ".local", "bin", "agy.real"),
        shutil.which("agy.real"),
    ):
        if agy_real and os.path.isfile(agy_real):
            return [agy_real, "agentapi"]

    bat_cand = os.path.join(home, ".gemini", "antigravity", "bin", "agentapi.bat")
    if os.path.isfile(bat_cand):
        return [bat_cand]
    return [which_bin or "agentapi"]


def _extract_json_dict(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return None


def _coerce_output_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return str(val)


def _truncate_receipt_output(text: str, limit: int = _MAX_RECEIPT_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return f"...[truncated {len(text) - limit} chars]...\n" + text[-limit:]


def _run_capture(
    cmd: list[str],
    *,
    cwd: Any = None,
    env: dict[str, str] | None = None,
    timeout: float = 300.0,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    popen_kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=5.0,
                )
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
        try:
            out_tail, err_tail = proc.communicate(timeout=5.0)
        except Exception:
            out_tail, err_tail = "", ""
        raise subprocess.TimeoutExpired(cmd, timeout, output=out_tail, stderr=err_tail) from exc

    res = subprocess.CompletedProcess(cmd, proc.returncode, stdout or "", stderr or "")
    if check and res.returncode != 0:
        raise subprocess.CalledProcessError(res.returncode, cmd, output=res.stdout, stderr=res.stderr)
    return res


def _extract_codex_session_id(raw: str) -> str | None:
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        for key in ("thread_id", "session_id", "conversation_id"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                return validate_session_id(val)
    return None


def dispatch_wake(
    agent_cfg: dict[str, Any],
    envelopes: list[dict[str, Any]],
    *,
    mailbox_dir: Path,
    dry_run: bool = False,
    timeout: float = 300.0,
    on_session_created: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    driver = str(agent_cfg.get("driver") or "none").strip()
    if driver not in DRIVER_NAMES:
        raise MailboxError(f"Unsupported driver {driver!r}; valid drivers: {', '.join(DRIVER_NAMES)}.")

    try:
        res = _dispatch_wake_inner(
            agent_cfg,
            envelopes,
            driver=driver,
            mailbox_dir=mailbox_dir,
            dry_run=dry_run,
            timeout=timeout,
            on_session_created=on_session_created,
        )
        if isinstance(res, dict):
            if isinstance(res.get("stdout"), str):
                res["stdout"] = _truncate_receipt_output(res["stdout"])
            if isinstance(res.get("stderr"), str):
                res["stderr"] = _truncate_receipt_output(res["stderr"])
        return res
    except subprocess.TimeoutExpired as exc:
        cmd = exc.cmd if isinstance(exc.cmd, list) else [str(exc.cmd)]
        return {
            "status": "FAILED",
            "driver": driver,
            "command": [str(x) for x in cmd],
            "returncode": 124,
            "stdout": _coerce_output_text(exc.stdout),
            "stderr": _coerce_output_text(exc.stderr) or f"Driver '{driver}' timed out after {timeout}s.",
            "delivered_at": utc_iso(),
        }
    except subprocess.CalledProcessError as exc:
        cmd = exc.cmd if isinstance(exc.cmd, list) else [str(exc.cmd)]
        return {
            "status": "FAILED",
            "driver": driver,
            "command": [str(x) for x in cmd],
            "returncode": exc.returncode or 1,
            "stdout": _coerce_output_text(exc.stdout),
            "stderr": _coerce_output_text(exc.stderr) or str(exc),
            "delivered_at": utc_iso(),
        }
    except (OSError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        return {
            "status": "FAILED",
            "driver": driver,
            "returncode": 1,
            "stdout": "",
            "stderr": f"{type(exc).__name__}: {exc}",
            "delivered_at": utc_iso(),
        }


def _dispatch_wake_inner(
    agent_cfg: dict[str, Any],
    envelopes: list[dict[str, Any]],
    *,
    driver: str,
    mailbox_dir: Path,
    dry_run: bool = False,
    timeout: float = 300.0,
    on_session_created: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    agent_id = validate_agent_id(str(agent_cfg["agent_id"]))
    prompt = build_wake_prompt(agent_id, envelopes, mailbox_dir, driver=driver)
    raw_cwd = agent_cfg.get("cwd")
    cwd = os.path.expanduser(str(raw_cwd)) if raw_cwd else None or None
    raw_sid = str(agent_cfg.get("session_id") or "").strip()
    session_id = validate_session_id(raw_sid) if raw_sid else None

    if driver == "none":
        return {
            "status": "SKIPPED_PASSIVE",
            "driver": driver,
            "delivered_at": utc_iso(),
        }

    if driver == "grokbot-webhook":
        webhook_url = str(agent_cfg.get("http_url") or "").strip()
        webhook_key = str(agent_cfg.get("webhook_key") or "").strip()
        webhook_key_env = str(agent_cfg.get("webhook_key_env") or "").strip()
        if not webhook_key and webhook_key_env:
            webhook_key = os.environ.get(webhook_key_env, "").strip()
        if not webhook_url or not webhook_key:
            return {
                "status": "FAILED",
                "driver": driver,
                "returncode": 1,
                "stdout": "",
                "stderr": (
                    "GROKBOT_WEBHOOK_UNCONFIGURED: register the agent with both "
                    "`--http-url <routine-webhook-url>` and `--webhook-key` (or `--webhook-key-env`)."
                ),
                "delivered_at": utc_iso(),
            }
        webhook_url = validate_webhook_url(webhook_url)
        display_url = redact_webhook_url(webhook_url)
        payload = build_grokbot_webhook_payload(agent_id, envelopes, mailbox_dir, prompt=prompt)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if dry_run:
            return {
                "status": "DRY_RUN",
                "driver": driver,
                "command": [display_url],
                "delivered_at": utc_iso(),
            }
        try:
            req = urllib.request.Request(
                webhook_url,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Authorization": f"Bearer {webhook_key}",
                    "User-Agent": "aim-mailbox",
                },
            )
            with _urlopen_no_redirect(req, timeout=min(30.0, timeout)) as resp:
                status_code = int(getattr(resp, "status", None) or resp.getcode())
                resp_text = resp.read(4096).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            try:
                err_body = exc.read(4096).decode("utf-8", errors="replace")
            except Exception:
                err_body = ""
            return {
                "status": "FAILED",
                "driver": driver,
                "command": [display_url],
                "returncode": int(exc.code or 1),
                "stdout": err_body,
                "stderr": f"Grok Bot webhook HTTP {exc.code}: {err_body[:300] or exc.reason}",
                "delivered_at": utc_iso(),
            }
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, http.client.HTTPException) as exc:
            reason = getattr(exc, "reason", None) or exc
            return {
                "status": "FAILED",
                "driver": driver,
                "command": [display_url],
                "returncode": 1,
                "stdout": "",
                "stderr": f"Grok Bot webhook request failed: {reason}",
                "delivered_at": utc_iso(),
            }
        ok = 200 <= status_code < 300
        return {
            "status": "DELIVERED" if ok else "FAILED",
            "driver": driver,
            "command": [display_url],
            "returncode": status_code,
            "stdout": resp_text,
            "stderr": "" if ok else f"Grok Bot webhook returned HTTP {status_code}: {resp_text[:300]}",
            "delivered_at": utc_iso(),
        }

    if driver == "dsh-desktop":
        explicit_url = str(agent_cfg.get("http_url") or "").strip()
        store_for_hb = MailboxStore(mailbox_dir)
        dsh_hb = store_for_hb.read_dsh_heartbeat()
        raw_base_url = explicit_url or str((dsh_hb or {}).get("http_url") or "")
        resolved_dynamically = False
        target_sid = session_id
        if not target_sid and cwd:
            dsh_home_hint = (dsh_hb or {}).get("dsh_home")
            target_sid = resolve_latest_dsh_session(str(cwd), dsh_home=dsh_home_hint)
            resolved_dynamically = target_sid is not None

        if dry_run:
            preview_url = f"{raw_base_url}/wake" if raw_base_url else "http://127.0.0.1:<dsh-bridge>/wake"
            out_dsh_dry: dict[str, Any] = {
                "status": "DRY_RUN",
                "driver": driver,
                "command": [preview_url],
                "delivered_at": utc_iso(),
            }
            if resolved_dynamically and target_sid:
                out_dsh_dry["resolved_session_id"] = target_sid
            return out_dsh_dry

        if not explicit_url:
            if not dsh_hb or not dsh_hb.get("fresh") or not raw_base_url:
                return {
                    "status": "FAILED",
                    "driver": driver,
                    "returncode": 1,
                    "stderr": (
                        "DeepSeek Harness bridge heartbeat is missing or stale. "
                        "Install with `amail install-hooks --harness dsh` and ensure DeepSeek Harness Desktop is open."
                    ),
                    "delivered_at": utc_iso(),
                }
            ok_hb, hb_err = _validate_dsh_heartbeat_confinement(dsh_hb)
            if not ok_hb:
                return {
                    "status": "FAILED",
                    "driver": driver,
                    "returncode": 1,
                    "stderr": hb_err,
                    "delivered_at": utc_iso(),
                }
        if not session_id and not cwd:
            return {
                "status": "FAILED",
                "driver": driver,
                "returncode": 1,
                "stderr": f"Agent '{agent_id}' with driver 'dsh-desktop' requires --cwd (<workspace>) or --session-id (<session_id>).",
                "delivered_at": utc_iso(),
            }

        base_url = validate_http_url(raw_base_url)
        if not _is_loopback_http_url(base_url):
            return {
                "status": "FAILED",
                "driver": driver,
                "command": [f"{base_url}/wake"],
                "returncode": 1,
                "stderr": f"DeepSeek Harness bridge URL {base_url!r} must target a loopback authority.",
                "delivered_at": utc_iso(),
            }
        headers_dsh = {"Content-Type": "application/json"}
        tok_raw = str((dsh_hb or {}).get("token_file") or "").strip() if not explicit_url else ""
        if tok_raw:
            tok_local = _translate_local_bridge_path(tok_raw)
            if not os.path.isfile(tok_local) or os.path.islink(tok_local):
                return {
                    "status": "FAILED",
                    "driver": driver,
                    "command": [f"{base_url}/wake"],
                    "returncode": 1,
                    "stderr": f"DeepSeek Harness bridge token file {tok_raw!r} not found or unsafe.",
                    "delivered_at": utc_iso(),
                }
            with open(tok_local, "r", encoding="utf-8") as fh_tok:
                headers_dsh["Authorization"] = f"Bearer {fh_tok.read().strip()}"

        wake_url = f"{base_url}/wake"
        leader_id = str(envelopes[0].get("id") or "") if envelopes else ""
        wake_payload = {
            "agent_id": agent_id,
            "cwd": str(cwd) if cwd else None,
            "session_id": session_id,
            "prompt": prompt,
            "idempotency_key": f"aim-mail:{agent_id}:{leader_id}" if leader_id else None,
        }
        try:
            req_dsh = urllib.request.Request(
                wake_url,
                data=json.dumps(wake_payload).encode("utf-8"),
                headers=headers_dsh,
                method="POST",
            )
            with _urlopen_no_redirect(req_dsh, timeout=min(30.0, timeout)) as resp:
                body_txt = resp.read(_MAX_HTTP_RESPONSE_BYTES).decode("utf-8", errors="replace")
                status_code = resp.status
            parsed_dsh = _extract_json_dict(body_txt) or {}
            returned_sid_raw = str(parsed_dsh.get("session_id") or target_sid or "").strip()
            returned_sid = validate_session_id(returned_sid_raw) if returned_sid_raw else None
            dyn_flag = bool(parsed_dsh.get("resolved_dynamically", resolved_dynamically))
            out_dsh: dict[str, Any] = {
                "status": "DELIVERED" if (200 <= status_code < 300 and parsed_dsh.get("ok") is not False) else "FAILED",
                "driver": driver,
                "command": [wake_url],
                "returncode": 0 if (200 <= status_code < 300 and parsed_dsh.get("ok") is not False) else 1,
                "stdout": body_txt,
                "stderr": "" if parsed_dsh.get("ok") is not False else str(parsed_dsh.get("error") or ""),
                "session_id": None if dyn_flag else returned_sid,
                "delivered_at": utc_iso(),
            }
            if dyn_flag and returned_sid:
                out_dsh["resolved_session_id"] = returned_sid
            return out_dsh
        except urllib.error.HTTPError as exc:
            err_txt = ""
            try:
                err_txt = exc.read().decode("utf-8", errors="replace")
            except OSError:
                pass
            return {
                "status": "FAILED",
                "driver": driver,
                "command": [wake_url],
                "returncode": exc.code or 1,
                "stdout": err_txt,
                "stderr": f"HTTP {exc.code}: {err_txt or exc.reason}",
                "delivered_at": utc_iso(),
            }
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return {
                "status": "FAILED",
                "driver": driver,
                "command": [wake_url],
                "returncode": 1,
                "stdout": "",
                "stderr": str(exc),
                "delivered_at": utc_iso(),
            }

    if driver == "agy-desktop-sidecar":
        resolved_dynamically = False
        target_sid = session_id
        if not target_sid and cwd:
            target_sid = resolve_latest_agy_session(
                str(cwd),
                driver=driver,
                summary_db=agent_cfg.get("summary_db"),
            )
            resolved_dynamically = target_sid is not None
        if not target_sid:
            if dry_run and cwd:
                prefix = _resolve_agentapi_prefix(agent_cfg.get("binary"))
                cmd = [*prefix, "send-message", f"<auto:{cwd}>", prompt]
                return {"status": "DRY_RUN", "driver": driver, "command": cmd, "delivered_at": utc_iso()}
            err_detail = (
                f"No active Antigravity Desktop conversation found for workspace {cwd!r} in conversation_summaries.db "
                "(open the project in Antigravity Desktop or pass --session-id)."
                if cwd
                else f"Agent '{agent_id}' with driver 'agy-desktop-sidecar' requires --cwd (<workspace>) or --session-id (<conversation_id>)."
            )
            return {
                "status": "FAILED",
                "driver": driver,
                "returncode": 1,
                "stderr": err_detail,
                "delivered_at": utc_iso(),
            }
        prefix = _resolve_agentapi_prefix(agent_cfg.get("binary"))
        cmd = [*prefix, "send-message", target_sid, prompt]
        if dry_run:
            out_dry: dict[str, Any] = {"status": "DRY_RUN", "driver": driver, "command": cmd, "delivered_at": utc_iso()}
            if resolved_dynamically:
                out_dry["resolved_session_id"] = target_sid
            return out_dry
        if not os.environ.get("ANTIGRAVITY_LS_ADDRESS"):
            return {
                "status": "FAILED",
                "driver": driver,
                "command": cmd,
                "returncode": 1,
                "stderr": (
                    "ANTIGRAVITY_LS_ADDRESS is not set. Run `aim-mail watch` inside an Antigravity Desktop "
                    "Sidecar (`aim-mail install-agy-sidecar`)."
                ),
                "delivered_at": utc_iso(),
            }
        run_cwd = str(cwd) if (cwd and os.path.isdir(str(cwd))) else None
        res = _run_capture(cmd, cwd=run_cwd, timeout=timeout)
        out_res: dict[str, Any] = {
            "status": "DELIVERED" if res.returncode == 0 else "FAILED",
            "driver": driver,
            "command": cmd,
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
            "delivered_at": utc_iso(),
        }
        if resolved_dynamically:
            out_res["resolved_session_id"] = target_sid
        return out_res

    if driver == "agy-cli":
        resolved_dynamically = False
        target_sid = session_id
        if not target_sid and cwd:
            target_sid = resolve_latest_agy_session(
                str(cwd),
                driver=driver,
                summary_db=agent_cfg.get("summary_db"),
            )
            resolved_dynamically = target_sid is not None
        if target_sid and not is_agy_session_idle(target_sid, summary_db=agent_cfg.get("summary_db")):
            busy_out: dict[str, Any] = {
                "status": "BUSY_DEFERRED",
                "driver": driver,
                "session_id": session_id,
                "stderr": f"Session {target_sid} is currently active (not_fully_idle); deferring wake.",
                "delivered_at": utc_iso(),
            }
            if resolved_dynamically:
                busy_out["resolved_session_id"] = target_sid
            return busy_out
        agy_bin = agent_cfg.get("binary") or shutil.which("agy") or "agy"
        cmd = [str(agy_bin), "--output-format", "json"]
        if agent_cfg.get("dangerously_skip_permissions"):
            cmd.append("--dangerously-skip-permissions")
        if target_sid:
            cmd.extend(["--conversation", target_sid])
        cmd.extend(["-p", prompt])
        if dry_run:
            cli_dry: dict[str, Any] = {"status": "DRY_RUN", "driver": driver, "command": cmd, "delivered_at": utc_iso()}
            if resolved_dynamically:
                cli_dry["resolved_session_id"] = target_sid
            return cli_dry
        run_cwd = str(cwd) if (cwd and os.path.isdir(str(cwd))) else None
        res = _run_capture(cmd, cwd=run_cwd, timeout=timeout)
        parsed = _extract_json_dict(res.stdout) or {}
        discovered_sid = str(parsed.get("conversation_id") or target_sid or "").strip() or None
        cli_res: dict[str, Any] = {
            "status": "DELIVERED" if res.returncode == 0 else "FAILED",
            "driver": driver,
            "command": cmd,
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
            "session_id": None if resolved_dynamically else discovered_sid,
            "delivered_at": utc_iso(),
        }
        if resolved_dynamically and discovered_sid:
            cli_res["resolved_session_id"] = discovered_sid
        return cli_res

    if driver == "opencode-http":
        base_url = validate_http_url(str(agent_cfg.get("http_url") or "http://127.0.0.1:4096"))
        allow_remote_http = os.environ.get("AIM_ALLOW_REMOTE_HTTP", "").strip() == "1"
        if not _is_loopback_http_url(base_url) and not allow_remote_http:
            return {
                "status": "FAILED",
                "driver": driver,
                "command": [base_url],
                "returncode": 1,
                "stderr": (
                    f"opencode-http URL {base_url!r} must target a loopback authority "
                    "(set AIM_ALLOW_REMOTE_HTTP=1 to permit non-loopback OpenCode servers)."
                ),
                "delivered_at": utc_iso(),
            }
        headers = {"Content-Type": "application/json"}
        pwd = os.environ.get("OPENCODE_SERVER_PASSWORD")
        if pwd is not None and _is_loopback_http_url(base_url):
            user = os.environ.get("OPENCODE_SERVER_USERNAME") or "opencode"
            tok = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {tok}"

        if dry_run:
            sid_seg = urllib.parse.quote(session_id, safe="") if session_id else "<auto>"
            target_ep = f"{base_url}/session/{sid_seg}/message"
            return {"status": "DRY_RUN", "driver": driver, "command": [target_ep], "delivered_at": utc_iso()}

        active_sid = session_id
        try:
            if not active_sid:
                create_req = urllib.request.Request(
                    f"{base_url}/session",
                    data=json.dumps({"title": f"aim-mailbox:{agent_id}"}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with _urlopen_no_redirect(create_req, timeout=min(15.0, timeout)) as resp:
                    created = json.loads(resp.read(_MAX_HTTP_RESPONSE_BYTES).decode("utf-8"))
                    raw_created_sid = str(created.get("id") or "").strip()
                if not raw_created_sid:
                    return {
                        "status": "FAILED",
                        "driver": driver,
                        "returncode": 1,
                        "stderr": "OpenCode POST /session did not return a session 'id'.",
                        "delivered_at": utc_iso(),
                    }
                active_sid = validate_session_id(raw_created_sid)
                if on_session_created is not None:
                    on_session_created(active_sid)

            encoded_sid = urllib.parse.quote(active_sid, safe="")
            msg_url = f"{base_url}/session/{encoded_sid}/message"
            msg_payload = {"parts": [{"type": "text", "text": prompt}]}
            msg_req = urllib.request.Request(
                msg_url,
                data=json.dumps(msg_payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with _urlopen_no_redirect(msg_req, timeout=timeout) as resp:
                body_text = resp.read(_MAX_HTTP_RESPONSE_BYTES).decode("utf-8", errors="replace")
                status_code = resp.status
            return {
                "status": "DELIVERED" if 200 <= status_code < 300 else "FAILED",
                "driver": driver,
                "command": [msg_url],
                "returncode": 0 if 200 <= status_code < 300 else 1,
                "stdout": body_text,
                "stderr": "",
                "session_id": active_sid,
                "delivered_at": utc_iso(),
            }
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except OSError:
                pass
            return {
                "status": "FAILED",
                "driver": driver,
                "command": [base_url],
                "returncode": exc.code or 1,
                "stdout": err_body,
                "stderr": f"HTTP {exc.code}: {err_body or exc.reason}",
                "session_id": active_sid,
                "delivered_at": utc_iso(),
            }
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return {
                "status": "FAILED",
                "driver": driver,
                "command": [base_url],
                "returncode": 1,
                "stdout": "",
                "stderr": str(exc),
                "session_id": active_sid,
                "delivered_at": utc_iso(),
            }

    if driver == "grok-cli":
        grok_bin = agent_cfg.get("binary") or shutil.which("grok") or "grok"
        cmd = [str(grok_bin), "--no-auto-update", "--output-format", "json"]
        if session_id:
            cmd.extend(["--resume", session_id])
        if cwd:
            cmd.extend(["--cwd", str(cwd)])
        cmd.extend(["-p", prompt])
        if dry_run:
            return {"status": "DRY_RUN", "driver": driver, "command": cmd, "delivered_at": utc_iso()}
        run_cwd = str(cwd) if (cwd and os.path.isdir(str(cwd))) else None
        res = _run_capture(cmd, cwd=run_cwd, timeout=timeout)
        return {
            "status": "DELIVERED" if res.returncode == 0 else "FAILED",
            "driver": driver,
            "command": cmd,
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
            "session_id": session_id,
            "delivered_at": utc_iso(),
        }

    if driver == "muse-cli":
        muse_bin = str(agent_cfg.get("binary") or shutil.which("muse") or "muse")
        if os.name == "nt" and muse_bin.lower().endswith(".cmd") and os.path.isfile(muse_bin):
            muse_dir = os.path.dirname(muse_bin)
            try:
                sib_exes = sorted(
                    os.path.join(muse_dir, e.name)
                    for e in os.scandir(muse_dir)
                    if e.is_file() and e.name.lower().startswith("muse-bin-") and e.name.lower().endswith(".exe")
                )
                if sib_exes:
                    muse_bin = sib_exes[-1]
            except OSError:
                pass
        resolved_dynamically = False
        target_sid = session_id
        if not target_sid and cwd:
            target_sid = resolve_latest_muse_session(
                str(cwd),
                session_db=agent_cfg.get("summary_db"),
            )
            resolved_dynamically = target_sid is not None
        try:
            max_steps = int(agent_cfg.get("max_model_steps") or 12)
        except (TypeError, ValueError):
            max_steps = 12
        if max_steps <= 0:
            max_steps = 12
        cmd = [str(muse_bin), "exec", "--json"]
        if agent_cfg.get("dangerously_skip_permissions"):
            cmd.append("--disable-approval")
        cmd.extend(["--max-model-steps", str(max_steps)])
        if target_sid:
            cmd.extend(["--session-id", target_sid])
        cmd.append(prompt)
        if dry_run:
            muse_dry: dict[str, Any] = {
                "status": "DRY_RUN",
                "driver": driver,
                "command": cmd,
                "delivered_at": utc_iso(),
            }
            if resolved_dynamically:
                muse_dry["resolved_session_id"] = target_sid
            return muse_dry
        run_cwd = str(cwd) if (cwd and os.path.isdir(str(cwd))) else None
        res = _run_capture(cmd, cwd=run_cwd, timeout=timeout)
        discovered_sid = _extract_muse_session_id(res.stdout) or target_sid
        muse_res: dict[str, Any] = {
            "status": "DELIVERED" if res.returncode == 0 else "FAILED",
            "driver": driver,
            "command": cmd,
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
            "session_id": None if resolved_dynamically else discovered_sid,
            "delivered_at": utc_iso(),
        }
        if resolved_dynamically and discovered_sid:
            muse_res["resolved_session_id"] = discovered_sid
        return muse_res

    if driver == "codex-desktop":
        explicit_bin = str(agent_cfg.get("binary") or "").strip()
        c_homes = _discover_codex_home_candidates(
            str(cwd) if cwd else None,
            summary_db=agent_cfg.get("summary_db"),
            mailbox_dir=mailbox_dir,
        )
        codex_bin = _resolve_codex_binary(explicit_bin or None, codex_homes=c_homes) or "codex"
        resolved_dynamically = False
        if session_id:
            target_sid = (
                resolve_latest_codex_session(
                    str(cwd or ""),
                    session_id=session_id,
                    summary_db=agent_cfg.get("summary_db"),
                    mailbox_dir=mailbox_dir,
                )
                or session_id
            )
        elif cwd:
            target_sid = resolve_latest_codex_session(
                str(cwd),
                summary_db=agent_cfg.get("summary_db"),
                mailbox_dir=mailbox_dir,
            )
            resolved_dynamically = target_sid is not None
        else:
            target_sid = None

        if not target_sid:
            if dry_run and cwd:
                dry_cmd = [str(codex_bin), "queue", "--thread", f"<auto:{cwd}>", "--message", prompt]
                return {"status": "DRY_RUN", "driver": driver, "command": dry_cmd, "delivered_at": utc_iso()}
            err_msg = (
                f"No active OpenAI Codex thread found for workspace {cwd!r} in state_5.sqlite "
                "(send one initial message in Codex Desktop or pass --session-id)."
                if cwd
                else f"Agent '{agent_id}' with driver 'codex-desktop' requires --cwd (<workspace>) or --session-id (<thread_id>)."
            )
            return {
                "status": "FAILED",
                "driver": driver,
                "returncode": 1,
                "stderr": err_msg,
                "delivered_at": utc_iso(),
            }

        queue_cmd = [str(codex_bin), "queue", "--thread", target_sid, "--message", prompt]
        wake_uri = f"codex://threads/wake/{target_sid.lower()}" if _UUID_STRICT_RE.match(target_sid) else None
        if dry_run:
            cdx_dry: dict[str, Any] = {
                "status": "DRY_RUN",
                "driver": driver,
                "command": queue_cmd,
                "wake_uri": wake_uri,
                "delivered_at": utc_iso(),
            }
            if resolved_dynamically:
                cdx_dry["resolved_session_id"] = target_sid
            return cdx_dry

        res_q = _run_capture(queue_cmd, timeout=min(60.0, timeout))
        if res_q.returncode != 0:
            return {
                "status": "FAILED",
                "driver": driver,
                "command": queue_cmd,
                "returncode": res_q.returncode,
                "stdout": res_q.stdout,
                "stderr": res_q.stderr,
                "delivered_at": utc_iso(),
            }

        wake_info = _trigger_codex_desktop_wake(target_sid, has_explicit_binary=bool(explicit_bin))
        cdx_out: dict[str, Any] = {
            "status": "DELIVERED",
            "driver": driver,
            "command": queue_cmd,
            "wake": wake_info,
            "returncode": 0,
            "stdout": res_q.stdout,
            "stderr": res_q.stderr,
            "session_id": None if resolved_dynamically else target_sid,
            "delivered_at": utc_iso(),
        }
        if resolved_dynamically:
            cdx_out["resolved_session_id"] = target_sid
        return cdx_out

    if driver == "codex-cli":
        codex_bin = agent_cfg.get("binary") or shutil.which("codex") or "codex"
        if session_id:
            cmd = [str(codex_bin), "exec", "resume", "--json", session_id, prompt]
        else:
            cmd = [str(codex_bin), "exec", "--json", "--add-dir", str(mailbox_dir), prompt]
        if dry_run:
            return {"status": "DRY_RUN", "driver": driver, "command": cmd, "delivered_at": utc_iso()}
        run_cwd = str(cwd) if (cwd and os.path.isdir(str(cwd))) else None
        res = _run_capture(cmd, cwd=run_cwd, timeout=timeout)
        discovered_sid = _extract_codex_session_id(res.stdout) or session_id
        return {
            "status": "DELIVERED" if res.returncode == 0 else "FAILED",
            "driver": driver,
            "command": cmd,
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
            "session_id": discovered_sid,
            "delivered_at": utc_iso(),
        }

    if driver == "vscode-chat":
        code_bin = agent_cfg.get("binary") or shutil.which("code") or "code"
        cmd = [str(code_bin), "chat", "-m", "agent", "-r", prompt]
        if dry_run:
            return {"status": "DRY_RUN", "driver": driver, "command": cmd, "delivered_at": utc_iso()}
        run_cwd = str(cwd) if (cwd and os.path.isdir(str(cwd))) else None
        res = _run_capture(cmd, cwd=run_cwd, timeout=timeout)
        return {
            "status": "DELIVERED" if res.returncode == 0 else "FAILED",
            "driver": driver,
            "command": cmd,
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
            "delivered_at": utc_iso(),
        }

    if driver == "tmux":
        explicit_tmux = str(agent_cfg.get("binary") or "").strip()
        resolved_prefix, via_wsl = _resolve_tmux_prefix(explicit_tmux)
        tmux_prefix = resolved_prefix or [explicit_tmux or "tmux"]
        target_session = str(agent_cfg.get("tmux_session") or agent_id).strip()
        clean_target = target_session.lstrip("=")
        session_target = f"={clean_target.split(':', 1)[0]}"
        pane_target = f"={clean_target}" if ":" in clean_target else f"={clean_target}:"
        mb_override = _to_wsl_mnt_path(str(mailbox_dir)) if via_wsl else None
        doorbell = build_tmux_doorbell(agent_id, envelopes, mailbox_dir, mailbox_dir_override=mb_override)
        msg_ids = [validate_message_id(str(e["id"]), allow_json_ext=False) for e in envelopes]
        buf_name = f"aim_mail_{msg_ids[0][-12:]}"
        plan = [
            [*tmux_prefix, "has-session", "-t", session_target],
            [*tmux_prefix, "set-buffer", "-b", buf_name, "--", doorbell],
            [*tmux_prefix, "paste-buffer", "-b", buf_name, "-d", "-p", "-t", pane_target],
            [*tmux_prefix, "send-keys", "-t", pane_target, "Enter"],
        ]
        if dry_run:
            return {"status": "DRY_RUN", "driver": driver, "command": plan[-1], "doorbell": doorbell, "delivered_at": utc_iso()}

        chk = _run_capture(plan[0], timeout=10)
        if chk.returncode != 0:
            return {
                "status": "FAILED",
                "driver": driver,
                "command": plan[0],
                "returncode": chk.returncode,
                "stderr": chk.stderr or f"tmux session '{target_session}' not found.",
                "delivered_at": utc_iso(),
            }
        pane_chk = _run_capture(
            [*tmux_prefix, "display-message", "-p", "-t", pane_target, "#{pane_current_command}"],
            timeout=5,
        )
        pane_cmd = (pane_chk.stdout or "").strip().lower()
        if pane_chk.returncode == 0 and pane_cmd in _SHELL_PANE_CMDS and not agent_cfg.get("allow_shell_paste"):
            return {
                "status": "FAILED",
                "driver": driver,
                "command": plan[0],
                "returncode": 2,
                "stderr": f"RAW_SHELL_FOREGROUND: target tmux pane '{pane_target}' is running raw shell '{pane_cmd}'.",
                "delivered_at": utc_iso(),
            }
        pre_cmd = [*tmux_prefix, "capture-pane", "-t", pane_target, "-p", "-J", "-S", "-20"]
        pre_cap = _run_capture(pre_cmd, timeout=5)
        before_out = pre_cap.stdout or "" if pre_cap.returncode == 0 else ""
        if _has_live_watcher(mailbox_dir):
            is_busy, busy_reason = _is_tmux_pane_busy(before_out)
            if is_busy:
                return {
                    "status": "BUSY_DEFERRED",
                    "driver": driver,
                    "command": pre_cmd,
                    "returncode": 0,
                    "stdout": before_out[-600:] if before_out else "",
                    "stderr": (
                        f"BUSY_DEFERRED: target tmux pane '{pane_target}' is mid-turn "
                        f"({busy_reason}); live watcher will deliver when idle."
                    ),
                    "delivered_at": utc_iso(),
                }
        _run_capture(plan[1], check=True, timeout=10)
        _run_capture(plan[2], check=True, timeout=10)
        time.sleep(0.15)
        # Submit with Enter ONLY (never Escape, preventing multi-line/paste wipe on AGY & Grok)
        sub = _run_capture(plan[3], timeout=10)
        time.sleep(0.4)
        cap = _run_capture(
            [*tmux_prefix, "capture-pane", "-t", pane_target, "-p", "-J", "-S", "-120"],
            timeout=10,
        )
        cap_out = cap.stdout or ""
        cap_lines = [ln for ln in cap_out.splitlines() if ln.strip()]
        last_line = cap_lines[-1] if cap_lines else ""
        unsubmitted_composer = bool(re.match(r"^\s*(?:[>❯$#%➜]|\[?input\]?:?)\s+.*\[AIM-MAIL\b", last_line))

        def _cap_has_msg_id(text: str, mid: str) -> bool:
            if mid in text:
                return True
            # Handle mid-turn TUI queued doorbells (e.g. AGY 1.5.13+ ellipsizing `id:20261228T152343... (alt+m ...)`)
            if len(mid) >= 15:
                prefix15 = mid[:15]
                for ln in text.splitlines():
                    if "[AIM-MAIL" in ln and (f"id:{prefix15}" in ln or f"ids:{prefix15}" in ln) and ("..." in ln or "…" in ln):
                        return True
            return False

        has_all_ids = all(_cap_has_msg_id(cap_out, mid) for mid in msg_ids)
        if not has_all_ids and not unsubmitted_composer:
            after_q = _queued_aim_mail_lines(cap_out)
            before_q = _queued_aim_mail_lines(before_out)
            has_queue_hint = (
                "press up to edit queued messages" in cap_out.lower()
                or "(alt+m" in cap_out.lower()
            )
            narrow_queued_ok = (
                has_queue_hint
                and bool(after_q)
                and (
                    len(after_q) > len(before_q)
                    or "press up to edit queued messages" not in before_out.lower()
                )
            )
        else:
            narrow_queued_ok = False

        verified = (
            (sub.returncode == 0)
            and (has_all_ids or narrow_queued_ok)
            and not unsubmitted_composer
        )
        return {
            "status": "DELIVERED" if verified else "FAILED",
            "driver": driver,
            "command": plan[3],
            "returncode": 0 if verified else 2,
            "stdout": cap_out[-600:] if cap_out else "",
            "stderr": (
                ""
                if verified
                else (
                    "VERIFY_FAIL: doorbell appears unsubmitted in target tmux composer."
                    if unsubmitted_composer
                    else "VERIFY_FAIL: message ID needle(s) not found in target tmux pane capture."
                )
            ),
            "delivered_at": utc_iso(),
        }

    # driver == "command" (Custom hook / Lars vision GUI adapter)
    raw_template = agent_cfg.get("command")
    if not isinstance(raw_template, list) or not raw_template:
        return {
            "status": "FAILED",
            "driver": driver,
            "returncode": 1,
            "stderr": f"Agent '{agent_id}' with driver 'command' requires a non-empty command list (--command-json).",
            "delivered_at": utc_iso(),
        }
    all_ids = [validate_message_id(str(e["id"]), allow_json_ext=False) for e in envelopes]
    first_id = all_ids[0]
    joined_ids = ",".join(all_ids)
    fmt_vars = {
        "agent": agent_id,
        "message_id": first_id,
        "message_ids": joined_ids,
        "session_id": session_id or "",
        "mailbox_dir": str(mailbox_dir),
        "prompt": prompt,
    }
    _cmd_var_re = re.compile(r"\{(agent|message_id|message_ids|session_id|mailbox_dir|prompt)\}")
    cmd = [_cmd_var_re.sub(lambda m: fmt_vars[m.group(1)], str(part)) for part in raw_template]
    if dry_run:
        return {"status": "DRY_RUN", "driver": driver, "command": cmd, "delivered_at": utc_iso()}

    env = os.environ.copy()
    env.update(
        {
            "AIM_MAILBOX_DIR": str(mailbox_dir),
            "AIM_MAIL_AGENT": agent_id,
            "AIM_MAIL_MESSAGE_ID": first_id,
            "AIM_MAIL_MESSAGE_IDS": joined_ids,
            "AIM_MAIL_MESSAGE_COUNT": str(len(all_ids)),
            "AIM_MAIL_SESSION_ID": session_id or "",
            "AIM_MAIL_WAKE_PROMPT": prompt,
        }
    )
    res = _run_capture(cmd, cwd=cwd, env=env, timeout=timeout)
    return {
        "status": "DELIVERED" if res.returncode == 0 else "FAILED",
        "driver": driver,
        "command": cmd,
        "returncode": res.returncode,
        "stdout": res.stdout,
        "stderr": res.stderr,
        "delivered_at": utc_iso(),
    }


def install_agy_sidecar(
    mailbox_dir: Path,
    *,
    config_dir: Path | None = None,
    sidecar_id: str = "aim-mailbox",
    python_exe: str | None = None,
    interval: float = 1.5,
) -> dict[str, Any]:
    """Install and enable an Antigravity Desktop Sidecar running `aim-mail watch` non-destructively."""
    if not math.isfinite(float(interval)) or float(interval) <= 0:
        raise MailboxError(f"Invalid sidecar interval {interval!r}: must be a finite positive number.")
    cfg_root = (config_dir or (Path.home() / ".gemini" / "config")).expanduser().resolve()
    clean_sidecar_id = validate_agent_id(sidecar_id)
    sidecars_root = (cfg_root / "sidecars").resolve()
    sidecar_dir = (sidecars_root / clean_sidecar_id).resolve()
    if not sidecar_dir.is_relative_to(sidecars_root) or sidecar_dir == sidecars_root:
        raise MailboxError(f"Unsafe sidecar_id {sidecar_id!r}: escapes sidecars directory.")
    sidecar_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    py_bin = python_exe or sys.executable
    pkg_src_root = str(Path(__file__).resolve().parent.parent)
    mb_str = str(mailbox_dir)
    target_windows = str(cfg_root).startswith("/mnt/") or bool(re.match(r"^[A-Za-z]:[\\/]", str(py_bin)))
    if target_windows:
        m_mb = re.match(r"^/mnt/([A-Za-z])(?:/(.*))?$", mb_str.replace("\\", "/"))
        if m_mb:
            mb_str = f"{m_mb.group(1).upper()}:\\{(m_mb.group(2) or '').replace('/', chr(92))}"
        m_pkg = re.match(r"^/mnt/([A-Za-z])(?:/(.*))?$", pkg_src_root.replace("\\", "/"))
        if m_pkg:
            pkg_src_root = f"{m_pkg.group(1).upper()}:\\{(m_pkg.group(2) or '').replace('/', chr(92))}"

    runner_code = (
        "import sys\n"
        f"pkg_src = {pkg_src_root!r}\n"
        "if pkg_src not in sys.path:\n"
        "    sys.path.insert(0, pkg_src)\n"
        "from aim_mailbox.cli import main\n"
        "if __name__ == '__main__':\n"
        f"    raise SystemExit(main(['--mailbox-dir', {mb_str!r}, 'watch', '--interval', {str(interval)!r}]))\n"
    )
    runner_path = sidecar_dir / "sidecar_runner.py"
    write_text_atomic(runner_path, runner_code, mode=0o600, newline="\n")

    sidecar_spec = {
        "command": str(py_bin),
        "args": ["-u", "sidecar_runner.py"],
        "restart_policy": "on-failure",
        "display_name": "AIM Mailbox Sidecar",
        "description": "Zero-LLM Maildir watcher delivering inbound agent mail via agentapi send-message",
        "agent_permissions": {
            "access_grants": [
                "command(agentapi send-message)",
                "command(agentapi get-conversation-metadata)",
            ]
        },
    }
    write_json_atomic(sidecar_dir / "sidecar.json", sidecar_spec)

    config_json_path = cfg_root / "config.json"
    cfg: dict[str, Any] = {}
    if config_json_path.is_file():
        cfg = json.loads(config_json_path.read_text(encoding="utf-8"))

    sidecars_map = cfg.setdefault("sidecars", {})
    existing_entry = dict(sidecars_map.get(clean_sidecar_id) or {})
    existing_entry["enabled"] = True
    existing_entry.setdefault("schemaVersion", 1)
    sidecars_map[clean_sidecar_id] = existing_entry
    write_json_atomic(config_json_path, cfg)

    warnings: list[str] = []
    is_wsl = "microsoft" in platform.release().lower() or bool(os.environ.get("WSL_DISTRO_NAME"))
    if is_wsl and config_dir is None and python_exe is None:
        warnings.append(
            "Running under WSL without --config-dir/--python wrote WSL paths that native Windows Antigravity.exe cannot execute directly."
        )

    out: dict[str, Any] = {
        "installed": True,
        "sidecar_id": clean_sidecar_id,
        "sidecar_dir": str(sidecar_dir),
        "config_json": str(config_json_path),
        "mailbox_dir": str(mailbox_dir),
        "python": str(py_bin),
    }
    if warnings:
        out["warnings"] = warnings
    return out


def uninstall_agy_sidecar(
    *,
    config_dir: Path | None = None,
    sidecar_id: str = "aim-mailbox",
) -> dict[str, Any]:
    cfg_root = (config_dir or (Path.home() / ".gemini" / "config")).expanduser().resolve()
    clean_sidecar_id = validate_agent_id(sidecar_id)
    sidecars_root = (cfg_root / "sidecars").resolve()
    sidecar_dir = (sidecars_root / clean_sidecar_id).resolve()
    if not sidecar_dir.is_relative_to(sidecars_root) or sidecar_dir == sidecars_root:
        raise MailboxError(f"Unsafe sidecar_id {sidecar_id!r}: escapes sidecars directory.")
    config_json_path = cfg_root / "config.json"

    removed_config = False
    if config_json_path.is_file():
        cfg = json.loads(config_json_path.read_text(encoding="utf-8"))
        sidecars_map = cfg.get("sidecars")
        if isinstance(sidecars_map, dict) and clean_sidecar_id in sidecars_map:
            del sidecars_map[clean_sidecar_id]
            write_json_atomic(config_json_path, cfg)
            removed_config = True

    removed_dir = False
    if sidecar_dir.is_dir():
        shutil.rmtree(sidecar_dir)
        removed_dir = True

    return {
        "uninstalled": removed_config or removed_dir,
        "sidecar_id": clean_sidecar_id,
        "removed_config": removed_config,
        "removed_dir": removed_dir,
    }


_TMUX_SPINNER_BUSY_RE = re.compile(
    r"^\s*[\u2801-\u28ff]\s+(?:Working|Generating|Thinking|Running|\d+/\d+\s+steps\b)",
    re.IGNORECASE,
)


def _is_tmux_pane_busy(cap_out: str) -> tuple[bool, str]:
    """Detect whether an interactive CLI tmux pane (e.g. AGY CLI) is actively mid-turn."""
    lines = [ln.strip() for ln in (cap_out or "").splitlines() if ln.strip()]
    if not lines:
        return False, ""
    tail_footer = lines[-2:]
    # Explicit idle footer wins even if prior model output quoted busy strings above the composer.
    for ln in tail_footer:
        if "? for shortcuts" in ln.lower():
            return False, ""
    for ln in tail_footer:
        low = ln.lower()
        if "esc to cancel" in low:
            return True, "footer shows 'esc to cancel' (active turn)"
        if "press up to edit queued messages" in low:
            return True, "footer shows 'Press up to edit queued messages' (active turn with queued input)"
    for ln in lines[-12:]:
        if _TMUX_SPINNER_BUSY_RE.match(ln):
            return True, f"active turn spinner ({ln[:60]})"
    return False, ""


def _has_live_watcher(mailbox_dir: Path | str | None) -> bool:
    """Return True if a Sidecar or `amail watch` loop has a fresh heartbeat for `mailbox_dir`."""
    if not mailbox_dir:
        return False
    try:
        st = MailboxStore(mailbox_dir)
        for is_sidecar in (True, False):
            hb = st.read_watcher_heartbeat(sidecar=is_sidecar)
            if hb and hb.get("fresh"):
                return True
    except Exception:
        return False
    return False


def _queued_aim_mail_lines(text: str) -> list[str]:
    """Extract AGY CLI TUI queued-doorbell preview lines (including narrow-pane ellipsized lines)."""
    out: list[str] = []
    for ln in (text or "").splitlines():
        s = ln.strip()
        if "[AIM-MAIL" in s and (s.startswith("▸") or "(alt+m" in s.lower()) and ("..." in s or "…" in s):
            out.append(s)
    return out


_SHELL_PANE_CMDS = frozenset({"bash", "zsh", "sh", "dash", "fish", "ksh", "csh", "tcsh", "pwsh", "powershell", "cmd.exe"})


def _probe_live_tmux_sessions(tmux_prefix: str | list[str]) -> dict[str, str]:
    """Query all live `tmux` sessions and preferred foreground commands in a single subprocess call."""
    cmd_prefix = [tmux_prefix] if isinstance(tmux_prefix, str) else list(tmux_prefix)
    try:
        res = _run_capture(
            [*cmd_prefix, "list-panes", "-a", "-F", "#{session_name}\t#{window_active}\t#{pane_active}\t#{pane_current_command}"],
            timeout=3.0,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if res.returncode != 0 or not res.stdout:
        return {}

    sessions: dict[str, str] = {}
    for raw_line in res.stdout.splitlines():
        parts = raw_line.split("\t")
        if not parts or not parts[0].strip():
            continue
        sess = parts[0].strip()
        win_act = parts[1].strip() == "1" if len(parts) > 1 else False
        pane_act = parts[2].strip() == "1" if len(parts) > 2 else False
        cmd = parts[3].strip() if len(parts) > 3 else ""

        prev = sessions.get(sess)
        if prev is None:
            sessions[sess] = cmd
            continue
        prev_is_shell = prev.lower() in _SHELL_PANE_CMDS or not prev
        cmd_is_shell = cmd.lower() in _SHELL_PANE_CMDS or not cmd
        if prev_is_shell and not cmd_is_shell:
            sessions[sess] = cmd
        elif prev_is_shell == cmd_is_shell and win_act and pane_act and cmd:
            sessions[sess] = cmd
    return sessions


def _probe_tcp_endpoint(http_url: str, timeout: float = 0.2) -> tuple[bool, str]:
    import socket

    parsed = urllib.parse.urlparse(http_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not _is_loopback_http_url(f"{parsed.scheme or 'http'}://{host}:{port}"):
        return False, f"{host}:{port} non-loopback endpoint (probe blocked)"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"{host}:{port} reachable"
    except OSError as exc:
        return False, f"{host}:{port} unreachable ({exc.__class__.__name__})"


def inspect_fleet_health(
    store: MailboxStore,
    *,
    now: Any = None,
) -> dict[str, Any]:
    """
    Inspect live endpoint presence, DND guards, Sidecar heartbeat freshness, and Maildir queue
    counts (`unread`, `claimed`, `done`, `dead`) across all registered agents in one fast pass.
    """
    ref_now = now or utc_now()
    agents = store.load_agents()
    sidecar_hb = store.read_watcher_heartbeat(sidecar=True, now=ref_now)
    watch_hb = store.read_watcher_heartbeat(sidecar=False, now=ref_now)
    dsh_hb = store.read_dsh_heartbeat(now=ref_now)

    tmux_sessions: dict[str, str] = {}
    needs_default_tmux = any(
        str(c.get("driver") or "none").strip() == "tmux" and not str(c.get("binary") or "").strip()
        for c in agents.values()
    )
    if needs_default_tmux:
        default_tmux_prefix, _ = _resolve_tmux_prefix()
        if default_tmux_prefix:
            tmux_sessions = _probe_live_tmux_sessions(default_tmux_prefix)

    default_bins = {
        "agy-cli": "agy",
        "grok-cli": "grok",
        "muse-cli": "muse",
        "codex-cli": "codex",
        "vscode-chat": "code",
    }

    totals = {
        "total": len(agents),
        "online": 0,
        "ready": 0,
        "offline": 0,
        "passive": 0,
        "remote_host": 0,
        "dnd": 0,
        "unread": 0,
        "claimed": 0,
        "done": 0,
        "dead": 0,
    }
    entries: dict[str, dict[str, Any]] = {}

    for aid, cfg in sorted(agents.items()):
        drv = str(cfg.get("driver") or "none").strip()
        queues = store.count_box_states(aid)
        for st_key in ("unread", "claimed", "done", "dead"):
            totals[st_key] += queues[st_key]

        dnd_active, dnd_detail = is_agent_dnd(cfg, now=ref_now)
        if dnd_active:
            totals["dnd"] += 1

        raw_http_url = cfg.get("http_url")
        if drv == "grokbot-webhook" and raw_http_url:
            raw_http_url = redact_webhook_url(str(raw_http_url))
        target = cfg.get("session_id") or cfg.get("tmux_session") or raw_http_url
        if not target and drv in ("agy-desktop-sidecar", "agy-cli", "muse-cli", "dsh-desktop", "codex-desktop") and cfg.get("cwd"):
            target = "auto(cwd)"
        target = str(target or "-")

        presence = "OFFLINE"
        detail = ""

        if drv == "none":
            presence = "PASSIVE"
            detail = "passive inbox (driver=none)"

        elif drv == "tmux":
            explicit_bin = str(cfg.get("binary") or "").strip()
            affinity = check_driver_host_affinity(cfg)
            if affinity is not None and affinity["reason"] == "HOST_MISMATCH":
                presence = "REMOTE_HOST"
                detail = affinity["detail"]
            else:
                sess_map = _probe_live_tmux_sessions(explicit_bin) if (explicit_bin and os.path.isfile(explicit_bin)) else tmux_sessions
                raw_sess = str(cfg.get("tmux_session") or aid).strip().lstrip("=")
                clean_sess = raw_sess.split(":", 1)[0]
                if clean_sess in sess_map:
                    cmd_name = sess_map[clean_sess]
                    presence = "ONLINE"
                    detail = f"tmux:{clean_sess} ({cmd_name})" if cmd_name else f"tmux:{clean_sess}"
                else:
                    presence = "OFFLINE"
                    detail = f"tmux:{clean_sess} not running"

        elif drv == "agy-desktop-sidecar":
            raw_cwd = str(cfg.get("cwd") or "").strip()
            target_needs_nt = bool(raw_cwd and _is_windows_drive_path(raw_cwd))
            target_needs_posix = bool(raw_cwd and _is_pure_posix_path(raw_cwd))
            hb_os = str((sidecar_hb or {}).get("host_os") or "")
            hb_matches_target = bool(
                sidecar_hb
                and (not target_needs_nt or hb_os == "nt")
                and (not target_needs_posix or hb_os != "nt")
            )
            affinity = check_driver_host_affinity(cfg)
            if hb_matches_target and sidecar_hb and sidecar_hb.get("fresh"):
                presence = "ONLINE"
                detail = f"sidecar pid={sidecar_hb.get('pid')} host={hb_os} ({sidecar_hb.get('age_seconds')}s ago)"
            elif hb_matches_target and sidecar_hb:
                presence = "OFFLINE"
                detail = f"sidecar heartbeat stale ({sidecar_hb.get('age_seconds')}s ago)"
            elif affinity is None and os.environ.get("ANTIGRAVITY_LS_ADDRESS"):
                presence = "ONLINE"
                detail = "sidecar context active"
            else:
                presence = "OFFLINE"
                detail = "no active sidecar heartbeat"

        elif drv == "dsh-desktop":
            explicit_url = str(cfg.get("http_url") or "").strip()
            if explicit_url:
                reachable, tcp_detail = _probe_tcp_endpoint(explicit_url)
                presence = "ONLINE" if reachable else "OFFLINE"
                detail = tcp_detail
            else:
                raw_cwd = str(cfg.get("cwd") or "").strip()
                target_needs_nt = bool(raw_cwd and _is_windows_drive_path(raw_cwd))
                target_needs_posix = bool(raw_cwd and _is_pure_posix_path(raw_cwd))
                hb_os = str((dsh_hb or {}).get("host_os") or "")
                hb_confined, hb_conf_err = _validate_dsh_heartbeat_confinement(dsh_hb) if dsh_hb else (False, "")
                hb_matches_target = bool(
                    dsh_hb
                    and hb_confined
                    and (not target_needs_nt or hb_os == "nt")
                    and (not target_needs_posix or hb_os != "nt")
                )
                if hb_matches_target and dsh_hb and dsh_hb.get("fresh"):
                    presence = "ONLINE"
                    detail = f"dsh pid={dsh_hb.get('pid')} host={hb_os} ({dsh_hb.get('age_seconds')}s ago)"
                elif dsh_hb and not hb_confined:
                    presence = "OFFLINE"
                    detail = hb_conf_err
                elif hb_matches_target and dsh_hb:
                    presence = "OFFLINE"
                    detail = f"dsh plugin heartbeat stale ({dsh_hb.get('age_seconds')}s ago)"
                else:
                    presence = "OFFLINE"
                    detail = "no active dsh plugin heartbeat"

        elif drv == "codex-desktop":
            raw_cwd = str(cfg.get("cwd") or "").strip()
            raw_sid = str(cfg.get("session_id") or "").strip()
            explicit_bin = str(cfg.get("binary") or "").strip()
            affinity = check_driver_host_affinity(cfg)
            if affinity is not None and affinity["reason"] == "HOST_MISMATCH":
                presence = "REMOTE_HOST"
                detail = affinity["detail"]
            else:
                c_homes = _discover_codex_home_candidates(
                    raw_cwd,
                    summary_db=cfg.get("summary_db"),
                    mailbox_dir=store.root,
                )
                c_bin = _resolve_codex_binary(explicit_bin or None, codex_homes=c_homes)
                bin_ok = bool(c_bin and (os.path.isfile(c_bin) or shutil.which(c_bin) is not None))
                resolved_sid = resolve_latest_codex_session(
                    raw_cwd,
                    session_id=raw_sid or None,
                    summary_db=cfg.get("summary_db"),
                    mailbox_dir=store.root,
                )
                if not bin_ok:
                    presence = "OFFLINE"
                    detail = "codex binary not found"
                elif not resolved_sid:
                    presence = "OFFLINE"
                    detail = "no active Codex thread found for workspace"
                else:
                    has_writer_lock = any(
                        os.path.exists(os.path.join(ch, "thread-writer-locks", f"{resolved_sid}.lock"))
                        for ch in c_homes
                    )
                    short_sid = resolved_sid[:8]
                    if has_writer_lock:
                        presence = "ONLINE"
                        detail = f"codex thread {short_sid} active (Desktop open)"
                    else:
                        presence = "READY"
                        detail = f"codex thread {short_sid} ready (queue+wake)"

        elif drv == "grokbot-webhook":
            raw_url = str(cfg.get("http_url") or "").strip()
            raw_key = str(cfg.get("webhook_key") or "").strip()
            raw_key_env = str(cfg.get("webhook_key_env") or "").strip()
            has_key = bool(raw_key or (raw_key_env and os.environ.get(raw_key_env, "").strip()))
            if raw_url and has_key:
                presence = "READY"
                detail = "grokbot webhook configured"
            else:
                presence = "OFFLINE"
                detail = "grokbot webhook URL or key not configured"

        elif drv == "opencode-http":
            url = str(cfg.get("http_url") or "http://127.0.0.1:4096")
            reachable, tcp_detail = _probe_tcp_endpoint(url)
            presence = "ONLINE" if reachable else "OFFLINE"
            detail = tcp_detail

        elif drv in default_bins:
            affinity = check_driver_host_affinity(cfg)
            if affinity is not None and affinity["reason"] == "HOST_MISMATCH":
                presence = "REMOTE_HOST"
                detail = affinity["detail"]
            else:
                explicit_bin = str(cfg.get("binary") or "").strip()
                bin_name = explicit_bin or default_bins[drv]
                found = os.path.isfile(explicit_bin) if explicit_bin else (shutil.which(bin_name) is not None)
                if found:
                    presence = "READY"
                    detail = f"{bin_name} ready"
                else:
                    presence = "OFFLINE"
                    detail = f"binary '{bin_name}' not found"

        else:
            # driver == "command"
            affinity = check_driver_host_affinity(cfg)
            if affinity is not None and affinity["reason"] == "HOST_MISMATCH":
                presence = "REMOTE_HOST"
                detail = affinity["detail"]
            else:
                raw_cmd = cfg.get("command")
                cmd0 = str(raw_cmd[0]).strip() if isinstance(raw_cmd, list) and raw_cmd else ""
                if not cmd0:
                    presence = "OFFLINE"
                    detail = "empty command list"
                elif os.path.isfile(cmd0) or shutil.which(cmd0) is not None:
                    presence = "READY"
                    detail = f"cmd:{os.path.basename(cmd0)} ready"
                else:
                    presence = "OFFLINE"
                    detail = f"executable '{cmd0}' not found"

        totals_key = presence.lower()
        if totals_key in totals:
            totals[totals_key] += 1

        entries[aid] = {
            "agent_id": aid,
            "driver": drv,
            "target": target,
            "cwd": cfg.get("cwd"),
            "status": presence,
            "dnd": dnd_active,
            "dnd_until": cfg.get("dnd_until") if dnd_active else None,
            "dnd_reason": cfg.get("dnd_reason") if dnd_active else None,
            "detail": detail,
            "dnd_detail": dnd_detail,
            "queues": queues,
        }

    return {
        "checked_at": utc_iso(ref_now),
        "mailbox_dir": str(store.root),
        "sidecar_heartbeat": sidecar_hb,
        "watch_heartbeat": watch_hb,
        "dsh_heartbeat": dsh_hb,
        "summary": totals,
        "agents": entries,
    }
