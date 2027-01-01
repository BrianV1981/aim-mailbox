from __future__ import annotations

import datetime as dt
import errno
import json
import os
import re
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

AGENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
THREAD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
TMUX_SESSION_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
ENV_VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
MAX_BODY_BYTES = 1024 * 1024
MAX_SUBJECT_CHARS = 256
_IPV4_LOOPBACK_HOST_RE = re.compile(r"^127(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}$")
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
BOX_STATES = ("unread", "claimed", "done", "dead")
PRIORITY_LEVELS = ("urgent", "normal", "low")
PRIORITY_RANK = {"urgent": 0, "normal": 1, "low": 2}


class MailboxError(RuntimeError):
    """Raised when a mailbox validation, lookup, or state transition fails."""


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def utc_iso(ts: dt.datetime | None = None) -> str:
    val = ts or utc_now()
    return val.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_utc_iso(raw: str) -> dt.datetime:
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def validate_agent_id(raw: str) -> str:
    """Normalize (strip optional leading '@', lowercase) and validate a logical agent ID safely across POSIX & Windows."""
    if not isinstance(raw, str):
        raise MailboxError("Agent ID must be a non-empty string.")
    cleaned = raw.strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
    if not cleaned or cleaned.endswith(".") or not AGENT_ID_RE.match(cleaned):
        raise MailboxError(
            f"Invalid agent ID {raw!r}: use 1-64 alphanumeric, '_', '.', or '-' characters (starting with alphanumeric, no trailing '.')."
        )
    cleaned = cleaned.lower()
    if ".." in cleaned or cleaned.split(".")[0].upper() in WINDOWS_RESERVED_NAMES:
        raise MailboxError(f"Reserved or unsafe agent ID: {raw!r}")
    return cleaned


def validate_message_id(raw: str, *, allow_json_ext: bool = True) -> str:
    """Validate a message ID or lookup prefix, blocking path separators, '..', and control characters."""
    if not isinstance(raw, str):
        raise MailboxError("Message ID must be a non-empty string.")
    cleaned = raw.strip()
    if allow_json_ext and cleaned.endswith(".json"):
        cleaned = cleaned[:-5]
    if not cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise MailboxError(f"Invalid message ID {raw!r}.")
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or cleaned.startswith("."):
        raise MailboxError(f"Unsafe message ID {raw!r}: path traversal characters are forbidden.")
    if not MESSAGE_ID_RE.match(cleaned):
        raise MailboxError(f"Invalid message ID {raw!r}.")
    return cleaned


def validate_session_id(raw: str) -> str:
    """Validate a harness session/conversation ID, blocking leading '-' flag injection and whitespace/control chars."""
    if not isinstance(raw, str):
        raise MailboxError("Session ID must be a non-empty string.")
    cleaned = raw.strip()
    if not cleaned or cleaned.startswith("-"):
        raise MailboxError(f"Invalid session ID {raw!r}: must be non-empty and cannot start with '-'.")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in cleaned):
        raise MailboxError(f"Invalid session ID {raw!r}: whitespace and control characters are forbidden.")
    return cleaned


def validate_thread_id(raw: str) -> str:
    """Validate a thread ID, blocking path traversal, slashes, whitespace, and control characters."""
    if not isinstance(raw, str):
        raise MailboxError("Thread ID must be a non-empty string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise MailboxError(f"Invalid thread ID {raw!r}: control characters are forbidden.")
    cleaned = raw.strip()
    if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned or not THREAD_ID_RE.match(cleaned):
        raise MailboxError(
            f"Invalid thread ID {raw!r}: use 1-64 alphanumeric, '_', '.', or '-' characters (no '..' or slashes)."
        )
    if cleaned.split(".")[0].upper() in WINDOWS_RESERVED_NAMES:
        raise MailboxError(f"Reserved or unsafe thread ID: {raw!r}")
    return cleaned


def validate_subject(raw: str | None) -> str:
    """Validate a single-line message subject (blocking CR/LF/control chars and capping length)."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise MailboxError("Subject must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise MailboxError("Invalid subject: newlines and control characters are forbidden.")
    cleaned = raw.strip()
    if len(cleaned) > MAX_SUBJECT_CHARS:
        raise MailboxError(f"Subject exceeds maximum length of {MAX_SUBJECT_CHARS} characters.")
    return cleaned


def validate_tmux_session(raw: str) -> str:
    """Validate a tmux session/pane target, blocking leading '-', whitespace, control chars, and shell metachars."""
    if not isinstance(raw, str):
        raise MailboxError("tmux session must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise MailboxError(f"Invalid tmux_session {raw!r}: control characters are forbidden.")
    cleaned = raw.strip()
    if not cleaned:
        return ""
    unprefixed = cleaned[1:] if cleaned.startswith("=") else cleaned
    if (
        not unprefixed
        or unprefixed.startswith("-")
        or ".." in unprefixed
        or any(ch.isspace() for ch in unprefixed)
        or not TMUX_SESSION_RE.match(unprefixed)
    ):
        raise MailboxError(
            f"Invalid tmux_session {raw!r}: use 1-128 alphanumeric, '_', '.', ':', or '-' characters (cannot start with '-')."
        )
    return cleaned


_ALLOW_RULE_KEYS = frozenset({"from", "subject_prefix", "coalesce_key", "require_no_ack"})


def validate_allow_rule(rule: Any) -> dict[str, Any]:
    """Validate a scoped sender allow-rule for unattended initial dispatches (fail-closed)."""
    if not isinstance(rule, dict):
        raise MailboxError("Each allow_rule must be a JSON object.")
    unknown = set(rule.keys()) - _ALLOW_RULE_KEYS
    if unknown:
        raise MailboxError(f"Unknown allow_rule field(s): {sorted(unknown)}")
    if "from" not in rule or not isinstance(rule["from"], str) or not rule["from"].strip():
        raise MailboxError("allow_rule requires a non-empty 'from' agent ID.")
    out: dict[str, Any] = {"from": validate_agent_id(rule["from"])}
    if "subject_prefix" in rule and rule["subject_prefix"] is not None:
        prefix = validate_subject(rule["subject_prefix"])
        if not prefix:
            raise MailboxError("allow_rule 'subject_prefix' must be non-empty when provided.")
        out["subject_prefix"] = prefix
    if "coalesce_key" in rule and rule["coalesce_key"] is not None:
        ck = str(rule["coalesce_key"]).strip()
        if not ck or len(ck) > 128 or any(ord(ch) < 32 or ord(ch) == 127 for ch in ck):
            raise MailboxError("allow_rule 'coalesce_key' must be 1-128 printable characters.")
        out["coalesce_key"] = ck
    if "require_no_ack" in rule and rule["require_no_ack"] is not None:
        if not isinstance(rule["require_no_ack"], bool):
            raise MailboxError("allow_rule 'require_no_ack' must be a boolean.")
        if rule["require_no_ack"]:
            out["require_no_ack"] = True
    return out


def is_envelope_approved(env: dict[str, Any], agent_cfg: dict[str, Any] | None) -> bool:
    """Return True if an envelope is authorized to wake `agent_cfg` (reply, operator-approved, or matching allow_rule)."""
    if env.get("in_reply_to") is not None:
        return True
    if bool(env.get("operator_approved", False)):
        return True
    if not isinstance(agent_cfg, dict):
        return False
    if bool(agent_cfg.get("allow_unapproved", False)):
        return True
    rules = agent_cfg.get("allow_rules")
    if not isinstance(rules, list) or not rules:
        return False
    try:
        sender_id = validate_agent_id(str(env.get("from") or ""))
    except MailboxError:
        return False
    subject = str(env.get("subject") or "")
    ck = str(env.get("coalesce_key") or "").strip()
    ack_required = bool(env.get("ack_required", True))
    for raw_rule in rules:
        try:
            rule = validate_allow_rule(raw_rule)
        except MailboxError:
            continue
        if rule["from"] != sender_id:
            continue
        if "subject_prefix" in rule and not subject.startswith(rule["subject_prefix"]):
            continue
        if "coalesce_key" in rule and ck != rule["coalesce_key"]:
            continue
        if rule.get("require_no_ack") and ack_required:
            continue
        return True
    return False


def validate_env_var_name(raw: str) -> str:
    """Validate an environment variable identifier (empty string clears it)."""
    if not isinstance(raw, str):
        raise MailboxError("Environment variable name must be a string.")
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if not ENV_VAR_NAME_RE.match(cleaned):
        raise MailboxError(f"Invalid environment variable name {raw!r}.")
    return cleaned


def sanitize_display_agent_id(raw: Any, *, fallback: str = "peer") -> str:
    """Return a validated logical agent ID safe for steering notices and `<system-reminder>` blocks."""
    try:
        return validate_agent_id(str(raw or ""))
    except MailboxError:
        return fallback


def is_loopback_host(host: str | None) -> bool:
    h = (host or "").strip().lower()
    return h in ("localhost", "::1") or bool(_IPV4_LOOPBACK_HOST_RE.match(h))


def redact_webhook_url(raw: str) -> str:
    """Redact path/query secret tokens in non-loopback webhook URLs for display/receipts."""
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        parsed = urllib.parse.urlparse(text)
    except ValueError:
        return "***"
    if not parsed.scheme or not parsed.netloc:
        return "***"
    if is_loopback_host(parsed.hostname):
        return text
    host_part = parsed.hostname or ""
    if ":" in host_part and not host_part.startswith("["):
        host_part = f"[{host_part}]"
    port_part = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{host_part}{port_part}/***"


def validate_http_url(raw: str) -> str:
    """Validate an HTTP(S) base URL for HTTP wake drivers (blocking file:// and other schemes)."""
    if not isinstance(raw, str):
        raise MailboxError("HTTP URL must be a non-empty string.")
    cleaned = raw.strip().rstrip("/")
    if not cleaned or len(cleaned) > 4096 or any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in cleaned):
        raise MailboxError(f"Invalid HTTP URL {raw!r}: expected http:// or https:// with host.")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise MailboxError(f"Invalid HTTP URL {raw!r}: expected http:// or https:// with host.")
    return cleaned


def validate_webhook_url(raw: str) -> str:
    """Validate a full webhook URL (requiring https:// for non-loopback hosts; preserving trailing slash/query)."""
    if not isinstance(raw, str):
        raise MailboxError("Webhook URL must be a non-empty string.")
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 4096 or any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in cleaned):
        raise MailboxError(f"Invalid webhook URL {raw!r}: expected a single http:// or https:// URL.")
    parsed = urllib.parse.urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise MailboxError(f"Invalid webhook URL {raw!r}: expected https:// (or loopback http://) with host.")
    if scheme == "http" and not is_loopback_host(parsed.hostname):
        raise MailboxError(
            f"Insecure webhook URL {raw!r}: non-loopback grokbot-webhook URLs must use https://."
        )
    return cleaned


def validate_webhook_key(raw: str) -> str:
    """Validate/normalize a Grok Bot routine webhook bearer key (empty string clears it)."""
    if not isinstance(raw, str):
        raise MailboxError("Webhook key must be a string.")
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if cleaned.lower() == "bearer":
        raise MailboxError("Invalid webhook key: missing token after 'Bearer '.")
    if cleaned.lower().startswith("bearer "):
        cleaned = cleaned[7:].strip()
    if not cleaned:
        raise MailboxError("Invalid webhook key: missing token after 'Bearer '.")
    if len(cleaned) > 4096 or any(ord(ch) < 33 or ord(ch) == 127 for ch in cleaned):
        raise MailboxError("Invalid webhook key: must be 1-4096 printable non-whitespace characters.")
    return cleaned


def validate_priority(raw: str | None) -> str:
    """Validate envelope priority lane (urgent, normal, low)."""
    if raw is None:
        return "normal"
    if not isinstance(raw, str):
        raise MailboxError("Priority must be a string.")
    cleaned = raw.strip().lower()
    if cleaned not in PRIORITY_LEVELS:
        raise MailboxError(f"Unsupported priority {raw!r}; choose from {', '.join(PRIORITY_LEVELS)}.")
    return cleaned


def validate_coalesce_key(raw: str | None) -> str | None:
    """Validate an optional envelope coalesce key."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise MailboxError("Coalesce key must be a string.")
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 128 or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise MailboxError(f"Invalid coalesce key {raw!r}: must be 1-128 printable characters.")
    return cleaned


def _chmod_safe(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _mkdir_private(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    _chmod_safe(path, 0o700)


def _ensure_within(path: Path, base_dir: Path, label: str = "path") -> Path:
    resolved_base = base_dir.resolve()
    resolved_target = path.resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise MailboxError(f"Path traversal blocked for {label}: {path}")
    return resolved_target


def resolve_mailbox_dir(explicit_dir: str | Path | None = None) -> Path:
    if explicit_dir:
        return Path(explicit_dir).expanduser().resolve()
    env_dir = os.environ.get("AIM_MAILBOX_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / ".aim" / "mailbox").resolve()


def _is_transient_fs_error(exc: OSError) -> bool:
    return isinstance(exc, PermissionError) or getattr(exc, "errno", None) in (
        errno.EACCES,
        errno.EPERM,
        errno.EBUSY,
    )


def _replace_with_retry(src: Path, dst: Path, retries: int = 6, delay: float = 0.02) -> None:
    last_exc: OSError | None = None
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if not _is_transient_fs_error(exc):
                raise
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(delay * (attempt + 1))
    if last_exc is not None:
        raise last_exc


def _unlink_with_retry(path: Path, retries: int = 6, delay: float = 0.02) -> None:
    last_exc: OSError | None = None
    for attempt in range(retries):
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if not _is_transient_fs_error(exc):
                raise
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(delay * (attempt + 1))
    if last_exc is not None:
        raise last_exc


def _read_text_with_retry(path: Path, retries: int = 6, delay: float = 0.02) -> str:
    last_exc: OSError | None = None
    for attempt in range(retries):
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            if isinstance(exc, FileNotFoundError) or not _is_transient_fs_error(exc):
                raise
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(delay * (attempt + 1))
    if last_exc is not None:
        raise last_exc
    return ""


def write_text_atomic(
    dst: Path,
    text: str,
    *,
    tmp_dir: Path | None = None,
    mode: int = 0o600,
    newline: str = "\n",
) -> None:
    _mkdir_private(dst.parent)
    stage_dir = tmp_dir or dst.parent
    _mkdir_private(stage_dir)
    tmp_path = stage_dir / f".tmp_{dst.name}_{uuid.uuid4().hex[:8]}"
    try:
        fd = os.open(str(tmp_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as fh:
            fh.write(text)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        _chmod_safe(tmp_path, mode)
        _replace_with_retry(tmp_path, dst)
        _chmod_safe(dst, mode)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def write_json_atomic(dst: Path, payload: Any, tmp_dir: Path | None = None) -> None:
    encoded = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    write_text_atomic(dst, encoded, tmp_dir=tmp_dir, mode=0o600, newline="\n")


def generate_message_id(now: dt.datetime | None = None) -> str:
    ts = (now or utc_now()).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{ts}_{uuid.uuid4().hex[:8]}"


def is_agent_dnd(
    agent_cfg: dict[str, Any] | None,
    *,
    now: dt.datetime | None = None,
) -> tuple[bool, str | None]:
    """Return `(True, detail)` when an agent's mechanical Do-Not-Disturb guard is active and unexpired."""
    if not agent_cfg or not bool(agent_cfg.get("dnd", False)):
        return False, None
    ref_now = now or utc_now()
    raw_until = agent_cfg.get("dnd_until")
    if raw_until:
        try:
            until_dt = parse_utc_iso(str(raw_until))
            if ref_now >= until_dt:
                return False, None
        except ValueError:
            pass
    reason = str(agent_cfg.get("dnd_reason") or "").strip()
    parts = ["Do-Not-Disturb active"]
    if reason:
        parts.append(f"({reason})")
    if raw_until:
        parts.append(f"until {raw_until}")
    return True, " ".join(parts)


class MailboxStore:
    """Lock-free Maildir JSON store safe across Linux, macOS, native Windows 11 NTFS, and WSL2 /mnt/c."""

    def __init__(self, root_dir: str | Path | None = None) -> None:
        self.root = resolve_mailbox_dir(root_dir)
        self.boxes_dir = self.root / "boxes"
        self.locks_dir = self.root / "locks"
        self.threads_dir = self.root / "threads"
        self.agents_file = self.root / "agents.json"

    def ensure_root(self) -> None:
        _mkdir_private(self.root)
        _mkdir_private(self.boxes_dir)
        _mkdir_private(self.locks_dir)

    def ensure_agent_box(self, agent_id: str) -> Path:
        self.ensure_root()
        aid = validate_agent_id(agent_id)
        box = self.boxes_dir / aid
        _ensure_within(box, self.boxes_dir, "agent box")
        _mkdir_private(box)
        for sub in ("tmp", *BOX_STATES):
            _mkdir_private(box / sub)
        return box

    def count_box_states(self, agent_id: str) -> dict[str, int]:
        """Count `.json` envelopes across `unread`, `claimed`, `done`, and `dead` without parsing file bodies."""
        aid = validate_agent_id(agent_id)
        agent_dir = os.path.join(str(self.boxes_dir), aid)
        counts: dict[str, int] = {st: 0 for st in BOX_STATES}
        for st in BOX_STATES:
            sub_dir = os.path.join(agent_dir, st)
            if not os.path.isdir(sub_dir):
                continue
            try:
                with os.scandir(sub_dir) as it:
                    counts[st] = sum(1 for entry in it if entry.is_file() and entry.name.endswith(".json"))
            except OSError:
                counts[st] = 0
        return counts

    def write_watcher_heartbeat(
        self,
        *,
        interval: float = 1.5,
        sidecar: bool | None = None,
        now: dt.datetime | None = None,
    ) -> dict[str, Any] | None:
        """Non-fatally record a lightweight watcher/Sidecar heartbeat in `locks/` for `<1ms` cross-OS health checks."""
        is_sidecar = bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS")) if sidecar is None else bool(sidecar)
        hb_name = "_sidecar_heartbeat.json" if is_sidecar else "_watch_heartbeat.json"
        ts = now or utc_now()
        payload: dict[str, Any] = {
            "pid": os.getpid(),
            "host_os": os.name,
            "sidecar": is_sidecar,
            "interval": float(interval),
            "updated_at": utc_iso(ts),
        }
        try:
            self.ensure_root()
            write_json_atomic(self.locks_dir / hb_name, payload)
            return payload
        except OSError:
            return None

    def _read_heartbeat_file(
        self,
        hb_name: str,
        *,
        now: dt.datetime | None = None,
        stale_multiplier: float = 4.0,
        min_fresh_seconds: float = 10.0,
    ) -> dict[str, Any] | None:
        hb_path = os.path.join(str(self.locks_dir), hb_name)
        if not os.path.isfile(hb_path):
            return None
        try:
            with open(hb_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or not data.get("updated_at"):
                return None
            updated_dt = parse_utc_iso(str(data["updated_at"]))
            ref_now = now or utc_now()
            age_sec = max(0.0, (ref_now - updated_dt).total_seconds())
            interval = float(data.get("interval") or 1.5)
            max_age = max(float(min_fresh_seconds), interval * float(stale_multiplier))
            out = dict(data)
            out["age_seconds"] = round(age_sec, 2)
            out["fresh"] = age_sec <= max_age
            return out
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    def read_watcher_heartbeat(
        self,
        *,
        sidecar: bool = True,
        now: dt.datetime | None = None,
        stale_multiplier: float = 4.0,
        min_fresh_seconds: float = 10.0,
    ) -> dict[str, Any] | None:
        """Read and evaluate freshness of the latest Sidecar or watcher heartbeat file."""
        hb_name = "_sidecar_heartbeat.json" if sidecar else "_watch_heartbeat.json"
        return self._read_heartbeat_file(
            hb_name,
            now=now,
            stale_multiplier=stale_multiplier,
            min_fresh_seconds=min_fresh_seconds,
        )

    def read_dsh_heartbeat(
        self,
        *,
        now: dt.datetime | None = None,
        stale_multiplier: float = 4.0,
        min_fresh_seconds: float = 15.0,
    ) -> dict[str, Any] | None:
        """Read and evaluate freshness of the DeepSeek Harness (`dsh`) Cordis plugin heartbeat file."""
        return self._read_heartbeat_file(
            "_dsh_heartbeat.json",
            now=now,
            stale_multiplier=stale_multiplier,
            min_fresh_seconds=min_fresh_seconds,
        )

    # ------------------------------------------------------------------
    # Logical Agent Address Book (agents.json)
    # ------------------------------------------------------------------
    def _read_agents_raw(self, *, strict: bool = False) -> dict[str, dict[str, Any]]:
        if not self.agents_file.is_file():
            return {}
        try:
            raw_text = _read_text_with_retry(self.agents_file)
            data = json.loads(raw_text)
            if isinstance(data, dict) and isinstance(data.get("agents"), dict):
                return data["agents"]
            if strict:
                raise MailboxError(f"Corrupt agent registry in {self.agents_file}: expected object with 'agents' dict.")
        except (OSError, json.JSONDecodeError) as exc:
            if strict:
                raise MailboxError(f"Failed to read agent registry {self.agents_file}: {exc}") from exc
        return {}

    def _write_lock_exclusive(self, lock_path: Path, payload: dict[str, Any]) -> None:
        """Create a lockfile atomically with full JSON payload (zero-byte window eliminated on POSIX via os.link)."""
        encoded = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
        if os.name != "nt":
            tmp_lock = self.locks_dir / f".tmp_lock_{uuid.uuid4().hex[:10]}"
            try:
                fd = os.open(str(tmp_lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                try:
                    os.write(fd, encoded)
                finally:
                    os.close(fd)
                _chmod_safe(tmp_lock, 0o600)
                os.link(str(tmp_lock), str(lock_path))
                return
            except OSError as exc:
                if isinstance(exc, FileExistsError) or getattr(exc, "errno", None) == errno.EEXIST:
                    raise FileExistsError(str(lock_path)) from exc
                # Fall back to O_CREAT|O_EXCL on filesystems without hardlink support (e.g. FAT/9P variants)
            finally:
                try:
                    tmp_lock.unlink()
                except OSError:
                    pass
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, encoded)
        finally:
            os.close(fd)
        _chmod_safe(lock_path, 0o600)

    def _is_lock_expired(self, lock_path: Path, existing: dict[str, Any], default_ttl: float) -> bool:
        """Check lock expiry, using filesystem mtime on cross-OS locks to resist WSL2<->Win11 clock skew."""
        ttl = float(existing.get("ttl_seconds") or default_ttl)
        lock_host = str(existing.get("host_os") or "")
        if lock_host and lock_host != os.name:
            try:
                lock_mtime = lock_path.stat().st_mtime
                probe = self.locks_dir / f".clock_probe_{uuid.uuid4().hex[:8]}"
                try:
                    pfd = os.open(str(probe), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    os.close(pfd)
                    fs_now = probe.stat().st_mtime
                finally:
                    try:
                        probe.unlink()
                    except OSError:
                        pass
                return (fs_now - lock_mtime) >= max(1.0, ttl)
            except OSError:
                pass
        exp = parse_utc_iso(existing["expires_at"])
        return utc_now() >= exp

    def _acquire_agents_lock(self, timeout: float = 5.0) -> tuple[Path, str]:
        self.ensure_root()
        lock_path = self.locks_dir / "_agents.lock.json"
        token = uuid.uuid4().hex
        lock_ttl = 30.0
        deadline = time.monotonic() + max(0.5, float(timeout))
        while True:
            now = utc_now()
            payload = {
                "token": token,
                "pid": os.getpid(),
                "host_os": os.name,
                "ttl_seconds": lock_ttl,
                "acquired_at": utc_iso(now),
                "expires_at": utc_iso(now + dt.timedelta(seconds=lock_ttl)),
            }
            try:
                self._write_lock_exclusive(lock_path, payload)
                return lock_path, token
            except (FileExistsError, PermissionError):
                try:
                    if lock_path.exists():
                        raw_txt = _read_text_with_retry(lock_path)
                        if not raw_txt.strip():
                            time.sleep(0.015)
                            continue
                        existing = json.loads(raw_txt)
                        if self._is_lock_expired(lock_path, existing, lock_ttl):
                            stale_tok = str(existing.get("token") or "")
                            if stale_tok:
                                self._reclaim_stale_lock(lock_path, "_agents", stale_tok)
                except (OSError, KeyError, ValueError, json.JSONDecodeError):
                    try:
                        if lock_path.exists() and (time.time() - lock_path.stat().st_mtime) > lock_ttl:
                            self._reclaim_stale_lock(lock_path, "_agents", None)
                    except OSError:
                        pass
                if time.monotonic() >= deadline:
                    raise MailboxError(f"Timed out waiting for agent registry lock: {lock_path}")
                time.sleep(0.01)

    def _release_agents_lock(self, lock_path: Path, token: str) -> None:
        self._reclaim_stale_lock(lock_path, "_agents", token)

    def load_agents(self) -> dict[str, dict[str, Any]]:
        return self._read_agents_raw(strict=False)

    def get_agent(self, agent_id: str) -> dict[str, Any] | None:
        aid = validate_agent_id(agent_id)
        return self.load_agents().get(aid)

    def register_agent(
        self,
        agent_id: str,
        *,
        driver: str | None = None,
        cwd: str | None = None,
        session_id: str | None = None,
        clear_session_id: bool = False,
        tmux_session: str | None = None,
        http_url: str | None = None,
        webhook_key: str | None = None,
        webhook_key_env: str | None = None,
        command: list[str] | None = None,
        binary: str | None = None,
        summary_db: str | None = None,
        allow_unapproved: bool | None = None,
        allow_rules: list[dict[str, Any]] | None = None,
        clear_allow_rules: bool = False,
        dangerously_skip_permissions: bool | None = None,
        dnd: bool | None = None,
        dnd_ttl: float | None = None,
        dnd_reason: str | None = None,
        now: dt.datetime | None = None,
    ) -> dict[str, Any]:
        if clear_session_id and session_id is not None:
            raise MailboxError("Cannot combine --session-id and --clear-session-id.")
        if clear_allow_rules and allow_rules is not None:
            raise MailboxError("Cannot combine --allow-rule-json and --clear-allow-rules.")
        validated_allow_rules: list[dict[str, Any]] | None = None
        if allow_rules is not None:
            validated_allow_rules = [validate_allow_rule(r) for r in allow_rules]
        if dnd is False and (dnd_ttl is not None or dnd_reason is not None):
            raise MailboxError("Cannot combine --no-dnd with --dnd-ttl or --dnd-reason.")
        if dnd_ttl is not None:
            ttl_val = float(dnd_ttl)
            if ttl_val <= 0:
                raise MailboxError("--dnd-ttl must be positive seconds.")
        clean_dnd_reason: str | None = None
        if dnd_reason is not None:
            clean_dnd_reason = str(dnd_reason).strip()
            if len(clean_dnd_reason) > 200 or any(ord(ch) < 32 or ord(ch) == 127 for ch in clean_dnd_reason):
                raise MailboxError("Invalid --dnd-reason: must be <= 200 printable characters.")
        self.ensure_root()
        aid = validate_agent_id(agent_id)
        self.ensure_agent_box(aid)
        lock_path, token = self._acquire_agents_lock()
        try:
            agents = self._read_agents_raw(strict=True)
            entry = dict(agents.get(aid) or {"agent_id": aid, "driver": "none"})
            entry["agent_id"] = aid
            if driver is not None:
                entry["driver"] = driver.strip()
            if cwd is not None:
                entry["cwd"] = cwd
            if clear_session_id:
                entry.pop("session_id", None)
            elif session_id is not None:
                entry["session_id"] = validate_session_id(session_id)
            if tmux_session is not None:
                clean_tmux = validate_tmux_session(tmux_session)
                if clean_tmux:
                    entry["tmux_session"] = clean_tmux
                else:
                    entry.pop("tmux_session", None)
            if http_url is not None:
                if str(entry.get("driver") or "").strip() == "grokbot-webhook":
                    entry["http_url"] = validate_webhook_url(http_url)
                else:
                    entry["http_url"] = validate_http_url(http_url)
            if webhook_key is not None:
                clean_webhook_key = validate_webhook_key(webhook_key)
                if clean_webhook_key:
                    entry["webhook_key"] = clean_webhook_key
                else:
                    entry.pop("webhook_key", None)
            if webhook_key_env is not None:
                clean_env_name = validate_env_var_name(webhook_key_env)
                if clean_env_name:
                    entry["webhook_key_env"] = clean_env_name
                else:
                    entry.pop("webhook_key_env", None)
            if command is not None:
                entry["command"] = list(command)
            if binary is not None:
                entry["binary"] = binary
            if summary_db is not None:
                entry["summary_db"] = summary_db
            if allow_unapproved is not None:
                entry["allow_unapproved"] = bool(allow_unapproved)
            if clear_allow_rules:
                entry.pop("allow_rules", None)
            elif validated_allow_rules is not None:
                if validated_allow_rules:
                    entry["allow_rules"] = validated_allow_rules
                else:
                    entry.pop("allow_rules", None)
            if dangerously_skip_permissions is not None:
                entry["dangerously_skip_permissions"] = bool(dangerously_skip_permissions)
            eff_dnd = dnd
            if eff_dnd is None and (dnd_ttl is not None or clean_dnd_reason is not None):
                eff_dnd = True
            ref_now = now or utc_now()
            if eff_dnd is True:
                entry["dnd"] = True
                if dnd_ttl is not None:
                    entry["dnd_until"] = utc_iso(ref_now + dt.timedelta(seconds=float(dnd_ttl)))
                else:
                    entry.pop("dnd_until", None)
                if clean_dnd_reason is not None:
                    if clean_dnd_reason:
                        entry["dnd_reason"] = clean_dnd_reason
                    else:
                        entry.pop("dnd_reason", None)
            elif eff_dnd is False:
                entry.pop("dnd", None)
                entry.pop("dnd_until", None)
                entry.pop("dnd_reason", None)
            entry["updated_at"] = utc_iso(ref_now)
            agents[aid] = entry
            write_json_atomic(self.agents_file, {"schema_version": 1, "agents": agents})
            return entry
        finally:
            self._release_agents_lock(lock_path, token)

    def unregister_agent(self, agent_id: str) -> bool:
        aid = validate_agent_id(agent_id)
        lock_path, token = self._acquire_agents_lock()
        try:
            agents = self._read_agents_raw(strict=True)
            if aid not in agents:
                return False
            del agents[aid]
            write_json_atomic(self.agents_file, {"schema_version": 1, "agents": agents})
            return True
        finally:
            self._release_agents_lock(lock_path, token)

    # ------------------------------------------------------------------
    # Per-Agent Dispatch Lease Locks (locks/<agent>.lock.json)
    # ------------------------------------------------------------------
    def _reclaim_stale_lock(self, lock_path: Path, lock_key: str, expected_token: str | None) -> bool:
        """Atomically serialize stale-lock reclamation and owner release using one per-lock guard."""
        safe_key = re.sub(r"[^A-Za-z0-9_.-]", "_", lock_key)[:48]
        guard_path = self.locks_dir / f".reclaim_{safe_key}"
        acquired_guard = False
        for _ in range(6):
            try:
                gfd = os.open(str(guard_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(gfd)
                acquired_guard = True
                break
            except FileExistsError:
                try:
                    if (time.time() - guard_path.stat().st_mtime) > 30.0:
                        _unlink_with_retry(guard_path)
                        continue
                except OSError:
                    pass
                time.sleep(0.01)
            except OSError:
                return False
        if not acquired_guard:
            return False

        try:
            if not lock_path.exists():
                return False
            if expected_token is not None:
                try:
                    current = json.loads(_read_text_with_retry(lock_path))
                    if current.get("token") != expected_token:
                        return False
                except (OSError, json.JSONDecodeError):
                    return False
            _unlink_with_retry(lock_path)
            return True
        except OSError:
            return False
        finally:
            try:
                guard_path.unlink()
            except OSError:
                pass

    def acquire_agent_lock(self, agent_id: str, ttl_seconds: float = 600.0) -> str | None:
        self.ensure_root()
        aid = validate_agent_id(agent_id)
        lock_path = self.locks_dir / f"{aid}.lock.json"
        token = uuid.uuid4().hex
        eff_ttl = max(1.0, float(ttl_seconds))
        now = utc_now()
        expires = now + dt.timedelta(seconds=eff_ttl)
        payload = {
            "agent_id": aid,
            "token": token,
            "pid": os.getpid(),
            "host_os": os.name,
            "ttl_seconds": eff_ttl,
            "acquired_at": utc_iso(now),
            "expires_at": utc_iso(expires),
        }

        for _ in range(6):
            try:
                self._write_lock_exclusive(lock_path, payload)
                return token
            except PermissionError:
                time.sleep(0.02)
                continue
            except FileExistsError:
                try:
                    raw_txt = _read_text_with_retry(lock_path)
                    if not raw_txt.strip():
                        time.sleep(0.015)
                        continue
                    existing = json.loads(raw_txt)
                    if self._is_lock_expired(lock_path, existing, eff_ttl):
                        stale_tok = str(existing.get("token") or "")
                        if stale_tok and self._reclaim_stale_lock(lock_path, aid, stale_tok):
                            continue
                except (OSError, KeyError, ValueError, json.JSONDecodeError):
                    try:
                        if lock_path.exists() and (time.time() - lock_path.stat().st_mtime) > eff_ttl:
                            if self._reclaim_stale_lock(lock_path, aid, None):
                                continue
                    except OSError:
                        pass
                return None
        return None

    def release_agent_lock(self, agent_id: str, token: str) -> bool:
        aid = validate_agent_id(agent_id)
        lock_path = self.locks_dir / f"{aid}.lock.json"
        if not lock_path.is_file():
            return False
        return self._reclaim_stale_lock(lock_path, aid, token)

    # ------------------------------------------------------------------
    # Envelope Operations
    # ------------------------------------------------------------------
    def _thread_meta_path(self, thread_id: str) -> Path:
        clean_tid = validate_thread_id(thread_id)
        meta_path = self.threads_dir / f"{clean_tid}.json"
        _ensure_within(meta_path, self.threads_dir, "thread metadata")
        return meta_path

    def _record_thread_bounds(self, thread_id: str, hop_count: int, max_hops: int) -> None:
        """Non-fatally maintain O(1) per-thread hop metadata under `threads/<thread_id>.json`."""
        try:
            meta_path = self._thread_meta_path(thread_id)
            highest = int(hop_count)
            min_max = int(max_hops)
            if meta_path.is_file():
                try:
                    existing = json.loads(_read_text_with_retry(meta_path))
                    if isinstance(existing, dict):
                        highest = max(highest, int(existing.get("highest_hop", 0)))
                        min_max = min(min_max, int(existing.get("max_hops", min_max)))
                except (OSError, ValueError, json.JSONDecodeError):
                    pass
            write_json_atomic(
                meta_path,
                {
                    "thread_id": validate_thread_id(thread_id),
                    "highest_hop": highest,
                    "max_hops": min_max,
                    "updated_at": utc_iso(),
                },
            )
        except (OSError, MailboxError):
            pass

    def _lookup_thread_bounds(self, thread_id: str) -> tuple[int, int] | None:
        """Return (max_hop_count, min_max_hops) across existing envelopes for a thread_id, using O(1) cache when present."""
        clean_tid = validate_thread_id(thread_id)
        meta_path = self._thread_meta_path(clean_tid)
        if meta_path.is_file():
            try:
                cached = json.loads(_read_text_with_retry(meta_path))
                if isinstance(cached, dict) and cached.get("thread_id") == clean_tid:
                    return int(cached["highest_hop"]), int(cached["max_hops"])
            except (OSError, KeyError, ValueError, json.JSONDecodeError):
                pass
        if not self.boxes_dir.is_dir():
            return None
        found = False
        highest_hop = 0
        thread_max_hops: int | None = None
        for box in self.boxes_dir.iterdir():
            if not box.is_dir():
                continue
            for st in BOX_STATES:
                st_dir = box / st
                if not st_dir.is_dir():
                    continue
                for p in st_dir.glob("*.json"):
                    try:
                        data = self._load_envelope_file(p, st_dir)
                    except (OSError, json.JSONDecodeError, MailboxError):
                        continue
                    if data.get("thread_id") != clean_tid:
                        continue
                    found = True
                    highest_hop = max(highest_hop, int(data.get("hop_count", 0)))
                    env_max = int(data.get("max_hops", 1))
                    thread_max_hops = env_max if thread_max_hops is None else min(thread_max_hops, env_max)
        if not found or thread_max_hops is None:
            return None
        self._record_thread_bounds(clean_tid, highest_hop, thread_max_hops)
        return highest_hop, thread_max_hops

    def send_envelope(
        self,
        *,
        from_agent: str,
        to_agent: str,
        body: str,
        subject: str = "",
        reply_to: str | None = None,
        refs: list[str] | None = None,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
        hop_count: int = 0,
        max_hops: int | None = 1,
        ack_required: bool = True,
        operator_approved: bool = False,
        max_attempts: int = 3,
        priority: str = "normal",
        coalesce_key: str | None = None,
    ) -> dict[str, Any]:
        sender = validate_agent_id(from_agent)
        recipient = validate_agent_id(to_agent)
        reply_target = validate_agent_id(reply_to) if reply_to else sender
        clean_priority = validate_priority(priority)
        clean_coalesce_key = validate_coalesce_key(coalesce_key)
        clean_subject = validate_subject(subject)
        clean_thread_id = validate_thread_id(thread_id) if thread_id is not None else None
        if not isinstance(body, str) or not body.strip():
            raise MailboxError("Message body must be non-empty.")
        if len(body.encode("utf-8")) > MAX_BODY_BYTES:
            raise MailboxError(f"Message body exceeds maximum size of {MAX_BODY_BYTES} bytes.")

        effective_hop = int(hop_count)
        effective_max_hops = 1 if max_hops is None else int(max_hops)
        if effective_hop < 0:
            raise MailboxError("hop_count must be >= 0.")
        if effective_max_hops < 0:
            raise MailboxError("max_hops must be >= 0.")

        if clean_thread_id and in_reply_to is None:
            bounds = self._lookup_thread_bounds(clean_thread_id)
            if bounds is not None:
                highest_hop, thread_max_hops = bounds
                effective_hop = max(effective_hop, highest_hop + 1)
                effective_max_hops = thread_max_hops if max_hops is None else min(int(max_hops), thread_max_hops)
                if effective_hop > effective_max_hops:
                    raise MailboxError(
                        f"Thread '{clean_thread_id}' hop limit exceeded ({effective_hop} > {effective_max_hops})."
                    )

        box = self.ensure_agent_box(recipient)
        now = utc_now()
        msg_id = generate_message_id(now)
        envelope: dict[str, Any] = {
            "id": msg_id,
            "thread_id": clean_thread_id or f"thr_{uuid.uuid4().hex[:12]}",
            "in_reply_to": in_reply_to,
            "from": sender,
            "to": recipient,
            "reply_to": reply_target,
            "subject": clean_subject,
            "body": body.strip(),
            "refs": [str(r) for r in (refs or []) if str(r).strip()],
            "priority": clean_priority,
            "coalesce_key": clean_coalesce_key,
            "hop_count": effective_hop,
            "max_hops": effective_max_hops,
            "ack_required": bool(ack_required),
            "operator_approved": bool(operator_approved),
            "attempts": 0,
            "max_attempts": max(1, int(max_attempts)),
            "created_at": utc_iso(now),
        }
        write_json_atomic(box / "unread" / f"{msg_id}.json", envelope, tmp_dir=box / "tmp")
        self._record_thread_bounds(str(envelope["thread_id"]), effective_hop, effective_max_hops)
        out = dict(envelope)
        out["state"] = "unread"
        return out

    def _load_envelope_file(self, path: Path, state_dir: Path) -> dict[str, Any]:
        _ensure_within(path, state_dir, "envelope")
        canonical_id = validate_message_id(path.stem, allow_json_ext=False)
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise MailboxError(f"Invalid envelope format in {path.name}: expected JSON object.")
        if "id" in data and data["id"] is not None:
            validate_message_id(str(data["id"]), allow_json_ext=False)
        data["id"] = canonical_id
        data.setdefault("priority", "normal")
        data.setdefault("coalesce_key", None)
        return data

    def _envelope_timestamp(self, data: dict[str, Any], path: Path, *, primary_keys: tuple[str, ...] = ("created_at",)) -> dt.datetime:
        for key in (*primary_keys, "created_at", "acked_at", "quarantined_at", "claimed_at"):
            raw = data.get(key)
            if raw:
                try:
                    return parse_utc_iso(str(raw))
                except ValueError:
                    continue
        return dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.timezone.utc)

    def list_inbox(
        self,
        agent_id: str,
        state: str = "unread",
        *,
        from_agent: str | None = None,
        thread_id: str | None = None,
        query: str | None = None,
        since: str | None = None,
        limit: int | None = None,
        priority: str | None = None,
    ) -> list[dict[str, Any]]:
        aid = validate_agent_id(agent_id)
        if state == "all":
            states: tuple[str, ...] = BOX_STATES
        elif state == "active":
            states = ("unread", "claimed")
        elif state in BOX_STATES:
            states = (state,)
        else:
            raise MailboxError(
                f"Unsupported inbox state {state!r}; choose from {', '.join((*BOX_STATES, 'active', 'all'))}."
            )

        from_filter = validate_agent_id(from_agent) if from_agent is not None else None
        priority_filter = validate_priority(priority) if priority is not None else None
        thread_filter: str | None = None
        if thread_id is not None:
            thread_filter = thread_id.strip()
            if not thread_filter:
                raise MailboxError("Filter --thread-id must be non-empty.")

        query_filter: str | None = None
        if query is not None:
            query_filter = query.strip().lower()
            if not query_filter:
                raise MailboxError("Filter --query must be non-empty.")

        since_dt: dt.datetime | None = None
        if since is not None:
            try:
                since_dt = parse_utc_iso(since)
            except ValueError as exc:
                raise MailboxError(f"Invalid --since ISO timestamp {since!r}: {exc}") from exc

        limit_val: int | None = None
        if limit is not None:
            limit_val = int(limit)
            if limit_val <= 0:
                raise MailboxError("Filter --limit must be >= 1.")

        box = self.boxes_dir / aid
        if not box.is_dir():
            return []

        results: list[dict[str, Any]] = []
        for st in states:
            st_dir = box / st
            if not st_dir.is_dir():
                continue
            for p in sorted(st_dir.glob("*.json")):
                try:
                    data = self._load_envelope_file(p, st_dir)
                    if from_filter is not None and str(data.get("from", "")).lower() != from_filter:
                        continue
                    if priority_filter is not None and str(data.get("priority") or "normal").lower() != priority_filter:
                        continue
                    if thread_filter is not None and str(data.get("thread_id", "")) != thread_filter:
                        continue
                    if since_dt is not None and self._envelope_timestamp(data, p) < since_dt:
                        continue
                    if query_filter is not None:
                        haystack = "\n".join(
                            [
                                str(data.get("id", "")),
                                str(data.get("thread_id", "")),
                                str(data.get("from", "")),
                                str(data.get("to", "")),
                                str(data.get("reply_to", "")),
                                str(data.get("subject", "")),
                                str(data.get("body", "")),
                                " ".join(str(r) for r in (data.get("refs") or [])),
                            ]
                        ).lower()
                        if query_filter not in haystack:
                            continue
                    data["state"] = st
                    results.append(data)
                except (OSError, json.JSONDecodeError, MailboxError):
                    continue
        results.sort(key=lambda d: str(d.get("id", "")))
        if limit_val is not None:
            results = results[:limit_val]
        return results

    def gc_mailbox(
        self,
        *,
        agent_id: str | None = None,
        done_days: float = 14,
        dead_days: float = 30,
        dry_run: bool = False,
        archive_dir: str | Path | None = None,
        now: dt.datetime | None = None,
    ) -> dict[str, Any]:
        """Prune or archive aged terminal envelopes from done/ and dead/ while never touching unread/ or claimed/."""
        if done_days < 0 or dead_days < 0:
            raise MailboxError("Retention days (--done-days, --dead-days) must be >= 0.")

        archive_root: Path | None = None
        if archive_dir is not None:
            archive_root = Path(archive_dir).expanduser().resolve()
            resolved_root = self.root.resolve()
            resolved_boxes = self.boxes_dir.resolve()
            resolved_locks = self.locks_dir.resolve()
            if (
                archive_root == resolved_root
                or archive_root.is_relative_to(resolved_boxes)
                or archive_root.is_relative_to(resolved_locks)
            ):
                raise MailboxError(
                    f"Unsafe archive directory {archive_dir!r}: cannot overlap mailbox root, boxes/, or locks/."
                )

        target_agents: list[str] = []
        if agent_id is not None:
            aid = validate_agent_id(agent_id)
            if (self.boxes_dir / aid).is_dir():
                target_agents.append(aid)
        elif self.boxes_dir.is_dir():
            for box_dir in sorted(self.boxes_dir.iterdir()):
                if not box_dir.is_dir():
                    continue
                try:
                    aid = validate_agent_id(box_dir.name)
                except MailboxError:
                    continue
                target_agents.append(aid)

        ref_now = now or utc_now()
        cutoffs = {
            "done": ref_now - dt.timedelta(days=float(done_days)),
            "dead": ref_now - dt.timedelta(days=float(dead_days)),
        }
        primary_ts_keys = {
            "done": ("acked_at",),
            "dead": ("quarantined_at",),
        }

        items: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        by_state = {"done": 0, "dead": 0}

        for aid in target_agents:
            box = self.boxes_dir / aid
            for st in ("done", "dead"):
                st_dir = box / st
                if not st_dir.is_dir():
                    continue
                cutoff = cutoffs[st]
                for p in sorted(st_dir.glob("*.json")):
                    try:
                        data = self._load_envelope_file(p, st_dir)
                    except (OSError, json.JSONDecodeError, MailboxError) as exc:
                        errors.append(
                            {
                                "agent_id": aid,
                                "state": st,
                                "file": p.name,
                                "error": str(exc),
                            }
                        )
                        continue

                    age_dt = self._envelope_timestamp(data, p, primary_keys=primary_ts_keys[st])
                    if age_dt > cutoff:
                        continue

                    msg_id = str(data["id"])
                    entry: dict[str, Any] = {
                        "agent_id": aid,
                        "state": st,
                        "message_id": msg_id,
                        "age_timestamp": utc_iso(age_dt),
                    }
                    if archive_root is not None:
                        dst = archive_root / aid / st / f"{msg_id}.json"
                        _ensure_within(dst, archive_root, "archive envelope")
                        if not dry_run:
                            archived_payload = dict(data)
                            archived_payload["archived_at"] = utc_iso(ref_now)
                            archived_payload["archived_from_state"] = st
                            write_json_atomic(dst, archived_payload)
                            _unlink_with_retry(p)
                        entry["action"] = "would_archive" if dry_run else "archived"
                        entry["archive_path"] = str(dst)
                    else:
                        if not dry_run:
                            _unlink_with_retry(p)
                        entry["action"] = "would_prune" if dry_run else "pruned"

                    by_state[st] += 1
                    items.append(entry)

            # Prune aged orphaned staging temp files (> 24h old) in tmp/
            tmp_dir = box / "tmp"
            if not dry_run and tmp_dir.is_dir():
                tmp_cutoff = ref_now.timestamp() - 86400.0
                for tp in tmp_dir.iterdir():
                    if tp.is_file() and tp.name.startswith((".tmp_", ".stage_", ".claim_")):
                        try:
                            if tp.stat().st_mtime < tmp_cutoff:
                                _unlink_with_retry(tp)
                        except OSError:
                            pass

        return {
            "dry_run": dry_run,
            "done_days": done_days,
            "dead_days": dead_days,
            "archive_dir": str(archive_root) if archive_root is not None else None,
            "checked_agents": len(target_agents),
            "pruned_count": len(items),
            "archived_count": len(items) if archive_root is not None else 0,
            "by_state": by_state,
            "items": items,
            "errors": errors,
        }

    def _find_envelope(
        self,
        agent_id: str,
        msg_id_or_prefix: str | None = None,
        states: tuple[str, ...] = BOX_STATES,
    ) -> tuple[str, Path, dict[str, Any]]:
        aid = validate_agent_id(agent_id)
        box = self.boxes_dir / aid
        if not box.is_dir():
            raise MailboxError(f"No mailbox found for agent '{aid}'.")

        if msg_id_or_prefix is None:
            active_states = tuple(st for st in ("unread", "claimed") if st in states)
            for st in active_states:
                st_dir = box / st
                if not st_dir.is_dir():
                    continue
                files = sorted(st_dir.glob("*.json"))
                if files:
                    data = self._load_envelope_file(files[0], st_dir)
                    return st, files[0], data
            raise MailboxError(f"No unread or claimed messages pending for agent '{aid}'.")

        needle = validate_message_id(msg_id_or_prefix, allow_json_ext=True)

        matches: list[tuple[str, Path, Path]] = []
        for st in states:
            st_dir = box / st
            if not st_dir.is_dir():
                continue
            exact = st_dir / f"{needle}.json"
            if exact.is_file():
                data = self._load_envelope_file(exact, st_dir)
                return st, exact, data
            for cand in sorted(st_dir.glob("*.json")):
                if cand.stem.startswith(needle) or cand.stem.endswith(needle):
                    matches.append((st, st_dir, cand))

        if not matches:
            raise MailboxError(f"Message {msg_id_or_prefix!r} not found for agent '{aid}'.")
        if len(matches) > 1:
            ids = ", ".join(p.stem for _, _, p in matches[:5])
            raise MailboxError(f"Ambiguous message prefix {msg_id_or_prefix!r} (matches: {ids}).")
        st, st_dir, found = matches[0]
        data = self._load_envelope_file(found, st_dir)
        return st, found, data

    def claim_envelope(self, agent_id: str, msg_id: str) -> dict[str, Any] | None:
        """Atomically claim an unread envelope (unread -> claimed) via hidden tmp/ staging so readers never see partial state."""
        aid = validate_agent_id(agent_id)
        clean_id = validate_message_id(msg_id, allow_json_ext=True)
        box = self.ensure_agent_box(aid)
        unread_path = box / "unread" / f"{clean_id}.json"
        claimed_path = box / "claimed" / f"{clean_id}.json"
        stage_path = box / "tmp" / f".claim_{clean_id}_{uuid.uuid4().hex[:8]}.json"
        _ensure_within(unread_path, box / "unread", "unread envelope")
        _ensure_within(claimed_path, box / "claimed", "claimed envelope")
        _ensure_within(stage_path, box / "tmp", "staged envelope")
        try:
            _replace_with_retry(unread_path, stage_path)
        except FileNotFoundError:
            return None

        try:
            data = json.loads(_read_text_with_retry(stage_path))
            if not isinstance(data, dict):
                raise MailboxError(f"Invalid envelope format in {clean_id}.json: expected JSON object.")
            data["id"] = clean_id
            data.setdefault("priority", "normal")
            data.setdefault("coalesce_key", None)
            data["attempts"] = int(data.get("attempts", 0)) + 1
            data["claimed_at"] = utc_iso()
            write_json_atomic(claimed_path, data, tmp_dir=box / "tmp")
            _unlink_with_retry(stage_path)
        except Exception:
            if stage_path.exists() and not claimed_path.exists():
                try:
                    _replace_with_retry(stage_path, unread_path)
                except OSError:
                    pass
            raise
        out = dict(data)
        out["state"] = "claimed"
        return out

    def _transition_envelope(
        self,
        src_path: Path,
        dst_path: Path,
        data: dict[str, Any],
        box: Path,
        target_state: str,
    ) -> None:
        """Atomically stage src_path to tmp/ (proving ownership), write complete JSON to dst_path, then remove stage."""
        _ensure_within(dst_path, box / target_state, "destination envelope")
        _ensure_within(src_path, box, "source envelope")
        stage_path = box / "tmp" / f".stage_{dst_path.stem}_{uuid.uuid4().hex[:8]}.json"
        _ensure_within(stage_path, box / "tmp", "staged envelope")
        _replace_with_retry(src_path, stage_path)
        try:
            write_json_atomic(dst_path, data, tmp_dir=box / "tmp")
            _unlink_with_retry(stage_path)
        except Exception:
            if stage_path.exists() and not dst_path.exists():
                try:
                    _replace_with_retry(stage_path, src_path)
                except OSError:
                    pass
            raise

    def release_claim(
        self,
        agent_id: str,
        msg_id: str,
        *,
        last_error: str = "",
        delivery: dict[str, Any] | None = None,
        defer: bool = False,
    ) -> dict[str, Any]:
        """Return a claimed envelope to unread/ for retry, or quarantine to dead/ if max_attempts reached."""
        aid = validate_agent_id(agent_id)
        clean_id = validate_message_id(msg_id, allow_json_ext=True)
        box = self.ensure_agent_box(aid)
        st, path, data = self._find_envelope(aid, clean_id, states=("claimed", "unread", "done", "dead"))
        if st in ("done", "dead"):
            out = dict(data)
            out["state"] = st
            return out
        done_path = box / "done" / f"{data['id']}.json"
        if done_path.is_file():
            done_data = self._load_envelope_file(done_path, box / "done")
            # Remove stale zombie duplicate in claimed/ or unread/ so it never loops infinitely
            if path != done_path:
                _unlink_with_retry(path)
            out = dict(done_data)
            out["state"] = "done"
            return out

        if last_error:
            data["last_error"] = last_error
        if delivery is not None:
            data["delivery"] = delivery

        attempts = int(data.get("attempts", 1))
        if defer and attempts > 0:
            attempts -= 1
            data["attempts"] = attempts
        max_attempts = int(data.get("max_attempts", 3))
        if not defer and attempts >= max_attempts:
            data["dead_reason"] = last_error or "MAX_ATTEMPTS_EXCEEDED"
            data["quarantined_at"] = utc_iso()
            dst = box / "dead" / f"{data['id']}.json"
            target_state = "dead"
        else:
            data.pop("claimed_at", None)
            dst = box / "unread" / f"{data['id']}.json"
            target_state = "unread"

        try:
            self._transition_envelope(path, dst, data, box, target_state)
        except FileNotFoundError:
            if done_path.is_file():
                done_data = self._load_envelope_file(done_path, box / "done")
                out = dict(done_data)
                out["state"] = "done"
                return out
            raise
        out = dict(data)
        out["state"] = target_state
        return out

    def reclaim_expired_claims(self, agent_id: str, lease_seconds: float = 900.0) -> list[str]:
        aid = validate_agent_id(agent_id)
        box = self.boxes_dir / aid
        claimed_dir = box / "claimed"
        if not claimed_dir.is_dir():
            return []
        reclaimed: list[str] = []
        now = utc_now()
        for p in sorted(claimed_dir.glob("*.json")):
            try:
                data = self._load_envelope_file(p, claimed_dir)
                # Lease expiry only recovers undelivered claims orphaned by a crashed
                # dispatcher before wake delivery completed. Never reclaim or re-wake
                # an envelope whose wake delivery was already confirmed DELIVERED or
                # that the target agent has already read during an in-progress turn.
                delivery = data.get("delivery")
                if isinstance(delivery, dict) and str(delivery.get("status") or "").upper() == "DELIVERED":
                    continue
                if data.get("read_at"):
                    continue
                claimed_at = parse_utc_iso(data["claimed_at"]) if data.get("claimed_at") else None
                expired = (
                    (now - claimed_at).total_seconds() >= lease_seconds
                    if claimed_at
                    else (time.time() - p.stat().st_mtime) >= lease_seconds
                )
                if expired:
                    self.release_claim(aid, data["id"], last_error="CLAIM_LEASE_EXPIRED")
                    reclaimed.append(str(data["id"]))
            except (OSError, KeyError, ValueError, json.JSONDecodeError, MailboxError):
                continue
        return reclaimed

    def record_wake_delivery(
        self,
        agent_id: str,
        msg_id: str,
        delivery: dict[str, Any],
        *,
        auto_complete_if_no_ack: bool = True,
    ) -> dict[str, Any]:
        """Persist wake delivery receipt on a claimed message (moving to done/ if ack_required is False)."""
        aid = validate_agent_id(agent_id)
        clean_id = validate_message_id(msg_id, allow_json_ext=True)
        box = self.ensure_agent_box(aid)
        st, path, data = self._find_envelope(aid, clean_id, states=("claimed", "unread", "done", "dead"))
        if st == "dead":
            out = dict(data)
            out["state"] = "dead"
            return out
        done_path = box / "done" / f"{data['id']}.json"
        if st != "done" and done_path.is_file():
            done_data = self._load_envelope_file(done_path, box / "done")
            done_data["delivery"] = delivery
            write_json_atomic(done_path, done_data, tmp_dir=box / "tmp")
            _unlink_with_retry(path)
            out = dict(done_data)
            out["state"] = "done"
            return out
        data["delivery"] = delivery
        if st == "done" or (auto_complete_if_no_ack and not data.get("ack_required", True)):
            data.setdefault("acked_at", utc_iso())
            dst = done_path
            target_state = "done"
        else:
            dst = box / "claimed" / f"{data['id']}.json"
            target_state = "claimed"

        try:
            self._transition_envelope(path, dst, data, box, target_state)
        except FileNotFoundError:
            # Woken agent concurrently ACKed (claimed -> done) during wake; update done/ without resurrecting claimed/
            if done_path.is_file():
                done_data = self._load_envelope_file(done_path, box / "done")
                done_data["delivery"] = delivery
                write_json_atomic(done_path, done_data, tmp_dir=box / "tmp")
                out = dict(done_data)
                out["state"] = "done"
                return out
            raise
        out = dict(data)
        out["state"] = target_state
        return out

    def read_message(
        self,
        agent_id: str,
        msg_id_or_prefix: str | None = None,
        *,
        claim: bool = False,
        ack: bool = False,
        auto_ack_no_ack_required: bool = True,
        mark_read: bool = True,
    ) -> dict[str, Any]:
        aid = validate_agent_id(agent_id)
        st, path, data = self._find_envelope(aid, msg_id_or_prefix)
        msg_id = str(data["id"])
        if ack:
            return self.ack_message(aid, msg_id)
        if claim and st == "unread":
            claimed = self.claim_envelope(aid, msg_id)
            if claimed is not None:
                st = "claimed"
                data = claimed
                path = self.boxes_dir / aid / "claimed" / f"{msg_id}.json"
            else:
                st, path, data = self._find_envelope(aid, msg_id)
        if auto_ack_no_ack_required and not claim and st in ("unread", "claimed") and not data.get("ack_required", True):
            return self.ack_message(aid, msg_id, note="Auto-acknowledged on read (ack_required=false)")
        if mark_read and st == "claimed" and not data.get("read_at"):
            box = self.boxes_dir / aid
            done_path = box / "done" / f"{msg_id}.json"
            if path.is_file() and not done_path.is_file():
                data = dict(data)
                data.pop("state", None)
                data["read_at"] = utc_iso()
                try:
                    write_json_atomic(path, data, tmp_dir=box / "tmp")
                    if done_path.is_file():
                        _unlink_with_retry(path)
                except OSError:
                    pass
        out = dict(data)
        out["state"] = st
        return out

    def ack_message(
        self,
        agent_id: str,
        msg_id_or_prefix: str,
        *,
        note: str = "",
        delivery: dict[str, Any] | None = None,
        coalesced_into: str | None = None,
    ) -> dict[str, Any]:
        aid = validate_agent_id(agent_id)
        box = self.ensure_agent_box(aid)
        _, path, data = self._find_envelope(aid, msg_id_or_prefix, states=("unread", "claimed", "done"))
        data["acked_at"] = data.get("acked_at") or utc_iso()
        if note.strip():
            data["ack_note"] = note.strip()
        if delivery is not None:
            data["delivery"] = delivery
        if coalesced_into is not None:
            data["coalesced_into"] = validate_message_id(coalesced_into, allow_json_ext=False)
        dst = box / "done" / f"{data['id']}.json"
        self._transition_envelope(path, dst, data, box, "done")
        out = dict(data)
        out["state"] = "done"
        return out

    def update_claimed_metadata(
        self,
        agent_id: str,
        msg_id: str,
        *,
        coalesced_ids: list[str] | None = None,
        ack_required: bool | None = None,
    ) -> dict[str, Any]:
        aid = validate_agent_id(agent_id)
        box = self.ensure_agent_box(aid)
        _, path, data = self._find_envelope(aid, msg_id, states=("claimed",))
        if coalesced_ids is not None:
            data["coalesced_ids"] = [validate_message_id(cid, allow_json_ext=False) for cid in coalesced_ids]
        if ack_required is not None:
            data["ack_required"] = bool(ack_required)
        write_json_atomic(path, data, tmp_dir=box / "tmp")
        out = dict(data)
        out["state"] = "claimed"
        return out

    def quarantine_message(
        self,
        agent_id: str,
        msg_id_or_prefix: str,
        *,
        reason: str,
        delivery: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        aid = validate_agent_id(agent_id)
        box = self.ensure_agent_box(aid)
        _, path, data = self._find_envelope(aid, msg_id_or_prefix, states=("unread", "claimed", "dead"))
        data["dead_reason"] = reason
        data["quarantined_at"] = utc_iso()
        if delivery is not None:
            data["delivery"] = delivery
        dst = box / "dead" / f"{data['id']}.json"
        self._transition_envelope(path, dst, data, box, "dead")
        out = dict(data)
        out["state"] = "dead"
        return out

    def reply_message(
        self,
        agent_id: str,
        msg_id_or_prefix: str,
        *,
        body: str,
        subject: str | None = None,
        refs: list[str] | None = None,
        ack_parent: bool = True,
        ack_required: bool = False,
        priority: str = "normal",
        coalesce_key: str | None = None,
    ) -> dict[str, Any]:
        aid = validate_agent_id(agent_id)
        try:
            _, _, parent = self._find_envelope(aid, msg_id_or_prefix, states=("unread", "claimed", "done"))
        except MailboxError:
            # Give a specific diagnostic if the parent is quarantined in dead/
            try:
                st_dead, _, _ = self._find_envelope(aid, msg_id_or_prefix, states=("dead",))
                if st_dead == "dead":
                    raise MailboxError(
                        f"Cannot reply to quarantined dead/ message {msg_id_or_prefix!r}; re-queue it first."
                    )
            except MailboxError as dead_exc:
                if "quarantined dead/" in str(dead_exc):
                    raise
            raise

        next_hop = int(parent.get("hop_count", 0)) + 1
        max_hops = int(parent.get("max_hops", 1))
        if next_hop > max_hops:
            raise MailboxError(
                f"Cannot reply to '{parent['id']}': hop limit exceeded ({next_hop} > {max_hops})."
            )

        parent_sub = str(parent.get("subject", "")).strip()
        if subject is not None:
            reply_sub = subject.strip()
        elif parent_sub and not parent_sub.lower().startswith("re:"):
            reply_sub = f"Re: {parent_sub}"
        else:
            reply_sub = parent_sub

        sent = self.send_envelope(
            from_agent=aid,
            to_agent=str(parent.get("reply_to") or parent["from"]),
            reply_to=aid,
            subject=reply_sub,
            body=body,
            refs=refs,
            thread_id=str(parent["thread_id"]),
            in_reply_to=str(parent["id"]),
            hop_count=next_hop,
            max_hops=max_hops,
            ack_required=ack_required,
            operator_approved=True,
            priority=priority,
            coalesce_key=coalesce_key,
        )
        if ack_parent:
            self.ack_message(aid, str(parent["id"]), note=f"Replied via {sent['id']}")
        return sent

    def wait_for_mail(
        self,
        agent_id: str,
        *,
        thread_id: str | None = None,
        timeout: float = 60.0,
        poll_interval: float = 0.25,
        claim: bool = False,
    ) -> dict[str, Any] | None:
        aid = validate_agent_id(agent_id)
        started_at = utc_now()
        # Prefix cushion (5s) skips historical done/ envelopes in O(1) without opening JSON files
        ts_prefix = (started_at - dt.timedelta(seconds=5)).strftime("%Y%m%dT%H%M%S")
        _canon_ts_re = re.compile(r"^\d{8}T\d{6}")
        deadline = time.monotonic() + max(0.0, float(timeout))
        interval = max(0.05, float(poll_interval))
        box = self.boxes_dir / aid
        last_done_mtime: float | None = None
        while True:
            unread = self.list_inbox(aid, state="unread")
            for msg in unread:
                if thread_id is None or msg.get("thread_id") == thread_id:
                    if claim:
                        claimed = self.claim_envelope(aid, str(msg["id"]))
                        if claimed is not None:
                            return claimed
                        continue
                    return msg

            # Detect envelopes claimed/completed by a concurrent watcher after wait started (filename-pruned)
            for post_state in ("claimed", "done"):
                st_dir = box / post_state
                if not st_dir.is_dir():
                    continue
                if post_state == "done":
                    try:
                        cur_mtime = st_dir.stat().st_mtime
                    except OSError:
                        continue
                    if last_done_mtime is not None and cur_mtime == last_done_mtime:
                        continue
                    last_done_mtime = cur_mtime
                try:
                    entries = sorted(
                        (e.name for e in os.scandir(st_dir) if e.is_file() and e.name.endswith(".json"))
                    )
                except OSError:
                    continue
                for fname in entries:
                    if _canon_ts_re.match(fname) and fname[:15] < ts_prefix:
                        continue
                    try:
                        msg = self._load_envelope_file(st_dir / fname, st_dir)
                    except (OSError, json.JSONDecodeError, MailboxError):
                        continue
                    if thread_id is not None and msg.get("thread_id") != thread_id:
                        continue
                    ts_raw = msg.get("created_at") or msg.get("claimed_at") or msg.get("acked_at")
                    if not ts_raw:
                        continue
                    try:
                        if parse_utc_iso(str(ts_raw)) >= started_at:
                            msg["state"] = post_state
                            return msg
                    except ValueError:
                        continue

            if time.monotonic() >= deadline:
                return None
            time.sleep(min(interval, max(0.01, deadline - time.monotonic())))
