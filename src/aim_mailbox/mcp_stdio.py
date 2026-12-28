from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, BinaryIO

_PKG_SRC_ROOT = Path(__file__).resolve().parent.parent
if str(_PKG_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_SRC_ROOT))

from aim_mailbox import __version__  # noqa: E402
from aim_mailbox.store import resolve_mailbox_dir, validate_agent_id  # noqa: E402

ALLOWED_SUBCOMMANDS = (
    "inbox",
    "read",
    "send",
    "reply",
    "ack",
    "check",
    "agents",
    "wait",
    "describe",
)
_ALLOWED_SET = frozenset(ALLOWED_SUBCOMMANDS)
_MAX_ARGS = 64
_MAX_ARG_CHARS = 32768
_MAX_WAIT_TIMEOUT_SEC = 120.0
_MAX_FRAME_BYTES = 4 * 1024 * 1024
_MAX_BATCH_REQUESTS = 16
_SAFE_PROTO_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}$")


def _build_tool_definition(default_agent: str | None = None) -> dict[str, Any]:
    agent_hint = f" Default registered agent for this host: '{default_agent}'." if default_agent else ""
    return {
        "name": "aim_mail",
        "description": (
            "Execute an allowlisted A-Mail (aim-mailbox) Maildir operation on the host plane "
            "outside workspace sandboxes (inbox, read, send, reply, ack, check, agents, wait, describe)."
            + agent_hint
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "subcommand": {
                    "type": "string",
                    "enum": list(ALLOWED_SUBCOMMANDS),
                    "description": "Allowlisted A-Mail subcommand to execute.",
                },
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "CLI arguments passed after the subcommand (for example: "
                        '["codex", "--state", "active", "--json"]). '
                        "--mailbox-dir is pinned automatically."
                    ),
                },
            },
            "required": ["subcommand"],
            "additionalProperties": False,
        },
        "annotations": {
            "title": "A-Mail Local Post Office",
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    }


def _sanitize_cli_args(subcommand: str, raw_args: Any) -> tuple[list[str] | None, str | None]:
    if raw_args is None:
        raw_list: list[Any] = []
    elif isinstance(raw_args, list):
        raw_list = raw_args
    else:
        return None, "'args' must be a JSON array of strings."

    if len(raw_list) > _MAX_ARGS:
        return None, f"'args' exceeds maximum of {_MAX_ARGS} items."

    cleaned: list[str] = []
    skip_next = False
    saw_timeout = False
    i = 0
    while i < len(raw_list):
        item = raw_list[i]
        i += 1
        if not isinstance(item, str):
            return None, "All elements in 'args' must be strings."
        if "\x00" in item:
            return None, "Null bytes are not permitted in 'args'."
        if len(item) > _MAX_ARG_CHARS:
            return None, f"Argument length exceeds {_MAX_ARG_CHARS} characters."

        if skip_next:
            skip_next = False
            continue
        flag_name = item.split("=", 1)[0].lower() if item.startswith("-") else ""
        if item == "--mailbox-dir":
            skip_next = True
            continue
        if item.startswith("--mailbox-dir="):
            continue
        if flag_name and (
            flag_name.startswith("--mailbox")
            or flag_name in ("--m", "--ma", "--mai", "--mail", "--mailb", "--mailbo")
        ):
            return None, f"Overriding --mailbox-dir via {flag_name!r} is forbidden on Host-plane aim_mail."
        if flag_name and (
            flag_name == "--body-file"
            or flag_name.startswith("--body-f")
            or flag_name in ("--body-", "--body-fi", "--body-fil")
        ):
            return None, "--body-file is forbidden on Host-plane aim_mail; pass UTF-8 text directly via --body."
        if flag_name and (
            flag_name.startswith("--operator")
            or flag_name.startswith("--no-operator")
            or flag_name.startswith("--hop")
            or flag_name.startswith("--max-h")
        ):
            return None, f"Flag {flag_name!r} is forbidden on Host-plane aim_mail."

        if subcommand == "wait":
            if flag_name.startswith("--time") and flag_name != "--timeout":
                return None, f"Abbreviated timeout flag {flag_name!r} is forbidden; use exact --timeout."
            if item == "--timeout" and i < len(raw_list) and isinstance(raw_list[i], str):
                saw_timeout = True
                try:
                    clamped = min(max(0.1, float(raw_list[i])), _MAX_WAIT_TIMEOUT_SEC)
                except ValueError:
                    return None, f"Invalid wait --timeout value: {raw_list[i]!r}"
                cleaned.extend(["--timeout", str(clamped)])
                i += 1
                continue
            if item.startswith("--timeout="):
                saw_timeout = True
                raw_val = item.split("=", 1)[1]
                try:
                    clamped = min(max(0.1, float(raw_val)), _MAX_WAIT_TIMEOUT_SEC)
                except ValueError:
                    return None, f"Invalid wait --timeout value: {raw_val!r}"
                cleaned.append(f"--timeout={clamped}")
                continue

        cleaned.append(item)

    if subcommand == "wait" and not saw_timeout:
        cleaned.extend(["--timeout", "30"])
    return cleaned, None


def execute_aim_mail_tool(
    arguments: dict[str, Any] | None,
    *,
    mailbox_dir: Path,
    default_agent: str | None = None,
) -> tuple[str, bool]:
    if not isinstance(arguments, dict):
        return "MCP tool arguments must be a JSON object.", True

    subcmd = str(arguments.get("subcommand") or "").strip().lower()
    if subcmd not in _ALLOWED_SET:
        return (
            f"Unsupported or disallowed subcommand {subcmd!r}; "
            f"allowed: {', '.join(ALLOWED_SUBCOMMANDS)}.",
            True,
        )

    clean_args, arg_err = _sanitize_cli_args(subcmd, arguments.get("args"))
    if arg_err is not None or clean_args is None:
        return arg_err or "Invalid arguments.", True

    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "").strip()
    pkg_src = str(_PKG_SRC_ROOT)
    env["PYTHONPATH"] = f"{pkg_src}{os.pathsep}{existing_pp}" if existing_pp else pkg_src
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIM_MAILBOX_PINNED_DIR"] = str(mailbox_dir)

    cmd = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "aim_mailbox",
        "--mailbox-dir",
        str(mailbox_dir),
        subcmd,
        *clean_args,
    ]
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=_MAX_WAIT_TIMEOUT_SEC + 10.0,
        )
    except subprocess.TimeoutExpired:
        return f"aim_mail '{subcmd}' timed out.", True
    except OSError as exc:
        return f"Failed to execute aim_mail '{subcmd}': {exc}", True

    out = (res.stdout or "").strip()
    err = (res.stderr or "").strip()
    combined = f"{out}\n{err}".strip() if (out and err) else (out or err or "(no output)")
    return combined, res.returncode != 0


def _handle_jsonrpc_message(
    msg: Any,
    *,
    mailbox_dir: Path,
    default_agent: str | None = None,
) -> dict[str, Any] | None:
    if not isinstance(msg, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }

    has_id = "id" in msg
    req_id = msg.get("id")
    method = msg.get("method")
    if not isinstance(method, str) or not method:
        if not has_id:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Missing method name"},
        }

    # Notifications (such as notifications/initialized or notifications/cancelled) produce no reply
    if not has_id:
        return None

    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    if method == "initialize":
        client_proto = str(params.get("protocolVersion") or "").strip()
        negotiated = client_proto if _SAFE_PROTO_RE.match(client_proto) else "2024-11-05"
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "aim-mailbox", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": [_build_tool_definition(default_agent)]},
        }

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}

    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "").strip()
        if tool_name != "aim_mail":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": f"Unknown tool: {tool_name!r}"},
            }
        raw_args = params.get("arguments")
        if raw_args is None:
            raw_args = {}
        out_txt, is_err = execute_aim_mail_tool(
            raw_args if isinstance(raw_args, dict) else None,
            mailbox_dir=mailbox_dir,
            default_agent=default_agent,
        )
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": out_txt}],
                "isError": is_err,
            },
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _write_rpc_response(outstream: BinaryIO, payload: dict[str, Any], *, use_content_length: bool) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if use_content_length:
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        outstream.write(header)
        outstream.write(encoded)
    else:
        outstream.write(encoded + b"\n")
    outstream.flush()


def serve_mcp_stdio(
    instream: BinaryIO,
    outstream: BinaryIO,
    *,
    mailbox_dir: Path,
    default_agent: str | None = None,
) -> int:
    while True:
        first_line = instream.readline(_MAX_FRAME_BYTES + 1)
        if not first_line:
            return 0
        if len(first_line) > _MAX_FRAME_BYTES:
            return 1
        stripped = first_line.strip()
        if not stripped:
            continue

        lower_first = stripped.lower()
        use_cl = lower_first.startswith(b"content-length:") or lower_first.startswith(b"content-type:")
        if use_cl:
            headers: dict[bytes, bytes] = {}
            cur_line = stripped
            while True:
                if b":" in cur_line:
                    k, v = cur_line.split(b":", 1)
                    headers[k.strip().lower()] = v.strip()
                hdr_line = instream.readline(8192)
                if not hdr_line:
                    return 0
                if hdr_line in (b"\r\n", b"\n"):
                    break
                cur_line = hdr_line.strip()
            raw_len = headers.get(b"content-length")
            if raw_len is None:
                return 1
            try:
                length = int(raw_len)
            except ValueError:
                return 1
            if length < 0 or length > _MAX_FRAME_BYTES:
                return 1
            raw_body = instream.read(length)
            if len(raw_body) < length:
                return 0
        else:
            if len(stripped) > _MAX_FRAME_BYTES:
                return 1
            raw_body = stripped

        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
            _write_rpc_response(outstream, err_resp, use_content_length=use_cl)
            continue

        if isinstance(parsed, list):
            if len(parsed) > _MAX_BATCH_REQUESTS:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": f"Batch exceeds maximum of {_MAX_BATCH_REQUESTS} requests"},
                }
                _write_rpc_response(outstream, err_resp, use_content_length=use_cl)
                continue
            batch_replies = []
            for item in parsed:
                rep = _handle_jsonrpc_message(item, mailbox_dir=mailbox_dir, default_agent=default_agent)
                if rep is not None:
                    batch_replies.append(rep)
            if batch_replies:
                encoded_batch = json.dumps(batch_replies, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                if use_cl:
                    outstream.write(f"Content-Length: {len(encoded_batch)}\r\n\r\n".encode("ascii") + encoded_batch)
                else:
                    outstream.write(encoded_batch + b"\n")
                outstream.flush()
            continue

        reply = _handle_jsonrpc_message(parsed, mailbox_dir=mailbox_dir, default_agent=default_agent)
        if reply is not None:
            _write_rpc_response(outstream, reply, use_content_length=use_cl)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aim-mailbox-mcp", description="A-Mail pure-stdlib stdio MCP server")
    parser.add_argument("--mailbox-dir", default=None, help="Pinned Maildir root directory")
    parser.add_argument("--default-agent", default=None, help="Optional default registered agent ID")
    args = parser.parse_args(argv)

    mb_dir = resolve_mailbox_dir(args.mailbox_dir)
    def_agent = validate_agent_id(args.default_agent) if args.default_agent else None
    return serve_mcp_stdio(sys.stdin.buffer, sys.stdout.buffer, mailbox_dir=mb_dir, default_agent=def_agent)


if __name__ == "__main__":
    raise SystemExit(main())
