# aim-mailbox — Engineering Handoff

> **Updated:** 2026-11-30T04:07:00-05:00
> **Updated by:** `aim-mailbox` (`agy` / Gemini 4 Carbon, session `b8a9ac8d-c90f-4ddb-931f-21b51d304b73`)
> **Priority Mission:** Maintain steady-state **Grade `A+`** A-Mail `v0.3.5` (`amail` / `aim-mail`, live on PyPI at `https://pypi.org/project/aim-mailbox/0.3.5/`) bidirectional Windows 11 ↔ WSL2 28-endpoint fleet post office (`11` drivers including `codex-desktop`, `dsh-desktop`, Antigravity Desktop Sidecar, and `wsl.exe --exec tmux` bridging), optionally inspect/prune `aim-social-studio` `dead=2!` envelopes or roll out `<2ms` turn-boundary hooks (`install-hooks`) / retention `gc` as Operator-directed, and ship `#16` (`events.jsonl` write-only feed) **only when** unheld after `aim-office` `#23`–`#30`.
> **Operator:** Brian Vasquez (`@BrianV1981`)

---

## 0. COMPLETED WORK (DO NOT REVISIT)

| Issue / PR | Work | Status |
|---|---|---|
| `aim-mailbox#1` (`v0.1.0`) | Core lock-free Maildir engine, 9 drivers, 13 CLI commands, dual-OS CI | ✅ RESOLVED (`28ee239`) |
| `aim-mailbox#2` (`v0.1.1`) | Symlink-safe POSIX `bin/aim-mail` launcher + E2E test | ✅ RESOLVED (`2edaedf`) |
| `aim-mailbox#3`–`#10` | Security (`0700`/`0600`, traversal block), NTFS/WSL2 lock hardening, hop bounds, `wait` vs `watch`, dispatcher isolation, active inbox / async `ack_required=False`, `opencode-http` `parts` schema, `aim-mail.cmd` exit code, fail-closed `--wake`, `operator_approved` gate | ✅ RESOLVED (`1b77c5a`..`8ded2b7`) |
| `aim-mailbox#11` (`v0.1.2`) | Real `tmux` `target-pane` (`=session:` vs `=session`), Windows UTF-8 subprocess capture & NTFS delete-pending lock retry, `agy-cli` opt-in docs, landscape audit (`hcom`, `amux`), `30/30` pytest, Win+Linux CI + `gitleaks` green | ✅ RESOLVED (`26114ff`, tag `v0.1.2`) |
| `aim-mailbox#12` | Advisory path/glob file leases | ✅ CLOSED `wontfix` (worktrees isolate edits) |
| `aim-skill-library#26`, `#27` (`PR #28`–`#30`) | `tmux_send.sh` count-delta + `mktemp` + DND guard + exact `=session:`, Linux+Windows CI + `gitleaks` green, `18/18` unittest | ✅ RESOLVED (`cbe08f2`) |
| Host Symlink & Mailbox | Gitignored `~/aim-connect/.gemini/skills/aim-communicate` symlinked; `~/.aim/mailbox` registrations updated (`aim-mailbox`, `aim-auditor`); roadmap triage logged in `memory-wiki/` | ✅ RESOLVED (`48f7d95`) |
| `aim-mailbox#15`, `#14`, `#13` (`v0.2.0`) | `inbox` filters (`--from`, `--thread-id`, `--priority`, `--query`, `--since`, `--limit`) + `gc` (`--done-days`, `--dead-days`, `--archive-dir`), priority lanes (`urgent\|normal\|low`) + `--coalesce-key` + `--low-batch-window`, `install-hooks` (`agy`, `codex`, `grok`, `opencode`, `generic`) + `<2ms` bash / `<10ms` `-S` empty-inbox `check` fast-path; OSS/paid moat comparison added to `README.md` | ✅ RESOLVED (`45aea39`..`73b09e9`, tag `v0.2.0`) |
| `aim-mailbox#17` (`v0.2.1`) | Dynamic project-scoped `--cwd` session resolution (`resolve_latest_agy_session()` in `drivers.py` filtering `nesting_depth=0, killed=0` across Win11/WSL2/POSIX `conversation_summaries.db`), `--clear-session-id`, `target=auto(cwd)`; `38/38` pytest, Win+Linux CI + `gitleaks` green | ✅ RESOLVED (`306aa92`, tag `v0.2.1`) |
| `aim-skill-library` `PR #34` (`v2.1`) & Live Win11+WSL2 Fleet Bridge | Merged `aim-communicate` `v2.1` (`b1dc653`), repaired Win11 NTFS skill junction (installing all 16 skills), synced all Win11+WSL2 skill roots (`agy`, `codex`, `grok`, `opencode`), installed live Win11 Sidecar (`C:\aim-mailbox`, `%USERPROFILE%\.aim\mailbox` shared via `AIM_MAILBOX_DIR`), and verified live 3-peer round-trip (`aim-connect` `8.8s`, `aim-auditor` `24.6s`, `joshua-win11` `34.1s`) | ✅ RESOLVED (`b1dc653`) |
| `aim-mailbox#18` (`v0.2.2`) | Cross-OS watcher host-affinity guard (`check_driver_host_affinity()` in `drivers.py` + pre-claim skip in `dispatcher.py` + `HOST_MISMATCH` / `SIDECAR_CONTEXT_REQUIRED` diagnostics in `cli.py`); `40/40` pytest + native Win11 Python 3.14 green, Win+Linux CI + `gitleaks` green | ✅ RESOLVED (`7d1a7fc`, tag `v0.2.2`) |
| Live Sidecar Reload & 18-Endpoint Fleet Enrollment | Fast-forwarded `C:\aim-mailbox`, respawned Win11 Sidecar, pruned 3 test `dead/` envelopes, verified `6.0s` live watch isolation (`attempts=0`), enrolled all `18` active fleet workspaces (`14` WSL2 `tmux` + `4` Win11 Desktop `auto(cwd)`), and symlinked `~/.aim/mailbox` + `tmux` global `AIM_MAILBOX_DIR` | ✅ RESOLVED (`808a7d2`) |
| `aim-mailbox#19` (`v0.3.0`), `aim-skill-library#35` (`PR #36`) & `aim-ecosystem` Sync (Epic `aim-joshua#181`) | Shipped first-class `amail` entrypoint/shims (`bin/amail{.cmd,.ps1}`, `~/.local/bin/amail`), `AGENTS.md` `§8c`, `describe` A-Mail metadata, and canonical `skills/aim-mail/SKILL.md` (`8f78f91`, tag `v0.3.0`, `41/41` pytest, CI green); promoted `aim-mail` & deprecated `aim-communicate` / retired `tmux_send.sh` across `aim-skill-library` (`043d462`, `16/16` unittest, CI green) + WSL2/Win11 skill roots (preserving local WIP); refreshed `aim-ecosystem/README.md` (`469c290`) | ✅ RESOLVED (`8f78f91` / `043d462` / `469c290`) |
| `aim-mailbox#20`, `#21`, `#22` (`v0.3.1`) & 2026 Landscape Audit | Audited OSS/commercial agent mailers (`Paperclip`, `Orchestrator.inc`, `mcp_agent_mail_rust`, `hcom`, `Agent Relay`, `Gas Town`, `A2A`, `AgentMail.to`), shelved 3 scope-creep candidates, shipped mechanical `--dnd` / `--no-dnd` + `--dnd-ttl` auto-expiry (`#20` @ `a71dc9b`) and live `amail agents --check [--json]` + `_sidecar_heartbeat.json` (`#21` @ `41a6b3b`, tag `v0.3.1`), updated `README.md` + `memory-wiki/` two-layer comparison matrix (`#22` @ `ef0fda2`, `47/47` pytest, Win+Linux CI + `gitleaks` green) | ✅ RESOLVED (`ef0fda2`, tag `v0.3.1`) |
| `aim-mailbox#23` (`v0.3.2`) | Bundled DeepSeek Harness Desktop (`dsh`) Cordis plugin (`src/aim_mailbox/dsh_plugin.py`), `amail install-hooks --harness dsh`, `driver="dsh-desktop"`, Host-plane `aim_mail` tool bypassing Windows `pwsh` ACL sandbox prompts, `_dsh_heartbeat.json`, `51/51` pytest, live Win11 `dsh-hmr` hot-load & `26.98s` E2E wake+reply round-trip (`25` endpoints) | ✅ RESOLVED (`7081f93`, tag `v0.3.2`) |
| `aim-mailbox#24` (`v0.3.3`) | Public repo redaction gate across all tracked files (`MAIL-012`), `amail reply --no-ack-required` (`BooleanOptionalAction`) + `<50ms` `agents --check` docs + `SKILL.md` sync + `v0.3.3 --latest` GitHub Release + `archive-fix/*` branch cleanup (`MAIL-013`), and `dsh-desktop` loopback/token/agentId confinement (`53/53` pytest, `aim-auditor` Pass 6 **certified `A+`**) | ✅ RESOLVED (`9ab23ba`, tag `v0.3.3`) |
| `aim-mailbox#25` (`v0.3.4`) & `aim-skill-library#40` | Bidirectional Windows 11 → WSL2 `wsl.exe --exec tmux` wake & `agents --check` bridge (`_resolve_tmux_prefix()`, `/mnt/<drive>/...` doorbell paths, zero-idle-spawn `WSL_TMUX_SESSION_OFFLINE` pre-claim guard, `54/54` pytest, CI `46227003475` + `gitleaks` `46227003470` green), merged `aim-skill-library#40` (`f3ddd99` DeepSeek vessel pack, CI `46226597769` green), enrolled `deepseek` (`26` endpoints, `19` `ONLINE`) | ✅ RESOLVED (`a7f618d`, tag `v0.3.4`) |
| `aim-mailbox#26` (`v0.3.5`) | OpenAI Codex Desktop (`ChatGPT.exe`) `driver="codex-desktop"` (`codex queue` + silent `codex://threads/wake/<uuid>` bypassing `thread-writer-locks`), Win32 `\\?\` normalization + WSL2 `9P` immutable SQLite / `rollout-*.jsonl` `auto(cwd)` resolution, auto-approved zero-dep Host-plane `aim_mail` stdio MCP (`src/aim_mailbox/mcp_stdio.py`, `default_tools_approval_mode="approve"` in `config.toml`), `58/58` pytest, Win+Linux CI + `gitleaks` green, enrolled `codex` (`28` endpoints, `21` `ONLINE`), live bidirectional Win11 ↔ WSL2 round-trip verified | ✅ RESOLVED (`096c6b7`, tag `v0.3.5`) |
| `aim-skill-library` `PR #42` (`#22`, `#23`, `#31`, `#33`, `#41`) & Canonical Skill Sync | Shipped `vessels/codex-desktop` (`11` skills incl. `aim-codex-context` + Windows-native `aim-handoff`), dual-OS PowerShell `.\aim.cmd` + `joshua_os` shared skills, `-Scope User\|Project` + PS 5.1 `py -3` stdin fix + `windows-latest` `pwsh`/PS 5.1 CI smoke, anti-`Escape` & email/brand redactions (`31/31` unittest, CI `46297190071` green, Pass 4 **Grade `A`**), synced `skills/aim-mail/SKILL.md` (`mcp__aim_mail__aim_mail`, `76020c6`) + all WSL2/Win11 skill roots | ✅ RESOLVED (`e58f840` / `76020c6`) |
| `aim-mailbox#27` (PyPI `v0.3.5`) | Added tag-driven `.github/workflows/release.yml` (`v*` version parity check, `python -m build`, `twine check`, clean-venv CLI smoke, OIDC Trusted Publishing `pypa/gh-action-pypi-publish@release/v1` under environment `pypi`, idempotent GitHub Release upload) + `CHANGELOG.md` `[0.3.5]`; published live to `https://pypi.org/project/aim-mailbox/0.3.5/` (`HTTP 200`, clean-venv `pip install aim-mailbox==0.3.5` `amail`/`aim-mail` `--help` `rc=0`, CI `46347198068` + `gitleaks` `46347198023` + `Release` `46347348922` green) | ✅ RESOLVED (`c32808c`, PyPI `0.3.5`) |

*(Keep this table consolidated. See `memory-wiki/log.md` and closed GitHub issues for full history — do not re-audit.)*

---

## 1. PROJECT IDENTITY

**A-Mail** (`aim-mailbox`, CLI `amail` / `aim-mail`, `v0.3.5`, MIT) is a pure-Python 3.10+ stdlib (`0` runtime pip dependencies, `0` daemons, `15` CLI subcommands, canonical skill `skills/aim-mail/SKILL.md`) local JSON Maildir post office, priority wake dispatcher, mechanical DND guard, live fleet health checker, and turn-hook installer across Linux, WSL2, macOS, and Windows 11 (`agy-desktop-sidecar`, `dsh-desktop`, `codex-desktop`, `agy-cli`, `opencode-http`, `grok-cli`, `codex-cli`, `vscode-chat`, `tmux`, `command`, `none`).

- **Repo, PyPI & Project Board:** `~/aim-mailbox` (`BrianV1981/aim-mailbox`, PyPI [`aim-mailbox` `0.3.5`](https://pypi.org/project/aim-mailbox/0.3.5/), GitHub Project `#15`: `26 Done`, `1 Todo [ON HOLD]`), `main` (`tag: v0.3.5`), Windows clone synced at `/mnt/c/aim-mailbox` (`C:\aim-mailbox`), user-bin symlinks at `~/.local/bin/{amail,aim-mail}`
- **Test Baseline:** `python3 -m pytest tests/ -v -W error::DeprecationWarning` (`58 passed` on Linux & Windows; `ubuntu-latest` + `windows-latest` CI + `gitleaks` green)
- **Live Shared Mailbox (`AIM_MAILBOX_DIR`):** `/mnt/c/Users/<WindowsUser>/.aim/mailbox` (`%USERPROFILE%\.aim\mailbox`, also symlinked at `~/.aim/mailbox` and exported in `tmux` global env) with **28 registered project-scoped endpoints** (`20` WSL2 `driver=tmux`, `4` Win11 `driver=agy-desktop-sidecar` `target=auto(cwd)`, `3` Win11 `driver=dsh-desktop` `target=auto(cwd)` (`deepseek`, `dsh-desktop`, `rea`), and `1` Win11 `driver=codex-desktop` `target=auto(cwd)` (`codex`, `%USERPROFILE%\codex`)), live Windows Sidecar (`locks/_sidecar_heartbeat.json`), live DeepSeek Harness Cordis bridge (`locks/_dsh_heartbeat.json`), and live Codex Host-plane `aim_mail` stdio MCP (`%USERPROFILE%\.codex\config.toml`)

### Your Knowledge Base
- `memory-wiki/index.md` — Project wiki index
- `memory-wiki/log.md` — Chronological engineering & live fleet test log
- `memory-wiki/pages/open-source-landscape.md` — Unbiased 2026 OSS/commercial audit, shelved scope-creep decisions & **§4 Explicit Non-Goals**
- `memory-wiki/pages/maildir-and-dispatcher-architecture.md` — Atomic JSON Maildir layout, `_sidecar_heartbeat.json` / `_dsh_heartbeat.json` & `--dnd` schemas
- `memory-wiki/pages/windows-11-and-cross-os-drivers.md` — Cross-OS wake driver matrix (`11` drivers), `auto(cwd)` mechanics, host-affinity, DSH Cordis & Codex MCP confinement
- `memory-wiki/pages/aim-communicate-v2-migration.md` — `v0.3.0` A-Mail standardization & `aim-communicate` deprecation

---

## 2. YOUR MISSION: STEADY-STATE `v0.3.5` (`A+` CERTIFIED) FLEET OPERATIONS & `#16` READINESS (WHEN UNHELD)

All `v0.1.0`–`v0.3.5` engineering & release issues (`#1`–`#15`, `#17`–`#27`), public PyPI publication (`pip install aim-mailbox==0.3.5` via OIDC Trusted Publishing), `aim-auditor` Pass 6 **`A+` certification** (`13/13` findings closed; `aim-skill-library` `codex-desktop` pack co-certified **Grade `A`** on Pass 4), and 28-endpoint bidirectional Windows 11 ↔ WSL2 fleet enrollment (across Antigravity Desktop, DeepSeek Harness Desktop, OpenAI Codex/`ChatGPT` Desktop, and WSL2 `tmux`) are **100% complete and live**. Stand by for Operator directives on fleet operations, inspecting/pruning `dead=2!` envelopes on `aim-social-studio`, enabling mechanical `--dnd` on live batch verticals, optional hook/GC rollout, future `v0.3.6+` tag releases, or unholding `aim-mailbox#16` once `aim-office` `#23`–`#30` are ready.

### Execution Queue (Operator-Directed Only)

#### 1️⃣ Optional Live Queue Hygiene & Batch DND Guards (If Operator Requests)
**Problem:** Live `amail agents --check` surfaced `dead=2!` quarantined envelopes on `aim-social-studio`, and live production verticals currently have `dnd` unset unless muted for an active batch.
**Fix:** Only if directed by the Operator, inspect `amail inbox aim-social-studio --state dead` (and prune via `amail gc --agent aim-social-studio --dead-days 0`), or enable mechanical DND during live batch runs via `amail register batch-worker --dnd [--dnd-ttl <sec>] --dnd-reason "live batch"`.
**Key files:** `$AIM_MAILBOX_DIR/agents.json`, `$AIM_MAILBOX_DIR/boxes/aim-social-studio/dead/`

#### 2️⃣ Optional Mid-Turn Hook & Maildir Retention `gc` Rollout (If Operator Requests)
**Problem:** Bidirectional cross-OS wakes now work out of the box in `v0.3.4` (`WSL2 → Win11` via `dsh-desktop` `/wake` in `0.34s` + Antigravity Sidecar `watch` in `1.5s`; `Win11 → WSL2 tmux` via `wsl.exe --exec tmux` in `~108ms` on both `--wake` and Sidecar `watch`). Optional `<2ms` turn-boundary hooks (`install-hooks --harness agy|grok|codex`) and scheduled `amail gc` remain available if mid-turn awareness or aged-receipt pruning is desired.
**Fix:** Only if directed by the Operator, install `<2ms` turn-boundary hooks (`amail install-hooks --harness agy|grok|codex --agent <id>`) or schedule weekly retention cleanup (`amail gc --done-days 14 --dead-days 30`).
**Key files:** `src/aim_mailbox/hooks.py`, `bin/amail`, `$AIM_MAILBOX_DIR/agents.json`

#### 3️⃣ `aim-mailbox#16` (`[ON HOLD]` — Unhold Only When `aim-office` `#23`–`#30` Complete)
**Problem:** `aim-office` will eventually need a single bounded audit stream (`$AIM_MAILBOX_DIR/events.jsonl`) to display live message flow, wake outcomes, and `dead/` alerts without polling 26+ `boxes/<agent>/*` subdirectories.
**Fix:** **Keep `#16` untouched until the Operator explicitly unholds it.** When unheld, emit non-fatal append-only JSONL records (`send`, `claim`, `wake_delivered`, `wake_failed`, `wake_deferred`, `ack`, `dead_letter`) to `$AIM_MAILBOX_DIR/events.jsonl` with bounded size rotation (`0o600`), NTFS lock-retry safety, **zero** new CLI subcommands (keep CLI `<= 15`), and **zero** socket/HTTP daemons.
**Key files:** `src/aim_mailbox/store.py`, `src/aim_mailbox/dispatcher.py`, `tests/test_store.py`

---

## 3. DETAILED ANALYSIS / BREAKDOWN

- **How Cross-OS Host-Affinity, Win11 → WSL2 `tmux` Bridging, `codex-desktop` Queue+Wake & `dsh-desktop` Confinement Work (`v0.2.2`–`v0.3.5`):**
  - `check_driver_host_affinity()` (`src/aim_mailbox/drivers.py`) runs inside `pulse_mailbox()` (`src/aim_mailbox/dispatcher.py`) **before** `reclaim_expired_claims()`, `acquire_agent_lock()`, or `claim_envelope()` whenever `dry_run=False`.
  - On Windows (`os.name == "nt"`): for `driver="tmux"`, `_resolve_tmux_prefix()` bridges via `wsl.exe --exec tmux` when cached `_probe_wsl_tmux_available()` succeeds (translating `<Drive>:\...` `mailbox_dir` paths to `/mnt/<drive>/...` inside `build_tmux_doorbell()`), spawns `0` `wsl.exe` processes when `unread == 0 and claimed == 0`, skips offline WSL2 `tmux` sessions pre-claim (`WSL_TMUX_SESSION_OFFLINE`, `attempts=0`), and falls back to `HOST_MISMATCH` on Windows hosts without WSL `tmux`. Pure-POSIX CLI/`command`/`agy-desktop-sidecar`/`dsh-desktop`/`codex-desktop` `cwd`/binaries still skip as `HOST_MISMATCH`.
  - On POSIX/WSL2 (`os.name != "nt"`): skips `driver="agy-desktop-sidecar"` when `ANTIGRAVITY_LS_ADDRESS` is unset (`SIDECAR_CONTEXT_REQUIRED`), skips Windows `<drive>:\` `cwd`/binary targets (`HOST_MISMATCH`) unless an existing local `binary` shim was explicitly passed (or WSL2 interop reaches MSIX `codex.exe` + `/mnt/c/Windows/System32/cmd.exe` for `codex-desktop`), and for `driver="dsh-desktop"` validates `_dsh_heartbeat.json` freshness + loopback-only `http_url` (`127.0.0.1` / `localhost` / `[::1]`) + non-symlink `aim-mailbox-bridge.token` basename (`DSH_BRIDGE_UNAVAILABLE` / `HOST_MISMATCH`).
  - For `driver="codex-desktop"` (`OpenAI.Codex` MSIX, displayed as **`ChatGPT`** / `ChatGPT.exe` on Windows 11): `resolve_latest_codex_session()` strips Win32 `\\?\` extended prefixes on `state_5.sqlite` `threads.cwd`, falls back from `?mode=ro` to `?mode=ro&immutable=1` on WSL2 `9P` `disk I/O error`, and scans newest `sessions/YYYY/MM/DD/rollout-*.jsonl` `session_meta` headers for uncheckpointed WAL threads (`CODEX_DESKTOP_UNAVAILABLE` skips pre-claim with `attempts=0` on unmaterialized drafts). Dispatch runs `codex queue --thread <uuid> --message <prompt>` + `codex://threads/wake/<uuid>` (`isWakeOnlyLaunch=true`, `~1.24s`), while `src/aim_mailbox/mcp_stdio.py` (`[mcp_servers.aim_mail]` with `default_tools_approval_mode = "approve"` and `openWorldHint = false`) runs on the Host plane outside Codex's restricted `cap_sid` sandbox.
  - Inside `src/aim_mailbox/dsh_plugin.py`, `SAFE_AGENT_ID` (`sanitizeAgentId()`) + `path.resolve(boxesRoot, safeId, "unread")` confinement + cross-workspace fallback isolation prevent `agents.json` path traversal in `agent/pre-step`.
  - `_evaluate_wake_exit_code()` (`src/aim_mailbox/cli.py`) fails closed (`rc=2`) on `DND_ACTIVE`, `HOST_MISMATCH`, `SIDECAR_CONTEXT_REQUIRED`, `DSH_BRIDGE_UNAVAILABLE`, `CODEX_DESKTOP_UNAVAILABLE`, and `WSL_TMUX_SESSION_OFFLINE` unless `--allow-deferred` is passed, supports both `--ack-required` and `--no-ack-required` on `send` and `reply`, and keeps `PASSIVE_DRIVER` (`driver=none`) strictly `rc=2` even under `--allow-deferred`.
- **How Mechanical `--dnd` (`#20`) & `amail agents --check` (`#21`, `<50ms` on POSIX `ext4`) Work:**
  - `is_agent_dnd()` (`src/aim_mailbox/store.py`) evaluates `dnd` + optional UTC `dnd_until` (`--dnd-ttl <sec>`); once `now >= dnd_until`, DND auto-expires without manual cleanup. `pulse_mailbox()` skips active DND targets pre-claim (`attempts=0`).
  - `watch_mailbox()` writes `locks/_sidecar_heartbeat.json` each cycle, and the DSH Cordis plugin writes `locks/_dsh_heartbeat.json` every `5s`. `inspect_fleet_health()` pairs a single `tmux list-panes -a` call with `host_os` + confinement-verified Sidecar/DSH heartbeats and `os.scandir` `unread`/`claimed`/`done`/`dead` counts.
- **Design Notes for `#16` (`events.jsonl`) When Unheld:**
  - Because Windows 11 Sidecar/DSH and WSL2 agents share `$AIM_MAILBOX_DIR` over `9P`/NTFS, appending and rotating `events.jsonl` **must** acquire a lightweight lock (`locks/_events.lock.json` via existing atomic lock helpers in `store.py`) and wrap all `open`/`os.replace` operations in `try ... except OSError:` so event-feed contention can **never** abort envelope delivery, claim, or ACK transitions.
  - Do **not** add a `tail` subcommand (`COMMAND_HANDLERS` is already at the `15`-command ceiling!).

---

## 4. IMPLEMENTATION STRATEGY

1. On Inquiries or status checks, obey `AGENTS.md` §2 (YOLO Restraint): answer empirically and **STOP** without modifying files.
2. If directed to unhold and implement `#16` (or any new issue `<N>`):
   - Claim on board: `./aim projects in-progress <N>`
   - Spawn isolated worktree: `./aim fix <N>` and execute all edits/tests inside `workspace/issue-<N>`.
   - Write TDD tests covering Linux + simulated/native Windows NTFS lock contention, run `python3 -m pytest tests/ -v -W error::DeprecationWarning`, surgically stage explicit paths, commit (`Closes #<N>`), promote (`../../aim promote --yes`), prune remote/local archive branches, move board item to `Done`, verify green GitHub Actions CI + `gitleaks`, and sync `/mnt/c/aim-mailbox` + respawn Windows Sidecar / reinstall DSH plugin if runtime modules changed.

---

## 5. THE CRITICAL TRAPS & WARNINGS

> **⚠️ EPISTEMIC / OPERATIONAL WARNINGS**
> - **WSL2 → WINDOWS SUBPROCESS STDIN & `WM_SETTINGCHANGE` HANGS:** Whenever invoking `/mnt/c/Python314/python.exe` or `/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe` from WSL2, **ALWAYS** append `< /dev/null` (and `-NoLogo -NoProfile -NonInteractive` for PowerShell), and modify Windows User env vars via `Set-ItemProperty -Path "HKCU:\Environment"` rather than `[Environment]::SetEnvironmentVariable(..., "User")` (which broadcasts `WM_SETTINGCHANGE` and can block on unresponsive GUI windows).
> - **SIDECAR IN-MEMORY MODULE CACHE & POWERSHELL SELF-KILL TRAP:** Updating `/mnt/c/aim-mailbox` via `git pull` does **not** reload Python modules inside the already-running `C:\Python314\python.exe -u sidecar_runner.py` process. When stopping it via PowerShell `Get-CimInstance Win32_Process`, filter `Name -eq 'python.exe' -and CommandLine -like '*sidecar_runner.py*'` (otherwise `powershell.exe` matches its own `-Command` string and kills itself after stopping Python!)—`restart_policy: on-failure` respawns the Sidecar within ~2s (verify via `amail agents --check`).
> - **`pathlib.Path` & CROSS-OS BINARY TRAP IN TESTS:** On Python 3.12+, instantiating `Path(...)` while `os.name` is monkeypatched to the opposite OS raises `NotImplementedError`. Always use `os.path.isfile()`/`os.path.basename()`/`os.scandir()` in cross-OS helpers, scope `os.name` monkeypatches inside `with monkeypatch.context() as mp:`, and use bare binary names (not `/posix_only_path`) in E2E tests meant to test `OFFLINE` on both Linux and `windows-latest` CI.
> - **REAL `tmux` TEST TRAP & NON-AGENT SESSIONS:** Any test invoking real `tmux` **MUST** unset `TMUX`, set an isolated `TMUX_TMPDIR`, and verify `#{socket_path}` is inside `TMUX_TMPDIR` before `tmux kill-server`. Never enroll service/scratch `tmux` sessions (`aim-connect-workspace`, `aim-facelift-proto`, `aim-social-ui`) in `agents.json`.
> - **CODEX DESKTOP (`ChatGPT.exe`) NAMING, `.cmd` QUOTE-TOGGLE & `9P` WAL TRAPS:** OpenAI's Microsoft Store Codex app has MSIX identity `OpenAI.Codex` (`WindowsApps` parent listing is ACL-denied; read `CODEX_CLI_PATH` in `config.toml` or `Get-AppxPackage`) while its Windows 11 app/process name is **`ChatGPT`** (`ChatGPT.exe` / `chatgpt-desktop.exe`). Keep `codex-desktop` wake prompts free of `<`/`>` and odd `\"` counts so `.cmd` shims never trigger `cmd.exe` redirection, and always pair WSL2 `9P` SQLite reads with `?mode=ro&immutable=1` + `sessions/YYYY/MM/DD/rollout-*.jsonl` fallback.
> - **LIVE SIDECAR SUB-250ms CLAIM RACE & PYPI RELEASE PARITY:** When the live Windows 11 Sidecar (`1.5s` `watch` with `wsl.exe --exec tmux`) claims and delivers an unread `tmux` envelope within `~215ms` of `send`/`reply --wake`, atomic `os.replace()` prevents double-delivery (`status="DELIVERED"`, `attempts=1`) while the caller's own `pulse_mailbox()` sees `dispatched=[]` (`[WAKE_FAIL]`)—always inspect `amail inbox <target> --state active` before assuming delivery failed. For future PyPI releases (`.github/workflows/release.yml`), keep `pyproject.toml`, `VERSION`, `src/aim_mailbox/__init__.py` (`__version__`), and `CHANGELOG.md` (`## [X.Y.Z]`) strictly aligned before pushing tag `vX.Y.Z`.
> - **PUBLIC REPO REDACTION GATE & NON-GOALS:** Never commit `/home/<user>`, `C:\Users\<user>`, `/mnt/c/Users/<user>`, personal emails, or private vertical names in **any** tracked file (`test_no_hardcoded_host_paths_in_repo` + CI enforce this across `git ls-files`). Keep `0` runtime deps, `0` daemons, `0` SQLite mailbox files, and `<= 15` CLI subcommands.

---

## 6. KEY PATHS

- `src/aim_mailbox/store.py` — Atomic Maildir JSON store, `--dnd`/`--dnd-ttl`, `count_box_states()`, watcher & DSH heartbeats, filters & `gc`
- `src/aim_mailbox/drivers.py` — 11 wake drivers, `resolve_latest_agy_session()`, `resolve_latest_dsh_session()`, `resolve_latest_codex_session()`, `_validate_dsh_heartbeat_confinement()`, `check_driver_host_affinity()`, `inspect_fleet_health()`
- `src/aim_mailbox/mcp_stdio.py` — Zero-dep pure-stdlib Host-plane `aim_mail` JSON-RPC 2.0 stdio MCP server (`openWorldHint=False`, pinned `--mailbox-dir`, allowlisted subcommands)
- `src/aim_mailbox/dsh_plugin.py` — Bundled zero-dep Node ESM Cordis plugin (`aim-mailbox-plugin/index.js`, `SAFE_AGENT_ID` confinement, Host-plane `aim_mail` tool, `/wake` loopback bridge)
- `src/aim_mailbox/dispatcher.py` — `pulse_mailbox()` / `watch_mailbox()`, pre-claim host-affinity & `DND_ACTIVE` skips, heartbeat emission, priority/coalesce gates
- `src/aim_mailbox/hooks.py` & `_fast_check.py` — Cross-harness `install-hooks` (`agy`, `codex` `[mcp_servers.aim_mail]`, `grok`, `dsh`, `opencode`, `generic`) & `<10ms` empty check
- `src/aim_mailbox/cli.py` & `bin/{amail,aim-mail}` — 15-verb CLI, `reply --no-ack-required`, `agents --check`, `_evaluate_wake_exit_code()`, & `<2ms` bash check fast-path
- `skills/aim-mail/SKILL.md` — Canonical A-Mail agent skill (`mcp__aim_mail__aim_mail` + `aim_mail`, synced across WSL2 & Windows 11 skill roots)
- `.github/workflows/release.yml` — Tag-driven (`v*`) PyPI OIDC Trusted Publishing (`environment: pypi`) + GitHub Release artifact workflow
- `tests/` — 58 unit + E2E pytest tests (`test_store.py`, `test_drivers_and_dispatcher.py`, `test_cli_e2e.py`)
- `/mnt/c/aim-mailbox` — Synced Windows 11 clone (`v0.3.5`) used by `C:\Python314\python.exe` Sidecar, Codex `mcp_stdio.py`, & DSH `aim_mail` tool
- `/mnt/c/Users/<WindowsUser>/.aim/mailbox` (`~/.aim/mailbox` symlink) — Shared Windows 11 + WSL2 live Maildir (`28` endpoints in `agents.json`)

---

## 7. THE FULL PICTURE / WHAT COMES AFTER

| Phase | Target | Gate |
|---|---|---|
| Live Fleet & PyPI (`v0.3.5`, Active) | 28 cross-OS endpoints (`20` WSL2 `tmux` + `4` Win11 Sidecar `auto(cwd)` + `3` Win11 `dsh-desktop` `auto(cwd)` + `1` Win11 `codex-desktop` `auto(cwd)`), bidirectional Win11 ↔ WSL2 wakes, public PyPI package (`pip install aim-mailbox==0.3.5`) | ✅ Live (`58/58` pytest, dual-OS CI + `gitleaks` + `Release` green, PyPI & GitHub Release `v0.3.5` `Latest`) |
| Optional WSL2 Wake/Hook & Hygiene | Operator-directed `aim-social-studio` `dead=2!` cleanup, batch `--dnd`, `install-hooks`, or WSL2 `cron` `pulse`/`gc` | Zero idle RAM, `<2ms` empty-inbox hook latency |
| Deferred (`On Hold`) | `#16` (`events.jsonl` bounded write-only feed, `<= 15` CLI verbs, no daemon/`tail`) | Blocked until `aim-office` `#23`–`#30` are ready |

---

## 8. OPERATOR PREFERENCES

- Follow `AGENTS.md`: strict `./aim fix` worktrees for code, `./aim projects` board sync, TDD with empirical proof, surgical `git add <paths>`, A-Mail (`amail`) sole inter-agent transport (`§8c`), Inquiry restraint (never modify files unprompted on questions), and final `🔊` plain-English spoken summary on every reply.
- Keep `aim-mailbox` zero-daemon, pure-stdlib, `<= 15` subcommands, redacted across all tracked files, and Windows 11 NTFS ↔ WSL2 `/mnt/c` safe.

---

## 9. IMMEDIATE NEXT STEPS

1. Verify clean baseline & live fleet health: `python3 -m pytest tests/ -v -W error::DeprecationWarning && amail agents --check && ./aim projects board`
2. Await Operator directive (e.g., inspecting/pruning `dead=2!` on `aim-social-studio`, enabling `--dnd` on live batch verticals, WSL2 `install-hooks` / `pulse` timer setup, or unholding `#16` once `aim-office` `#23`–`#30` land).
