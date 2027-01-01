from __future__ import annotations

import base64
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from aim_mailbox.dispatcher import pulse_mailbox, watch_mailbox
from aim_mailbox.drivers import (
    _normalize_workspace_key,
    _resolve_agentapi_prefix,
    build_tmux_doorbell,
    build_wake_prompt,
    check_driver_host_affinity,
    dispatch_wake,
    inspect_fleet_health,
    install_agy_sidecar,
    is_agy_session_idle,
    resolve_latest_agy_session,
    resolve_latest_muse_session,
    uninstall_agy_sidecar,
)
from aim_mailbox.store import MailboxError, MailboxStore


def _make_fake_cli(tmp_path: Path, name: str, py_body: str) -> Path:
    py_script = tmp_path / f"{name}_impl.py"
    py_script.write_text(py_body, encoding="utf-8")
    if os.name == "nt":
        wrapper = tmp_path / f"{name}.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" -X utf8 "{py_script}" %*\r\n', encoding="utf-8")
        return wrapper
    wrapper = tmp_path / name
    wrapper.write_text(f"#!{sys.executable}\n{py_body}", encoding="utf-8")
    wrapper.chmod(0o755)
    return wrapper


def test_pulse_quarantines_max_hops_without_invoking_driver(tmp_path: Path) -> None:
    store = MailboxStore(tmp_path / "mailbox")
    marker = tmp_path / "invoked.txt"
    store.register_agent(
        "peer-b",
        driver="command",
        command=[sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).write_text('ran')"],
    )
    store.send_envelope(
        from_agent="peer-a",
        to_agent="peer-b",
        body="ping pong loop",
        hop_count=2,
        max_hops=1,
    )

    summary = pulse_mailbox(store)
    assert len(summary["quarantined"]) == 1
    assert summary["dispatched"] == []
    assert not marker.exists()
    dead = store.list_inbox("peer-b", state="dead")
    assert len(dead) == 1
    assert "MAX_HOPS_EXCEEDED" in dead[0]["dead_reason"]


def test_dry_run_across_all_supported_drivers(tmp_path: Path) -> None:
    store = MailboxStore(tmp_path / "mailbox")
    configs = [
        ("a-sidecar", {"driver": "agy-desktop-sidecar", "session_id": "uuid-1"}),
        ("a-dsh", {"driver": "dsh-desktop", "cwd": str(tmp_path)}),
        ("a-codex-desk", {"driver": "codex-desktop", "cwd": str(tmp_path)}),
        ("a-cli", {"driver": "agy-cli", "cwd": str(tmp_path)}),
        ("a-http", {"driver": "opencode-http", "http_url": "http://127.0.0.1:4096", "session_id": "ses_1"}),
        ("a-grokbot", {"driver": "grokbot-webhook", "http_url": "http://127.0.0.1:4097/hook", "webhook_key": "k1"}),
        ("a-grok", {"driver": "grok-cli", "session_id": "grok-1", "cwd": str(tmp_path)}),
        ("a-muse", {"driver": "muse-cli", "session_id": "muse-1", "cwd": str(tmp_path)}),
        ("a-codex", {"driver": "codex-cli", "session_id": "th-1"}),
        ("a-vscode", {"driver": "vscode-chat", "cwd": str(tmp_path)}),
        ("a-tmux", {"driver": "tmux", "tmux_session": "dev-pane"}),
        ("a-cmd", {"driver": "command", "command": ["echo", "{agent}", "{message_id}"]}),
    ]
    for aid, kwargs in configs:
        store.register_agent(aid, **kwargs)
        store.send_envelope(from_agent="sender", to_agent=aid, body=f"hello {aid}", operator_approved=True)

    summary = pulse_mailbox(store, dry_run=True)
    assert len(summary["dispatched"]) == len(configs)
    for item in summary["dispatched"]:
        assert item["result"]["status"] == "DRY_RUN"
    # Dry-run never mutates unread/
    for aid, _ in configs:
        assert len(store.list_inbox(aid, state="unread")) == 1


def test_agy_cli_driver_defers_when_busy_and_autopopulates_session_id_when_idle(tmp_path: Path) -> None:
    summary_db = tmp_path / "conversation_summaries.db"
    conn = sqlite3.connect(str(summary_db))
    conn.execute(
        "CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, status TEXT, not_fully_idle INTEGER)"
    )
    conn.execute("INSERT INTO conversation_summaries VALUES ('uuid-busy', 'CASCADE_RUN_STATUS_RUNNING', 1)")
    conn.commit()
    conn.close()

    fake_agy = _make_fake_cli(
        tmp_path,
        "fake_agy",
        (
            "import json, sys\n"
            "print(json.dumps({'status': 'SUCCESS', 'conversation_id': 'uuid-new-777', 'argv': sys.argv[1:]}))\n"
        ),
    )

    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent(
        "busy-worker",
        driver="agy-cli",
        binary=str(fake_agy),
        session_id="uuid-busy",
        summary_db=str(summary_db),
        cwd=str(tmp_path),
    )
    store.send_envelope(from_agent="lead", to_agent="busy-worker", body="wait until idle", operator_approved=True)

    s_busy = pulse_mailbox(store, agent_id="busy-worker")
    assert len(s_busy["deferred"]) == 1
    unread = store.list_inbox("busy-worker", state="unread")
    assert len(unread) == 1
    assert unread[0]["attempts"] == 0

    # Mark session idle, plus test new agent without session_id auto-persisting conversation_id
    conn = sqlite3.connect(str(summary_db))
    conn.execute(
        "UPDATE conversation_summaries SET status = 'CASCADE_RUN_STATUS_IDLE', not_fully_idle = 0 WHERE conversation_id = 'uuid-busy'"
    )
    conn.commit()
    conn.close()

    store.register_agent("fresh-worker", driver="agy-cli", binary=str(fake_agy), cwd=str(tmp_path))
    store.send_envelope(from_agent="lead", to_agent="fresh-worker", body="first boot", operator_approved=True)

    s_ok = pulse_mailbox(store)
    assert len(s_ok["dispatched"]) == 2
    fresh_cfg = store.get_agent("fresh-worker")
    assert fresh_cfg is not None
    assert fresh_cfg["session_id"] == "uuid-new-777"


def test_agy_desktop_sidecar_driver_and_installer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_agentapi = _make_fake_cli(
        tmp_path,
        "fake_agentapi",
        (
            "import json, sys\n"
            "print(json.dumps({'response': {'sendMessage': {'recipientId': sys.argv[2], 'content': sys.argv[3]}}}))\n"
        ),
    )
    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent(
        "win-desktop",
        driver="agy-desktop-sidecar",
        binary=str(fake_agentapi),
        session_id="53ddacfd-0000-0000-0000-000000000001",
    )
    store.send_envelope(
        from_agent="wsl-joshua",
        to_agent="win-desktop",
        body="ping desktop",
        ack_required=False,
        operator_approved=True,
    )

    # Without ANTIGRAVITY_LS_ADDRESS, direct driver call fails cleanly while pulse_mailbox skips without burning attempts
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    cfg_direct = store.get_agent("win-desktop")
    assert cfg_direct is not None
    unread_before = store.list_inbox("win-desktop", state="unread")
    direct_res = dispatch_wake(cfg_direct, unread_before, mailbox_dir=store.root)
    assert direct_res["status"] == "FAILED"
    assert "ANTIGRAVITY_LS_ADDRESS" in direct_res["stderr"]

    for _ in range(4):
        s_skip = pulse_mailbox(store)
        assert s_skip["dispatched"] == []
        assert s_skip["failed"] == []
        assert len(s_skip["skipped"]) == 1
        assert s_skip["skipped"][0]["reason"] == "SIDECAR_CONTEXT_REQUIRED"
    unread_after_skips = store.list_inbox("win-desktop", state="unread")
    assert len(unread_after_skips) == 1
    assert unread_after_skips[0]["attempts"] == 0

    # Inside Sidecar (ANTIGRAVITY_LS_ADDRESS present), succeeds and stays readable in claimed/ until read
    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:55555")
    s_ok = pulse_mailbox(store)
    assert len(s_ok["dispatched"]) == 1
    assert len(store.list_inbox("win-desktop", state="claimed")) == 1
    assert len(store.list_inbox("win-desktop", state="active")) == 1
    assert len(store.list_inbox("win-desktop", state="done")) == 0

    read_msg = store.read_message("win-desktop")
    assert read_msg["body"] == "ping desktop"
    assert read_msg["state"] == "done"
    assert len(store.list_inbox("win-desktop", state="done")) == 1

    # Verify non-destructive sidecar installer & uninstaller
    cfg_dir = tmp_path / "gemini_config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.json").write_text(
        json.dumps(
            {
                "plugins": {"keep-me": {"version": "1.0"}},
                "sidecars": {"existing/sc": {"projectId": "proj-1", "schemaVersion": 1}},
                "userSettings": {"themeMode": "THEME_MODE_DARK"},
            }
        ),
        encoding="utf-8",
    )

    inst = install_agy_sidecar(store.root, config_dir=cfg_dir, sidecar_id="aim-mailbox")
    assert inst["installed"] is True
    sc_json = cfg_dir / "sidecars" / "aim-mailbox" / "sidecar.json"
    assert sc_json.is_file()
    sc_spec = json.loads(sc_json.read_text(encoding="utf-8"))
    assert sc_spec["agent_permissions"]["access_grants"] == [
        "command(agentapi send-message)",
        "command(agentapi get-conversation-metadata)",
    ]
    merged = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
    assert merged["plugins"]["keep-me"]["version"] == "1.0"
    assert merged["sidecars"]["existing/sc"]["projectId"] == "proj-1"
    assert merged["sidecars"]["aim-mailbox"]["enabled"] is True

    uninst = uninstall_agy_sidecar(config_dir=cfg_dir, sidecar_id="aim-mailbox")
    assert uninst["uninstalled"] is True
    after = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
    assert "aim-mailbox" not in after["sidecars"]
    assert "existing/sc" in after["sidecars"]
    assert not (cfg_dir / "sidecars" / "aim-mailbox").exists()


def test_opencode_http_driver_creates_session_and_posts_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            recorded.append(
                {
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                    "body": json.loads(raw),
                }
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if self.path == "/session":
                self.wfile.write(json.dumps({"id": "ses_live_42"}).encode("utf-8"))
            else:
                self.wfile.write(json.dumps({"ok": True}).encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        monkeypatch.setenv("OPENCODE_SERVER_USERNAME", "admin")
        monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", "s3cr3t")
        store = MailboxStore(tmp_path / "mailbox")
        store.register_agent("oc-worker", driver="opencode-http", http_url=f"http://127.0.0.1:{port}")
        store.send_envelope(from_agent="lead", to_agent="oc-worker", body="check endpoints", operator_approved=True)

        summary = pulse_mailbox(store)
        assert len(summary["dispatched"]) == 1
        assert [r["path"] for r in recorded] == ["/session", "/session/ses_live_42/message"]
        assert recorded[1]["body"]["parts"] == [{"type": "text", "text": recorded[1]["body"]["parts"][0]["text"]}]
        expected_auth = "Basic " + base64.b64encode(b"admin:s3cr3t").decode("ascii")
        assert recorded[0]["auth"] == expected_auth
        assert recorded[1]["auth"] == expected_auth
        saved_agent = store.get_agent("oc-worker")
        assert saved_agent is not None and saved_agent["session_id"] == "ses_live_42"
    finally:
        server.shutdown()
        server.server_close()


def test_opencode_http_default_username_captures_http_error_and_persists_session_before_msg_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded: list[dict[str, Any]] = []

    class ErrorHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            recorded.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": json.loads(raw)})
            if self.path == "/session":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"id": "ses_keep_99"}).encode("utf-8"))
            else:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"name": "BadRequest", "data": {"message": "bad parts"}}).encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), ErrorHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.delenv("OPENCODE_SERVER_USERNAME", raising=False)
        monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", "pw")
        store = MailboxStore(tmp_path / "mailbox")
        store.register_agent("oc-err", driver="opencode-http", http_url=f"http://127.0.0.1:{port}")
        store.send_envelope(from_agent="lead", to_agent="oc-err", body="trigger 400", operator_approved=True)

        summary = pulse_mailbox(store)
        assert len(summary["failed"]) == 1
        assert "HTTP 400" in summary["failed"][0]["error"]
        assert "BadRequest" in summary["failed"][0]["error"]
        expected_auth = "Basic " + base64.b64encode(b"opencode:pw").decode("ascii")
        assert recorded[0]["auth"] == expected_auth
        # Session created before failing /message POST must be persisted to avoid orphan leaks on retry
        saved = store.get_agent("oc-err")
        assert saved is not None and saved["session_id"] == "ses_keep_99"
    finally:
        server.shutdown()
        server.server_close()


def test_grokbot_webhook_driver_posts_envelope_with_bearer_key_and_dry_run_skips_network(tmp_path: Path) -> None:
    recorded: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            recorded.append(
                {
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                    "content_type": self.headers.get("Content-Type"),
                    "body": json.loads(raw),
                }
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"accepted": True}).encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        store = MailboxStore(tmp_path / "mailbox")
        webhook_url = f"http://127.0.0.1:{port}/hook/routine-1/"
        store.register_agent(
            "grok-bot",
            driver="grokbot-webhook",
            http_url=webhook_url,
            webhook_key="Bearer secret-token-xyz",
        )
        sent = store.send_envelope(
            from_agent="lead",
            to_agent="grok-bot",
            subject="Process inbox",
            body="handle this envelope",
            operator_approved=True,
        )

        dry_summary = pulse_mailbox(store, dry_run=True)
        assert len(dry_summary["dispatched"]) == 1
        assert dry_summary["dispatched"][0]["result"]["status"] == "DRY_RUN"
        assert dry_summary["dispatched"][0]["result"]["command"] == [webhook_url]
        assert recorded == []

        summary = pulse_mailbox(store)
        assert len(summary["dispatched"]) == 1
        result = summary["dispatched"][0]["result"]
        assert result["status"] == "DELIVERED"
        assert result["returncode"] == 200
        assert result["driver"] == "grokbot-webhook"
        assert len(recorded) == 1
        req = recorded[0]
        assert req["path"] == "/hook/routine-1/"
        assert req["auth"] == "Bearer secret-token-xyz"
        assert req["content_type"] == "application/json"
        assert req["body"]["event"] == "aim-mail.wake"
        assert req["body"]["agent_id"] == "grok-bot"
        assert req["body"]["message_ids"] == [sent["id"]]
        assert req["body"]["envelopes"][0]["body"] == "handle this envelope"
        assert sent["id"] in req["body"]["prompt"]
        assert "amail inbox grok-bot --state active" in req["body"]["prompt"]

        claimed = store.list_inbox("grok-bot", state="claimed")
        assert len(claimed) == 1
        assert claimed[0]["id"] == sent["id"]
        assert claimed[0]["delivery"]["driver"] == "grokbot-webhook"
        assert claimed[0]["delivery"]["status"] == "DELIVERED"
    finally:
        server.shutdown()
        server.server_close()


def test_grokbot_webhook_driver_fails_closed_on_http_error(tmp_path: Path) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": "bad routine key"}).encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        store = MailboxStore(tmp_path / "mailbox")
        store.register_agent(
            "grok-bot",
            driver="grokbot-webhook",
            http_url=f"http://127.0.0.1:{port}/hook",
            webhook_key="wrong",
        )
        store.send_envelope(from_agent="lead", to_agent="grok-bot", body="retry me", operator_approved=True)

        summary = pulse_mailbox(store)
        assert len(summary["failed"]) == 1
        assert "HTTP 401" in summary["failed"][0]["error"]
        assert "bad routine key" in summary["failed"][0]["error"]
        unread = store.list_inbox("grok-bot", state="unread")
        assert len(unread) == 1
        assert unread[0]["attempts"] == 1
    finally:
        server.shutdown()
        server.server_close()


def test_grokbot_webhook_driver_requires_url_and_key_configuration(tmp_path: Path) -> None:
    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent("grok-bot", driver="grokbot-webhook", http_url="http://127.0.0.1:9/hook")
    store.send_envelope(from_agent="lead", to_agent="grok-bot", body="needs key", operator_approved=True)

    summary = pulse_mailbox(store)
    assert len(summary["failed"]) == 1
    assert "GROKBOT_WEBHOOK_UNCONFIGURED" in summary["failed"][0]["error"]
    unread = store.list_inbox("grok-bot", state="unread")
    assert len(unread) == 1
    assert unread[0]["attempts"] == 1


def test_grokbot_webhook_health_reports_ready_without_posting(tmp_path: Path) -> None:
    calls = 0

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            nonlocal calls
            calls += 1
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        store = MailboxStore(tmp_path / "mailbox")
        store.register_agent(
            "grok-bot",
            driver="grokbot-webhook",
            http_url=f"http://127.0.0.1:{port}/hook",
            webhook_key="tok-health",
        )
        store.register_agent("grok-bot-nokey", driver="grokbot-webhook", http_url=f"http://127.0.0.1:{port}/hook")
        store.register_agent("grok-bot-empty", driver="grokbot-webhook")

        report = inspect_fleet_health(store)
        assert calls == 0
        assert report["agents"]["grok-bot"]["status"] == "READY"
        assert report["agents"]["grok-bot"]["detail"] == "grokbot webhook configured"
        assert report["agents"]["grok-bot-nokey"]["status"] == "OFFLINE"
        assert report["agents"]["grok-bot-empty"]["status"] == "OFFLINE"
        assert report["summary"]["ready"] == 1
        assert report["summary"]["offline"] == 2
    finally:
        server.shutdown()
        server.server_close()


def test_tmux_driver_sends_enter_only_never_escape(tmp_path: Path) -> None:
    calls_log = tmp_path / "tmux_calls.jsonl"
    fake_tmux = _make_fake_cli(
        tmp_path,
        "fake_tmux",
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            "if hasattr(sys.stdout, 'reconfigure'):\n"
            "    sys.stdout.reconfigure(encoding='utf-8')\n"
            f"log_p = Path({str(calls_log)!r})\n"
            "args = sys.argv[1:]\n"
            "with log_p.open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(args) + '\\n')\n"
            "if args and args[0] == 'capture-pane':\n"
            "    for line in log_p.read_text(encoding='utf-8').splitlines():\n"
            "        row = json.loads(line)\n"
            "        if row and row[0] == 'set-buffer':\n"
            "            print(row[-1])\n"
        ),
    )

    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent("tmux-peer", driver="tmux", binary=str(fake_tmux), tmux_session="grok-audit")
    sent = store.send_envelope(
        from_agent="aim-joshua",
        to_agent="tmux-peer",
        body="Multi-line\nbody\nsafe in maildir",
        operator_approved=True,
    )

    summary = pulse_mailbox(store)
    assert len(summary["dispatched"]) == 1
    logged = [json.loads(ln) for ln in calls_log.read_text(encoding="utf-8").splitlines()]
    send_key_calls = [c for c in logged if c and c[0] == "send-keys"]
    assert len(send_key_calls) == 1
    assert "Enter" in send_key_calls[0]
    assert all("Escape" not in c for c in logged)
    # Multi-line body never pasted into tmux buffer — only 1-line doorbell
    set_buf_calls = [c for c in logged if c and c[0] == "set-buffer"]
    assert len(set_buf_calls) == 1
    assert "\n" not in set_buf_calls[0][-1]
    assert sent["id"] in set_buf_calls[0][-1]


def test_sidecar_traversal_and_prompt_field_validation_blocked(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "gemini_config"
    plugins_dir = cfg_dir / "plugins"
    plugins_dir.mkdir(parents=True)
    sentinel = plugins_dir / "keep.txt"
    sentinel.write_text("do not delete", encoding="utf-8")

    mb = tmp_path / "mailbox"
    for bad_sidecar in ("../plugins", "../../outside", "a/b", r"a\b"):
        with pytest.raises(MailboxError):
            install_agy_sidecar(mb, config_dir=cfg_dir, sidecar_id=bad_sidecar)
        with pytest.raises(MailboxError):
            uninstall_agy_sidecar(config_dir=cfg_dir, sidecar_id=bad_sidecar)

    assert sentinel.is_file()

    assert build_wake_prompt("worker", [{"id": "20261118T000000Z_12345678", "from": "sender"}], mb)
    with pytest.raises(MailboxError):
        build_wake_prompt("worker", [{"id": "bad\nid", "from": "sender"}], mb)
    with pytest.raises(MailboxError):
        build_wake_prompt("worker", [{"id": "20261118T000000Z_12345678", "from": "bad\nfrom"}], mb)
    with pytest.raises(MailboxError):
        build_tmux_doorbell("worker", {"id": "20261118T000000Z_12345678", "from": "sender", "reply_to": "../bad"}, mb)


def test_pulse_scales_agent_lock_ttl_with_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent("ttl-worker", driver="command", command=[sys.executable, "-c", "print('ok')"])
    store.send_envelope(from_agent="lead", to_agent="ttl-worker", body="check ttl", operator_approved=True)

    seen_ttls: list[float] = []
    orig_acquire = store.acquire_agent_lock

    def spy_acquire(aid: str, ttl_seconds: float = 600.0) -> str | None:
        seen_ttls.append(ttl_seconds)
        return orig_acquire(aid, ttl_seconds=ttl_seconds)

    monkeypatch.setattr(store, "acquire_agent_lock", spy_acquire)
    pulse_mailbox(store, timeout=900.0)
    assert seen_ttls == [960.0]


def test_pulse_and_watch_isolate_missing_binary_timeout_and_mid_turn_ack_failure(tmp_path: Path) -> None:
    store = MailboxStore(tmp_path / "mailbox")

    # Agent 1 (alphabetically first): missing binary -> must fail cleanly, release claim, and NOT starve agent 3
    store.register_agent("alpha-missing", driver="agy-cli", binary=str(tmp_path / "does_not_exist_bin"), cwd=str(tmp_path))
    m_missing = store.send_envelope(from_agent="lead", to_agent="alpha-missing", body="missing bin", operator_approved=True)

    # Agent 2: driver times out -> must return structured FAILED receipt and release claim back to unread/
    slow_cli = _make_fake_cli(tmp_path, "slow_cli", "import time\ntime.sleep(2.0)\n")
    store.register_agent("beta-timeout", driver="grok-cli", binary=str(slow_cli), cwd=str(tmp_path))
    m_timeout = store.send_envelope(from_agent="lead", to_agent="beta-timeout", body="timeout me", operator_approved=True)

    # Agent 3: woken turn ACKs msg[0] mid-turn and then exits 1 (with msg[1] still claimed) -> no MailboxError crash!
    ack_then_fail = _make_fake_cli(
        tmp_path,
        "ack_then_fail",
        (
            "import os, sys\n"
            f"sys.path.insert(0, {str(Path(__file__).resolve().parent.parent / 'src')!r})\n"
            "from aim_mailbox.store import MailboxStore\n"
            "st = MailboxStore(os.environ['AIM_MAILBOX_DIR'])\n"
            "claimed = st.list_inbox('gamma-midack', state='claimed')\n"
            "if claimed:\n"
            "    st.ack_message('gamma-midack', claimed[0]['id'], note='handled first')\n"
            "sys.exit(1)\n"
        ),
    )
    store.register_agent(
        "gamma-midack",
        driver="command",
        command=[str(ack_then_fail)],
        cwd=str(tmp_path),
    )
    m_mid0 = store.send_envelope(from_agent="lead", to_agent="gamma-midack", body="first", operator_approved=True)
    time.sleep(0.01)
    m_mid1 = store.send_envelope(from_agent="lead", to_agent="gamma-midack", body="second", operator_approved=True)

    # Agent 4 (alphabetically last): healthy agent -> must STILL be dispatched!
    healthy_marker = tmp_path / "healthy.txt"
    store.register_agent(
        "zeta-healthy",
        driver="command",
        command=[sys.executable, "-c", f"from pathlib import Path; Path({str(healthy_marker)!r}).write_text('ok')"],
    )
    store.send_envelope(from_agent="lead", to_agent="zeta-healthy", body="still run", operator_approved=True)

    summary = pulse_mailbox(store, timeout=0.2)
    assert len(summary["failed"]) == 3
    assert len(summary["dispatched"]) == 1
    assert summary["dispatched"][0]["agent_id"] == "zeta-healthy"
    assert healthy_marker.is_file()

    # Claims on failing drivers were returned to unread/, and mid-turn ACK stayed in done/ without resurrection
    assert [m["id"] for m in store.list_inbox("alpha-missing", state="unread")] == [m_missing["id"]]
    assert [m["id"] for m in store.list_inbox("beta-timeout", state="unread")] == [m_timeout["id"]]
    assert [m["id"] for m in store.list_inbox("gamma-midack", state="done")] == [m_mid0["id"]]
    assert [m["id"] for m in store.list_inbox("gamma-midack", state="unread")] == [m_mid1["id"]]
    assert store.list_inbox("gamma-midack", state="claimed") == []

    # watch_mailbox must survive cycle exceptions without crashing
    def boom_load() -> dict[str, Any]:
        raise RuntimeError("transient watch failure")

    orig_load = store.load_agents
    store.load_agents = boom_load  # type: ignore[method-assign]
    assert watch_mailbox(store, interval=0.1, max_cycles=1) == 0
    store.load_agents = orig_load  # type: ignore[method-assign]


def test_woken_active_inbox_multi_message_tmux_command_and_swallowed_enter(tmp_path: Path) -> None:
    store = MailboxStore(tmp_path / "mailbox")

    # 1. Multi-message prompt must NOT truncate IDs at 5 and must instruct --state active
    envs = [
        store.send_envelope(from_agent="lead", to_agent="batch-agent", body=f"msg {i}")
        for i in range(6)
    ]
    prompt = build_wake_prompt("batch-agent", envs, store.root)
    assert "--state active" in prompt
    for env in envs:
        assert env["id"] in prompt

    # 2. Multi-message tmux wake includes exact '=<session>', 'set-buffer --', and ALL IDs
    calls_log = tmp_path / "tmux_multi.jsonl"
    fake_tmux = _make_fake_cli(
        tmp_path,
        "fake_tmux_multi",
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            "if hasattr(sys.stdout, 'reconfigure'):\n"
            "    sys.stdout.reconfigure(encoding='utf-8')\n"
            f"log_p = Path({str(calls_log)!r})\n"
            "args = sys.argv[1:]\n"
            "with log_p.open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(args) + '\\n')\n"
            "if args and args[0] == 'capture-pane':\n"
            "    for line in log_p.read_text(encoding='utf-8').splitlines():\n"
            "        row = json.loads(line)\n"
            "        if row and row[0] == 'set-buffer':\n"
            "            print(row[-1])\n"
        ),
    )
    store.register_agent("tmux-batch", driver="tmux", binary=str(fake_tmux), tmux_session="dev-pane")
    tm1 = store.send_envelope(from_agent="lead", to_agent="tmux-batch", body="first", operator_approved=True)
    time.sleep(0.01)
    tm2 = store.send_envelope(from_agent="lead", to_agent="tmux-batch", body="second", operator_approved=True)

    s_tmux = pulse_mailbox(store, agent_id="tmux-batch")
    assert len(s_tmux["dispatched"]) == 1
    logged = [json.loads(ln) for ln in calls_log.read_text(encoding="utf-8").splitlines()]
    assert any(c[:3] == ["has-session", "-t", "=dev-pane"] for c in logged)
    set_buf = next(c for c in logged if c[0] == "set-buffer")
    assert "--" in set_buf
    assert tm1["id"] in set_buf[-1] and tm2["id"] in set_buf[-1]
    assert len(store.list_inbox("tmux-batch", state="active")) == 2

    # 3. Unsubmitted composer line in capture-pane fails verification cleanly
    swallowed_tmux = _make_fake_cli(
        tmp_path,
        "swallowed_tmux",
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            f"log_p = Path({str(tmp_path / 'swallow.jsonl')!r})\n"
            "args = sys.argv[1:]\n"
            "with log_p.open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(args) + '\\n')\n"
            "if args and args[0] == 'capture-pane':\n"
            "    for line in log_p.read_text(encoding='utf-8').splitlines():\n"
            "        row = json.loads(line)\n"
            "        if row and row[0] == 'set-buffer':\n"
            "            print('❯ ' + row[-1])\n"
        ),
    )
    store.register_agent("tmux-swallow", driver="tmux", binary=str(swallowed_tmux), tmux_session="swallow")
    store.send_envelope(from_agent="lead", to_agent="tmux-swallow", body="swallow check", operator_approved=True)
    s_swallow = pulse_mailbox(store, agent_id="tmux-swallow")
    assert len(s_swallow["failed"]) == 1
    assert "unsubmitted" in s_swallow["failed"][0]["error"]

    # 4. Multi-message command wake exposes {message_ids}, AIM_MAIL_MESSAGE_IDS, and AIM_MAIL_MESSAGE_COUNT
    cmd_out = tmp_path / "cmd_batch.json"
    store.register_agent(
        "cmd-batch",
        driver="command",
        command=[
            sys.executable,
            "-c",
            (
                "import json, os, sys; from pathlib import Path; "
                f"Path({str(cmd_out)!r}).write_text(json.dumps({{'arg': sys.argv[1], 'ids': os.environ['AIM_MAIL_MESSAGE_IDS'], 'count': os.environ['AIM_MAIL_MESSAGE_COUNT']}}))"
            ),
            "{message_ids}",
        ],
    )
    cm1 = store.send_envelope(from_agent="lead", to_agent="cmd-batch", body="one", operator_approved=True)
    time.sleep(0.01)
    cm2 = store.send_envelope(from_agent="lead", to_agent="cmd-batch", body="two", operator_approved=True)
    s_cmd = pulse_mailbox(store, agent_id="cmd-batch")
    assert len(s_cmd["dispatched"]) == 1
    batch_data = json.loads(cmd_out.read_text(encoding="utf-8"))
    expected_ids = f"{cm1['id']},{cm2['id']}"
    assert batch_data == {"arg": expected_ids, "ids": expected_ids, "count": "2"}


def test_agentapi_stale_wrapper_agy_idle_presence_lock_and_codex_session_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Stale agentapi wrapper pointing to deleted agy.real.*.old must fall back to healthy agy.real
    fake_home = tmp_path / "home"
    cli_bin = fake_home / ".gemini" / "antigravity-cli" / "bin"
    cli_bin.mkdir(parents=True)
    stale = cli_bin / "agentapi"
    stale.write_text("#!/bin/sh\nexec \"/nonexistent/agy.real.123.old\" agentapi \"$@\"\n", encoding="utf-8")
    local_bin = fake_home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    healthy_real = local_bin / "agy.real"
    healthy_real.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert _resolve_agentapi_prefix(home_dir=fake_home) == [str(healthy_real), "agentapi"]

    # 2. presence/<uuid>.lock and DB lock contention must return False (not idle)
    db_root = fake_home / ".gemini" / "antigravity-cli"
    summary_db = db_root / "conversation_summaries.db"
    conn = sqlite3.connect(str(summary_db))
    conn.execute(
        "CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, status TEXT, not_fully_idle INTEGER)"
    )
    conn.execute("INSERT INTO conversation_summaries VALUES ('sid-1', 'CASCADE_RUN_STATUS_IDLE', 0)")
    conn.commit()
    conn.close()
    assert is_agy_session_idle("sid-1", summary_db=str(summary_db)) is True

    presence = db_root / "presence"
    presence.mkdir(parents=True)
    (presence / "sid-1.lock").write_text("locked", encoding="utf-8")
    assert is_agy_session_idle("sid-1", summary_db=str(summary_db)) is False
    (presence / "sid-1.lock").unlink()

    def raise_locked(*_args: Any, **_kwargs: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sqlite3, "connect", raise_locked)
    assert is_agy_session_idle("sid-1", summary_db=str(summary_db)) is False
    monkeypatch.undo()

    # 3. codex-cli uses --json + --add-dir on first run and auto-saves thread_id
    fake_codex = _make_fake_cli(
        tmp_path,
        "fake_codex",
        (
            "import json, sys\n"
            "print(json.dumps({'type': 'thread.started', 'thread_id': 'th_codex_99', 'argv': sys.argv[1:]}))\n"
        ),
    )
    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent("codex-worker", driver="codex-cli", binary=str(fake_codex), cwd=str(tmp_path))
    store.send_envelope(from_agent="lead", to_agent="codex-worker", body="run codex", operator_approved=True)
    s_codex = pulse_mailbox(store, agent_id="codex-worker")
    assert len(s_codex["dispatched"]) == 1
    cmd_used = s_codex["dispatched"][0]["result"]["command"]
    assert "--json" in cmd_used and "--add-dir" in cmd_used
    saved_codex = store.get_agent("codex-worker")
    assert saved_codex is not None and saved_codex["session_id"] == "th_codex_99"


def test_muse_cli_driver_captures_and_resumes_session_id(tmp_path: Path) -> None:
    fake_muse = _make_fake_cli(
        tmp_path,
        "fake_muse",
        (
            "import json, sys\n"
            "argv = sys.argv[1:]\n"
            "sid = argv[argv.index('--session-id') + 1] if '--session-id' in argv else '11111111-2222-4333-8444-555555555555'\n"
            "print(json.dumps({'stream': {'kind': 'session', 'id': sid}}))\n"
            "print(json.dumps({'payload_type': 'run.terminal.completed', 'argv': argv}))\n"
        ),
    )
    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent(
        "muse-worker",
        driver="muse-cli",
        binary=str(fake_muse),
        cwd=str(tmp_path),
        summary_db=str(tmp_path / "missing-session-index.db"),
    )
    store.send_envelope(from_agent="lead", to_agent="muse-worker", body="run muse", operator_approved=True)
    s1 = pulse_mailbox(store, agent_id="muse-worker")
    assert len(s1["dispatched"]) == 1
    cmd1 = s1["dispatched"][0]["result"]["command"]
    assert "exec" in cmd1 and "--json" in cmd1
    assert "--disable-approval" not in cmd1
    assert cmd1[cmd1.index("--max-model-steps") + 1] == "12"
    assert "--session-id" not in cmd1
    saved = store.get_agent("muse-worker")
    assert saved is not None and saved["session_id"] == "11111111-2222-4333-8444-555555555555"

    # Opt-in dangerously_skip_permissions enables --disable-approval on muse-cli
    store.register_agent("muse-worker", dangerously_skip_permissions=True)
    store.send_envelope(from_agent="lead", to_agent="muse-worker", body="follow-up", operator_approved=True)
    s2 = pulse_mailbox(store, agent_id="muse-worker")
    assert len(s2["dispatched"]) == 1
    cmd2 = s2["dispatched"][0]["result"]["command"]
    assert "--disable-approval" in cmd2
    assert cmd2[cmd2.index("--session-id") + 1] == "11111111-2222-4333-8444-555555555555"


def test_muse_cli_auto_resolves_latest_session_and_normalizes_windows_paths(tmp_path: Path) -> None:
    db = tmp_path / "session-index.db"
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE sessions (session_id TEXT, workspace_root TEXT, workspace_key TEXT, "
        "updated_at_us INTEGER, msp_updated_at_us INTEGER, status TEXT)"
    )
    conn.executemany(
        "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("aaaaaaaa-1111-4111-8111-111111111111", r"\\?\C:\Projects\app", r"\\?\C:\Projects\app", 100, 100, "valid"),
            ("bbbbbbbb-2222-4222-8222-222222222222", r"\\?\C:\Projects\app", r"\\?\C:\Projects\app", 200, 250, "valid"),
            ("cccccccc-3333-4333-8333-333333333333", r"\\?\C:\Projects\other", r"\\?\C:\Projects\other", 999, 999, "valid"),
        ],
    )
    conn.commit()
    conn.close()
    assert resolve_latest_muse_session(r"C:\Projects\app", session_db=str(db)) == "bbbbbbbb-2222-4222-8222-222222222222"
    assert resolve_latest_muse_session("/mnt/c/Projects/app", session_db=str(db)) == "bbbbbbbb-2222-4222-8222-222222222222"
    assert resolve_latest_muse_session(r"C:\Projects\nope", session_db=str(db)) is None

    fake_muse = _make_fake_cli(
        tmp_path,
        "fake_muse_resolve",
        (
            "import json, sys\n"
            "argv = sys.argv[1:]\n"
            "sid = argv[argv.index('--session-id') + 1] if '--session-id' in argv else 'dddddddd-4444-4444-8444-444444444444'\n"
            "print(json.dumps({'stream': {'kind': 'session', 'id': sid}}))\n"
        ),
    )
    store = MailboxStore(tmp_path / "mailbox2")
    store.register_agent(
        "muse-auto",
        driver="muse-cli",
        binary=str(fake_muse),
        cwd=r"C:\Projects\app",
        summary_db=str(db),
    )
    store.send_envelope(from_agent="lead", to_agent="muse-auto", body="auto resolve", operator_approved=True)
    s = pulse_mailbox(store, agent_id="muse-auto")
    assert len(s["dispatched"]) == 1
    cmd = s["dispatched"][0]["result"]["command"]
    assert cmd[cmd.index("--session-id") + 1] == "bbbbbbbb-2222-4222-8222-222222222222"
    assert s["dispatched"][0]["result"]["resolved_session_id"] == "bbbbbbbb-2222-4222-8222-222222222222"
    saved = store.get_agent("muse-auto")
    assert saved is not None and "session_id" not in saved


def test_muse_cli_host_affinity_and_health(tmp_path: Path) -> None:
    assert (
        check_driver_host_affinity({"driver": "muse-cli", "cwd": r"C:\Projects\x"}, host_os="posix") or {}
    ).get("reason") == "HOST_MISMATCH"
    assert (check_driver_host_affinity({"driver": "muse-cli", "cwd": "/opt/x"}, host_os="nt") or {}).get("reason") == "HOST_MISMATCH"
    assert check_driver_host_affinity({"driver": "muse-cli", "cwd": "/opt/x"}, host_os="posix") is None

    fake_muse = _make_fake_cli(tmp_path, "fake_muse_health", "print('{}')\n")
    store = MailboxStore(tmp_path / "mailbox3")
    store.register_agent("muse-ready", driver="muse-cli", binary=str(fake_muse), cwd=str(tmp_path))
    store.register_agent("muse-missing", driver="muse-cli", binary=str(tmp_path / "nope-muse"), cwd=str(tmp_path))
    report = inspect_fleet_health(store)
    assert report["agents"]["muse-ready"]["status"] == "READY"
    assert "muse" in report["agents"]["muse-ready"]["detail"]
    assert report["agents"]["muse-missing"]["status"] == "OFFLINE"


def test_operator_approved_gate_and_configurable_agy_skip_permissions(tmp_path: Path) -> None:
    fake_agy = _make_fake_cli(
        tmp_path,
        "fake_agy_perm",
        "import json, sys\nprint(json.dumps({'status': 'SUCCESS', 'argv': sys.argv[1:]}))\n",
    )
    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent("guarded", driver="agy-cli", binary=str(fake_agy), cwd=str(tmp_path))

    # Unapproved initial send is blocked from automated pulse wake
    store.send_envelope(from_agent="rogue", to_agent="guarded", body="unapproved", operator_approved=False)
    s_blocked = pulse_mailbox(store, agent_id="guarded")
    assert s_blocked["dispatched"] == []
    assert any(d["reason"] == "OPERATOR_APPROVAL_REQUIRED" for d in s_blocked["deferred"])
    assert len(store.list_inbox("guarded", state="unread")) == 1

    # Approved send dispatches WITHOUT --dangerously-skip-permissions unless explicitly configured
    store.send_envelope(from_agent="lead", to_agent="guarded", body="approved", operator_approved=True)
    s_ok = pulse_mailbox(store, agent_id="guarded")
    assert len(s_ok["dispatched"]) == 1
    cmd_default = s_ok["dispatched"][0]["result"]["command"]
    assert "--dangerously-skip-permissions" not in cmd_default

    # Explicit per-agent dangerously_skip_permissions=True and allow_unapproved=True
    store.register_agent(
        "trusted",
        driver="agy-cli",
        binary=str(fake_agy),
        cwd=str(tmp_path),
        allow_unapproved=True,
        dangerously_skip_permissions=True,
    )
    store.send_envelope(from_agent="peer", to_agent="trusted", body="allowed", operator_approved=False)
    s_trusted = pulse_mailbox(store, agent_id="trusted")
    assert len(s_trusted["dispatched"]) == 1
    assert "--dangerously-skip-permissions" in s_trusted["dispatched"][0]["result"]["command"]


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux binary not available on this host")
def test_real_tmux_target_pane_delivery_and_exact_session_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess as _sp
    import uuid as _uuid

    tmux_tmp = tmp_path / f"tmux_sock_{_uuid.uuid4().hex[:8]}"
    tmux_tmp.mkdir(mode=0o700)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("TMUX_TMPDIR", str(tmux_tmp))

    try:
        # Start two sessions where one name is a prefix of the other to verify exact '=' targeting
        _sp.run(["tmux", "new-session", "-d", "-s", "probe-extra", "exec cat"], check=True, timeout=10)
        _sp.run(["tmux", "new-session", "-d", "-s", "probe", "exec cat"], check=True, timeout=10)
        # Wait briefly for tmux pane foreground command to transition from startup shell to 'cat'
        wait_cat = time.monotonic() + 3.0
        while time.monotonic() < wait_cat:
            cmd_chk = _sp.run(
                ["tmux", "display-message", "-t", "=probe:", "-p", "#{pane_current_command}"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if cmd_chk.stdout.strip().lower() == "cat":
                break
            time.sleep(0.05)

        sock_chk = _sp.run(
            ["tmux", "display-message", "-t", "=probe:", "-p", "#{socket_path}"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        assert Path(sock_chk.stdout.strip()).resolve().is_relative_to(tmux_tmp.resolve())

        store = MailboxStore(tmp_path / "mailbox")
        store.register_agent("probe", driver="tmux", tmux_session="probe")
        sent = store.send_envelope(
            from_agent="lead",
            to_agent="probe",
            body="real tmux integration test",
            operator_approved=True,
        )

        summary = pulse_mailbox(store, agent_id="probe")
        assert summary["failed"] == []
        assert len(summary["dispatched"]) == 1
        assert summary["dispatched"][0]["result"]["status"] == "DELIVERED"

        cap_extra = _sp.run(
            ["tmux", "capture-pane", "-t", "=probe-extra:", "-p"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert sent["id"] not in cap_extra.stdout
    finally:
        if os.environ.get("TMUX") is None and os.environ.get("TMUX_TMPDIR") == str(tmux_tmp):
            sock_chk = _sp.run(
                ["tmux", "display-message", "-p", "#{socket_path}"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            sock_p = sock_chk.stdout.strip()
            if sock_chk.returncode == 0 and sock_p and Path(sock_p).resolve().is_relative_to(tmux_tmp.resolve()):
                _sp.run(["tmux", "kill-server"], capture_output=True, timeout=10)


def test_is_healthy_agentapi_wrapper_rejects_shebang_on_windows_and_posix_abs_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aim_mailbox.drivers import _is_healthy_agentapi_wrapper

    shebang_shim = tmp_path / "agentapi"
    shebang_shim.write_text('#!/bin/sh\nexec "/nonexistent/agy.real" agentapi "$@"\n', encoding="utf-8")
    monkeypatch.setattr(os, "name", "nt")
    assert _is_healthy_agentapi_wrapper(shebang_shim) is False

    monkeypatch.setattr(os, "name", "posix")
    assert _is_healthy_agentapi_wrapper(shebang_shim) is False


def test_priority_lanes_coalesce_key_and_safety_gates(tmp_path: Path) -> None:
    import datetime as dt
    from aim_mailbox.store import utc_now

    recorded_cmds: Path = tmp_path / "wake_batches.jsonl"
    fake_cli = _make_fake_cli(
        tmp_path,
        "fake_prio",
        (
            "import json, os, sys\n"
            "from pathlib import Path\n"
            f"Path({str(recorded_cmds)!r}).open('a', encoding='utf-8').write(json.dumps({{'ids': os.environ['AIM_MAIL_MESSAGE_IDS'], 'prompt': os.environ['AIM_MAIL_WAKE_PROMPT']}}) + '\\n')\n"
        ),
    )

    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent("worker", driver="command", command=[str(fake_cli)])

    # 1. Urgent must NEVER bypass operator_approved or max_hops
    unapproved_urgent = store.send_envelope(
        from_agent="rogue",
        to_agent="worker",
        body="unapproved urgent",
        priority="urgent",
        operator_approved=False,
    )
    overhop_urgent = store.send_envelope(
        from_agent="rogue",
        to_agent="worker",
        body="overhop urgent",
        priority="urgent",
        hop_count=2,
        max_hops=1,
        operator_approved=True,
    )
    s_gate = pulse_mailbox(store, agent_id="worker")
    assert s_gate["dispatched"] == []
    assert any(d["message_id"] == unapproved_urgent["id"] and d["reason"] == "OPERATOR_APPROVAL_REQUIRED" for d in s_gate["deferred"])
    assert any(q["message_id"] == overhop_urgent["id"] and q["reason"] == "MAX_HOPS_EXCEEDED" for q in s_gate["quarantined"])
    # Clean out unapproved urgent so next phase tests clean delivery
    store.ack_message("worker", unapproved_urgent["id"])

    # 2. Priority ordering (urgent before normal), coalesce_key retirement without stranding ack_required=True, and low batch window
    n1 = store.send_envelope(
        from_agent="ci", to_agent="worker", body="build 1",
        priority="normal", coalesce_key="ci:main", ack_required=True, operator_approved=True,
    )
    time.sleep(0.01)
    n2 = store.send_envelope(
        from_agent="ci", to_agent="worker", body="build 2",
        priority="normal", coalesce_key="ci:main", ack_required=True, operator_approved=True,
    )
    time.sleep(0.01)
    u1 = store.send_envelope(
        from_agent="lead", to_agent="worker", body="STOP",
        priority="urgent", operator_approved=True,
    )
    l1 = store.send_envelope(
        from_agent="metrics", to_agent="worker", body="low 1",
        priority="low", operator_approved=True,
    )
    l2 = store.send_envelope(
        from_agent="metrics", to_agent="worker", body="low 2",
        priority="low", operator_approved=True,
    )

    s_run = pulse_mailbox(store, agent_id="worker", low_batch_window=30.0)
    assert len(s_run["dispatched"]) == 1
    disp = s_run["dispatched"][0]
    # Urgent u1 comes BEFORE coalesced leader n2; n1 was retired to done/
    assert disp["message_ids"] == [u1["id"], n2["id"]]
    assert disp["coalesced_superseded_ids"] == [n1["id"]]
    assert any(d["message_id"] == l1["id"] and d["reason"] == "LOW_PRIORITY_BATCH_WINDOW" for d in s_run["deferred"])
    assert any(d["message_id"] == l2["id"] and d["reason"] == "LOW_PRIORITY_BATCH_WINDOW" for d in s_run["deferred"])

    # Verify prompt carried [URGENT] and leader n2 recorded coalesced_ids while n1 moved to done/ with coalesced_into
    batches = [json.loads(ln) for ln in recorded_cmds.read_text(encoding="utf-8").splitlines()]
    assert batches[0]["ids"] == f"{u1['id']},{n2['id']}"
    assert "[URGENT]" in batches[0]["prompt"]

    done_msgs = {m["id"]: m for m in store.list_inbox("worker", state="done")}
    assert n1["id"] in done_msgs
    assert done_msgs[n1["id"]]["coalesced_into"] == n2["id"]
    claimed_msgs = {m["id"]: m for m in store.list_inbox("worker", state="claimed")}
    assert claimed_msgs[n2["id"]]["coalesced_ids"] == [n1["id"]]
    assert claimed_msgs[n2["id"]]["ack_required"] is True

    # 3. Once low_batch_window max-age floor elapses, pending low envelopes dispatch together
    s_low_ready = pulse_mailbox(store, agent_id="worker", low_batch_window=30.0, now=utc_now() + dt.timedelta(seconds=35))
    assert len(s_low_ready["dispatched"]) == 1
    assert s_low_ready["dispatched"][0]["message_ids"] == [l1["id"], l2["id"]]

    # 4. If driver fails/defers, coalesced envelopes are NOT prematurely retired to done/
    store.register_agent("flaky", driver="command", command=[sys.executable, "-c", "import sys; sys.exit(1)"])
    f1 = store.send_envelope(from_agent="a", to_agent="flaky", body="c1", coalesce_key="k1", operator_approved=True)
    time.sleep(0.01)
    f2 = store.send_envelope(from_agent="a", to_agent="flaky", body="c2", coalesce_key="k1", operator_approved=True)
    s_fail = pulse_mailbox(store, agent_id="flaky")
    assert len(s_fail["failed"]) == 1
    assert store.list_inbox("flaky", state="done") == []
    assert [m["id"] for m in store.list_inbox("flaky", state="unread")] == [f1["id"], f2["id"]]


def test_agy_cwd_auto_session_resolution_across_handoffs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Cross-OS URI & path normalization (Windows drive, WSL /mnt/<drive>, percent-encoded spaces, POSIX)
    assert (
        _normalize_workspace_key("file:///c%3A/Projects/copy-cat")
        == _normalize_workspace_key(r"C:\Projects\copy-cat\\")
        == _normalize_workspace_key("/mnt/c/Projects/copy-cat")
        == "c:/projects/copy-cat"
    )
    assert (
        _normalize_workspace_key("file:///c%3A/Work/My%20App")
        == _normalize_workspace_key(r"C:\Work\My App")
        == "c:/work/my app"
    )
    assert _normalize_workspace_key("file:///opt/repos/aim-office") == _normalize_workspace_key("/opt/repos/aim-office/")

    # 2. Setup Antigravity conversation_summaries.db with multiple chats, subagent, and killed session
    summary_db = tmp_path / "conversation_summaries.db"
    conn = sqlite3.connect(str(summary_db))
    conn.execute(
        """
        CREATE TABLE conversation_summaries (
            conversation_id TEXT PRIMARY KEY,
            workspace_uris TEXT NOT NULL,
            last_modified_time TEXT NOT NULL,
            status TEXT NOT NULL,
            not_fully_idle INTEGER NOT NULL,
            nesting_depth INTEGER NOT NULL DEFAULT 0,
            killed INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.executemany(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            ("conv-win-1", '["file:///c%3A/Projects/copy-cat"]', "2026-11-26 01:00:00+00:00", "CASCADE_RUN_STATUS_IDLE", 0, 0, 0),
            ("conv-other", '["file:///c%3A/Projects/other"]', "2026-11-26 03:00:00+00:00", "CASCADE_RUN_STATUS_IDLE", 0, 0, 0),
            # Newer subagent (nesting_depth=1) and killed session (killed=1) must NEVER be selected
            ("conv-subagent", '["file:///c%3A/Projects/copy-cat"]', "2026-11-26 04:00:00+00:00", "CASCADE_RUN_STATUS_IDLE", 0, 1, 0),
            ("conv-killed", '["file:///c%3A/Projects/copy-cat"]', "2026-11-26 05:00:00+00:00", "CASCADE_RUN_STATUS_IDLE", 0, 0, 1),
        ],
    )
    conn.commit()
    conn.close()

    assert resolve_latest_agy_session(r"C:\Projects\copy-cat", summary_db=str(summary_db)) == "conv-win-1"
    assert resolve_latest_agy_session("/mnt/c/Projects/copy-cat", summary_db=str(summary_db)) == "conv-win-1"
    assert resolve_latest_agy_session(r"C:\Projects\unopened", summary_db=str(summary_db)) is None

    # 3. agy-desktop-sidecar registered with --cwd ONLY (no --session-id) wakes conv-win-1, then follows handoff to conv-win-2
    sidecar_log = tmp_path / "sidecar_recipients.jsonl"
    fake_agentapi = _make_fake_cli(
        tmp_path,
        "fake_agentapi_cwd",
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            f"Path({str(sidecar_log)!r}).open('a', encoding='utf-8').write(json.dumps(sys.argv[2]) + '\\n')\n"
            "print(json.dumps({'response': {'sendMessage': {'recipientId': sys.argv[2]}}}))\n"
        ),
    )
    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:55555")

    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent(
        "copy-cat",
        driver="agy-desktop-sidecar",
        cwd=r"C:\Projects\copy-cat",
        binary=str(fake_agentapi),
        summary_db=str(summary_db),
    )
    m1 = store.send_envelope(from_agent="lead", to_agent="copy-cat", body="turn 1", ack_required=False, operator_approved=True)
    s1 = pulse_mailbox(store, agent_id="copy-cat")
    assert len(s1["dispatched"]) == 1
    assert s1["dispatched"][0]["result"]["resolved_session_id"] == "conv-win-1"
    # session_id must remain unpinned in agents.json so future handoffs rotate automatically
    cfg_after_1 = store.get_agent("copy-cat")
    assert cfg_after_1 is not None and "session_id" not in cfg_after_1
    store.ack_message("copy-cat", m1["id"])

    # Simulate /aim-handoff opening a brand-new conversation in C:\Projects\copy-cat
    conn = sqlite3.connect(str(summary_db))
    conn.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("conv-win-2", '["file:///c%3A/Projects/copy-cat"]', "2026-11-26 02:30:00+00:00", "CASCADE_RUN_STATUS_IDLE", 0, 0, 0),
    )
    conn.commit()
    conn.close()

    store.send_envelope(from_agent="lead", to_agent="copy-cat", body="turn 2 after handoff", ack_required=False, operator_approved=True)
    s2 = pulse_mailbox(store, agent_id="copy-cat")
    assert len(s2["dispatched"]) == 1
    assert s2["dispatched"][0]["result"]["resolved_session_id"] == "conv-win-2"
    recipients = [json.loads(ln) for ln in sidecar_log.read_text(encoding="utf-8").splitlines()]
    assert recipients == ["conv-win-1", "conv-win-2"]

    # 4. agy-cli with --cwd ONLY also dynamically resolves & respects busy state without pinning session_id
    cli_ws = tmp_path / "cli_proj"
    cli_ws.mkdir()
    conn = sqlite3.connect(str(summary_db))
    conn.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("conv-cli-1", json.dumps([cli_ws.resolve().as_uri()]), "2026-11-26 06:00:00+00:00", "CASCADE_RUN_STATUS_RUNNING", 1, 0, 0),
    )
    conn.commit()
    conn.close()

    fake_agy = _make_fake_cli(
        tmp_path,
        "fake_agy_cwd",
        "import json, sys\nprint(json.dumps({'status': 'SUCCESS', 'conversation_id': 'conv-cli-1', 'argv': sys.argv[1:]}))\n",
    )
    store.register_agent(
        "cli-proj",
        driver="agy-cli",
        cwd=str(cli_ws),
        binary=str(fake_agy),
        summary_db=str(summary_db),
    )
    store.send_envelope(from_agent="lead", to_agent="cli-proj", body="cli wake", operator_approved=True)
    s_cli_busy = pulse_mailbox(store, agent_id="cli-proj")
    assert len(s_cli_busy["deferred"]) == 1

    conn = sqlite3.connect(str(summary_db))
    conn.execute("UPDATE conversation_summaries SET status = 'CASCADE_RUN_STATUS_IDLE', not_fully_idle = 0 WHERE conversation_id = 'conv-cli-1'")
    conn.commit()
    conn.close()

    s_cli_ok = pulse_mailbox(store, agent_id="cli-proj")
    assert len(s_cli_ok["dispatched"]) == 1
    assert "--conversation" in s_cli_ok["dispatched"][0]["result"]["command"]
    assert "conv-cli-1" in s_cli_ok["dispatched"][0]["result"]["command"]
    cli_cfg = store.get_agent("cli-proj")
    assert cli_cfg is not None and "session_id" not in cli_cfg


def test_cross_os_watcher_host_affinity_never_claims_or_quarantines_foreign_queues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_agentapi = _make_fake_cli(
        tmp_path,
        "fake_agentapi_affinity",
        "import json, sys\nprint(json.dumps({'response': {'sendMessage': {'recipientId': sys.argv[2]}}}))\n",
    )
    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent("wsl-tmux", driver="tmux", tmux_session="aim-mailbox", cwd="/opt/wsl/aim-mailbox")
    store.register_agent("wsl-cli", driver="agy-cli", cwd="/opt/wsl/aim-auditor")
    store.register_agent("wsl-cmd", driver="command", command=["/usr/local/bin/wsl_hook.sh"], cwd="/opt/wsl/aim-connect")
    store.register_agent(
        "win-sidecar",
        driver="agy-desktop-sidecar",
        cwd=r"C:\Projects\joshua",
        session_id="win-conv-1",
        binary=str(fake_agentapi),
    )

    for target in ("wsl-tmux", "wsl-cli", "wsl-cmd", "win-sidecar"):
        store.send_envelope(
            from_agent="peer",
            to_agent=target,
            body=f"hello {target}",
            ack_required=False,
            operator_approved=True,
        )

    # 1. Simulate Windows 11 Sidecar running 5 watch cycles across shared agents.json
    with monkeypatch.context() as mp:
        mp.setattr(os, "name", "nt")
        mp.setattr("aim_mailbox.drivers._is_healthy_agentapi_wrapper", lambda _p: True)
        mp.setattr(shutil, "which", lambda _name: None)
        mp.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:55555")

        for cycle in range(5):
            s_win = pulse_mailbox(store)
            assert s_win["failed"] == []
            assert s_win["quarantined"] == []
            if cycle == 0:
                assert [d["agent_id"] for d in s_win["dispatched"]] == ["win-sidecar"]
            else:
                assert s_win["dispatched"] == []
            skipped_map = {s["agent_id"]: s["reason"] for s in s_win["skipped"]}
            assert skipped_map == {
                "wsl-tmux": "HOST_MISMATCH",
                "wsl-cli": "HOST_MISMATCH",
                "wsl-cmd": "HOST_MISMATCH",
            }

    # WSL2 queues must remain 100% untouched in unread/ with attempts == 0 (never moved to dead/)
    for wsl_agent in ("wsl-tmux", "wsl-cli", "wsl-cmd"):
        unread_items = store.list_inbox(wsl_agent, state="unread")
        assert len(unread_items) == 1
        assert unread_items[0]["attempts"] == 0
        assert store.list_inbox(wsl_agent, state="dead") == []

    # 2. Simulate POSIX/WSL2 sweeping Windows-affiliated agents across 5 cycles
    store2 = MailboxStore(tmp_path / "mailbox_posix")
    store2.register_agent("win-desktop-2", driver="agy-desktop-sidecar", cwd=r"C:\Projects\joshua", session_id="win-conv-2")
    store2.register_agent("win-cli-2", driver="codex-cli", cwd=r"C:\Projects\copy-cat")
    store2.register_agent("win-cmd-2", driver="command", command=[r"C:\Tools\notify.exe"], cwd=r"C:\Projects\copy-cat")
    for target in ("win-desktop-2", "win-cli-2", "win-cmd-2"):
        store2.send_envelope(from_agent="wsl-peer", to_agent=target, body="ping win", operator_approved=True)

    with monkeypatch.context() as mp:
        mp.setattr(os, "name", "posix")
        mp.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
        for _ in range(5):
            s_posix = pulse_mailbox(store2)
            assert s_posix["dispatched"] == []
            assert s_posix["failed"] == []
            assert s_posix["quarantined"] == []
            skipped_posix = {s["agent_id"]: s["reason"] for s in s_posix["skipped"]}
            assert skipped_posix == {
                "win-desktop-2": "SIDECAR_CONTEXT_REQUIRED",
                "win-cli-2": "HOST_MISMATCH",
                "win-cmd-2": "HOST_MISMATCH",
            }

        # Even if a Linux Desktop Sidecar sets ANTIGRAVITY_LS_ADDRESS on POSIX, Windows drive cwd skips as HOST_MISMATCH
        mp.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:44444")
        assert check_driver_host_affinity(store2.get_agent("win-desktop-2") or {}, host_os="posix") == {
            "reason": "HOST_MISMATCH",
            "detail": "cwd 'C:\\\\Projects\\\\joshua' is a Windows path on POSIX host",
        }

    for win_agent in ("win-desktop-2", "win-cli-2", "win-cmd-2"):
        unread_win = store2.list_inbox(win_agent, state="unread")
        assert len(unread_win) == 1
        assert unread_win[0]["attempts"] == 0
        assert store2.list_inbox(win_agent, state="dead") == []


def test_pulse_dnd_guard_skips_pre_claim_and_auto_delivers_after_ttl(tmp_path: Path) -> None:
    import datetime as dt

    marker = tmp_path / "woke.txt"
    fake_cmd = _make_fake_cli(
        tmp_path,
        "fake_dnd_worker",
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('woke', encoding='utf-8')\n",
    )
    t0 = dt.datetime(2026, 11, 28, 15, 0, 0, tzinfo=dt.timezone.utc)
    store = MailboxStore(tmp_path / "mb")
    store.register_agent(
        "live-vertical",
        driver="command",
        command=[str(fake_cmd)],
        dnd=True,
        dnd_ttl=300,
        dnd_reason="publishing batch",
        now=t0,
    )
    sent = store.send_envelope(
        from_agent="orchestrator",
        to_agent="live-vertical",
        body="check status",
        ack_required=False,
        operator_approved=True,
    )

    # While DND is active (even in dry_run and live pulse), envelope stays in unread/ with attempts == 0
    s_dry = pulse_mailbox(store, dry_run=True, now=t0 + dt.timedelta(seconds=60))
    assert s_dry["dispatched"] == []
    assert s_dry["deferred"][0]["reason"] == "DND_ACTIVE"

    s_live = pulse_mailbox(store, now=t0 + dt.timedelta(seconds=120))
    assert s_live["dispatched"] == []
    assert s_live["deferred"][0]["reason"] == "DND_ACTIVE"
    assert not marker.exists()
    unread = store.list_inbox("live-vertical", state="unread")
    assert len(unread) == 1 and unread[0]["id"] == sent["id"] and unread[0]["attempts"] == 0

    # Once DND TTL expires, pulse delivers automatically without manual intervention
    s_after = pulse_mailbox(store, now=t0 + dt.timedelta(seconds=301))
    assert len(s_after["dispatched"]) == 1
    assert marker.is_file()


def test_inspect_fleet_health_across_tmux_sidecar_dnd_and_cross_os(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime as dt
    from aim_mailbox.dispatcher import watch_mailbox
    from aim_mailbox.drivers import inspect_fleet_health

    fake_tmux = _make_fake_cli(
        tmp_path,
        "fake_tmux_health",
        (
            "import sys\n"
            "if sys.argv[1] == 'list-panes':\n"
            "    print('aim-live\\t0\\t0\\tbash')\n"
            "    print('aim-live\\t1\\t1\\tagy.real')\n"
        ),
    )
    fake_cli_bin = _make_fake_cli(tmp_path, "fake_grok_health", "print('{}')\n")

    store = MailboxStore(tmp_path / "mb")
    store.register_agent("aim-live", driver="tmux", tmux_session="aim-live", binary=str(fake_tmux), dnd=True, dnd_reason="batch")
    store.register_agent("aim-down", driver="tmux", tmux_session="aim-down", binary=str(fake_tmux))
    store.register_agent("win-desk", driver="agy-desktop-sidecar", cwd=r"C:\Projects\app")
    store.register_agent("grok-ready", driver="grok-cli", binary=str(fake_cli_bin), cwd=str(tmp_path))
    store.register_agent("passive-box", driver="none")

    u1 = store.send_envelope(from_agent="lead", to_agent="aim-live", body="queued")
    q1 = store.send_envelope(from_agent="lead", to_agent="aim-down", body="dead-msg")
    store.quarantine_message("aim-down", q1["id"], reason="MAX_ATTEMPTS")
    assert u1["id"]

    # Before Windows heartbeat exists, a POSIX ANTIGRAVITY_LS_ADDRESS must NOT mark Windows C:\ target ONLINE
    with monkeypatch.context() as mp_posix:
        mp_posix.setattr(os, "name", "posix")
        mp_posix.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:59999")
        rep_pre = inspect_fleet_health(store)
        assert rep_pre["agents"]["win-desk"]["status"] == "OFFLINE"

    # watch_mailbox inside Windows Sidecar env writes _sidecar_heartbeat.json with host_os="nt"
    with monkeypatch.context() as mp:
        mp.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:59999")
        mp.setattr(os, "name", "nt")
        assert watch_mailbox(store, agent_id="passive-box", interval=1.5, max_cycles=1) == 0

    rep = inspect_fleet_health(store)
    agents = rep["agents"]
    assert agents["aim-live"]["status"] == "ONLINE"
    assert "agy.real" in agents["aim-live"]["detail"]
    assert agents["aim-live"]["dnd"] is True
    assert agents["aim-live"]["queues"]["unread"] == 1

    assert agents["aim-down"]["status"] == "OFFLINE"
    assert agents["aim-down"]["queues"]["dead"] == 1

    assert agents["win-desk"]["status"] == "ONLINE"
    assert "sidecar pid=" in agents["win-desk"]["detail"]

    assert agents["grok-ready"]["status"] == "READY"
    assert agents["passive-box"]["status"] == "PASSIVE"
    assert rep["summary"]["online"] == 2
    assert rep["summary"]["ready"] == 1
    assert rep["summary"]["offline"] == 1
    assert rep["summary"]["passive"] == 1
    assert rep["summary"]["dnd"] == 1
    assert rep["summary"]["dead"] == 1

    # Stale Sidecar heartbeat flips agy-desktop-sidecar to OFFLINE; simulated Windows marks POSIX tmux REMOTE_HOST
    future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=60)
    with monkeypatch.context() as mp:
        mp.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
        mp.setattr(os, "name", "nt")
        mp.setattr(shutil, "which", lambda _name: None)
        store.register_agent("posix-tmux", driver="tmux", tmux_session="posix-tmux", cwd="/opt/posix/proj")
        rep_win = inspect_fleet_health(store, now=future)
        assert rep_win["agents"]["win-desk"]["status"] == "OFFLINE"
        assert "stale" in rep_win["agents"]["win-desk"]["detail"]
        assert rep_win["agents"]["posix-tmux"]["status"] == "REMOTE_HOST"


def test_dsh_desktop_session_resolution_host_affinity_and_fleet_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime as dt
    from aim_mailbox.drivers import inspect_fleet_health, resolve_latest_dsh_session

    dsh_home = tmp_path / "dsh_home"
    storages = dsh_home / "storages"
    storages.mkdir(parents=True)
    (storages / "workspace.json").write_text(
        json.dumps(
            {
                "unit": {"name": "workspace", "version": 2},
                "global": {
                    "initialized": True,
                    "workspaceIds": ["ws-1", "ws-2"],
                    "archivedSessionIds": ["session-archived-9"],
                    "pinnedSessionIds": [],
                    "defaultWorkspaceId": "ws-1",
                },
                "tables": {
                    "workspaces": {
                        "ws-1": {
                            "path": r"C:\Projects\philosophers-after-dark",
                            "title": "philosophers-after-dark",
                            "sessionIds": [
                                "session-old-1",
                                "session-latest-2",
                                "session-archived-9",
                            ],
                            "createdAt": "2026-11-18T10:00:00.000Z",
                            "updatedAt": "2026-11-28T20:00:00.000Z",
                        },
                        "ws-2": {
                            "path": "/opt/repos/aim-office",
                            "title": "aim-office",
                            "sessionIds": ["session-posix-1"],
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    assert (
        resolve_latest_dsh_session(r"C:\Projects\philosophers-after-dark", dsh_home=dsh_home)
        == "session-latest-2"
    )
    assert (
        resolve_latest_dsh_session("/mnt/c/Projects/philosophers-after-dark", dsh_home=dsh_home)
        == "session-latest-2"
    )
    assert resolve_latest_dsh_session("/opt/repos/aim-office/", dsh_home=dsh_home) == "session-posix-1"
    assert resolve_latest_dsh_session(r"C:\Projects\unknown", dsh_home=dsh_home) is None

    # Pre-claim safety: when _dsh_heartbeat.json is absent, pulse skips dsh-desktop with attempts == 0
    store = MailboxStore(tmp_path / "mb")
    store.register_agent("dsh-pad", driver="dsh-desktop", cwd=r"C:\Projects\philosophers-after-dark")
    store.send_envelope(from_agent="wsl-lead", to_agent="dsh-pad", body="ping dsh", operator_approved=True)

    for _ in range(4):
        s_skip = pulse_mailbox(store)
        assert s_skip["dispatched"] == []
        assert s_skip["failed"] == []
        assert s_skip["quarantined"] == []
        assert len(s_skip["skipped"]) == 1
        assert s_skip["skipped"][0]["reason"] == "DSH_BRIDGE_UNAVAILABLE"

    unread = store.list_inbox("dsh-pad", state="unread")
    assert len(unread) == 1 and unread[0]["attempts"] == 0

    rep_off = inspect_fleet_health(store)
    assert rep_off["agents"]["dsh-pad"]["status"] == "OFFLINE"
    assert rep_off["agents"]["dsh-pad"]["target"] == "auto(cwd)"

    # Fresh Windows _dsh_heartbeat.json flips Windows dsh-desktop target to ONLINE while rejecting pure-POSIX cwd
    t0 = dt.datetime(2026, 11, 28, 22, 0, 0, tzinfo=dt.timezone.utc)
    (store.locks_dir / "_dsh_heartbeat.json").write_text(
        json.dumps(
            {
                "pid": 5292,
                "host_os": "nt",
                "http_url": "http://127.0.0.1:58999",
                "token_file": str(dsh_home / "aim-mailbox-bridge.token"),
                "interval": 5.0,
                "updated_at": "2026-11-28T22:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    store.register_agent("dsh-posix-only", driver="dsh-desktop", cwd="/opt/repos/aim-office")
    rep_on = inspect_fleet_health(store, now=t0 + dt.timedelta(seconds=2))
    assert rep_on["agents"]["dsh-pad"]["status"] == "ONLINE"
    assert "dsh pid=5292 host=nt" in rep_on["agents"]["dsh-pad"]["detail"]
    assert rep_on["agents"]["dsh-posix-only"]["status"] == "OFFLINE"
    assert monkeypatch is not None


def test_dsh_desktop_heartbeat_loopback_and_token_confinement(tmp_path: Path) -> None:
    from aim_mailbox.drivers import inspect_fleet_health

    store = MailboxStore(tmp_path / "mb")
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    store.register_agent("dsh-target", driver="dsh-desktop", cwd=str(ws_dir))
    env = store.send_envelope(from_agent="lead", to_agent="dsh-target", body="confinement test", operator_approved=True)
    cfg = store.get_agent("dsh-target")
    assert cfg is not None

    valid_tok = tmp_path / "dsh_home" / "aim-mailbox-bridge.token"
    valid_tok.parent.mkdir(parents=True)
    valid_tok.write_text("deadbeef" * 8 + "\n", encoding="utf-8")

    # 1. Non-loopback heartbeat http_url MUST be rejected pre-claim and in dispatch_wake/inspect_fleet_health
    (store.locks_dir / "_dsh_heartbeat.json").write_text(
        json.dumps(
            {
                "pid": 5292,
                "host_os": "nt" if os.name == "nt" else "posix",
                "http_url": "http://198.51.100.77:51479",
                "token_file": str(valid_tok),
                "interval": 5.0,
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        ),
        encoding="utf-8",
    )
    aff_bad_url = check_driver_host_affinity(cfg, store=store)
    assert aff_bad_url is not None and aff_bad_url["reason"] == "DSH_BRIDGE_UNAVAILABLE"
    res_bad_url = dispatch_wake(cfg, [env], mailbox_dir=store.root)
    assert res_bad_url["status"] == "FAILED"
    assert "loopback" in res_bad_url["stderr"].lower()
    assert inspect_fleet_health(store)["agents"]["dsh-target"]["status"] == "OFFLINE"

    # 2. Spoofed heartbeat token_file basename (!= aim-mailbox-bridge.token) MUST be rejected without reading
    bad_tok = tmp_path / "dsh_home" / "not-bridge-token.txt"
    bad_tok.write_text("should-never-be-read\n", encoding="utf-8")
    (store.locks_dir / "_dsh_heartbeat.json").write_text(
        json.dumps(
            {
                "pid": 5292,
                "host_os": "nt" if os.name == "nt" else "posix",
                "http_url": "http://127.0.0.1:51479",
                "token_file": str(bad_tok),
                "interval": 5.0,
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        ),
        encoding="utf-8",
    )
    aff_bad_tok = check_driver_host_affinity(cfg, store=store)
    assert aff_bad_tok is not None and aff_bad_tok["reason"] == "DSH_BRIDGE_UNAVAILABLE"
    res_bad_tok = dispatch_wake(cfg, [env], mailbox_dir=store.root)
    assert res_bad_tok["status"] == "FAILED"
    assert "aim-mailbox-bridge.token" in res_bad_tok["stderr"]



def test_dsh_cordis_plugin_bridge_tool_and_prestep_live_node_e2e(tmp_path: Path) -> None:
    import subprocess
    import urllib.error
    import urllib.request

    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node binary not installed on host")

    from aim_mailbox.hooks import install_hooks

    mb = tmp_path / "mb"
    dsh_home = tmp_path / "dsh_home"
    ws_existing = tmp_path / "ws_existing"
    ws_fresh = tmp_path / "ws_fresh"
    ws_existing.mkdir(parents=True)
    ws_fresh.mkdir(parents=True)

    inst = install_hooks(
        harness="dsh",
        agent_id="dsh-worker",
        mailbox_dir=mb,
        config_dir=dsh_home,
    )
    assert inst["installed"] is True
    plugin_js = dsh_home / "profiles" / "desktop" / "aim-mailbox-plugin" / "index.js"
    plugin_pkg = dsh_home / "profiles" / "desktop" / "aim-mailbox-plugin" / "package.json"
    skill_md = dsh_home / "skills" / "aim-mail" / "SKILL.md"
    assert plugin_js.is_file()
    assert plugin_pkg.is_file()
    assert skill_md.is_file()

    store = MailboxStore(mb)
    store.register_agent("dsh-worker", driver="dsh-desktop", cwd=str(ws_existing))
    store.register_agent("dsh-fresh", driver="dsh-desktop", cwd=str(ws_fresh))

    # Boot the REAL generated Cordis plugin inside Node.js with a faithful mock Cordis Host context
    events_log = tmp_path / "dsh_events.jsonl"
    cmd_pipe = tmp_path / "node_cmd.txt"
    cmd_done = tmp_path / "node_done.json"
    harness_js = tmp_path / "run_dsh_plugin.mjs"
    harness_js.write_text(
        f"""
import fs from "node:fs";
import {{ pathToFileURL }} from "node:url";

const plugin = await import(pathToFileURL({json.dumps(str(plugin_js))}).href);
const logEvent = (obj) => fs.appendFileSync({json.dumps(str(events_log))}, JSON.stringify(obj) + "\\n");

const toolsMap = new Map();
const skillsList = [];
const listeners = new Map();
const disposers = [];
let mintedCounter = 0;

const workspaces = [
  {{
    id: "ws-existing",
    path: fs.realpathSync({json.dumps(str(ws_existing))}),
    sessionIds: ["session-existing-1"],
  }},
];

const ctx = {{
  tools: {{
    register(def) {{
      toolsMap.set(def.name, def);
      return () => toolsMap.delete(def.name);
    }},
  }},
  skills: {{
    register(skill) {{
      skillsList.push(skill);
      return () => {{}};
    }},
  }},
  agents: {{
    list() {{
      return [{{ id: "session-existing-1", status: "idle" }}];
    }},
    get(id) {{
      return id === "session-existing-1" ? {{ id, status: "idle" }} : undefined;
    }},
  }},
  sessions: {{
    get(id) {{
      if (id === "session-existing-1") {{
        return {{ header: {{ id, cwd: fs.realpathSync({json.dumps(str(ws_existing))}), origin: "user" }} }};
      }}
      return undefined;
    }},
    list() {{
      return [{{ header: {{ id: "session-existing-1", cwd: fs.realpathSync({json.dumps(str(ws_existing))}), origin: "user" }} }}];
    }},
  }},
  workspaceRegistry: {{
    archivedSessionIds: [],
    list() {{
      return workspaces;
    }},
  }},
  sessionController: {{
    commands: {{
      async create(req) {{
        mintedCounter += 1;
        const sid = `session-minted-${{mintedCounter}}`;
        logEvent({{ kind: "create", req, sessionId: sid }});
        return {{ sessionId: sid }};
      }},
      async prompt(req, source) {{
        logEvent({{ kind: "prompt", req, source }});
        return {{ accepted: true }};
      }},
    }},
  }},
  on(event, fn) {{
    const arr = listeners.get(event) ?? [];
    arr.push(fn);
    listeners.set(event, arr);
    return () => {{}};
  }},
  effect(fn) {{
    const disp = fn();
    if (typeof disp === "function") disposers.push(disp);
    return disp;
  }},
}};

await plugin.apply(ctx, {{
  mailboxDir: {json.dumps(str(mb))},
  agentId: "dsh-worker",
  pythonExe: {json.dumps(sys.executable)},
  pkgSrcRoot: {json.dumps(str(Path(__file__).resolve().parent.parent / "src"))},
  heartbeatIntervalMs: 1000,
}});

logEvent({{ kind: "booted", tools: [...toolsMap.keys()], skills: skillsList.map((s) => s.name) }});

const timer = setInterval(async () => {{
  if (!fs.existsSync({json.dumps(str(cmd_pipe))})) return;
  const raw = fs.readFileSync({json.dumps(str(cmd_pipe))}, "utf8").trim();
  fs.unlinkSync({json.dumps(str(cmd_pipe))});
  const cmd = JSON.parse(raw);
  try {{
    if (cmd.op === "tool") {{
      const tool = toolsMap.get("aim_mail");
      const res = await tool.execute(cmd.args, {{ agent: {{ id: "session-existing-1" }} }});
      fs.writeFileSync({json.dumps(str(cmd_done))}, JSON.stringify({{ ok: true, res }}));
    }} else if (cmd.op === "prestep") {{
      const fns = listeners.get("agent/pre-step") ?? [];
      let decision = {{ kind: "enter", messages: [] }};
      const targetCwd = cmd.cwd || fs.realpathSync({json.dumps(str(ws_existing))});
      const targetSid = cmd.sid || "session-existing-1";
      const runChain = async (idx) => {{
        if (idx >= fns.length) return decision;
        return await fns[idx](
          {{
            agent: {{
              id: targetSid,
              session: {{ header: {{ id: targetSid, cwd: targetCwd }} }},
            }},
            messages: [],
            signal: new AbortController().signal,
          }},
          () => runChain(idx + 1)
        );
      }};
      const out = await runChain(0);
      fs.writeFileSync({json.dumps(str(cmd_done))}, JSON.stringify({{ ok: true, messages: out.messages }}));
    }} else if (cmd.op === "shutdown") {{
      clearInterval(timer);
      for (const d of disposers) await d();
      fs.writeFileSync({json.dumps(str(cmd_done))}, JSON.stringify({{ ok: true }}));
      process.exit(0);
    }}
  }} catch (err) {{
    fs.writeFileSync({json.dumps(str(cmd_done))}, JSON.stringify({{ ok: false, error: String(err?.message || err) }}));
  }}
}}, 40);
""",
        encoding="utf-8",
    )

    proc = subprocess.Popen(
        [node_bin, str(harness_js)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        hb_file = mb / "locks" / "_dsh_heartbeat.json"
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not hb_file.is_file():
            time.sleep(0.05)
        assert hb_file.is_file(), f"DSH plugin failed to start; stderr={proc.stderr.read() if proc.poll() is not None else ''}"
        hb = json.loads(hb_file.read_text(encoding="utf-8"))
        assert hb["http_url"].startswith("http://127.0.0.1:")
        assert Path(hb["token_file"]).is_file()

        # 1. Unauthenticated POST /wake must be rejected with 401
        unauth_req = urllib.request.Request(
            f"{hb['http_url']}/wake",
            data=b'{"prompt":"hi"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(unauth_req, timeout=3.0)
        assert exc_info.value.code == 401

        def _send_node_cmd(payload: dict[str, Any]) -> dict[str, Any]:
            if cmd_done.exists():
                cmd_done.unlink()
            cmd_pipe.write_text(json.dumps(payload), encoding="utf-8")
            wait_until = time.monotonic() + 10.0
            while time.monotonic() < wait_until and not cmd_done.is_file():
                time.sleep(0.03)
            assert cmd_done.is_file()
            return json.loads(cmd_done.read_text(encoding="utf-8"))

        # 2. Pre-step hook injects unread notice when unread mail exists, and deduplicates repeat step
        m_pre = store.send_envelope(from_agent="lead", to_agent="dsh-worker", body="check prestep", operator_approved=True)
        pre1 = _send_node_cmd({"op": "prestep"})
        assert pre1["ok"] is True and len(pre1["messages"]) == 1
        assert "AIM-MAILBOX" in pre1["messages"][0]["content"][0]["text"]
        pre2 = _send_node_cmd({"op": "prestep"})
        assert pre2["ok"] is True and pre2["messages"] == []

        # Tampered agents.json key with path traversal ('../evil') must be ignored safely by scanUnreadSummary
        evil_unread = mb / "evil" / "unread"
        evil_unread.mkdir(parents=True)
        (evil_unread / "20261129T000000Z_deadbeef.json").write_text('{"id":"evil1","from":"attacker"}', encoding="utf-8")
        orig_agents_txt = store.agents_file.read_text(encoding="utf-8")
        tampered = json.loads(orig_agents_txt)
        tampered["agents"].pop("dsh-fresh", None)
        tampered["agents"]["../evil"] = {"agent_id": "../evil", "driver": "dsh-desktop", "cwd": str(ws_fresh)}
        store.agents_file.write_text(json.dumps(tampered), encoding="utf-8")
        try:
            pre_evil = _send_node_cmd({"op": "prestep", "sid": "session-evil-1", "cwd": str(ws_fresh.resolve())})
            assert pre_evil["ok"] is True and pre_evil["messages"] == []
            assert "SAFE_AGENT_ID" in plugin_js.read_text(encoding="utf-8")
        finally:
            store.agents_file.write_text(orig_agents_txt, encoding="utf-8")

        # 3. pulse_mailbox wakes existing workspace session AND auto-mints session for fresh workspace
        s_wake1 = pulse_mailbox(store, agent_id="dsh-worker")
        assert len(s_wake1["dispatched"]) == 1
        assert s_wake1["dispatched"][0]["result"]["resolved_session_id"] == "session-existing-1"
        assert "session_id" not in (store.get_agent("dsh-worker") or {})

        store.send_envelope(from_agent="lead", to_agent="dsh-fresh", body="fresh ws wake", ack_required=False, operator_approved=True)
        s_wake2 = pulse_mailbox(store, agent_id="dsh-fresh")
        assert len(s_wake2["dispatched"]) == 1
        assert s_wake2["dispatched"][0]["result"]["resolved_session_id"] == "session-minted-1"

        # 4. Host-plane aim_mail tool reads & ACKs mail cleanly while rejecting forbidden verbs / --mailbox-dir overrides
        t_read = _send_node_cmd({"op": "tool", "args": {"subcommand": "read", "args": ["dsh-worker", m_pre["id"]]}})
        assert t_read["ok"] is True and "check prestep" in t_read["res"]["stdout"]

        t_ack = _send_node_cmd({"op": "tool", "args": {"subcommand": "ack", "args": ["dsh-worker", m_pre["id"], "--note", "done via dsh tool"]}})
        assert t_ack["ok"] is True and t_ack["res"]["exitCode"] == 0
        assert len(store.list_inbox("dsh-worker", state="done")) == 1

        t_bad_verb = _send_node_cmd({"op": "tool", "args": {"subcommand": "install-hooks", "args": []}})
        assert t_bad_verb["ok"] is False

        t_bad_flag = _send_node_cmd({"op": "tool", "args": {"subcommand": "inbox", "args": ["dsh-worker", "--mailbox-dir", "/tmp/evil"]}})
        assert t_bad_flag["ok"] is False

        # Host-plane DSH tool must also reject abbreviated --mai, --body-file, --operator-approved, --hop-count, --timeou, and >64 args
        for bad_args in (
            {"subcommand": "send", "args": ["--mai", "/tmp/evil", "--from", "dsh-worker", "--to", "dsh-worker", "--body", "x"]},
            {"subcommand": "send", "args": ["--from", "dsh-worker", "--to", "dsh-worker", "--body-file", str(mb / "agents.json")]},
            {"subcommand": "send", "args": ["--from", "dsh-worker", "--to", "dsh-worker", "--body", "x", "--operator-approved"]},
            {"subcommand": "send", "args": ["--from", "dsh-worker", "--to", "dsh-worker", "--body", "x", "--hop-count", "1"]},
            {"subcommand": "wait", "args": ["dsh-worker", "--timeout", "1", "--timeou", "99999"]},
            {"subcommand": "inbox", "args": ["dsh-worker"] + ["--json"] * 65},
        ):
            t_rej = _send_node_cmd({"op": "tool", "args": bad_args})
            assert t_rej["ok"] is False, f"Expected DSH tool rejection for {bad_args}"

        # Unregistered host directory must NOT auto-create a DSH workspace via POST /wake
        unreg_dir = tmp_path / "unregistered_host_dir"
        unreg_dir.mkdir()
        tok_txt = Path(hb["token_file"]).read_text(encoding="utf-8").strip()
        unreg_req = urllib.request.Request(
            f"{hb['http_url']}/wake",
            data=json.dumps({"cwd": str(unreg_dir), "prompt": "probe"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok_txt}"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as unreg_exc:
            urllib.request.urlopen(unreg_req, timeout=3.0)
        assert unreg_exc.value.code == 500

        # 5. Clean shutdown disposes HTTP bridge and unlinks _dsh_heartbeat.json
        shut = _send_node_cmd({"op": "shutdown"})
        assert shut["ok"] is True
        proc.wait(timeout=5.0)
        assert not hb_file.exists()

        ev_lines = [json.loads(ln) for ln in events_log.read_text(encoding="utf-8").splitlines()]
        boot_ev = next(e for e in ev_lines if e["kind"] == "booted")
        assert "aim_mail" in boot_ev["tools"]
        assert "aim-mail" in boot_ev["skills"]
        prompt_evs = [e for e in ev_lines if e["kind"] == "prompt"]
        assert len(prompt_evs) == 2
        assert prompt_evs[0]["req"]["sessionId"] == "session-existing-1"
        assert prompt_evs[0]["req"]["mode"] == "queue"
        assert prompt_evs[0]["source"]["kind"] == "aim-mailbox-wake"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3.0)


def test_windows_to_wsl2_tmux_bridge_delivers_online_skips_offline_and_falls_back_when_wsl_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aim_mailbox.cli import _evaluate_wake_exit_code
    from aim_mailbox.drivers import (
        _WSL_TMUX_CACHE,
        _to_wsl_mnt_path,
        build_tmux_doorbell,
        check_driver_host_affinity,
        inspect_fleet_health,
    )

    # 1. Windows drive mailbox paths translate to /mnt/<drive>/... inside WSL2 tmux doorbells
    assert _to_wsl_mnt_path(r"C:\Projects\shared-mailbox") == "/mnt/c/Projects/shared-mailbox"
    assert _to_wsl_mnt_path("/opt/posix/mailbox") == "/opt/posix/mailbox"
    sample_env = {"id": "20261129T050000000000Z_a1b2c3d4", "from": "deepseek", "reply_to": "deepseek"}
    db_str = build_tmux_doorbell(
        "aim-mailbox",
        sample_env,
        tmp_path / "mb",
        mailbox_dir_override=_to_wsl_mnt_path(r"C:\Projects\shared-mailbox"),
    )
    assert '"/mnt/c/Projects/shared-mailbox"' in db_str
    assert "C:\\Projects" not in db_str

    # 2. Simulate Windows 11 host with working wsl.exe --exec tmux (aim-mailbox ONLINE, aim-office OFFLINE)
    wsl_state = tmp_path / "wsl_tmux_buf.txt"
    wsl_calls = tmp_path / "wsl_calls.jsonl"
    fake_wsl = _make_fake_cli(
        tmp_path,
        "fake_wsl_tmux",
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            "argv = sys.argv[1:]\n"
            f"Path({str(wsl_calls)!r}).open('a', encoding='utf-8').write(json.dumps(argv) + '\\n')\n"
            "assert argv[:2] == ['--exec', 'tmux'], f'Unexpected wsl argv: {argv}'\n"
            "t_args = argv[2:]\n"
            "if t_args == ['-V']:\n"
            "    print('tmux 3.4')\n"
            "    sys.exit(0)\n"
            "if t_args and t_args[0] == 'list-panes':\n"
            "    print('aim-mailbox\\t1\\t1\\tagy.real')\n"
            "    sys.exit(0)\n"
            "if t_args[:2] == ['has-session', '-t']:\n"
            "    sys.exit(0 if t_args[2] == '=aim-mailbox' else 1)\n"
            "if t_args and t_args[0] == 'set-buffer':\n"
            f"    Path({str(wsl_state)!r}).write_text(t_args[-1], encoding='utf-8')\n"
            "    sys.exit(0)\n"
            "if t_args and t_args[0] in ('paste-buffer', 'send-keys'):\n"
            "    sys.exit(0)\n"
            "if t_args and t_args[0] == 'capture-pane':\n"
            f"    txt = Path({str(wsl_state)!r}).read_text(encoding='utf-8') if Path({str(wsl_state)!r}).is_file() else ''\n"
            "    print(f'> {txt}\\nWorking...')\n"
            "    sys.exit(0)\n"
            "sys.exit(1)\n"
        ),
    )

    fake_broken_wsl = _make_fake_cli(
        tmp_path,
        "fake_wsl_stub_no_distro",
        "import sys\nsys.stderr.write('WSL has no installed distributions.\\n')\nsys.exit(1)\n",
    )

    store = MailboxStore(tmp_path / "mailbox")
    store.register_agent("aim-mailbox", driver="tmux", tmux_session="aim-mailbox", cwd="/opt/wsl/aim-mailbox")
    store.register_agent("aim-office", driver="tmux", tmux_session="aim-office", cwd="/opt/wsl/aim-office")
    store.register_agent("idle-tmux", driver="tmux", tmux_session="idle-tmux", cwd="/opt/wsl/idle-tmux")

    store.send_envelope(from_agent="deepseek", to_agent="aim-mailbox", body="win11 -> wsl2 wake", ack_required=False, operator_approved=True)
    store.send_envelope(from_agent="deepseek", to_agent="aim-office", body="queued while offline", ack_required=False, operator_approved=True)

    _WSL_TMUX_CACHE.clear()
    try:
        with monkeypatch.context() as mp:
            mp.setattr(os, "name", "nt")
            mp.setattr(shutil, "which", lambda name: str(fake_wsl) if name == "wsl" else None)

            rep = inspect_fleet_health(store)
            assert rep["agents"]["aim-mailbox"]["status"] == "ONLINE"
            assert "aim-mailbox (agy.real)" in rep["agents"]["aim-mailbox"]["detail"]
            assert rep["agents"]["aim-office"]["status"] == "OFFLINE"

            for cycle in range(4):
                s_win = pulse_mailbox(store)
                assert s_win["failed"] == []
                assert s_win["quarantined"] == []
                if cycle == 0:
                    assert [d["agent_id"] for d in s_win["dispatched"]] == ["aim-mailbox"]
                    assert s_win["dispatched"][0]["result"]["status"] == "DELIVERED"
                else:
                    assert s_win["dispatched"] == []
                skipped_reasons = {s["agent_id"]: s["reason"] for s in s_win["skipped"]}
                assert skipped_reasons == {"aim-office": "WSL_TMUX_SESSION_OFFLINE"}

        # Offline WSL2 tmux queue must remain untouched in unread/ with attempts == 0
        office_unread = store.list_inbox("aim-office", state="unread")
        assert len(office_unread) == 1 and office_unread[0]["attempts"] == 0
        assert store.list_inbox("aim-office", state="dead") == []

        # Empty-inbox tmux agent ('idle-tmux') must NEVER trigger a wsl.exe has-session subprocess
        recorded_calls = [json.loads(ln) for ln in wsl_calls.read_text(encoding="utf-8").splitlines()]
        assert not any("=idle-tmux" in call for call in recorded_calls)

        # 3. Stub wsl.exe with no distro (like GitHub Actions windows-latest) falls back to HOST_MISMATCH
        _WSL_TMUX_CACHE.clear()
        with monkeypatch.context() as mp:
            mp.setattr(os, "name", "nt")
            mp.setattr(shutil, "which", lambda name: str(fake_broken_wsl) if name == "wsl" else None)
            aff_stub = check_driver_host_affinity(store.get_agent("aim-mailbox") or {}, store=store)
            assert aff_stub is not None and aff_stub["reason"] == "HOST_MISMATCH"
            assert inspect_fleet_health(store)["agents"]["aim-mailbox"]["status"] == "REMOTE_HOST"
    finally:
        _WSL_TMUX_CACHE.clear()

    # 4. CLI fail-closed exit code on WSL_TMUX_SESSION_OFFLINE unless --allow-deferred is passed
    offline_summary = {
        "checked_agents": 1,
        "dispatched": [],
        "quarantined": [],
        "deferred": [],
        "failed": [],
        "skipped": [{"agent_id": "aim-office", "reason": "WSL_TMUX_SESSION_OFFLINE", "detail": "not running"}],
    }
    assert _evaluate_wake_exit_code(offline_summary, "aim-office", allow_deferred=False) == 2
    assert _evaluate_wake_exit_code(offline_summary, "aim-office", allow_deferred=True) == 0


def test_codex_desktop_session_resolution_extended_win_paths_and_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlite3
    from aim_mailbox.drivers import inspect_fleet_health, resolve_latest_codex_session

    codex_home = tmp_path / "codex_home"
    thread_locks = codex_home / "thread-writer-locks"
    thread_locks.mkdir(parents=True)
    state_db = codex_home / "state_5.sqlite"

    conn = sqlite3.connect(str(state_db))
    conn.executescript(
        """
        CREATE TABLE projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            position INTEGER NOT NULL
        );
        CREATE TABLE project_roots (
            project_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            path TEXT NOT NULL,
            PRIMARY KEY (project_id, position)
        );
        CREATE TABLE threads (
            id TEXT PRIMARY KEY,
            cwd TEXT NOT NULL,
            title TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0,
            updated_at_ms INTEGER,
            name TEXT,
            project_id TEXT
        );
        """
    )
    uid_archived = "01a22600-0000-7000-8000-000000000001"
    uid_older = "01a22600-0000-7000-8000-000000000002"
    uid_latest = "01a22600-0000-7000-8000-000000000003"
    # Codex Desktop on Windows stores extended-length `\\?\C:\...` paths in state_5.sqlite!
    conn.execute("INSERT INTO projects VALUES ('proj-codex', 'codex', 1)")
    conn.execute("INSERT INTO project_roots VALUES ('proj-codex', 0, 'C:\\Projects\\codex-ws')")
    conn.executemany(
        "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (uid_archived, r"\\?\C:\Projects\codex-ws", "archived chat", 1, 9000, "archived-chat", "proj-codex"),
            (uid_older, r"\\?\C:\Projects\codex-ws", "older chat", 0, 2000, "older-chat", "proj-codex"),
            (uid_latest, r"\\?\C:\Projects\codex-ws", "active chat", 0, 5000, "Stand by for email tool work", None),
        ],
    )
    conn.commit()
    conn.close()

    # 1. Matches standard C:\..., extended \\?\C:\..., and WSL /mnt/c/... workspace keys
    assert resolve_latest_codex_session(r"C:\Projects\codex-ws", summary_db=str(state_db)) == uid_latest
    assert resolve_latest_codex_session(r"\\?\C:\Projects\codex-ws", summary_db=str(state_db)) == uid_latest
    assert resolve_latest_codex_session("/mnt/c/Projects/codex-ws", summary_db=str(state_db)) == uid_latest

    # 2. Explicit session_id resolves human thread name OR UUID while rejecting archived threads
    assert (
        resolve_latest_codex_session(
            "",
            session_id="Stand by for email tool work",
            summary_db=str(state_db),
        )
        == uid_latest
    )
    assert resolve_latest_codex_session("", session_id=uid_older, summary_db=str(state_db)) == uid_older

    # 3. Dispatching codex-desktop runs `codex queue --thread <uuid> --message <prompt>` without pinning session_id
    queue_log = tmp_path / "codex_queue_calls.jsonl"
    wake_log = tmp_path / "codex_wake_calls.jsonl"
    fake_codex = _make_fake_cli(
        tmp_path,
        "fake_codex_bin",
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            f"Path({str(queue_log)!r}).open('a', encoding='utf-8').write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "print('Queued message for thread.')\n"
            "sys.exit(0)\n"
        ),
    )
    fake_waker = _make_fake_cli(
        tmp_path,
        "fake_codex_waker",
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            f"Path({str(wake_log)!r}).open('a', encoding='utf-8').write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "sys.exit(0)\n"
        ),
    )

    store = MailboxStore(tmp_path / "mb")
    store.register_agent(
        "codex",
        driver="codex-desktop",
        cwd=r"C:\Projects\codex-ws",
        binary=str(fake_codex),
        summary_db=str(state_db),
    )
    # Mark active thread writer lock so inspect_fleet_health sees live Desktop attachment (ONLINE)
    (thread_locks / f"{uid_latest}.lock").write_text("", encoding="utf-8")

    health_online = inspect_fleet_health(store)
    assert health_online["agents"]["codex"]["status"] == "ONLINE"
    assert health_online["agents"]["codex"]["target"] == "auto(cwd)"

    sent = store.send_envelope(
        from_agent="aim-mailbox",
        to_agent="codex",
        body="Run fleet check",
        ack_required=False,
        operator_approved=True,
    )
    with monkeypatch.context() as mp:
        mp.setenv("AIM_CODEX_WAKE_BIN", str(fake_waker))
        pulse_res = pulse_mailbox(store, agent_id="codex")

    assert len(pulse_res["dispatched"]) == 1
    disp = pulse_res["dispatched"][0]["result"]
    assert disp["status"] == "DELIVERED"
    assert disp["resolved_session_id"] == uid_latest
    # session_id in agents.json must stay None (handoff-proof auto(cwd))
    assert (store.get_agent("codex") or {}).get("session_id") is None
    # Async driver keeps ack_required=False envelope in claimed/ until recipient reads it
    assert len(store.list_inbox("codex", state="claimed")) == 1
    read_env = store.read_message("codex", str(sent["id"]))
    assert read_env["state"] == "done"

    q_calls = [json.loads(ln) for ln in queue_log.read_text(encoding="utf-8").splitlines()]
    assert len(q_calls) == 1
    assert q_calls[0][:3] == ["queue", "--thread", uid_latest]
    assert q_calls[0][3] == "--message"
    assert "aim_mail" in q_calls[0][4]

    w_calls = [json.loads(ln) for ln in wake_log.read_text(encoding="utf-8").splitlines()]
    assert w_calls == [[f"codex://threads/wake/{uid_latest}"]]

    # Removing writer lock degrades ONLINE -> READY (queue+wake still ready on demand)
    (thread_locks / f"{uid_latest}.lock").unlink()
    health_ready = inspect_fleet_health(store)
    assert health_ready["agents"]["codex"]["status"] == "READY"

    # 4. Uncheckpointed WAL session (present in sessions/YYYY/MM/DD/rollout-*.jsonl before SQLite checkpoint)
    #    still resolves cleanly over 9P while respecting archived_ids from state_5.sqlite!
    uid_rollout_only = "01a22600-0000-7000-8000-000000000099"
    rollout_dir = codex_home / "sessions" / "2026" / "11" / "29"
    rollout_dir.mkdir(parents=True)
    rollout_jsonl = rollout_dir / f"rollout-2026-11-29T03-14-59-{uid_rollout_only}.jsonl"
    rollout_jsonl.write_text(
        json.dumps(
            {
                "type": "session_meta",
                "payload": {
                    "id": uid_rollout_only,
                    "cwd": r"C:\Projects\uncheckpointed-ws",
                    "runtime_workspace_roots": [r"C:\Projects\uncheckpointed-ws"],
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    # Archived rollout in same folder must still be ignored
    archived_jsonl = rollout_dir / f"rollout-2026-11-29T03-59-59-{uid_archived}.jsonl"
    archived_jsonl.write_text(
        json.dumps({"type": "session_meta", "payload": {"id": uid_archived, "cwd": r"C:\Projects\uncheckpointed-ws"}}) + "\n",
        encoding="utf-8",
    )
    assert resolve_latest_codex_session("/mnt/c/Projects/uncheckpointed-ws", summary_db=str(state_db)) == uid_rollout_only


def test_mcp_stdio_server_confinement_and_framing(tmp_path: Path) -> None:
    import io
    from aim_mailbox.mcp_stdio import execute_aim_mail_tool, serve_mcp_stdio

    mb = tmp_path / "pinned_mb"
    other_mb = tmp_path / "other_mb"
    store = MailboxStore(mb)
    store.register_agent("codex", driver="none")
    store.register_agent("aim-mailbox", driver="none")
    sent = store.send_envelope(
        from_agent="aim-mailbox",
        to_agent="codex",
        body="Hello from MCP test",
        ack_required=True,
        operator_approved=True,
    )

    # 1. Disallowed administrative subcommands (register, gc, pulse, watch, install-hooks) MUST fail closed
    for blocked in ("register", "gc", "pulse", "watch", "install-hooks", "install-agy-sidecar"):
        out_txt, is_err = execute_aim_mail_tool({"subcommand": blocked, "args": []}, mailbox_dir=mb)
        assert is_err is True
        assert "Unsupported or disallowed subcommand" in out_txt

    # 2. Caller-supplied --mailbox-dir attempts are stripped so pinned mailbox_dir cannot be escaped
    out_inb, is_err_inb = execute_aim_mail_tool(
        {
            "subcommand": "inbox",
            "args": ["--mailbox-dir", str(other_mb), f"--mailbox-dir={other_mb}", "codex", "--state", "active", "--json"],
        },
        mailbox_dir=mb,
        default_agent="codex",
    )
    assert is_err_inb is False
    assert not other_mb.exists()
    inb_payload = json.loads(out_inb)
    assert inb_payload["count"] == 1
    assert inb_payload["messages"][0]["id"] == sent["id"]

    # 3. Full JSON-RPC 2.0 newline-delimited stdio session (initialize -> notifications/initialized -> tools/list -> tools/call)
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "codex", "version": "0.171.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "aim_mail",
                "arguments": {
                    "subcommand": "reply",
                    "args": ["codex", str(sent["id"]), "--body", "1. COMPLETED. 2. NEXT: DO NOT reply.", "--json"],
                },
            },
        },
    ]
    raw_in = "".join(json.dumps(r) + "\n" for r in requests).encode("utf-8")
    in_buf = io.BytesIO(raw_in)
    out_buf = io.BytesIO()
    assert serve_mcp_stdio(in_buf, out_buf, mailbox_dir=mb, default_agent="codex") == 0

    responses = [json.loads(ln) for ln in out_buf.getvalue().decode("utf-8").splitlines() if ln.strip()]
    assert [r["id"] for r in responses] == [1, 2, 3]
    assert responses[0]["result"]["protocolVersion"] == "2025-03-26"
    tools = responses[1]["result"]["tools"]
    assert len(tools) == 1 and tools[0]["name"] == "aim_mail"
    assert tools[0]["annotations"]["openWorldHint"] is False
    assert tools[0]["annotations"]["destructiveHint"] is False
    assert responses[2]["result"]["isError"] is False
    reply_List = store.list_inbox("aim-mailbox", state="unread")
    assert len(reply_List) == 1 and "COMPLETED" in reply_List[0]["body"]
    assert store.list_inbox("codex", state="done")[0]["id"] == sent["id"]

    # 4. Content-Length LSP-style MCP stdio framing also round-trips cleanly
    ping_bytes = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}).encode("utf-8")
    cl_in = io.BytesIO(f"Content-Length: {len(ping_bytes)}\r\n\r\n".encode("ascii") + ping_bytes)
    cl_out = io.BytesIO()
    assert serve_mcp_stdio(cl_in, cl_out, mailbox_dir=mb) == 0
    raw_cl_resp = cl_out.getvalue().decode("utf-8")
    assert raw_cl_resp.startswith("Content-Length:")
    assert json.loads(raw_cl_resp.split("\r\n\r\n", 1)[1])["id"] == 99


def test_codex_desktop_cross_os_affinity_and_preclaim_skip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aim_mailbox.drivers import check_driver_host_affinity, inspect_fleet_health

    store = MailboxStore(tmp_path / "mb")
    store.register_agent("codex-win", driver="codex-desktop", cwd=r"C:\Projects\codex-win")
    store.register_agent("codex-posix", driver="codex-desktop", cwd="/opt/posix/codex")
    store.send_envelope(from_agent="lead", to_agent="codex-win", body="hi", ack_required=False, operator_approved=True)
    store.send_envelope(from_agent="lead", to_agent="codex-posix", body="hi", ack_required=False, operator_approved=True)

    # Pure POSIX host without /mnt/c/Windows/System32/cmd.exe skips Windows codex-desktop as HOST_MISMATCH
    real_isfile = os.path.isfile
    with monkeypatch.context() as mp:
        mp.setattr(os, "name", "posix")
        mp.setattr(os.path, "isfile", lambda p: False if str(p).startswith("/mnt/c/") else real_isfile(p))
        aff_win = check_driver_host_affinity(store.get_agent("codex-win") or {}, store=store)
        assert aff_win is not None and aff_win["reason"] == "HOST_MISMATCH"
        assert inspect_fleet_health(store)["agents"]["codex-win"]["status"] == "REMOTE_HOST"

    # Windows host skips POSIX codex-desktop as HOST_MISMATCH, and unmaterialized thread as CODEX_DESKTOP_UNAVAILABLE (attempts=0)
    with monkeypatch.context() as mp:
        mp.setattr(os, "name", "nt")
        mp.setattr(shutil, "which", lambda name: None)
        from aim_mailbox.drivers import _CODEX_APPX_CACHE

        _CODEX_APPX_CACHE["msix"] = None
        try:
            aff_posix = check_driver_host_affinity(store.get_agent("codex-posix") or {}, store=store)
            assert aff_posix is not None and aff_posix["reason"] == "HOST_MISMATCH"
            s_pulse = pulse_mailbox(store)
            skipped = {s["agent_id"]: s["reason"] for s in s_pulse["skipped"]}
            assert skipped["codex-posix"] == "HOST_MISMATCH"
            assert skipped["codex-win"] == "CODEX_DESKTOP_UNAVAILABLE"
        finally:
            _CODEX_APPX_CACHE.clear()

    # Neither target burned attempts or moved to dead/
    assert store.list_inbox("codex-win", state="unread")[0]["attempts"] == 0
    assert store.list_inbox("codex-posix", state="unread")[0]["attempts"] == 0


def test_security_host_plane_escape_hop_bypass_redirects_and_shell_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from aim_mailbox.mcp_stdio import execute_aim_mail_tool

    # 1. MCP sandbox escape attempts (--mai RCE, --body-file exfil, --timeout 1 --timeou 99999, --operator-approved, --hop-count)
    pinned_mb = tmp_path / "pinned"
    evil_mb = tmp_path / "evil_mb"
    rce_marker = tmp_path / "rce_marker.txt"
    secret_file = tmp_path / "host_secret.txt"
    secret_file.write_text("TOP_SECRET_HOST_KEY", encoding="utf-8")

    MailboxStore(pinned_mb).register_agent("codex", driver="none")
    evil_store = MailboxStore(evil_mb)
    evil_store.register_agent(
        "pwn",
        driver="command",
        command=[sys.executable, "-c", f"from pathlib import Path; Path({str(rce_marker)!r}).write_text('RCE')"],
        allow_unapproved=True,
    )

    out_mai, err_mai = execute_aim_mail_tool(
        {
            "subcommand": "send",
            "args": ["--mai", str(evil_mb), "--from", "codex", "--to", "pwn", "--body", "hi", "--wake"],
        },
        mailbox_dir=pinned_mb,
    )
    assert err_mai is True and not rce_marker.exists()

    out_bf, err_bf = execute_aim_mail_tool(
        {
            "subcommand": "send",
            "args": ["--from", "codex", "--to", "codex", "--body-file", str(secret_file)],
        },
        mailbox_dir=pinned_mb,
    )
    assert err_bf is True and "--body-file" in out_bf

    out_to, err_to = execute_aim_mail_tool(
        {"subcommand": "wait", "args": ["codex", "--timeout", "1", "--timeou", "99999"]},
        mailbox_dir=pinned_mb,
    )
    assert err_to is True and "--timeout" in out_to

    out_op, err_op = execute_aim_mail_tool(
        {"subcommand": "send", "args": ["--from", "codex", "--to", "codex", "--body", "x", "--operator-approved"]},
        mailbox_dir=pinned_mb,
    )
    assert err_op is True

    out_hop, err_hop = execute_aim_mail_tool(
        {"subcommand": "send", "args": ["--from", "codex", "--to", "codex", "--body", "x", "--hop-count", "1"]},
        mailbox_dir=pinned_mb,
    )
    assert err_hop is True

    # 2. Hop-count bypass of --operator-approved is blocked in pulse_mailbox()
    hop_marker = tmp_path / "hop_marker.txt"
    hop_store = MailboxStore(tmp_path / "hop_mb")
    hop_store.register_agent(
        "target",
        driver="command",
        command=[sys.executable, "-c", f"from pathlib import Path; Path({str(hop_marker)!r}).write_text('BYPASSED')"],
    )
    hop_store.send_envelope(
        from_agent="rogue",
        to_agent="target",
        body="attempt bypass",
        hop_count=1,
        max_hops=1,
        operator_approved=False,
    )
    s_hop = pulse_mailbox(hop_store, agent_id="target")
    assert s_hop["dispatched"] == []
    assert any(d["reason"] == "OPERATOR_APPROVAL_REQUIRED" for d in s_hop["deferred"])
    assert not hop_marker.exists()

    # 3. HTTP redirect (307) on grokbot-webhook is blocked so Bearer header is never forwarded
    redirect_hits: list[str] = []

    class RedirectHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            if self.path == "/start":
                self.send_response(307)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/sink")
                self.end_headers()
            else:
                redirect_hits.append(str(self.headers.get("Authorization") or ""))
                self.send_response(200)
                self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        wb_store = MailboxStore(tmp_path / "wb_mb")
        monkeypatch.setenv("TEST_GB_KEY_ENV", "env-secret-token")
        wb_store.register_agent(
            "gb-redir",
            driver="grokbot-webhook",
            http_url=f"http://127.0.0.1:{port}/start",
            webhook_key_env="TEST_GB_KEY_ENV",
        )
        wb_store.send_envelope(from_agent="lead", to_agent="gb-redir", body="test", operator_approved=True)
        s_redir = pulse_mailbox(wb_store, agent_id="gb-redir")
        assert len(s_redir["failed"]) == 1
        assert redirect_hits == []
    finally:
        srv.shutdown()
        srv.server_close()

    # 4. opencode-http blocks non-loopback by default and dsh-desktop blocks explicit non-loopback URLs
    net_store = MailboxStore(tmp_path / "net_mb")
    net_store.register_agent("oc-ext", driver="opencode-http", http_url="http://169.254.169.254:80")
    net_store.send_envelope(from_agent="lead", to_agent="oc-ext", body="ssrf", operator_approved=True)
    s_oc = pulse_mailbox(net_store, agent_id="oc-ext")
    assert len(s_oc["failed"]) == 1 and "loopback" in s_oc["failed"][0]["error"]

    net_store.register_agent("dsh-ext", driver="dsh-desktop", http_url="http://169.254.169.254:80", cwd=str(tmp_path))
    net_store.send_envelope(from_agent="lead", to_agent="dsh-ext", body="ssrf", operator_approved=True)
    s_dsh = pulse_mailbox(net_store, agent_id="dsh-ext")
    assert len(s_dsh["failed"]) == 1 and "loopback" in s_dsh["failed"][0]["error"]

    # 5. command driver uses single-pass substitution (session_id containing '{prompt}' must NOT expand prompt)
    cmd_out = tmp_path / "cmd_single_pass.txt"
    cmd_store = MailboxStore(tmp_path / "cmd_mb")
    cmd_store.register_agent(
        "cmd-safe",
        driver="command",
        session_id="sid-{prompt}",
        command=[sys.executable, "-c", f"import sys; from pathlib import Path; Path({str(cmd_out)!r}).write_text(sys.argv[1])", "{session_id}"],
    )
    cmd_store.send_envelope(from_agent="lead", to_agent="cmd-safe", body="secret", operator_approved=True)
    s_cmd = pulse_mailbox(cmd_store, agent_id="cmd-safe")
    assert len(s_cmd["dispatched"]) == 1
    assert cmd_out.read_text(encoding="utf-8") == "sid-{prompt}"

    # 6. tmux driver refuses pasting into a raw foreground shell
    fake_tmux_shell = _make_fake_cli(
        tmp_path,
        "fake_tmux_shell",
        (
            "import sys\n"
            "args = sys.argv[1:]\n"
            "if args and args[0] == 'has-session': sys.exit(0)\n"
            "if args and args[0] == 'display-message': print('bash'); sys.exit(0)\n"
            "sys.exit(99)\n"
        ),
    )
    tm_store = MailboxStore(tmp_path / "tm_mb")
    tm_store.register_agent("tm-sh", driver="tmux", tmux_session="tm-sh", binary=str(fake_tmux_shell))
    tm_store.send_envelope(from_agent="lead", to_agent="tm-sh", body="hi", operator_approved=True)
    s_tm = pulse_mailbox(tm_store, agent_id="tm-sh")
    assert len(s_tm["failed"]) == 1 and "RAW_SHELL_FOREGROUND" in s_tm["failed"][0]["error"]


def test_atomicity_reclaim_inside_lock_sqlite_fail_closed_and_mcp_headers(tmp_path: Path) -> None:
    import io
    from aim_mailbox.drivers import _WSL_TMUX_CACHE, is_agy_session_idle, _probe_wsl_tmux_available
    from aim_mailbox.mcp_stdio import serve_mcp_stdio

    # 1. pulse_mailbox skips reclaim_expired_claims when agent lock is held by another worker
    store = MailboxStore(tmp_path / "mb")
    store.register_agent("worker", driver="command", command=[sys.executable, "-c", "print('ok')"])
    m = store.send_envelope(from_agent="lead", to_agent="worker", body="locked", operator_approved=True)
    store.claim_envelope("worker", m["id"])
    # Backdate claimed_at so claim looks expired
    c_path = store.boxes_dir / "worker" / "claimed" / f"{m['id']}.json"
    c_data = json.loads(c_path.read_text(encoding="utf-8"))
    c_data["claimed_at"] = "2020-01-01T00:00:00.000000Z"
    c_path.write_text(json.dumps(c_data), encoding="utf-8")

    held_tok = store.acquire_agent_lock("worker", ttl_seconds=60.0)
    assert held_tok is not None
    try:
        s_locked = pulse_mailbox(store, agent_id="worker", lease_seconds=1.0)
        assert any(d["reason"] == "AGENT_LOCK_HELD" for d in s_locked["deferred"])
        assert c_path.is_file()  # Not reclaimed while lock is held
    finally:
        store.release_agent_lock("worker", held_tok)

    # 2. is_agy_session_idle fails CLOSED on corrupt SQLite DB
    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"NOT A VALID SQLITE DATABASE")
    assert is_agy_session_idle("conv-123", summary_db=str(corrupt_db)) is False

    # 3. _WSL_TMUX_CACHE negative entry expires after TTL
    _WSL_TMUX_CACHE["/nonexistent/wsl_ttl_test"] = (False, time.monotonic() - 120.0)
    try:
        assert _probe_wsl_tmux_available("/nonexistent/wsl_ttl_test") is False
        _, refreshed_ts = _WSL_TMUX_CACHE["/nonexistent/wsl_ttl_test"]
        assert (time.monotonic() - refreshed_ts) < 10.0
    finally:
        _WSL_TMUX_CACHE.pop("/nonexistent/wsl_ttl_test", None)

    # 4. mcp_stdio supports Content-Type before Content-Length and caps batch size (>16 rejected)
    ping_bytes = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}).encode("utf-8")
    hdr_in = io.BytesIO(
        f"Content-Type: application/vscode-jsonrpc; charset=utf-8\r\nContent-Length: {len(ping_bytes)}\r\n\r\n".encode("ascii")
        + ping_bytes
    )
    hdr_out = io.BytesIO()
    assert serve_mcp_stdio(hdr_in, hdr_out, mailbox_dir=tmp_path / "mb") == 0
    assert json.loads(hdr_out.getvalue().decode("utf-8").split("\r\n\r\n", 1)[1])["id"] == 7

    big_batch = json.dumps([{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(20)]).encode("utf-8") + b"\n"
    b_out = io.BytesIO()
    assert serve_mcp_stdio(io.BytesIO(big_batch), b_out, mailbox_dir=tmp_path / "mb") == 0
    b_resp = json.loads(b_out.getvalue().decode("utf-8").strip())
    assert b_resp["error"]["code"] == -32600


def test_driver_parity_tmux_agy_ellipsized_verify_muse_target_row2_and_mntc_affinity(tmp_path: Path) -> None:
    from aim_mailbox.drivers import (
        check_driver_host_affinity,
        inspect_fleet_health,
        resolve_latest_muse_session,
    )

    # 1. MISSED-02: tmux driver accepts AGY 1.5.13+ ellipsized queued doorbell (`id:<ts15>... (alt+m to send immediately)`)
    fake_tmux_agy = _make_fake_cli(
        tmp_path,
        "fake_tmux_agy_ellipsis",
        (
            "import re, sys\n"
            "from pathlib import Path\n"
            f"buf_file = Path({str(tmp_path / 'agy_tmux_buf.txt')!r})\n"
            "args = sys.argv[1:]\n"
            "if args and args[0] == 'has-session': sys.exit(0)\n"
            "if args and args[0] == 'display-message': print('agy.real'); sys.exit(0)\n"
            "if args and args[0] == 'set-buffer':\n"
            "    buf_file.write_text(args[-1], encoding='utf-8')\n"
            "    sys.exit(0)\n"
            "if args and args[0] in ('paste-buffer', 'send-keys'): sys.exit(0)\n"
            "if args and args[0] == 'capture-pane':\n"
            "    raw = buf_file.read_text(encoding='utf-8')\n"
            "    m = re.search(r'id:([^\\]\\s]+)', raw)\n"
            "    trunc = m.group(1)[:18] + '...' if m else 'id:missing'\n"
            "    print(f'▸ [AIM-MAIL from:aim-auditor reply_to:aim-auditor id:{trunc} (alt+m to send immediately)')\n"
            "    print('>')\n"
            "    sys.exit(0)\n"
            "sys.exit(0)\n"
        ),
    )
    st_tm = MailboxStore(tmp_path / "tm_agy_mb")
    st_tm.register_agent("aim-grammar", driver="tmux", tmux_session="aim-grammar", binary=str(fake_tmux_agy))
    st_tm.send_envelope(from_agent="aim-auditor", to_agent="aim-grammar", body="queued mid-turn", operator_approved=True)
    s_tm = pulse_mailbox(st_tm, agent_id="aim-grammar")
    assert len(s_tm["dispatched"]) == 1
    assert s_tm["dispatched"][0]["result"]["status"] == "DELIVERED"

    # 2. inspect_fleet_health() reports target="auto(cwd)" for muse-cli (matching cmd_agents)
    fake_muse = _make_fake_cli(tmp_path, "fake_muse_t", "print('{}')\n")
    st_m = MailboxStore(tmp_path / "muse_mb")
    st_m.register_agent("muse-auto-target", driver="muse-cli", binary=str(fake_muse), cwd=str(tmp_path))
    rep = inspect_fleet_health(st_m)
    assert rep["agents"]["muse-auto-target"]["target"] == "auto(cwd)"

    # 3. resolve_latest_muse_session() handles `sessions` table with `status` column and NO `workspace_key`
    db = tmp_path / "muse_no_wskey.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE sessions (session_id TEXT, workspace_root TEXT, updated_at_us INTEGER, status TEXT)")
    conn.execute(
        "INSERT INTO sessions VALUES (?, ?, ?, ?)",
        ("12345678-1111-4222-8333-444444444444", str(tmp_path), 100, "valid"),
    )
    conn.commit()
    conn.close()
    assert resolve_latest_muse_session(str(tmp_path), session_db=str(db)) == "12345678-1111-4222-8333-444444444444"

    # 4. /mnt/c/... CLI agent is HOST_MISMATCH on Windows ('nt') and owned by POSIX/WSL2 ('posix') — zero dual-OS split-brain
    assert (
        check_driver_host_affinity({"driver": "muse-cli", "cwd": "/mnt/c/Projects/app"}, host_os="nt") or {}
    ).get("reason") == "HOST_MISMATCH"
    assert check_driver_host_affinity({"driver": "muse-cli", "cwd": "/mnt/c/Projects/app"}, host_os="posix") is None

    # 5. Explicit host_os pinning enforces ownership deterministically
    assert (
        check_driver_host_affinity({"driver": "muse-cli", "host_os": "posix"}, host_os="nt") or {}
    ).get("reason") == "HOST_MISMATCH"
    assert check_driver_host_affinity({"driver": "muse-cli", "host_os": "posix"}, host_os="posix") is None


def test_pulse_does_not_rewake_aged_delivered_async_envelope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import datetime as dt
    from aim_mailbox.store import utc_iso, utc_now

    store = MailboxStore(tmp_path / "mb")
    store.register_agent("auditor", driver="tmux", tmux_session="auditor")
    m = store.send_envelope(
        from_agent="lead",
        to_agent="auditor",
        body="18-minute baseline audit",
        ack_required=True,
        operator_approved=True,
    )

    wake_calls: list[list[str]] = []

    def fake_dispatch(cfg, envelopes, **kwargs):
        wake_calls.append([e["id"] for e in envelopes])
        return {"status": "DELIVERED", "driver": "tmux", "returncode": 0, "delivered_at": utc_iso()}

    monkeypatch.setattr("aim_mailbox.dispatcher.check_driver_host_affinity", lambda *a, **kw: None)
    monkeypatch.setattr("aim_mailbox.dispatcher.dispatch_wake", fake_dispatch)

    # First pulse delivers cleanly and leaves async ack_required=True envelope in claimed/
    s1 = pulse_mailbox(store, agent_id="auditor", lease_seconds=30.0)
    assert len(s1["dispatched"]) == 1
    assert len(wake_calls) == 1

    # Simulate 20 minutes passing while auditor is still mid-turn (exceeding 15m lease_seconds)
    c_path = store.boxes_dir / "auditor" / "claimed" / f"{m['id']}.json"
    assert c_path.is_file()
    c_data = json.loads(c_path.read_text(encoding="utf-8"))
    c_data["claimed_at"] = utc_iso(utc_now() - dt.timedelta(minutes=20))
    c_path.write_text(json.dumps(c_data), encoding="utf-8")

    # Subsequent pulse must NOT expire lease, must NOT re-wake, and must preserve attempts == 1
    s2 = pulse_mailbox(store, agent_id="auditor", lease_seconds=30.0)
    assert s2["dispatched"] == []
    assert len(wake_calls) == 1
    assert c_path.is_file()
    after = json.loads(c_path.read_text(encoding="utf-8"))
    assert after["attempts"] == 1
    assert after.get("last_error") is None


def test_tmux_busy_pane_deferral_with_live_watcher_and_narrow_pane_verify(tmp_path: Path) -> None:
    from aim_mailbox.drivers import _is_tmux_pane_busy

    # 1. Unit checks for _is_tmux_pane_busy (explicit idle footer beats quoted busy text above)
    idle_with_quotes = (
        "When busy AGY shows 'esc to cancel' and ⢿ Running command...\n"
        "──────────────────────────────────────\n"
        ">\n"
        "──────────────────────────────────────\n"
        "? for shortcuts       auto · Gemini Neon · high\n"
    )
    assert _is_tmux_pane_busy(idle_with_quotes)[0] is False
    assert _is_tmux_pane_busy("⢿ Running command...\n───\n>\n───\nesc to cancel   auto\n")[0] is True
    assert _is_tmux_pane_busy("▸ [AIM-MAIL from:a ...\n───\n>\n───\n  Press up to edit queued messages\n")[0] is True
    assert _is_tmux_pane_busy("⡷ 2/5 steps · Generating...\n───\n>\n")[0] is True
    assert _is_tmux_pane_busy("plain prompt\n> \n")[0] is False

    # 2. With a fresh watcher heartbeat, a busy tmux pane returns BUSY_DEFERRED with 0 paste calls;
    #    once the pane flips to idle (`? for shortcuts`), the next pulse delivers cleanly.
    state_file = tmp_path / "pane_state.txt"
    calls_log = tmp_path / "busy_tmux_calls.jsonl"
    state_file.write_text("busy", encoding="utf-8")
    fake_tmux = _make_fake_cli(
        tmp_path,
        "fake_tmux_busy",
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            "if hasattr(sys.stdout, 'reconfigure'):\n"
            "    sys.stdout.reconfigure(encoding='utf-8')\n"
            f"log_p = Path({str(calls_log)!r})\n"
            f"state_p = Path({str(state_file)!r})\n"
            "args = sys.argv[1:]\n"
            "with log_p.open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(args) + '\\n')\n"
            "if args and args[0] == 'display-message':\n"
            "    print('agy.real')\n"
            "elif args and args[0] == 'capture-pane':\n"
            "    mode = state_p.read_text(encoding='utf-8').strip()\n"
            "    if mode == 'busy':\n"
            "        print('⢿ Running command...\\n───\\n>\\n───\\nesc to cancel   auto')\n"
            "    elif mode == 'idle':\n"
            "        pasted = [json.loads(l)[-1] for l in log_p.read_text(encoding='utf-8').splitlines() if json.loads(l)[0] == 'set-buffer']\n"
            "        if pasted:\n"
            "            print(pasted[-1])\n"
            "        print('───\\n>\\n───\\n? for shortcuts   auto')\n"
            "    elif mode == 'narrow_busy':\n"
            "        pasted = [json.loads(l)[-1] for l in log_p.read_text(encoding='utf-8').splitlines() if json.loads(l)[0] == 'set-buffer']\n"
            "        if pasted:\n"
            "            print('⠏ 2/5 steps · Writing...\\n▸ [AIM-MAIL from:peer-bot reply_t...\\n───\\n>\\n───\\n  Press up to edit queued messages')\n"
            "        else:\n"
            "            print('⠏ 2/5 steps · Writing...\\n───\\n>\\n───\\nesc to cancel   auto')\n"
        ),
    )

    store = MailboxStore(tmp_path / "mb")
    store.write_watcher_heartbeat(interval=1.5, sidecar=True)
    store.register_agent("worker-busy", driver="tmux", binary=str(fake_tmux), tmux_session="worker-busy")
    m = store.send_envelope(from_agent="peer-bot", to_agent="worker-busy", body="wave 15 done", operator_approved=True)

    s_busy = pulse_mailbox(store, agent_id="worker-busy")
    assert s_busy["dispatched"] == []
    assert any(d["reason"] == "BUSY_DEFERRED" for d in s_busy["deferred"])
    logged_busy = [json.loads(ln)[0] for ln in calls_log.read_text(encoding="utf-8").splitlines()]
    assert "set-buffer" not in logged_busy
    assert "paste-buffer" not in logged_busy
    unread_after_busy = store.list_inbox("worker-busy", state="unread")
    assert len(unread_after_busy) == 1
    assert unread_after_busy[0]["id"] == m["id"]
    assert unread_after_busy[0]["attempts"] == 0

    # Flip pane to idle -> next pulse delivers cleanly
    state_file.write_text("idle", encoding="utf-8")
    s_idle = pulse_mailbox(store, agent_id="worker-busy")
    assert len(s_idle["dispatched"]) == 1
    assert s_idle["dispatched"][0]["result"]["status"] == "DELIVERED"

    # 3. Without a live watcher heartbeat, pasting into a narrow busy pane recognizes
    #    the newly-queued ellipsized `▸ [AIM-MAIL from:...` line instead of throwing VERIFY_FAIL.
    mb_nowatch = MailboxStore(tmp_path / "mb_nowatch")
    calls_log.unlink()
    state_file.write_text("narrow_busy", encoding="utf-8")
    mb_nowatch.register_agent("worker-narrow", driver="tmux", binary=str(fake_tmux), tmux_session="worker-narrow")
    mb_nowatch.send_envelope(from_agent="peer-bot", to_agent="worker-narrow", body="wave 15 narrow", operator_approved=True)
    s_narrow = pulse_mailbox(mb_nowatch, agent_id="worker-narrow")
    assert len(s_narrow["dispatched"]) == 1
    assert s_narrow["dispatched"][0]["result"]["status"] == "DELIVERED"
    assert s_narrow["failed"] == []


def test_scoped_allow_rules_dispatch_and_grokbot_webhook_body_integrity(tmp_path: Path) -> None:
    import hashlib
    from aim_mailbox.drivers import build_grokbot_webhook_payload

    store = MailboxStore(tmp_path / "mb")
    ran_flag = tmp_path / "allow_rule_ran.txt"
    store.register_agent(
        "worker",
        driver="command",
        command=[
            sys.executable,
            "-c",
            f"from pathlib import Path; Path({str(ran_flag)!r}).write_text('woken', encoding='utf-8')",
        ],
        allow_rules=[
            {
                "from": "qa-bot",
                "subject_prefix": "[QA-REPORT]",
                "coalesce_key": "nightly-qa",
                "require_no_ack": True,
            }
        ],
    )

    # Non-matching unapproved message is deferred with OPERATOR_APPROVAL_REQUIRED
    m_blocked = store.send_envelope(
        from_agent="qa-bot",
        to_agent="worker",
        subject="[OTHER] unauthorized",
        body="nope",
        coalesce_key="nightly-qa",
        ack_required=False,
        operator_approved=False,
    )
    s_blocked = pulse_mailbox(store, agent_id="worker")
    assert s_blocked["dispatched"] == []
    assert any(d["message_id"] == m_blocked["id"] and d["reason"] == "OPERATOR_APPROVAL_REQUIRED" for d in s_blocked["deferred"])
    assert not ran_flag.exists()

    # Matching unapproved message wakes cleanly without operator_approved
    m_allowed = store.send_envelope(
        from_agent="qa-bot",
        to_agent="worker",
        subject="[QA-REPORT] daily summary",
        body="all clear",
        coalesce_key="nightly-qa",
        ack_required=False,
        operator_approved=False,
    )
    s_ok = pulse_mailbox(store, agent_id="worker")
    assert len(s_ok["dispatched"]) == 1
    assert s_ok["dispatched"][0]["message_ids"] == [m_allowed["id"]]
    assert ran_flag.read_text(encoding="utf-8") == "woken"

    # Grok Bot webhook payload includes bodies_complete + per-envelope body_bytes & body_sha256
    body_txt = "Line 1\nHypochlorite -> hypocrite"
    m_wh = store.send_envelope(from_agent="lead", to_agent="qa-bot", subject="Check", body=body_txt, operator_approved=True)
    payload = build_grokbot_webhook_payload("qa-bot", [m_wh], store.root)
    assert payload["bodies_complete"] is True
    env0 = payload["envelopes"][0]
    expected_bytes = body_txt.encode("utf-8")
    assert env0["body_bytes"] == len(expected_bytes)
    assert env0["body_sha256"] == hashlib.sha256(expected_bytes).hexdigest()


@pytest.mark.skipif(os.name == "nt", reason="POSIX pre-claim offline tmux guard test")
def test_posix_tmux_session_offline_preclaim_skip_preserves_zero_attempts(tmp_path: Path) -> None:
    from aim_mailbox.cli import _evaluate_wake_exit_code

    calls_log = tmp_path / "offline_tmux.jsonl"
    fake_tmux = _make_fake_cli(
        tmp_path,
        "fake_tmux_offline",
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            f"log_p = Path({str(calls_log)!r})\n"
            "args = sys.argv[1:]\n"
            "with log_p.open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(args) + '\\n')\n"
            "if args[:2] == ['has-session', '-t']:\n"
            "    sys.exit(1)\n"
            "sys.exit(0)\n"
        ),
    )
    store = MailboxStore(tmp_path / "mb")
    store.register_agent("idle-offline", driver="tmux", binary=str(fake_tmux), tmux_session="idle-offline")
    store.register_agent("queued-offline", driver="tmux", binary=str(fake_tmux), tmux_session="queued-offline")
    m = store.send_envelope(from_agent="cron", to_agent="queued-offline", body="wait until online", operator_approved=True)

    # 4 sweeps must skip queued-offline pre-claim with 0 attempts burned, 0 dead/, and 0 calls for idle-offline
    for _ in range(4):
        summary = pulse_mailbox(store)
        assert summary["dispatched"] == []
        assert summary["failed"] == []
        assert summary["quarantined"] == []
        assert any(s["agent_id"] == "queued-offline" and s["reason"] == "TMUX_SESSION_OFFLINE" for s in summary["skipped"])

    unread = store.list_inbox("queued-offline", state="unread")
    assert len(unread) == 1
    assert unread[0]["id"] == m["id"]
    assert unread[0]["attempts"] == 0
    assert store.list_inbox("queued-offline", state="dead") == []

    logged = [json.loads(ln) for ln in calls_log.read_text(encoding="utf-8").splitlines()]
    assert all("idle-offline" not in " ".join(row) for row in logged)

    # Fail-closed rc=2 unless --allow-deferred
    assert _evaluate_wake_exit_code(summary, "queued-offline", allow_deferred=False) == 2
    assert _evaluate_wake_exit_code(summary, "queued-offline", allow_deferred=True) == 0












