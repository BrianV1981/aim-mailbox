# Changelog

All notable changes to `aim-mailbox` are documented in this file.

## [Unreleased]

### Added
- **Meta Muse Code CLI Wake Driver (`muse-cli`, `#30`):** Added `driver="muse-cli"` (`src/aim_mailbox/drivers.py`) so `amail` / `aim-mail` can wake Meta's local Muse Code CLI headlessly via `muse exec --json --disable-approval --max-model-steps 12 [--session-id <uuid>] <prompt>` (synchronous wake, envelope auto-completed unless ACKed by the turn). Added `resolve_latest_muse_session()` (read-only `session-index.db` lookup matching `workspace_root`/`workspace_key` with Win32 `\\?\` and `/mnt/<drive>` normalization, plus immutable fallback), JSONL session-id capture/persistence for first runs, cross-OS host-affinity guards for Windows `muse.cmd`/`C:\...` vs POSIX `muse`/`/...` targets, `READY`/`OFFLINE` fleet health (`amail agents --check`), dry-run support, README/SKILL docs, and unit tests. Tested locally on Windows 11 and WSL2/Linux; macOS remains unverified (follow-up ticket).
- **Grok Bot Routine Webhook Wake Driver (`grokbot-webhook`, `#28`):** Added `driver="grokbot-webhook"` (`src/aim_mailbox/drivers.py`) so `amail` / `aim-mail` can wake a Grok Bot cloud agent through its official routine Webhook trigger (`POST <routine-webhook-url>` with `Authorization: Bearer <key>`; HTTP `2xx` = `DELIVERED`, non-`2xx`/network error fails closed). Added `--webhook-key` registration (`MailboxStore.register_agent()`, bearer prefix normalization, redacted `***` in CLI JSON output), webhook URL/key validation preserving trailing slashes, async wake semantics (`ASYNC_WAKE_DRIVERS`, envelope stays `claimed/` pending `ack`/`reply`), host-agnostic dispatch across Windows 11 + WSL2/Linux/macOS, read-only `READY`/`OFFLINE` health reporting in `amail agents --check` (never POSTs during health probes), `GROKBOT_WEBHOOK_UNCONFIGURED` fail-closed errors, README/SKILL/wiki docs, and local mock HTTP server unit + unmocked CLI E2E tests (`64` tests).

### Fixed
- **Windows Launcher Argument/UTF-8 Corruption & `--body-file` / stdin (`#32`):** Added `--body-file <path>` and `--body-file -` (strict UTF-8 stdin, 1 MiB cap, mutually exclusive with `--body`) to `amail send` and `amail reply`, and reconfigured `stdin` alongside `stdout`/`stderr` to UTF-8 in `cli.py`. Hardened all launchers with deterministic UTF-8 mode (`-X utf8`, `PYTHONUTF8=1`, `PYTHONIOENCODING=utf-8`), documented native `.exe` console scripts (`pip`/`pipx` from `[project.scripts]`) and `bin\amail.ps1` `@args` splatting as the safe Windows entrypoints, marked legacy `.cmd` shims as simple single-line ASCII only, added Linux + Windows TDD coverage (multiline, `%VAR%`, `100%`, `^`, `>&|`, em-dash via `.ps1`, file and stdin), and removed the stale chained `.cargo\bin\amail.cmd` shim on Windows after installing the native `.exe`.

## [0.3.5] - 2026-11-29

### Added
- **OpenAI Codex Desktop Driver (`codex-desktop`), `state_5.sqlite` `auto(cwd)` & Host-Plane `aim_mail` Stdio MCP (`#26`):** Added `driver="codex-desktop"`, `resolve_latest_codex_session()` (normalizing Win32 `\\?\` extended workspace paths and matching `threads` / `project_roots` in `state_5.sqlite` across Windows 11 and WSL2 `/mnt/<drive>`), zero-glob MSIX `codex.exe` discovery (`config.toml` `CODEX_CLI_PATH` / `Get-AppxPackage`), lock-free `codex queue` + silent `codex://threads/wake/<uuid>` (`isWakeOnlyLaunch`) wake dispatch bypassing open GUI `thread-writer-locks`, `<5ms` `ONLINE`/`READY` presence via `thread-writer-locks/<uuid>.lock` in `amail agents --check`, `CODEX_DESKTOP_UNAVAILABLE` pre-claim guard (`attempts == 0`), and a zero-dependency pure-stdlib JSON-RPC 2.0 stdio MCP server (`src/aim_mailbox/mcp_stdio.py`, registered in `~/.codex/config.toml` `[mcp_servers.aim_mail]` by `amail install-hooks --harness codex`) so Windows sandboxed Codex sessions can read, reply, and ACK without outside-workspace ACL prompts.
- **PyPI Trusted Publishing Release Pipeline (`.github/workflows/release.yml`, `#27`):** Added tag-driven (`v*`) GitHub Actions release workflow enforcing `pyproject.toml` / `VERSION` / `__init__.__version__` parity, building sdist + wheel via `python -m build`, validating metadata with `twine check`, verifying clean-venv wheel installation (`amail --help` & `aim-mail --help`), publishing to PyPI via OIDC Trusted Publishing (`pypa/gh-action-pypi-publish@release/v1`, environment `pypi`), and attaching distribution artifacts to GitHub Releases.

## [0.3.4] - 2026-11-28

### Added
- **Windows-to-WSL2 `wsl.exe --exec tmux` Wake & Fleet-Health Bridge (`#25`):** Added `_resolve_tmux_prefix()` and cached `_probe_wsl_tmux_available()` in `src/aim_mailbox/drivers.py` so native Windows 11 callers (`dsh-desktop`, `agy-desktop-sidecar`, PowerShell CLI) can wake running WSL2 `driver="tmux"` sessions directly via `wsl.exe --exec tmux` (`0` daemons), translate Windows `<Drive>:\...` `mailbox_dir` paths to `/mnt/<drive>/...` inside `build_tmux_doorbell()`, report live WSL2 `tmux` session presence in Windows `amail agents --check`, skip empty-inbox `tmux` targets with `0` `wsl.exe` spawns, and skip offline WSL2 `tmux` sessions pre-claim (`WSL_TMUX_SESSION_OFFLINE`, `attempts == 0`) while falling back to `HOST_MISMATCH` on Windows hosts without WSL `tmux`.

## [0.3.3] - 2026-11-28

### Fixed & Hardened
- **`amail reply --no-ack-required` Flag Parity & `--allow-deferred` Help (`#24`, `MAIL-013`):** Switched `reply` `--ack-required` to `argparse.BooleanOptionalAction` (`default=False`) so both `--ack-required` and `--no-ack-required` succeed (`rc=0`), updated `send` and `reply` `--allow-deferred` help strings (`DND_ACTIVE`, `HOST_MISMATCH`, `SIDECAR_CONTEXT_REQUIRED`, `DSH_BRIDGE_UNAVAILABLE`), aligned `amail agents --check` latency claims in `README.md` to `<50ms` on POSIX `ext4`, and synced `skills/aim-mail/SKILL.md` (`~/.dsh/skills/aim-mail` + fail-closed wake codes).
- **`dsh-desktop` Heartbeat & `agentId` Confinement (`#24`):** Restricted `_dsh_heartbeat.json` `http_url` in `src/aim_mailbox/drivers.py` strictly to loopback authorities (`127.0.0.1`, `localhost`, `[::1]`) and required `token_file` basename `== "aim-mailbox-bridge.token"` (non-symlink, no `..`), and added `SAFE_AGENT_ID` + `boxes/` path confinement to `resolveAgentIdForCwd()` and `scanUnreadSummary()` in `src/aim_mailbox/dsh_plugin.py`.
- **Full Tracked-Repo Redaction Gate (`#24`, `MAIL-012`):** Redacted host-specific paths, personal emails, and private workspace slugs from `HANDOFF.md` and `memory-wiki/`, expanded `test_no_hardcoded_host_paths_in_repo` across all `git ls-files` tracked files, and added a CI redaction check in `.github/workflows/ci.yml`.

## [0.3.2] - 2026-11-28

### Added
- **DeepSeek Harness Desktop (`dsh`) Cordis Plugin, `dsh-desktop` Driver & `--harness dsh` Installer (`#23`):** Added bundled zero-dependency Node ESM Cordis plugin (`src/aim_mailbox/dsh_plugin.py`) installed/uninstalled non-destructively via `amail install-hooks --harness dsh` (`<= 15` CLI subcommands preserved) into `<dsh_home>/profiles/desktop/cordis.patch.yml` (hot-reloaded live by `@deepseek-ai/dsh-hmr`) plus `<dsh_home>/skills/aim-mail/SKILL.md`. Provides an authenticated loopback `POST /wake` bridge (`<dsh_home>/aim-mailbox-bridge.token` `0o600`), non-fatal `locks/_dsh_heartbeat.json` liveness stamps for `amail agents --check`, a Host-plane `aim_mail` model tool bypassing Windows 11 `pwsh` Win32 restricted-token ACL sandbox prompts while preserving `workspace-write` confinement, and `<1ms` `agent/pre-step` unread Maildir reminders. Added `driver="dsh-desktop"`, `resolve_latest_dsh_session()`, WSL2 ↔ Windows token path translation, and pre-claim `DSH_BRIDGE_UNAVAILABLE` / `HOST_MISMATCH` guards in `drivers.py`, `store.py`, `dispatcher.py`, and `cli.py`.

## [0.3.1] - 2026-11-28

### Added
- **Mechanical `--dnd` / `--no-dnd` Wake Guard & Auto-Expiring `--dnd-ttl` (`#20`):** Added `dnd`, `dnd_until` (`--dnd-ttl <seconds>`), and `dnd_reason` (`--dnd-reason`) support on `amail register` (`MailboxStore.register_agent()`) plus `is_agent_dnd()`. `pulse_mailbox()` skips active DND targets pre-claim (`DND_ACTIVE`, keeping `unread/` `attempts == 0` until cleared or expired), `send --wake` / `reply --wake` fail closed (`rc=2`) unless `--allow-deferred` is passed (while scoping `OPERATOR_APPROVAL_REQUIRED` checks to the sent `message_id`), and `amail agents` displays `[DND]`.
- **Live Fleet Health & Queue Diagnostics (`amail agents --check`, `#21`):** Added `inspect_fleet_health()` and `amail agents --check [--json]` (`0` new CLI subcommands) combining single-shot POSIX `tmux` session/foreground-command probing, non-fatal `watch_mailbox()` / Antigravity Desktop Sidecar heartbeats (`locks/_sidecar_heartbeat.json` for `<1ms` cross-OS WSL2 ↔ Windows 11 liveness checks), TCP OpenCode checks, CLI binary readiness, DND badges, and `os.scandir` `unread`/`claimed`/`done`/`dead` counts.

## [0.3.0] - 2026-11-26

### Added
- **First-Class `amail` CLI Alias & Canonical `aim-mail` Skill (`#19`, `aim-joshua#181`):** Added `amail` alongside `aim-mail` in `pyproject.toml` `[project.scripts]` and cross-OS zero-install launchers (`bin/amail`, `bin/amail.cmd`, `bin/amail.ps1`, including the `<2ms` POSIX empty-inbox `check` fast-path and symlink-chain resolution). Updated `describe` (`brand: "A-Mail"`, `aliases: ["amail", "aim-mail"]`, `skill: "aim-mail"`), `--version` / `--help`, `hooks.py` (`amail` + `aim-mail` hook recognition), `README.md`, and `AGENTS.md` (`§8c. THE A-MAIL PROTOCOL`), and bundled canonical `skills/aim-mail/SKILL.md` superseding `aim-communicate` and retiring standalone `tmux_send.sh` scripts.

## [0.2.2] - 2026-11-25

### Fixed
- **Cross-OS Shared-Mailbox Watcher Host-Affinity Guard (`#18`):** Added `check_driver_host_affinity()` in `src/aim_mailbox/drivers.py` and pre-claim skipping in `pulse_mailbox()` (`src/aim_mailbox/dispatcher.py`) so Windows 11 Sidecar `watch` and POSIX/WSL2 `pulse`/`watch` sharing one `AIM_MAILBOX_DIR` (`agents.json`) never claim, fail, or quarantine envelopes belonging to opposite-OS drivers (`tmux` and pure-POSIX `cwd`/binaries on Windows; `agy-desktop-sidecar` without `ANTIGRAVITY_LS_ADDRESS` and Windows `<drive>:\` `cwd`/binaries on POSIX). Updated `_evaluate_wake_exit_code()` in `src/aim_mailbox/cli.py` to report `HOST_MISMATCH` and `SIDECAR_CONTEXT_REQUIRED` distinctly from `PASSIVE_DRIVER` (`driver=none`) while leaving `unread/` `attempts` at `0`.

## [0.2.1] - 2026-11-25

### Added
- **Project-Scoped `--cwd` Auto-Session Resolution Across Handoffs (`#17`):** `agy-desktop-sidecar` and `agy-cli` now dynamically resolve the most recently active top-level (`nesting_depth = 0`, `killed = 0`) `conversation_id` matching `--cwd` (`workspace_uris`) from Antigravity's read-only `conversation_summaries.db` across Windows (`file:///c%3A/...`, `C:\...`), WSL2 (`/mnt/c/...`), and POSIX (`file:///...`) without pinning `session_id` in `agents.json`, eliminating manual mailbox updates during `/aim-handoff`. Added `--clear-session-id` on `aim-mail register` and `target=auto(cwd)` display in `aim-mail agents`.

## [0.2.0] - 2026-11-24

### Added
- **Inbox Query Filters & Maildir Retention GC (`#15`):** Extended `aim-mail inbox <agent>` with pure-stdlib `--from`, `--thread-id`, `--priority`, `--query`, `--since`, and `--limit` filters (zero SQLite/FTS5), and added `aim-mail gc [--agent A] [--done-days 14] [--dead-days 30] [--dry-run] [--archive-dir DIR] [--json]` to prune or atomically archive aged terminal envelopes from `done/` and `dead/` while never touching `unread/` or `claimed/`.
- **Priority Lanes & Coalesce-Key Batching (`#14`):** Added backward-compatible `priority` (`urgent|normal|low`, default `normal`) and `coalesce_key` fields across envelopes (`send`, `reply`, `inbox`, `read`). `pulse_mailbox()` / `watch_mailbox()` dispatch `urgent` first, coalesce matching `coalesce_key` unread envelopes into one wake batch (atomically retiring superseded IDs to `done/` with `coalesced_into` only on `DELIVERED`), defer `low` envelopes into bounded `--low-batch-window` windows (with fail-closed `send --priority low --wake` unless `--allow-deferred`), and preserve `operator_approved` and `max_hops` gates across all priorities.
- **Cross-Harness Turn-Boundary Hook Installer & `<15ms` Fast Check (`#13`):** Added `aim-mail install-hooks --harness agy|opencode|codex|grok|generic` (`--uninstall`, `--dry-run`, `--json`) to non-destructively install turn-boundary `check --inject --quiet` hooks (using Antigravity `hooks.json` `SessionStart`/`PreInvocation`/`Stop`, Codex `hooks.json` `Stop`, Grok `hooks/aim-mailbox.json`, and generic shell fallback for OpenCode/`generic`), added `--format agy-inject|agy-stop` (with `continuationActive` loop guard) on `check`, and added a `<2ms` pure-shell / `<10ms` zero-import empty-inbox fast-path keeping empty `check --inject --quiet` well under `15ms`.

## [0.1.2] - 2026-11-23

### Security & Reliability
- **Path Confinement, Permissions & Validation (`#3`, `#6`, `#8`):** Blocked `../` traversal on `message_id`, envelope `id`, and `--sidecar-id`, enforced `0o700`/`0o600` file permissions, validated `session_id`/`http_url`, normalized `agent_id` to lowercase (disallowing trailing `.`), locked `agents.json` RMW, eliminated `acquire_agent_lock()` stale-unlink TOCTOU, and retried `EBUSY`/`PermissionError` atomic moves.
- **Thread & Dispatcher Integrity (`#4`, `#5`, `#7`, `#9`):** Propagated thread `hop_count` on `send --thread-id`, rejected over-hop/`dead/` replies, added `wait --claim` and `inbox --state active`, kept async `ack_required=False` wakes readable until read, isolated driver OS/subprocess/HTTP failures in `pulse`/`watch`, and enforced fail-closed `--wake` exits plus initial `operator_approved` gating.
- **Real `tmux` & Windows CI Fixes (`#6`, `#11`):** Separated `tmux` `session_target` (`=name`) from `pane_target` (`=name:`), updated `opencode-http` to OpenCode `parts` schema, fixed `bin/aim-mail.cmd` exit-code propagation, fixed Windows wrapper/UTF-8 test shim handling, and made `--dangerously-skip-permissions` opt-in for `agy-cli`.

## [0.1.1] - 2026-11-20

### Fixed
- **Symlink-Safe POSIX Launcher (`bin/aim-mail`, `#2`):** Resolved relative and absolute symlink chains (`~/.local/bin/aim-mail -> .../bin/aim-mail`) portably across Linux, WSL2, and macOS before computing `REPO_ROOT`, and added an E2E symlink invocation regression test.

## [0.1.0] - 2026-11-19

### Added
- **Lock-Free Atomic Maildir Store (`aim_mailbox.store`):** Pure-Python stdlib JSON Maildir engine (`tmp/`, `unread/`, `claimed/`, `done/`, `dead/` via `os.replace()`), safe across POSIX, native Windows 11 NTFS, and WSL2 `/mnt/c` (`9P`) boundaries without SQLite WAL lock contention.
- **Agent Registry & Lease Locks:** Logical agent address book (`agents.json`), strict agent-name path-traversal validation, per-agent TTL dispatch locks (`locks/<agent>.lock.json`), and expired `claimed/` lease recovery.
- **Multi-Harness Wake Drivers (`aim_mailbox.drivers`):** Pluggable zero-LLM wake adapters for `agy-desktop-sidecar` (Antigravity Desktop/IDE Sidecar `agentapi send-message`), `agy-cli` (with read-only `conversation_summaries.db` idle check and automatic `conversation_id` persistence), `opencode-http` (`POST /session/<id>/message`), `grok-cli` (`grok --resume`), `codex-cli` (`codex exec`), `vscode-chat` (`code chat -m agent -r`), `tmux` (`Enter`-only 1-line doorbell + `capture-pane` verify), and `command` (custom script / GUI vision fallback).
- **Zero-Token Dispatcher (`aim_mailbox.dispatcher`):** Single-pass `pulse` (for `cron` / Windows Task Scheduler) and continuous `watch` loop enforcing `max_hops` loop quarantine before waking any LLM.
- **Self-Describing CLI (`aim-mail`) & Launchers:** 13 subcommands (`register`, `agents`, `send`, `inbox`, `read`, `reply`, `ack`, `check`, `wait`, `pulse`, `watch`, `install-agy-sidecar`, `describe`) plus zero-install cross-platform shims (`bin/aim-mail`, `bin/aim-mail.ps1`, `bin/aim-mail.cmd`).
- **Dual-OS CI & Test Suite:** Unit tests and real unmocked subprocess CLI E2E tests running under `-W error::DeprecationWarning` on `ubuntu-latest` and `windows-latest`, plus Gitleaks secret scanning.
