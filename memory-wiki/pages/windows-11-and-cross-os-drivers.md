# Windows 11, WSL2 & POSIX Harness Driver Matrix

## Overview
While [Maildir & Dispatcher Architecture](maildir-and-dispatcher-architecture.md) provides a single shared envelope store across operating systems, each AI coding harness requires a tailored **last-mile wake driver** to target an exact `session_id` safely. Across Windows 11, WSL2, and Linux, harnesses divide into **API/CLI-open surfaces** (100% deterministic Python, zero screen clicking) and **locked GUI surfaces** (served by the optional Lars vision fallback).

---

## 1. Driver Capability Matrix

| Harness Surface | Driver ID | OS Support | Session Targeting | Needs GUI / Vision? |
| :--- | :--- | :--- | :--- | :--- |
| **Antigravity Desktop / IDE** | `agy-desktop-sidecar` | Win11, macOS, Linux | Auto-resolved latest top-level `conversation_id` for `--cwd` via `conversation_summaries.db` (or explicit `--session-id`) + Sidecar `agentapi send-message` | **No** *(works minimized)* |
| **DeepSeek Harness Desktop (`dsh`)** | `dsh-desktop` | Win11, macOS, Linux | Bundled Cordis plugin (`amail install-hooks --harness dsh`), auto-resolved/minted `session-*` for `--cwd` via `workspaceRegistry` + `sessionController.commands.prompt` | **No** *(works minimized + WSL2 direct)* |
| **OpenAI Codex Desktop (`OpenAI.Codex`)** | `codex-desktop` | Win11, macOS, Linux *(+ WSL2 direct)* | Auto-resolved `<uuid>` from `state_5.sqlite` / `sessions/**/rollout-*.jsonl` (`auto(cwd)` or thread name) + `codex queue` + silent `codex://threads/wake/<uuid>` (`isWakeOnlyLaunch`) + Host-plane `aim_mail` stdio MCP | **No** *(works minimized + WSL2 direct)* |
| **Antigravity CLI (`agy`)** | `agy-cli` | Win11, WSL2, macOS, Linux | Auto-resolved latest top-level `conversation_id` for `--cwd` (or explicit `--session-id`) via `agy --conversation <uuid> -p` | **No** (`0` idle RAM) |
| **OpenCode Desktop + CLI** | `opencode-http` | Win11, WSL2, macOS, Linux | `POST http://127.0.0.1:4096/session/<id>/message` | **No** |
| **VS Code (`v1.145+`)** | `vscode-chat` | Win11, macOS, Linux | `code chat -m agent -r` | **No** |
| **Grok Build (`grok`)** | `grok-cli` | Win11, WSL2, macOS, Linux | Named ID in `~/.grok/sessions` via `grok --resume <id> -p` | **No** (`0` idle RAM) |
| **Grok Bot (cloud agent)** | `grokbot-webhook` | Win11, WSL2, macOS, Linux | `POST <routine-webhook-url>` JSON wake payload (`agent_id`, `message_ids`, `prompt`, `envelopes`) with `Authorization: Bearer <key>`; HTTP `2xx` = `DELIVERED` + local-computer execution for `amail inbox/reply/ack` | **No** (`0` idle RAM, headless) |
| **Codex CLI (`codex`)** | `codex-cli` | Win11, WSL2, macOS, Linux | `codex exec resume <id> <prompt>` (or `codex exec <prompt>`) | **No** |
| **Live Interactive TUI (`tmux`)** | `tmux` | WSL2, Linux, macOS *(+ Win11 via `wsl.exe --exec tmux`)* | `tmux` session name + 1-line `paste-buffer` + `Enter` (`/mnt/<drive>/...` doorbell path translation from Win11) | **No** |
| **Closed Desktop GUIs / Custom Hooks** (`Cursor`, `Windsurf`, `Codex` Store GUI) | `command` | Win11, Linux Desktop | Custom JSON argv template (`--command-json`, e.g., Lars + Win32 UIA) | **Yes** *(optional)* |
| **Passive Inbox** | `none` | Win11, WSL2, macOS, Linux | Manual `inbox`/`read` or `check --inject` turn hooks | **No** |

---

## 2. Harness-Specific Engineering Mechanics

### A. Antigravity Desktop / IDE (`agy-desktop-sidecar`) — *Empirically Proven Live (2026-11-18)*
- **Storage Split:** Antigravity Desktop (`%USERPROFILE%\.gemini\antigravity`) and Antigravity CLI (`%USERPROFILE%\.gemini\antigravity-cli`) maintain isolated databases; CLI `-p` flags cannot target Desktop sessions.
- **Official Sidecar Mechanism:** Antigravity Desktop natively hosts background scripts configured at `%USERPROFILE%\.gemini\config\sidecars\<sidecar-id>\sidecar.json` and enabled in `%USERPROFILE%\.gemini\config\config.json` (`"sidecars": {"<sidecar-id>": {"enabled": true, "schemaVersion": 1}}`), writing logs to `%USERPROFILE%\.gemini\antigravity\sidecar_data\<sidecar-id>\logs\`.
- **Authenticated `agentapi` Injection:** Antigravity automatically injects `ANTIGRAVITY_LS_ADDRESS` and `agentapi` into managed Sidecar child processes (external shells receive `{"error": "ANTIGRAVITY_LS_ADDRESS is not set"}`).
- **Windows `CreateProcess` Safety Rule:** On Windows 11, invoke `[language_server_exe, "agentapi", "send-message", recipient_id, content]` with `shell=False` rather than wrapping `agentapi.bat %*` in `cmd.exe`, preventing batch metacharacter splitting on quotes, `&`, `|`, or `!`.
- **Verified Live Behavior:** Hot-loads within ~10 seconds of enabling in `config.json` with **zero app restart**, auto-resolves the latest top-level (`nesting_depth = 0`, `killed = 0`) `conversation_id` matching `--cwd` (`workspace_uris`) across `/aim-handoff` session rotations (`v0.2.1`), injects messages as `MESSAGE_PRIORITY_HIGH` even while `Antigravity.exe` is minimized (`Rect = -31992,-32000`), and respects Antigravity's native `MESSAGE_DELIVERY_STRATEGY_NEXT_INVOCATION` queue when the target session is mid-turn. Note: after pulling new `aim-mailbox` Python code on Windows, terminate the running `sidecar_runner.py` PID (`restart_policy: on-failure` respawns it immediately with updated modules).
- **Shared Cross-OS Watcher Host-Affinity Guard (`v0.2.2`, `#18`), Sidecar Heartbeat (`v0.3.1`, `#21`) & Win11 → WSL2 `tmux` Bridge (`v0.3.4`, `#25`):** When Windows 11 Sidecar `watch` shares `%USERPROFILE%\.aim\mailbox` with WSL2/POSIX agents, `check_driver_host_affinity()` in `drivers.py` and pre-claim gating in `pulse_mailbox()` skip opposite-OS CLI/command targets (`HOST_MISMATCH`) and `driver=agy-desktop-sidecar` without `ANTIGRAVITY_LS_ADDRESS` (`SIDECAR_CONTEXT_REQUIRED`) *before* acquiring agent locks or claiming unread files. For `driver="tmux"` on Windows (`os.name == "nt"`), `_resolve_tmux_prefix()` bridges via `wsl.exe --exec tmux` when WSL2 `tmux` is available (translating `<Drive>:\...` `mailbox_dir` paths to `/mnt/<drive>/...` inside `build_tmux_doorbell()`), spawns `0` `wsl.exe` processes when `unread == 0 and claimed == 0`, skips offline WSL2 `tmux` sessions pre-claim (`WSL_TMUX_SESSION_OFFLINE`, `attempts = 0`), and falls back to `HOST_MISMATCH` on pure Windows / CI hosts without WSL `tmux`. Each `watch_mailbox()` cycle also writes a non-fatal `locks/_sidecar_heartbeat.json` (`pid`, `host_os`, `interval`, `updated_at`) so `amail agents --check` in WSL2 verifies live Windows Sidecar health in `<1ms` without spawning `powershell.exe`.

### B. DeepSeek Harness Desktop (`dsh-desktop` + `install-hooks --harness dsh` — `v0.3.2`, `#23`)
- **Three Desktop Architectural Boundaries (`v0.2.2+`):**
  1. **Ephemeral Authenticated Host Port:** `@deepseek-ai/dsh-desktop-host` binds `ctx.webServer` on `--port 0` behind an in-memory 32-byte `BrowserAuth` `launchToken` sent exclusively over private Node IPC (`process.send`) to the Electron shell, rejecting external HTTP calls with `401`.
  2. **Headless CLI Isolation:** `dsh.cmd --profile headless` disables `deepseek-account` and `credentials` in its `cordis.patch.yml` and cannot drive or update open Desktop GUI sessions.
  3. **Windows 11 `pwsh` Win32 ACL Sandbox (`@deepseek-ai/dsh-sandbox-windows-acl`):** Default `workspace-write` confines PowerShell subprocesses via restricted-token SIDs strictly to `<workspaceRoot>` + `%TEMP%` (`additionalWritableRoots` applies only to `tool-fs`, not `pwsh`), blocking `amail` writes to `%USERPROFILE%\.aim\mailbox` without per-command approval prompts unless mediated by a Host-plane tool.
- **Zero-Dependency Cordis Plugin Solution (`src/aim_mailbox/dsh_plugin.py`):**
  - Installed/uninstalled non-destructively via `amail install-hooks --harness dsh` into `%USERPROFILE%\.dsh\profiles\desktop\aim-mailbox-plugin\{package.json,index.js}` (`engines.dsh: ">=0.1.0-0"`) and `%USERPROFILE%\.dsh\profiles\desktop\cordis.patch.yml` — **hot-reloaded in `<2s` by `@deepseek-ai/dsh-hmr` with zero app restart**, plus `%USERPROFILE%\.dsh\skills\aim-mail\SKILL.md`.
  - **Authenticated Loopback Wake Bridge + Heartbeat + Confinement (`v0.3.2`–`v0.3.3`):** Binds `127.0.0.1:0`, writes a 32-byte bearer token to `%USERPROFILE%\.dsh\aim-mailbox-bridge.token` (`0600`), and refreshes `locks/_dsh_heartbeat.json` (`pid`, `host_os`, `http_url`, `token_file`, `interval`, `updated_at`) every `5s`. `_validate_dsh_heartbeat_confinement()` enforces loopback-only `http_url` (`127.0.0.1` / `localhost` / `[::1]`) and non-symlink `aim-mailbox-bridge.token` basenames before reading or sending the bearer token. Because WSL2 localhost forwarding reaches `127.0.0.1:<port>` directly and `_translate_local_bridge_path()` maps `C:\...` ↔ `/mnt/c/...`, **both Windows Sidecar `watch` and direct WSL2 `amail send --wake` wake DeepSeek Harness Desktop synchronously** (`mode: "queue"` via `sessionController.commands.prompt`). When `DeepSeek Harness.exe` is closed, `check_driver_host_affinity()` skips pre-claim (`DSH_BRIDGE_UNAVAILABLE`, `attempts = 0`).
  - **Host-Plane `aim_mail` Tool & `<1ms` `agent/pre-step` Hook (`SAFE_AGENT_ID` Confinement):** Registers `aim_mail` on `ctx.tools` (pinned to `$AIM_MAILBOX_DIR` and allowlisted mail subcommands, executing in Node outside `pwsh-sandbox` so `workspace-write` ACL confinement stays intact) and injects `<system-reminder>` unread mail notices on `agent/pre-step` (validating `SAFE_AGENT_ID` and confining `boxes/<agentId>/unread` with cross-workspace fallback isolation).

### C. Antigravity CLI (`agy-cli` on Native Windows 11, WSL2 & Linux)
- **Native Windows Support:** Official Windows 10/11 (`x64`/`ARM64`) CLI (`irm https://antigravity.google/cli/install.ps1 | iex`) plus native `win_amd64` wheels for the `google-antigravity` Python SDK (`pip install google-antigravity`). Note: `sidecar.json` lifecycle management is Desktop/IDE-only; `agy` CLI uses OS schedulers (`cron` / `schtasks`) + headless resume.
- **Pinning & Verifying the Exact Session:**
  1. First headless turn (`agy --output-format json -p "..."`) returns `"conversation_id": "<uuid>"` in stdout JSON; persist this UUID in `agents.json`.
  2. Existing workspace sessions map via `cache/last_conversations.json` or read-only SQLite queries against `conversation_summaries.db` (`workspace_uris`, `title`).
  3. Pre-flight idle check verifies `status == 'CASCADE_RUN_STATUS_IDLE'` and `not_fully_idle == 0` in `conversation_summaries.db` (and absence of an active interactive lock in `presence/<uuid>.lock`).
- **Execution Command:**
  ```powershell
  agy.exe --conversation <uuid> --output-format json -p "You have unread mail. Run aim-mail inbox --state active, complete tasks, and ack."
  ```
  Boots the exact historical session in `cwd`, executes tool calls, appends the turn to `conversations/<uuid>.db`, prints a JSON receipt, and exits cleanly (`0` idle RAM). Permission skipping (`--dangerously-skip-permissions`) is **disabled by default** and opt-in per registered agent (`--allow-skip-permissions` / `--dangerously-skip-permissions`). Never hold the same `<uuid>` open simultaneously in an interactive terminal window.
- **WSL2 → Windows Subprocess Trap:** Whenever invoking `powershell.exe` or Windows Python from WSL2, always close stdin (`< /dev/null` and `-NoLogo -NonInteractive -NoProfile`) so PowerShell never hangs waiting on open stdin.

### D. OpenCode Desktop + CLI (`opencode-http`)
- OpenCode's Desktop app and TUI share a local background server (`opencode serve --port 4096 --hostname 127.0.0.1`, optional basic auth via `OPENCODE_SERVER_USERNAME` / `OPENCODE_SERVER_PASSWORD`).
- Create sessions via `POST /session` and inject prompts into an exact live session via `POST http://127.0.0.1:4096/session/<session_id>/message` — updating both GUI and CLI clients in real time.

### E. VS Code `v1.145+` (`vscode-chat`)
- Verified on Windows 11 (`Microsoft VS Code\bin\code.cmd`):
  - `code.exe chat -m agent -r "<prompt>"` (`--reuse-window`) routes a prompt directly into Agent Mode inside an active window.
  - `code-tunnel.exe agent` (`host`, `ps`, `endpoints`, `logs`, `stop`) publishes live machine-readable JSON agent-host endpoints under `<user-data-dir>/agent-host/local-endpoint/entries/`.

### F. Grok Build (`grok-cli` — `xAI.GrokBuild`)
- Installs natively on Windows 11 (`winget install xAI.GrokBuild` or `irm https://x.ai/cli/install.ps1 | iex`) and POSIX (`install.sh`), storing named sessions under `%USERPROFILE%\.grok\sessions` (`~/.grok/sessions`).
- Headless stateful execution:
  ```powershell
  grok --resume <session-id> --cwd <project_dir> --no-auto-update --output-format json -p "Check aim-mail inbox"
  ```

### F2. Grok Bot Cloud Agent (`grokbot-webhook` — `#28`, `0.3.6` unreleased)
- **Architecture (verified from Grok Bot desktop app `1.13.1` Electron bundle + `docs.grok.com/grok-bot/*`):** Grok Bot Bots execute on a persistent **cloud computer** (browser, filesystem, terminal) while the Electron desktop app (`Win11`, `macOS`, `Linux`; `~/.grokbot`, `%USERPROFILE%\.grokbot`) is a client. The desktop app's `grokbot://app/v1/prompt?id=<bot-id>&text=<msg>` deep link only **prefills** the composer (one-time confirm dialog; not sent until user presses Send), so it is **not** a headless wake driver.
- **Official Programmatic Wake (Routine Webhook Trigger):** Grok Bot routines support a **Webhook** trigger (`Routine → Webhook`: URL, key, `Authorization: Bearer <key>` header). `driver="grokbot-webhook"` POSTs `{"event": "aim-mail.wake", "agent_id", "message_ids", "count", "prompt", "mailbox_dir", "envelopes"}` to `--http-url` with `--webhook-key` (stored in `agents.json` `0600`, redacted `***` in CLI JSON). HTTP `2xx` = `DELIVERED` (async: envelope stays `claimed/` pending `reply`/`ack`); non-`2xx` or network error = `FAILED` (fail closed, attempts increment). Host-agnostic on Windows 11, WSL2, Linux, macOS; `amail agents --check` reports `READY` without POSTing (health checks never start routine runs).
- **Bot → Local A-Mail (`amail` CLI):** Enable **Settings → Computer → Execution on this computer** (`Ask every time` or `Always allow`) with the desktop app open; the app's `local-exec-daemon` lets the cloud Bot run `amail inbox <agent> --state active`, `amail read`, `amail reply`, and `amail ack` on the local Windows 11 or WSL machine. A routine instruction can direct the Bot to process the posted webhook envelope and reply via `amail` (requires `amail` on local `PATH`; `bin/amail.cmd`/`bin/amail.ps1` on Windows, `~/.local/bin/amail` on WSL/Linux).
- **Alternative (Bot-side MCP / Email):** Grok Bot supports MCP stdio on its *cloud* computer and remote Streamable HTTP MCP servers; a remote HTTP MCP bridge to `aim-mailbox` is out-of-scope for the zero-daemon design. The Bot's own `mail.grokbot.com` address + email routine trigger is another optional path.

### G. OpenAI Codex Desktop (`codex-desktop` + `install-hooks --harness codex` — `v0.3.5`, `#26`) & Codex CLI (`codex-cli`)
- **Headless CLI (`codex-cli`):** Runs `codex exec resume --json <id> <prompt>` (or `codex exec --json --add-dir <mailbox> <prompt>`).
- **Windows Store Desktop App (`OpenAI.Codex` MSIX `ChatGPT.exe` + embedded `codex-cli 0.171+` `app-server`):**
  1. **Exclusive Writer Lock Bypass (`codex queue` + `codex://threads/wake/<uuid>`):** Open Desktop threads hold `%USERPROFILE%\.codex\thread-writer-locks\<uuid>.lock` (`"thread already has an active writer"`), blocking `codex exec resume`. `driver="codex-desktop"` instead auto-discovers MSIX `codex.exe` (via `config.toml` `CODEX_CLI_PATH` / `Get-AppxPackage` with `0` `WindowsApps` parent-directory globbing), enqueues lock-free into `queue_1.sqlite` (`codex queue --thread <uuid> --message <prompt>`), and triggers `codex://threads/wake/<uuid>` (`chatgpt-desktop.exe --single-argument` / `cmd.exe /d /c start ""` with `cwd="/mnt/c"` from WSL2), which Electron handles with `isWakeOnlyLaunch=true` (zero window focus/navigation, works minimized in `~1.2s`–`1.5s`).
  2. **Win32 Extended-Path & WSL2 `9P` Session Resolution (`resolve_latest_codex_session()`):** Strips `\\?\` / `\\?\UNC\` prefixes stored by Codex Desktop in `state_5.sqlite` `threads.cwd`, falls back from `?mode=ro` to `?mode=ro&immutable=1` on WSL2 `9P` `-shm` `disk I/O error`, and scans newest `sessions/YYYY/MM/DD/rollout-*.jsonl` `session_meta` headers so uncheckpointed WAL threads resolve in `<2ms` across Windows 11 and WSL2. Note: draft conversations (`client-new-thread:*`) materialize a `threads` row only after one initial user prompt is sent (`CODEX_DESKTOP_UNAVAILABLE` skips pre-claim with `attempts=0` until materialized).
  3. **Windows Restricted Capability Sandbox (`cap_sid`) & Auto-Approved Host-Plane `aim_mail` Stdio MCP (`src/aim_mailbox/mcp_stdio.py`):** Under `[windows] sandbox = "elevated"` (`codex-windows-sandbox-service.exe`), `pwsh.exe` runs under a restricted capability SID (`cap_sid`) that cannot `stat` WSL2 `0700` Maildir directories (`FileExistsError: [WinError 183]`). `amail install-hooks --harness codex` non-destructively configures `[mcp_servers.aim_mail]` in `%USERPROFILE%\.codex\config.toml` with `default_tools_approval_mode = "approve"` (and `openWorldHint = false` / `destructiveHint = false` tool annotations in `mcp_stdio.py`), running on the full-trust Host plane outside `cap_sid` without pausing on UI approval banners. Note: Microsoft Store packages `OpenAI.Codex` under Windows DisplayName **`ChatGPT`** (`ChatGPT.exe` / `chatgpt-desktop.exe`), and attaches `config.toml` `[mcp_servers.*]` at app/thread start.

### H. Cursor & Windsurf Closed Panels (`command` / Lars GUI Vision Fallback)
- **Cursor Headless CLI:** `cursor-agent -p "<prompt>" --workspace <path> --output-format json` (`irm 'https://cursor.com/install?win32=true' | iex`) supports headless runs.
- **Closed Desktop GUI Panels (`Cursor` Composer, `Windsurf` Cascade):** Expose no external CLI/URI/HTTP endpoint to inject into an already-open sidebar chat. For persistent visible GUI sessions on these editors, the optional **Lars local vision + Win32 UIA driver** enforces a 4-gate safety sequence:
  1. Tag mail-enabled GUI chats with a unique sidebar prefix (`[MAIL:<agent>]`).
  2. Focus the app window and verify visually that no streaming/`Stop` indicator is active.
  3. Click `[MAIL:<agent>]` in the sidebar and **verify the active canvas header matches `[MAIL:<agent>]` before pasting** (abort on mismatch).
  4. Paste only a 4-word clipboard trigger (`Run: amail inbox`), press `Enter`, and visually verify turn start while real payloads stay in Maildir JSON (see [A-Mail Standardization & Skill Migration](aim-communicate-v2-migration.md)).
