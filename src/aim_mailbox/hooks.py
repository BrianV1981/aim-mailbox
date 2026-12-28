from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .store import (
    MailboxError,
    _unlink_with_retry,
    resolve_mailbox_dir,
    validate_agent_id,
    write_json_atomic,
    write_text_atomic,
)

HARNESS_NAMES = ("agy", "opencode", "codex", "grok", "dsh", "generic")
_CODEX_MCP_BEGIN = "# --- BEGIN AIM-MAILBOX CODEX MCP ---"
_CODEX_MCP_END = "# --- END AIM-MAILBOX CODEX MCP ---"
_CODEX_BLOCK_RE = re.compile(
    r"\n?# --- BEGIN AIM-MAILBOX CODEX MCP ---[\s\S]*?# --- END AIM-MAILBOX CODEX MCP ---\n?",
    re.MULTILINE,
)
_CODEX_SECTION_RE = re.compile(
    r"\r?\n?\[mcp_servers\.aim_mail(?:\.[^\]]+)?\][\s\S]*?(?=\r?\n\[|\Z)",
    re.MULTILINE,
)
_CMD_UNSAFE_RE = re.compile(r"[&|<>^%\r\n]")


def _to_win_drive_path_if_wsl_mnt(raw_path: str) -> str:
    m = re.match(r"^/mnt/([A-Za-z])(?:/(.*))?$", raw_path.replace("\\", "/"))
    if not m:
        return raw_path
    rest = (m.group(2) or "").replace("/", "\\")
    return f"{m.group(1).upper()}:\\{rest}"


def _resolve_aim_bin(aim_bin: str | None = None) -> str:
    if aim_bin:
        return aim_bin
    repo_root = Path(__file__).resolve().parent.parent.parent
    exe_dir = Path(sys.executable).resolve().parent
    if os.name == "nt":
        for cand_dir in (exe_dir, exe_dir / "Scripts"):
            for name in ("amail.exe", "aim-mail.exe"):
                native_exe = cand_dir / name
                if native_exe.is_file():
                    return str(native_exe)
        for name in ("amail.exe", "aim-mail.exe", "amail", "aim-mail"):
            found = shutil.which(name)
            if found and not found.lower().endswith(".cmd"):
                return found
        for name in ("amail.cmd", "aim-mail.cmd"):
            win_shim = repo_root / "bin" / name
            if win_shim.is_file():
                return str(win_shim)
        return shutil.which("amail") or shutil.which("aim-mail") or "amail"
    else:
        for name in ("amail", "aim-mail"):
            posix_shim = repo_root / "bin" / name
            if posix_shim.is_file():
                return str(posix_shim)
        for name in ("amail", "aim-mail"):
            sibling = exe_dir / name
            if sibling.is_file():
                return str(sibling)
    return shutil.which("amail") or shutil.which("aim-mail") or "amail"


def _quote_cmd_part(part: str, *, for_cmd_batch: bool = False) -> str:
    if os.name == "nt":
        if for_cmd_batch and _CMD_UNSAFE_RE.search(part):
            raise MailboxError(f"Unsafe cmd.exe metacharacter in Windows hook argument: {part!r}")
        return subprocess.list2cmdline([part])
    return shlex.quote(part)


def build_check_command(
    agent_id: str,
    *,
    mailbox_dir: Path | None = None,
    hook_format: str | None = None,
    aim_bin: str | None = None,
    for_cmd_batch: bool = False,
) -> str:
    aid = validate_agent_id(agent_id)
    bin_path = _resolve_aim_bin(aim_bin)
    parts = [_quote_cmd_part(bin_path, for_cmd_batch=for_cmd_batch)]
    if mailbox_dir is not None:
        parts.extend(["--mailbox-dir", _quote_cmd_part(str(mailbox_dir), for_cmd_batch=for_cmd_batch)])
    parts.extend(["check", aid, "--inject", "--quiet"])
    if hook_format and hook_format != "text":
        parts.extend(["--format", hook_format])
    return " ".join(parts)


def _read_json_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MailboxError(f"Failed to parse existing hook config {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise MailboxError(f"Invalid hook config {path}: expected top-level JSON object.")
    return data


def _is_aim_mailbox_command(cmd: Any) -> bool:
    if not isinstance(cmd, str):
        return False
    return ("aim-mail" in cmd or "amail" in cmd) and "check" in cmd and "--inject" in cmd


def _resolve_target_path(
    harness: str,
    agent_id: str,
    *,
    config_dir: Path | None = None,
    workspace: Path | None = None,
) -> tuple[Path, Path]:
    aid = validate_agent_id(agent_id)
    home = Path.home()
    if harness == "agy":
        if workspace is not None:
            base = workspace.expanduser().resolve() / ".agents"
        else:
            base = (config_dir or (home / ".gemini" / "config")).expanduser().resolve()
        return base, base / "hooks.json"

    if harness == "codex":
        base = (config_dir or (home / ".codex")).expanduser().resolve()
        return base, base / "hooks.json"

    if harness == "grok":
        if workspace is not None:
            base = workspace.expanduser().resolve() / ".grok"
        else:
            base = (config_dir or (home / ".grok")).expanduser().resolve()
        return base, base / "hooks" / "aim-mailbox.json"

    if harness == "opencode":
        base = (config_dir or (home / ".config" / "opencode")).expanduser().resolve()
        ext = "cmd" if os.name == "nt" else "sh"
        return base, base / f"aim-mailbox-hook.{ext}"

    # harness == "generic"
    base = (config_dir or (home / ".aim" / "hooks")).expanduser().resolve()
    ext = "cmd" if os.name == "nt" else "sh"
    return base, base / f"aim-mailbox-{aid}.{ext}"


def _write_script_atomic(dst: Path, content: str, *, mode: int = 0o700) -> None:
    write_text_atomic(dst, content, mode=mode, newline="\r\n" if os.name == "nt" else "\n")


def _strip_codex_mcp_sections(raw_toml: str) -> tuple[str, bool]:
    cleaned, n1 = _CODEX_BLOCK_RE.subn("\n", raw_toml)
    cleaned, n2 = _CODEX_SECTION_RE.subn("\n", cleaned)
    if (n1 + n2) == 0:
        return raw_toml, False
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).rstrip()
    return (f"{cleaned}\n" if cleaned else ""), True


def _build_codex_mcp_block(
    agent_id: str,
    *,
    mailbox_dir: Path | None = None,
    python_exe: str | None = None,
    mcp_script_path: Path | None = None,
    target_windows: bool = False,
) -> str:
    py_cmd = str(python_exe or sys.executable)
    mb_str = str(resolve_mailbox_dir(mailbox_dir))
    if target_windows:
        mb_str = _to_win_drive_path_if_wsl_mnt(mb_str)
    if mcp_script_path is not None:
        script_str = _to_win_drive_path_if_wsl_mnt(str(mcp_script_path)) if target_windows else str(mcp_script_path)
        argv_items = (script_str, "--mailbox-dir", mb_str, "--default-agent", agent_id)
        extra_env_block = ""
    else:
        argv_items = ("-m", "aim_mailbox.mcp_stdio", "--mailbox-dir", mb_str, "--default-agent", agent_id)
        pkg_src = Path(__file__).resolve().parent.parent
        pkg_src_str = str(pkg_src)
        is_site = "site-packages" in pkg_src.parts or "dist-packages" in pkg_src.parts
        if not is_site:
            env_pp = _to_win_drive_path_if_wsl_mnt(pkg_src_str) if target_windows else pkg_src_str
            extra_env_block = (
                "\n[mcp_servers.aim_mail.env]\n"
                f"PYTHONPATH = {json.dumps(env_pp)}\n"
            )
        else:
            extra_env_block = ""
    args_toml = ", ".join(json.dumps(item) for item in argv_items)
    return (
        f"{_CODEX_MCP_BEGIN}\n"
        "[mcp_servers.aim_mail]\n"
        f"command = {json.dumps(py_cmd)}\n"
        f"args = [{args_toml}]\n"
        "startup_timeout_sec = 15\n"
        'default_tools_approval_mode = "approve"\n'
        f"{extra_env_block}"
        f"{_CODEX_MCP_END}\n"
    )


def install_hooks(
    *,
    harness: str,
    agent_id: str = "default",
    mailbox_dir: Path | None = None,
    config_dir: Path | None = None,
    workspace: Path | None = None,
    aim_bin: str | None = None,
    python_exe: str | None = None,
    mcp_script_path: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Non-destructively install turn-boundary `check --inject --quiet` hooks for a target harness."""
    h_name = str(harness).strip().lower()
    if h_name not in HARNESS_NAMES:
        raise MailboxError(f"Unsupported harness {harness!r}; choose from {', '.join(HARNESS_NAMES)}.")

    if h_name == "dsh":
        from .dsh_plugin import install_dsh_plugin

        return install_dsh_plugin(
            agent_id=agent_id,
            mailbox_dir=mailbox_dir,
            config_dir=config_dir,
            dry_run=dry_run,
        )

    aid = validate_agent_id(agent_id)
    base_dir, target_path = _resolve_target_path(
        h_name,
        aid,
        config_dir=config_dir,
        workspace=workspace,
    )
    resolved_base = base_dir.resolve()
    resolved_target = target_path.resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise MailboxError(f"Unsafe hook target path {target_path}: escapes {base_dir}.")

    warnings: list[str] = []
    mode = "native"

    if h_name == "agy":
        existing = _read_json_object(target_path)
        inject_cmd = build_check_command(aid, mailbox_dir=mailbox_dir, hook_format="agy-inject", aim_bin=aim_bin)
        stop_cmd = build_check_command(aid, mailbox_dir=mailbox_dir, hook_format="agy-stop", aim_bin=aim_bin)
        merged = dict(existing)
        merged["aim-mailbox"] = {
            "enabled": True,
            "SessionStart": [{"type": "command", "command": inject_cmd, "timeout": 5}],
            "PreInvocation": [{"type": "command", "command": inject_cmd, "timeout": 5}],
            "Stop": [{"type": "command", "command": stop_cmd, "timeout": 5}],
        }
        if not dry_run:
            write_json_atomic(target_path, merged)
        cmd_preview = inject_cmd

    elif h_name == "codex":
        existing = _read_json_object(target_path)
        cmd_str = build_check_command(aid, mailbox_dir=mailbox_dir, aim_bin=aim_bin)
        merged = dict(existing)
        hooks_map = dict(merged.get("hooks") or {}) if isinstance(merged.get("hooks"), dict) else {}
        raw_stop = list(hooks_map.get("Stop") or []) if isinstance(hooks_map.get("Stop"), list) else []

        cleaned_stop: list[Any] = []
        for group in raw_stop:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                cleaned_stop.append(group)
                continue
            kept_hooks = [
                h
                for h in group["hooks"]
                if not (
                    isinstance(h, dict)
                    and (
                        str(h.get("statusMessage", "")).startswith("aim-mailbox:")
                        or _is_aim_mailbox_command(h.get("command"))
                    )
                )
            ]
            if kept_hooks:
                new_grp = dict(group)
                new_grp["hooks"] = kept_hooks
                cleaned_stop.append(new_grp)

        cleaned_stop.append(
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": cmd_str,
                        "timeout": 5,
                        "statusMessage": f"aim-mailbox:{aid}",
                    }
                ]
            }
        )
        hooks_map["Stop"] = cleaned_stop
        merged["hooks"] = hooks_map
        raw_cfg_toml = base_dir / "config.toml"
        if raw_cfg_toml.is_symlink():
            raise MailboxError(f"Unsafe Codex config.toml symlink refused: {raw_cfg_toml}")
        cfg_toml_path = raw_cfg_toml.resolve()
        if not cfg_toml_path.is_relative_to(resolved_base):
            raise MailboxError(f"Unsafe Codex config.toml path {cfg_toml_path}: escapes {base_dir}.")
        existing_toml = cfg_toml_path.read_text(encoding="utf-8") if cfg_toml_path.is_file() else ""
        stripped_toml, _ = _strip_codex_mcp_sections(existing_toml)
        target_windows = str(resolved_base).startswith("/mnt/") or (
            python_exe is not None and bool(re.match(r"^[A-Za-z]:[\\/]", str(python_exe)))
        )
        if target_windows and python_exe is None and str(sys.executable).startswith("/"):
            warnings.append(
                "Target Codex config is under /mnt/<drive> while Python executable is POSIX; pass a Windows Python path for Windows Codex Desktop."
            )
        mcp_block = _build_codex_mcp_block(
            aid,
            mailbox_dir=mailbox_dir,
            python_exe=python_exe,
            mcp_script_path=mcp_script_path,
            target_windows=target_windows,
        )
        prefix_toml = stripped_toml.rstrip()
        next_toml = f"{prefix_toml}\n\n{mcp_block}" if prefix_toml else mcp_block
        if not dry_run:
            write_json_atomic(target_path, merged)
            _write_script_atomic(cfg_toml_path, next_toml, mode=0o600)
        cmd_preview = cmd_str

    elif h_name == "grok":
        cmd_str = build_check_command(aid, mailbox_dir=mailbox_dir, aim_bin=aim_bin)
        payload = {
            "description": "aim-mailbox turn-boundary unread check",
            "hooks": {
                "SessionStart": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": cmd_str,
                                "timeout": 5,
                            }
                        ]
                    }
                ],
                "Stop": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": cmd_str,
                                "timeout": 5,
                            }
                        ]
                    }
                ],
            },
        }
        if not dry_run:
            write_json_atomic(target_path, payload)
        cmd_preview = cmd_str

    else:
        cmd_str = build_check_command(aid, mailbox_dir=mailbox_dir, aim_bin=aim_bin, for_cmd_batch=(os.name == "nt"))
        mode = "generic_fallback" if h_name == "opencode" else "generic"
        if h_name == "opencode":
            warnings.append(
                "OpenCode lacks native JSON command hooks in opencode.json; wrote generic turn-boundary hook script instead."
            )
        if os.name == "nt":
            script_body = f"@echo off\r\n{cmd_str}\r\n"
        else:
            script_body = f"#!/usr/bin/env bash\nset -euo pipefail\nexec {cmd_str}\n"
        if not dry_run:
            _write_script_atomic(target_path, script_body)
        cmd_preview = cmd_str

    out: dict[str, Any] = {
        "installed": not dry_run,
        "dry_run": dry_run,
        "harness": h_name,
        "mode": mode,
        "agent_id": aid,
        "target_path": str(target_path),
        "command": cmd_preview,
    }
    if h_name == "codex":
        out["mcp_config_path"] = str((base_dir / "config.toml").resolve())
    if warnings:
        out["warnings"] = warnings
    return out


def uninstall_hooks(
    *,
    harness: str,
    agent_id: str = "default",
    config_dir: Path | None = None,
    workspace: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Idempotently remove only `aim-mailbox` hook entries without disturbing unrelated user config."""
    h_name = str(harness).strip().lower()
    if h_name not in HARNESS_NAMES:
        raise MailboxError(f"Unsupported harness {harness!r}; choose from {', '.join(HARNESS_NAMES)}.")

    if h_name == "dsh":
        from .dsh_plugin import uninstall_dsh_plugin

        return uninstall_dsh_plugin(
            agent_id=agent_id,
            config_dir=config_dir,
            dry_run=dry_run,
        )

    aid = validate_agent_id(agent_id)
    base_dir, target_path = _resolve_target_path(
        h_name,
        aid,
        config_dir=config_dir,
        workspace=workspace,
    )
    resolved_base = base_dir.resolve()
    resolved_target = target_path.resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise MailboxError(f"Unsafe hook target path {target_path}: escapes {base_dir}.")

    removed = False
    if h_name == "agy":
        if target_path.is_file():
            existing = _read_json_object(target_path)
            if "aim-mailbox" in existing:
                removed = True
                if not dry_run:
                    updated = dict(existing)
                    del updated["aim-mailbox"]
                    write_json_atomic(target_path, updated)

    elif h_name == "codex":
        if target_path.is_file():
            existing = _read_json_object(target_path)
            hooks_map = dict(existing.get("hooks") or {}) if isinstance(existing.get("hooks"), dict) else {}
            raw_stop = list(hooks_map.get("Stop") or []) if isinstance(hooks_map.get("Stop"), list) else []
            kept_stop: list[Any] = []
            for group in raw_stop:
                if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                    kept_stop.append(group)
                    continue
                kept_hooks = [
                    h
                    for h in group["hooks"]
                    if not (
                        isinstance(h, dict)
                        and (
                            str(h.get("statusMessage", "")).startswith("aim-mailbox:")
                            or _is_aim_mailbox_command(h.get("command"))
                        )
                    )
                ]
                if len(kept_hooks) != len(group["hooks"]):
                    removed = True
                if kept_hooks:
                    new_grp = dict(group)
                    new_grp["hooks"] = kept_hooks
                    kept_stop.append(new_grp)
            if removed and not dry_run:
                updated = dict(existing)
                hooks_map["Stop"] = kept_stop
                updated["hooks"] = hooks_map
                write_json_atomic(target_path, updated)

        raw_cfg_toml = base_dir / "config.toml"
        if raw_cfg_toml.is_symlink():
            raise MailboxError(f"Unsafe Codex config.toml symlink refused: {raw_cfg_toml}")
        cfg_toml_path = raw_cfg_toml.resolve()
        if not cfg_toml_path.is_relative_to(resolved_base):
            raise MailboxError(f"Unsafe Codex config.toml path {cfg_toml_path}: escapes {base_dir}.")
        if cfg_toml_path.is_file():
            existing_toml = cfg_toml_path.read_text(encoding="utf-8")
            stripped_toml, had_mcp = _strip_codex_mcp_sections(existing_toml)
            if had_mcp:
                removed = True
                if not dry_run:
                    if stripped_toml.strip():
                        _write_script_atomic(cfg_toml_path, stripped_toml, mode=0o600)
                    else:
                        _unlink_with_retry(cfg_toml_path)

    else:
        if target_path.is_file():
            removed = True
            if not dry_run:
                _unlink_with_retry(target_path)

    return {
        "uninstalled": removed and not dry_run,
        "found": removed,
        "dry_run": dry_run,
        "harness": h_name,
        "agent_id": aid,
        "target_path": str(target_path),
    }
