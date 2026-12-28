# aim-mailbox — Engineering Handoff

> **Updated:** 2026-12-28T19:00:00Z
> **Updated by:** `agy` (`aim-mailbox`)
> **Priority Mission:** Receive `aim-auditor` Pass 8 delta re-audit **`A+` re-certification** (after closing all EGM/Pass 7 issues `#33`–`#36` / `MAIL-014`–`MAIL-020` at `d734e78` with 100% green CI + `gitleaks`), then complete **`aim-mailbox#30`** live E2E for the merged **`muse-cli`** wake driver (blocked only on Meta device sign-in) while maintaining steady-state **A-Mail `v0.3.5`** (`amail` / `aim-mail`, PyPI `0.3.5`; ready to cut `v0.3.6` after Pass 8 `A+`) and the **live 33-endpoint / 13-driver Windows 11 ↔ WSL2 fleet**. Keep the moat: `0` runtime pip deps, `0` daemons, `<= 15` CLI subcommands. `#29` is closed out of scope; `#31` is a macOS follow-up; `#16` remains `On Hold`.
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
| `aim-skill-library` `PR #34` (`v2.1`) & Live Win11+WSL2 Fleet Bridge | Merged `aim-communicate` `v2.1` (`b1dc653`), repaired Win11 NTFS skill junction, synced all Win11+WSL2 skill roots, installed live Win11 Sidecar (`C:\aim-mailbox`, shared `AIM_MAILBOX_DIR`), verified live 3-peer round-trip | ✅ RESOLVED (`b1dc653`) |
| `aim-mailbox#18` (`v0.2.2`) | Cross-OS watcher host-affinity guard (`check_driver_host_affinity()` in `drivers.py` + pre-claim skip in `dispatcher.py` + `HOST_MISMATCH` / `SIDECAR_CONTEXT_REQUIRED` diagnostics in `cli.py`); `40/40` pytest + native Win11 Python 3.14 green, Win+Linux CI + `gitleaks` green | ✅ RESOLVED (`7d1a7fc`, tag `v0.2.2`) |
| Live Sidecar Reload & 18-Endpoint Fleet Enrollment | Fast-forwarded `C:\aim-mailbox`, respawned Win11 Sidecar, pruned 3 test `dead/` envelopes, verified `6.0s` live watch isolation (`attempts=0`), enrolled all `18` active fleet workspaces, symlinked `~/.aim/mailbox` + `tmux` global `AIM_MAILBOX_DIR` | ✅ RESOLVED (`808a7d2`) |
| `aim-mailbox#19` (`v0.3.0`), `aim-skill-library#35` (`PR #36`) & `aim-ecosystem` Sync (Epic `aim-joshua#181`) | Shipped first-class `amail` entrypoint/shims (`bin/amail{.cmd,.ps1}`, `~/.local/bin/amail`), `AGENTS.md` `§8c`, `describe` A-Mail metadata, canonical `skills/aim-mail/SKILL.md` (`8f78f91`, tag `v0.3.0`, `41/41` pytest, CI green); promoted `aim-mail` & deprecated `aim-communicate` across `aim-skill-library` (`043d462`) + roots; refreshed `aim-ecosystem/README.md` (`469c290`) | ✅ RESOLVED (`8f78f91` / `043d462` / `469c290`) |
| `aim-mailbox#20`, `#21`, `#22` (`v0.3.1`) & 2026 Landscape Audit | Audited OSS/commercial agent mailers, shelved 3 scope-creep candidates, shipped mechanical `--dnd` / `--no-dnd` + `--dnd-ttl` auto-expiry (`#20` @ `a71dc9b`), live `amail agents --check [--json]` + `_sidecar_heartbeat.json` (`#21` @ `41a6b3b`, tag `v0.3.1`), updated `README.md` + `memory-wiki/` comparison matrix (`#22` @ `ef0fda2`, `47/47` pytest, CI + `gitleaks` green) | ✅ RESOLVED (`ef0fda2`, tag `v0.3.1`) |
| `aim-mailbox#23` (`v0.3.2`) | Bundled DeepSeek Harness Desktop (`dsh`) Cordis plugin (`src/aim_mailbox/dsh_plugin.py`), `amail install-hooks --harness dsh`, `driver="dsh-desktop"`, Host-plane `aim_mail` tool bypassing Windows `pwsh` ACL prompts, `_dsh_heartbeat.json`, `51/51` pytest, live Win11 `dsh-hmr` hot-load & `26.98s` E2E round-trip (`25` endpoints) | ✅ RESOLVED (`7081f93`, tag `v0.3.2`) |
| `aim-mailbox#24` (`v0.3.3`) | Public repo redaction gate across all tracked files (`MAIL-012`), `amail reply --no-ack-required` (`BooleanOptionalAction`) + `<50ms` `agents --check` docs + `SKILL.md` sync + `v0.3.3` GitHub Release + `archive-fix/*` cleanup (`MAIL-013`), `dsh-desktop` loopback/token/agentId confinement (`53/53` pytest, `aim-auditor` Pass 6 **certified `A+`**) | ✅ RESOLVED (`9ab23ba`, tag `v0.3.3`) |
| `aim-mailbox#25` (`v0.3.4`) & `aim-skill-library#40` | Bidirectional Win11 → WSL2 `wsl.exe --exec tmux` wake & `agents --check` bridge (`_resolve_tmux_prefix()`, `/mnt/<drive>/...` doorbell paths, zero-idle-spawn `WSL_TMUX_SESSION_OFFLINE` pre-claim guard, `54/54` pytest, CI + `gitleaks` green), merged `aim-skill-library#40` (`f3ddd99` DeepSeek vessel pack), enrolled `deepseek` | ✅ RESOLVED (`a7f618d`, tag `v0.3.4`) |
| `aim-mailbox#26` (`v0.3.5`) | OpenAI Codex Desktop (`ChatGPT.exe`) `driver="codex-desktop"` (`codex queue` + silent `codex://threads/wake/<uuid>` bypassing `thread-writer-locks`), Win32 `\\?\` normalization + WSL2 `9P` immutable SQLite / `rollout-*.jsonl` `auto(cwd)` resolution, auto-approved zero-dep Host-plane `aim_mail` stdio MCP (`src/aim_mailbox/mcp_stdio.py`), `58/58` pytest, CI + `gitleaks` green, enrolled `codex`, live bidirectional Win11 ↔ WSL2 round-trip | ✅ RESOLVED (`096c6b7`, tag `v0.3.5`) |
| `aim-skill-library` `PR #42` & Canonical Skill Sync | `vessels/codex-desktop` pack, dual-OS PowerShell `.\aim.cmd`, `-Scope User\|Project` + PS 5.1 `py -3` stdin fix + `windows-latest` CI smoke, redactions (`31/31` unittest, CI green, Pass 4 **Grade `A`**), synced `skills/aim-mail/SKILL.md` (`76020c6`) + WSL2/Win11 skill roots | ✅ RESOLVED (`e58f840` / `76020c6`) |
| `aim-mailbox#27` (PyPI `v0.3.5`) | Tag-driven `.github/workflows/release.yml` (version parity, build, `twine check`, clean-venv CLI smoke, OIDC Trusted Publishing under `environment: pypi`, GitHub Release upload) + `CHANGELOG.md` `[0.3.5]`; live PyPI `aim-mailbox==0.3.5` verified, CI + `gitleaks` + Release green | ✅ RESOLVED (`c32808c`, PyPI `0.3.5`) |
| `aim-mailbox#28` (`grokbot-webhook`) & Live Win11/WSL2 E2E | Added `driver="grokbot-webhook"` (`POST <routine-webhook-url>` JSON payload + `Authorization: Bearer <key>`, `2xx = DELIVERED`, async `claimed/` semantics, host-agnostic), `validate_webhook_url()`/`validate_webhook_key()`, redacted `webhook_key`, probe-free `READY` health, docs/tests (`64/64` pytest, CI + `gitleaks` green); installed/signed Grok Bot desktop `1.13.1`, created `A-Mail Wake` routine webhook, set local execution `always`, enrolled `grok-bot`, verified live Windows + WSL2 `send --wake` → webhook `200` → local `amail reply/ack` round-trips | ✅ RESOLVED (`de611ab` / wiki `5b96389`) |
| `aim-mailbox#29` (Design Issue) | GitHub Issues cloud mailbox / `aim-chalkboard` revival design; draft design page/comment removed and issue closed | ✅ CLOSED `not planned` — out of scope ("amail is amail") |
| `aim-mailbox#32` (Windows launcher/UTF-8 bug) | Added `--body-file <path>`/`--body-file -` (strict UTF-8 stdin, 1 MiB cap) to `send`/`reply`; UTF-8 stdin/stdout/stderr + `-X utf8`/`PYTHONUTF8=1` in all shims; `bin\amail.ps1` `@args` safe splatting; legacy `.cmd` documented single-line ASCII only; Linux + Windows TDD; installed native editable `amail.exe`/`aim-mail.exe` on Win11, prepended Scripts dir to User PATH via `Set-ItemProperty`, removed stale `.cargo\bin\amail*.cmd` shims | ✅ RESOLVED (`ff35247`, wiki `2c2e5d2`, `70` pytest Linux / `69 passed, 1 skipped` local Win11, CI + `gitleaks` green, issue closed Done) |
| `aim-mailbox#30` (`muse-cli`, code merged) | Added `driver="muse-cli"` (`13` drivers): `muse exec --json --max-model-steps 12 [--disable-approval when dangerously_skip_permissions] [--session-id] <prompt>`, `resolve_latest_muse_session()` (read-only `session-index.db`, Win32 `\\?\` + `/mnt/<drive>` normalization, immutable fallback), JSONL session-id capture, host-affinity, `READY`/`OFFLINE` health, docs, CI + `gitleaks` green. Installed Muse Code `1.5.1` on Win11 + WSL2; enrolled `muse-win11` + `muse-wsl` | 🟡 CODE MERGED (`1bc10da`) / **LIVE E2E BLOCKED ON META DEVICE SIGN-IN** — board `In Progress` |
| `aim-mailbox#33`–`#36` (EGM + Pass 7 `MAIL-014`–`MAIL-020`) | Full security/broker confinement (`#33` `6839376`), atomic locks/Maildir staging/scaling (`#34` `bdd3eae`), lazy `__init__`/fast-path/PEP 639 wheel/Windows shims/CI hardening (`#35` `ba9ef40`, `be37fc4`), AGY `1.5.13+` ellipsized `tmux` verify + `muse-cli`/`host_os`/docs + Python 3.10 `os.path` fix + zero stale `archive-fix/*` branches (`#36` `f81f95c`, `fc47f53`, `d734e78`); `77/77` pytest, CI `52363077544` + `gitleaks` `52363077597` 100% green | ✅ RESOLVED (`d734e78`, Pass 8 re-audit dispatched) |
| `aim-mailbox#31` (macOS follow-up) | `test(drivers): verify muse-cli wake driver on macOS (follow-up to #30)` | 📋 OPEN (`#31`, enhancement, **not on Project `#15` board**) |

*(Keep this table consolidated. See `memory-wiki/log.md` and closed GitHub issues for full history — do not re-audit.)*

---

## 1. PROJECT IDENTITY

**A-Mail** (`aim-mailbox`, CLI `amail` / `aim-mail`, `v0.3.5` on PyPI, unreleased commits on `main` since `v0.3.5`, MIT) is a pure-Python 3.10+ stdlib (`0` runtime pip dependencies, `0` daemons, `15` CLI subcommands, canonical skill `skills/aim-mail/SKILL.md`) local JSON Maildir post office, priority wake dispatcher, mechanical DND guard, live fleet health checker, and turn-hook installer across Linux, WSL2, macOS, and Windows 11 (`13` driver entries: `agy-desktop-sidecar`, `dsh-desktop`, `codex-desktop`, `grokbot-webhook`, `agy-cli`, `opencode-http`, `grok-cli`, `muse-cli`, `codex-cli`, `vscode-chat`, `tmux`, `command`, `none`).

- **Open Issues (`2026-12-26`, 3 total; `gh issue list --repo BrianV1981/aim-mailbox --state open --limit 50 --json number,title,labels` + `./aim projects board`):**
  - **`#30`** — `feat(drivers): add muse-cli headless wake driver (Meta Muse Code CLI) for Windows 11 + WSL2/Linux` — code merged (`1bc10da`), board says **In Progress**; blocked on Muse device sign-in for live E2E.
  - **`#31`** — `test(drivers): verify muse-cli wake driver on macOS` — open, **not yet on the project board** (no macOS host available).
  - **`#16`** — `[ON HOLD] feat(events): emit bounded events.jsonl feed for dashboard integration` — intentionally deferred pending `aim-office` `#23`–`#30`.
  - **Project `#15` board:** `35` items = `33 Done`, `1 In Progress` (`#30`), `1 Todo` (`#16`); `#31` is absent from the board.
- **Repo, PyPI & Project Board:** `~/aim-mailbox` (`BrianV1981/aim-mailbox`, PyPI [`aim-mailbox` `0.3.5`](https://pypi.org/project/aim-mailbox/0.3.5/)), `main` at code `d734e78` (unreleased `grokbot-webhook`, `muse-cli`, `#32`, and `#33`–`#36` hardening since `v0.3.5`); Windows clone synced at `/mnt/c/aim-mailbox` (`C:\aim-mailbox`); POSIX user-bin symlinks at `~/.local/bin/{amail,aim-mail}`; zero local/remote `archive-fix/*` branches.
- **Windows Native Entrypoint:** editable install via `pip install --user -e C:\aim-mailbox` created `amail.exe` / `aim-mail.exe` under `%APPDATA%\Python\Python314\Scripts`; that dir was prepended to User PATH via `Set-ItemProperty` (no `WM_SETTINGCHANGE` broadcast); stale `.cargo\bin\amail.cmd` / `aim-mail.cmd` shims were removed. `where amail` resolves native `amail.exe` first.
- **Test Baseline:** `python3 -m pytest tests/ -q -W error::DeprecationWarning` → `77 passed` on Linux; GitHub Actions `CI` (`52363077544`: `ubuntu-latest` Py 3.10/3.12/3.13 + `windows-latest` Py 3.12, clean-wheel smoke, `bash -n`, `node --check`, public redaction gate) and `gitleaks` (`52363077597`) 100% green on `d734e78`.
- **Live Shared Mailbox (`AIM_MAILBOX_DIR`):** `/mnt/c/Users/<WindowsUser>/.aim/mailbox` (`%USERPROFILE%\.aim\mailbox`, symlinked at `~/.aim/mailbox` and exported in `tmux` global env) with **33 registered endpoints** (`20` WSL2 `driver=tmux`, `4` Win11 `driver=agy-desktop-sidecar`, `3` Win11 `driver=dsh-desktop`, `1` Win11 `driver=codex-desktop`, `1` `driver=grokbot-webhook` (`grok-bot`, `READY`), plus new `muse-wsl` and `muse-win11` (`driver=muse-cli`)), live Windows Sidecar (`locks/_sidecar_heartbeat.json`; pid `51652` last verified), DSH Cordis bridge, and Codex Host-plane stdio MCP.
- **Muse Code Live State:** Muse Code `1.5.1` installed on WSL/Linux (`~/.local/bin/muse`) and Windows 11 (`%LOCALAPPDATA%\Programs\muse\muse.cmd`, native `muse-bin-1.5.1-R11278.1.exe`). Registered `muse-wsl` (`~/.local/bin/muse`, cwd `~/muse-workspace`) and `muse-win11` (`C:\Users\<WindowsUser>\AppData\Local\Programs\muse\muse.cmd`, cwd `C:\Users\<WindowsUser>\muse-workspace`). **Not yet authenticated**: no `META_API_KEY`; prior device-login codes expired. `amail agents --check` from WSL: `muse-wsl` `READY`, `muse-win11` `REMOTE_HOST` (expected host-affinity).
- **Grok Bot Live State:** Grok Bot desktop `1.13.1` installed on Windows 11, signed in (`localToolPermission: "always"`), `A-Mail Wake` routine with Webhook trigger, local-exec daemon connected; Windows + WSL2 `sender --wake` → webhook `200` → local `amail inbox/reply/ack` round-trips verified (`~24s` WSL2).

### Your Knowledge Base
- `memory-wiki/index.md` — Project wiki index
- `memory-wiki/log.md` — Chronological engineering, architecture research & live fleet log (newest: `#32` Windows launcher/UTF-8 fix + `#30`/`#31` open-issue snapshot)
- `memory-wiki/pages/open-source-landscape.md` — Unbiased 2026 OSS/commercial audit, shelved scope-creep decisions & **§4 Explicit Non-Goals**
- `memory-wiki/pages/maildir-and-dispatcher-architecture.md` — Atomic JSON Maildir layout, `_sidecar_heartbeat.json` / `_dsh_heartbeat.json` & `--dnd` / `webhook_key` schemas
- `memory-wiki/pages/windows-11-and-cross-os-drivers.md` — Cross-OS wake driver matrix (`13` drivers incl. `muse-cli`), Grok Bot `grokbot-webhook` (`F2`), Muse/Ollama scope (`F3`), `#32` Windows launcher/UTF-8 section (`I`), `auto(cwd)` mechanics, host-affinity, DSH Cordis & Codex MCP confinement
- `memory-wiki/pages/vision-and-positioning.md` — `aim-chalkboard` lineage + why `#29` GitHub Issues cloud bridge was closed out of scope
- `memory-wiki/pages/aim-communicate-v2-migration.md` — `v0.3.0` A-Mail standardization & `aim-communicate` deprecation

---

## 2. YOUR MISSION: `#30` MUSE CLI LIVE E2E + STEADY-STATE `v0.3.5` / 13-DRIVER FLEET

All `v0.1.0`–`v0.3.5` engineering/release issues (`#1`–`#15`, `#17`–`#27`), public PyPI `0.3.5`, `aim-auditor` Pass 6 **`A+`**, the `33`-endpoint fleet, `#28` `grokbot-webhook`, `#29` (closed out of scope), and `#32` Windows launcher/UTF-8 fix are **complete**. The active Operator-directed next work is finishing **`#30`** — the `muse-cli` driver code is merged (`1bc10da`) and both Windows 11 + WSL2 endpoints are installed/registered, but live wake/reply/ack E2E is blocked on Meta device sign-in. Keep the open issue list accurate: **`#30` (`In Progress`), `#31` (open, not on board), `#16` (`On Hold`)**.

### Execution Queue (in order)

#### 1️⃣ `aim-mailbox#30` — Muse CLI Live Sign-In & E2E (`In Progress`, board `In Progress`)
**Problem:** `muse-cli` driver (`1bc10da`) and both installs (`Muse Code 1.5.1`) are live, but neither installation is authenticated: no `META_API_KEY` is set and the 2026-12-19 device-login codes expired. Until sign-in, `amail send --wake` to `muse-wsl`/`muse-win11` will fail at `muse exec` (not delivered).
**Fix:**
1. Initiate fresh device login on **WSL/Linux**: `~/.local/bin/muse login` (prints `https://auth.meta.com/oauth/device/?code=...` and waits). On **Windows 11**, run the native binary with redirected output (the `.cmd` launcher can appear silent/non-flushing in non-interactive PowerShell): `C:\Users\<WindowsUser>\AppData\Local\Programs\muse\muse-bin-1.5.1-R11278.1.exe login` via `Start-Process -RedirectStandardOutput ... -RedirectStandardError ... -WindowStyle Hidden`, or run `muse.cmd login` in an interactive PowerShell window. Ask the Operator to approve both fresh URLs/codes.
2. Verify `muse auth`/login persistence and run an E2E:
   - WSL: `amail send --from aim-mailbox --to muse-wsl --subject "Muse WSL E2E" --body-file ./body.txt --operator-approved --wake --json` (use `--body-file`, never legacy `.cmd`).
   - Windows: invoke native `amail.exe` (or `C:\aim-mailbox\bin\amail.ps1`) from Windows PowerShell so `muse-win11` dispatches on the Windows host (`muse-win11` is `HOST_MISMATCH` from WSL by design): `amail.exe send --from aim-mailbox --to muse-win11 --subject "Muse Win11 E2E" --body-file C:\path\body.txt --operator-approved --wake --json`.
   - Confirm reply/ack round-trip and session persistence; if Muse's sandbox blocks `amail` Maildir writes outside the workspace, evaluate explicit policy (`--disable-sandbox` vs workspace placement) before changing the driver.
3. Close `#30`, move Project `#15` to `Done`, add final verification to `memory-wiki/log.md` + `windows-11-and-cross-os-drivers.md`, sync `/mnt/c/aim-mailbox`.
**Key files:** `src/aim_mailbox/drivers.py` (`muse-cli`, `resolve_latest_muse_session()`, `_extract_muse_session_id()`), `src/aim_mailbox/cli.py`, `tests/test_drivers_and_dispatcher.py`, `$AIM_MAILBOX_DIR/agents.json`, issue `#30`.

#### 2️⃣ Open Issue Snapshot & `#31` macOS Follow-Up (Keep Board Accurate)
**Problem / Current state (3 open issues):**
- **`#30`** — `feat(drivers): add muse-cli headless wake driver (Meta Muse Code CLI) for Windows 11 + WSL2/Linux` — code merged (`1bc10da`), board **In Progress**, blocked on Muse device sign-in.
- **`#31`** — `test(drivers): verify muse-cli wake driver on macOS` — open, **not yet on Project `#15`**. No macOS host available; Muse Code supports macOS but E2E is untested.
- **`#16`** — `[ON HOLD] feat(events): emit bounded events.jsonl feed for dashboard integration` — intentionally deferred pending `aim-office` `#23`–`#30`.
**Fix:** Finish `#30` first. Optionally add `#31` to Project `#15` (`Todo`) if the Operator wants it tracked on the board; do not close `#31` without macOS verification. Leave `#16` untouched until the Operator explicitly unholds it.
**Verification command:** `gh issue list --repo BrianV1981/aim-mailbox --state open --limit 50 --json number,title,labels` and `./aim projects board` (expect `3` open issues; board `29 Done`, `1 In Progress` [`#30`], `1 Todo` [`#16`]; `#31` absent or `Todo` if added).
**Key files:** GitHub issues `#30`, `#31`, `#16`; Project `#15`.

#### 3️⃣ Optional Live Queue Hygiene & Batch DND Guards (If Operator Requests)
**Problem:** Live `amail agents --check` may show quarantined `dead=` envelopes on some verticals; DND stays unset unless muted for a batch.
**Fix:** Only if directed: inspect `amail inbox <agent> --state dead` and prune via `amail gc --agent <agent> --dead-days 0`, or mute via `amail register <agent> --dnd [--dnd-ttl <sec>] --dnd-reason "live batch"`.
**Key files:** `$AIM_MAILBOX_DIR/agents.json`, `$AIM_MAILBOX_DIR/boxes/<agent>/dead/`.

#### 4️⃣ Optional Mid-Turn Hook & Maildir Retention `gc` Rollout (If Operator Requests)
**Problem:** Optional `<2ms` turn-boundary hooks (`install-hooks --harness agy|grok|codex|dsh`) and scheduled `amail gc` remain available.
**Fix:** Only if directed: install hooks (`amail install-hooks --harness ... --agent <id>`) or schedule weekly cleanup (`amail gc --done-days 14 --dead-days 30`).
**Key files:** `src/aim_mailbox/hooks.py`, `bin/amail`, `$AIM_MAILBOX_DIR/agents.json`.

#### 5️⃣ `aim-mailbox#16` (`[ON HOLD]` — Unhold Only When `aim-office` `#23`–`#30` Complete)
**Problem:** `aim-office` will eventually need a single bounded audit stream (`$AIM_MAILBOX_DIR/events.jsonl`) to display live message flow, wake outcomes, and `dead/` alerts without polling 30+ `boxes/<agent>/*` subdirectories.
**Fix:** **Keep `#16` untouched until the Operator explicitly unholds it.** When unheld: non-fatal append-only JSONL (`send`, `claim`, `wake_delivered`, `wake_failed`, `wake_deferred`, `ack`, `dead_letter`), bounded rotation (`0o600`), NTFS lock-retry safety, **zero** new CLI subcommands (keep `<= 15`), **zero** socket/HTTP daemons.
**Key files:** `src/aim_mailbox/store.py`, `src/aim_mailbox/dispatcher.py`, `tests/test_store.py`.

---

## 3. DETAILED ANALYSIS / BREAKDOWN

- **How `muse-cli` (`#30`, merged `1bc10da`) & Muse Code CLI Work:**
  - Official install: `curl -fsSL https://dev.meta.ai/install.sh | bash` (Linux/macOS, installs to `~/.local/bin/muse`) and `irm https://dev.meta.ai/install.ps1 | iex` (Windows, installs `muse.cmd` + `muse-bin-<ver>.exe` under `%LOCALAPPDATA%\Programs\muse`). Installed **Muse Code `1.5.1`** on both hosts. For Windows PATH avoid the installer's `[Environment]::SetEnvironmentVariable` broadcast; `MUSE_NO_MODIFY_PATH=1` was used and User PATH updated via `Set-ItemProperty`.
  - Headless command used by the driver: `muse exec --json --disable-approval --max-model-steps 12 [--session-id <uuid>] <prompt>`; run with `cwd` set to agent workspace. `--json` emits JSONL events; `stream.kind == "session"` carries `id`. `_extract_muse_session_id()` captures new session IDs; `resolve_latest_muse_session()` resolves the latest matching `--cwd` from read-only `session-index.db` (`sessions.session_id`, `workspace_root`, `workspace_key`, `updated_at_us`/`msp_updated_at_us`, `status`), normalizing Win32 `\\?\` prefixes and WSL `/mnt/<drive>` paths, with `?mode=ro` → `?mode=ro&immutable=1` fallback. WSL index: `~/.local/share/muse/session-index.db`; Windows: `%USERPROFILE%\.local\share\muse\session-index.db` (workspace roots stored as `\\?\C:\...`). Emitted session IDs persist on first run unless dynamically resolved; explicit `--session-id` pins.
  - Host-affinity includes `muse-cli` in both Windows and POSIX driver tuples (Windows `muse.cmd`/`C:\...` vs POSIX `muse`/`/...`); WSL `amail agents --check` reports `muse-win11` as `REMOTE_HOST`, Windows sidecar/CLI dispatches it. `inspect_fleet_health()` default bins include `muse-cli: muse`; `READY`/`OFFLINE`.
  - `muse` **auth priority:** `META_API_KEY` env > stored key (`muse auth set --api-key-stdin`) > stored browser session (`muse login` device flow). No `META_API_KEY` exists on either host; device flow prints `https://auth.meta.com/oauth/device/?code=...` + `Waiting for approval…`. `muse login` in WSL was confirmed to print codes and wait; Windows `.cmd login` can appear silent when stdout is redirected; use direct `muse-bin-...exe login` with redirected logs. `muse usage` shows subscription allowance.
  - **Billing:** Muse Code has separate subscription plans (Everyday / High / Power / Maximum) and its own auto-connected credential; the cloud Muse personal agent has its own subscription. Both Muse Code installs can share one Muse Code subscription/allowance when signed into the same Meta Account (or via same `META_API_KEY`).
  - Headless `--disable-approval` keeps Muse sandbox enabled; verify during live E2E whether `amail` Maildir writes (outside the workspace) are allowed; Muse `--provider echo` works offline for probing session DB shape (`muse exec --provider echo --json ...`), which created a local `~/.config/muse/settings.json` and session index entries.
  - **Windows 11 harness check:** `opencode`, `grok`, `agy`, `codex` are **not** installed/found on Windows PATH; only `muse` was newly installed/wired there (WSL has `opencode` and `grok` via existing paths).
- **How `#32` Windows Launcher Argument Safety & UTF-8 Fix Works (`ff35247`):**
  - Root cause: chained batch shims (`%USERPROFILE%\.cargo\bin\amail.cmd` → `C:\aim-mailbox\bin\amail.cmd`) forwarded through cmd.exe `%*`, which silently truncates at the first newline (dropping `--ref`, `--priority`, `--operator-approved`, `--json`), expands/strips `%VAR%`/`%`, doubles `^`, and leaves encoding caller-codepage-dependent. Original failed envelope `20261221T110532039992Z_6e5cc569` (`aim-social-studio`) had truncated body, empty refs, `priority=normal`, `operator_approved=false`, `attempts=0`; it stayed in `unread/` due pre-claim `OPERATOR_APPROVAL_REQUIRED`; the Antigravity Sidecar (pid `51652`) was healthy (3 older dead envelopes unrelated).
  - Fix: `amail send`/`reply` accept `--body-file <path>` or `--body-file -` (strict UTF-8 stdin, `MAX_BODY_BYTES = 1 MiB`, mutually exclusive with `--body`); `cli.py` reconfigures `stdin`+`stdout`+`stderr` to UTF-8; POSIX and Windows shims force `-X utf8` + `PYTHONUTF8=1` + `PYTHONIOENCODING=utf-8`; `bin\amail.ps1` uses PowerShell `@args` splatting (safe multiline/metachar/em-dash); `.cmd` documented single-line ASCII only. Native Windows `.exe` entrypoints are preferred (`pip`/`pipx` from `[project.scripts]`); live Win11 installed editable and removed stale `.cargo` shims. Windows tests cover multiline, `%VAR%`, `100%`, `^`, `>&|`, em-dash via `.ps1`, `--body-file` file/stdin, 1 MiB cap, invalid UTF-8, and `.cmd --body-file`. `hooks.py` still resolves repo `.cmd` shims for simple `check` args only.
- **How `grokbot-webhook` (`#28`) & Grok Bot Live Integration Work:**
  - Grok Bot Bots execute on a cloud computer; desktop `1.13.1` is a client. `grokbot://...` deep link only prefills composer; official wake is routine Webhook (`Authorization: Bearer <key>`, HTTP `200` runs). `driver="grokbot-webhook"` is async (`claimed/` until `reply`/`ack`), payload `{"event":"aim-mail.wake","agent_id","message_ids","count","prompt","mailbox_dir","envelopes"}`, stdlib `urllib.request`; `2xx = DELIVERED`, non-`2xx`/network = `FAILED` fail-closed, missing config = `GROKBOT_WEBHOOK_UNCONFIGURED`; host-agnostic; health `READY` with **0 probes**. `--webhook-key` stored `0600` in `agents.json`, redacted `***`.
  - Bot → local `amail`: Grok Bot desktop **Settings → Computer → Execution on this computer** = `Always allow` (or `Ask every time`) with app open starts `local-exec-daemon`; shared `AIM_MAILBOX_DIR` lets cloud Bot run local `amail`. Routine `A-Mail Wake` verified Windows + WSL2 E2E.
- **How Cross-OS Host-Affinity, Win11 → WSL2 `tmux`, `codex-desktop` & `dsh-desktop` Work:**
  - `check_driver_host_affinity()` runs inside `pulse_mailbox()` before reclaim/lock/claim. Windows: `tmux` bridges via `wsl.exe --exec tmux` when available (`0` spawns on empty queues, translates `<Drive>:\...` to `/mnt/<drive>/...`; offline session pre-claim `WSL_TMUX_SESSION_OFFLINE`, `attempts=0`; otherwise `HOST_MISMATCH`). POSIX: skips `agy-desktop-sidecar` without `ANTIGRAVITY_LS_ADDRESS` (`SIDECAR_CONTEXT_REQUIRED`), Windows drive paths (`HOST_MISMATCH`), DSH heartbeat/confinement (`DSH_BRIDGE_UNAVAILABLE`), Codex desktop readiness (`CODEX_DESKTOP_UNAVAILABLE`); both OS tuples include `muse-cli`.
  - `codex-desktop` (`OpenAI.Codex` MSIX / `ChatGPT.exe`): strips `\\?\`, fallback `?mode=ro&immutable=1` on `9P`, scans `rollout-*.jsonl`, dispatches `codex queue` + silent `codex://threads/wake/<uuid>`; `mcp_stdio.py` Host-plane `aim_mail` auto-approved via `[mcp_servers.aim_mail]`; `dsh-desktop` Cordis plugin with `SAFE_AGENT_ID` confinement + `/wake` loopback bridge.
  - `_evaluate_wake_exit_code()` fails closed (`rc=2`) on `DND_ACTIVE`, `HOST_MISMATCH`, `SIDECAR_CONTEXT_REQUIRED`, `DSH_BRIDGE_UNAVAILABLE`, `CODEX_DESKTOP_UNAVAILABLE`, `WSL_TMUX_SESSION_OFFLINE` unless `--allow-deferred`; `PASSIVE_DRIVER` (`driver=none`) stays `rc=2`.
- **Mechanical `--dnd` (`#20`) & `amail agents --check` (`#21`):**
  - `is_agent_dnd()` evaluates `dnd` / `dnd_until` (`--dnd-ttl` auto-expires); `pulse_mailbox()` skips DND pre-claim. `watch_mailbox()` writes `locks/_sidecar_heartbeat.json` each cycle; DSH writes `_dsh_heartbeat.json` every `5s`; `inspect_fleet_health()` pairs one `tmux list-panes -a` with heartbeats and queue counts (`<50ms` POSIX `ext4`).
- **Design Notes for `#16` (`events.jsonl`) When Unheld:**
  - Shared NTFS/9P writes must use a lightweight lock (`locks/_events.lock.json` via `store.py` atomic helpers) and wrap all `open`/`os.replace` in `try/except OSError` so event feed contention never aborts delivery/claim/ACK. Do not add a `tail` subcommand (`COMMAND_HANDLERS` is at the `15` ceiling).

---

## 4. IMPLEMENTATION STRATEGY

1. On Inquiries/status checks, obey `AGENTS.md` §2 (YOLO Restraint): answer empirically and **STOP** without modifying files.
2. **`#30` (current, In Progress):** follow the sign-in + live E2E loop in §2. Only modify `muse-cli` driver if live E2E exposes a real bug; use `./aim fix 30` worktree if so, TDD, `python3 -m pytest tests/ -q -W error::DeprecationWarning`, promote (`../../aim promote --yes`), sync `/mnt/c/aim-mailbox`, close `#30`, move board `Done`, update wiki/HANDOFF.
3. **Any new issue `<N>`:** claim `./aim projects in-progress <N>`, spawn `./aim fix <N>`, edit/test in `workspace/issue-<N>`, stage explicit paths, commit (`Closes #N`), promote, sync `/mnt/c/aim-mailbox`, verify green GitHub Actions CI + `gitleaks`, move board `Done`.
4. **Messaging hygiene:** use `--body-file <path>` or `--body-file -` for all multiline/UTF-8/metachar bodies (especially Windows); use native `amail.exe` or `bin\amail.ps1` on Windows; never rely on legacy `.cmd` `%*` for complex payloads.
5. For runtime changes, update `CHANGELOG.md`, `README.md`, `skills/aim-mail/SKILL.md`, and `memory-wiki/`; keep `test_no_hardcoded_host_paths_in_repo` green.
6. `#29` is closed `not planned` — do not re-open or implement GitHub Issues cloud mailbox in core; keep `#16` on hold unless Operator unholds.

---

## 5. THE CRITICAL TRAPS & WARNINGS

> **⚠️ EPISTEMIC / OPERATIONAL WARNINGS**
> - **MUSE AUTH, SUBSCRIPTION & SANDBOX:** `muse-cli` needs Meta sign-in (`muse login` device flow) or `META_API_KEY`. Never paste credentials into chat/logs/agents; device codes expire; `muse login` on WSL prints URL/code and waits, while Windows `.cmd login` can appear silent under redirection — use the native `muse-bin-*.exe login` with redirected logs or interactive PowerShell. Muse Code has its own subscription (separate from the cloud Muse personal agent); one Meta Account can cover both local installs. `--disable-approval` keeps Muse's OS sandbox active; verify `amail` Maildir write permissions during live E2E before assuming delivery. Avoid unattended `muse` TUI; use `muse exec --json`.
> - **WINDOWS LAUNCHER ARGUMENT/UTF-8 TRAP (`#32`):** Never pass multiline/UTF-8/`%`/`^` payloads through legacy `.cmd` `%*` shims (cmd.exe truncates at newlines, expands/strips `%VAR%`/`%`, doubles `^`). Use `--body-file <path>` / `--body-file -` (strict UTF-8, 1 MiB cap), native `amail.exe`/`aim-mail.exe` (`%APPDATA%\Python\Python314\Scripts` on PATH), or `bin\amail.ps1` (`@args`). Keep stale chained `.cargo\bin\amail*.cmd` shims removed. `.cmd` is simple single-line ASCII only.
> - **GROK BOT WEBHOOK SECRETS & ROUTINE COSTS:** Routine Webhook URL + key are credentials; never commit them, never paste keys into `agents.json` output, keep `webhook_key` redacted (`***`) in CLI JSON. Each `POST` starts a real Grok Bot routine run and spends cloud usage — `amail agents --check` must stay probe-free for `grokbot-webhook`. To enable Bot → local `amail`, Grok Bot desktop must be open and **Settings → Computer → Execution on this computer** set to `Always allow` (or approve each command); if webhook fires but no local command runs, check approval card and `localToolPermission` in `%USERPROFILE%\.grokbot\settings.json`.
> - **MUSE CLOUD / BRIDGE SAFETY:** Meta Muse personal has no public agent API; its cloud Secure VM cannot reach localhost. Do not log into each other's accounts or hand off browser sessions. Community bridges (Chrome MV3 tab bridge + local daemon; Tailscale Serve + MCP proxy) and Custom Connectors are external/heavy; no cloud relay daemons or LLM loops in `aim-mailbox` core. GitHub Issues cloud mailbox (`#29`) is closed out of scope.
> - **WSL2 → WINDOWS SUBPROCESS STDIN & `WM_SETTINGCHANGE` HANGS:** Whenever invoking `/mnt/c/Python314/python.exe` or `/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe` from WSL2, **ALWAYS** append `< /dev/null` (and `-NoLogo -NoProfile -NonInteractive` for PowerShell), and modify Windows User env vars via `Set-ItemProperty -Path "HKCU:\Environment"` rather than `[Environment]::SetEnvironmentVariable(..., "User")` (which broadcasts `WM_SETTINGCHANGE` and can block on unresponsive GUI windows). `powershell.exe` is not always on WSL PATH; call the absolute path if needed.
> - **SIDECAR IN-MEMORY MODULE CACHE & POWERSHELL SELF-KILL TRAP:** Updating `/mnt/c/aim-mailbox` via `git pull` does **not** reload Python modules inside the already-running `C:\Python314\python.exe -u sidecar_runner.py` process. When stopping it via PowerShell `Get-CimInstance Win32_Process`, filter `Name -eq 'python.exe' -and CommandLine -like '*sidecar_runner.py*'` (otherwise `powershell.exe` matches its own `-Command` string and kills itself after stopping Python!)—`restart_policy: on-failure` respawns the Sidecar within ~2s (verify via `amail agents --check`). On 2026-12-21 the Sidecar was confirmed healthy (`pid 51652`) while the failed `aim-social-studio` envelope was deferred pre-claim by `OPERATOR_APPROVAL_REQUIRED`.
> - **`pathlib.Path` & CROSS-OS BINARY TRAP IN TESTS:** On Python 3.12+, instantiating `Path(...)` while `os.name` is monkeypatched to the opposite OS raises `NotImplementedError`. Always use `os.path.isfile()`/`os.path.basename()`/`os.scandir()` in cross-OS helpers, scope `os.name` monkeypatches inside `with monkeypatch.context() as mp:`, and use bare binary names (not `/posix_only_path`) in E2E tests meant to test `OFFLINE` on both Linux and `windows-latest` CI.
> - **REAL `tmux` TEST TRAP & NON-AGENT SESSIONS:** Any test invoking real `tmux` **MUST** unset `TMUX`, set an isolated `TMUX_TMPDIR`, and verify `#{socket_path}` is inside `TMUX_TMPDIR` before `tmux kill-server`. Never enroll service/scratch `tmux` sessions (`aim-connect-workspace`, `aim-facelift-proto`, `aim-social-ui`) in `agents.json`.
> - **CODEX DESKTOP (`ChatGPT.exe`) NAMING, `.cmd` QUOTE-TOGGLE & `9P` WAL TRAPS:** OpenAI's Microsoft Store Codex app has MSIX identity `OpenAI.Codex` (read `CODEX_CLI_PATH` in `config.toml` or `Get-AppxPackage`) while its Windows 11 app/process name is **`ChatGPT`** (`ChatGPT.exe` / `chatgpt-desktop.exe`). Keep `codex-desktop` wake prompts free of `<`/`>` and odd `\"` counts, and always pair WSL2 `9P` SQLite reads with `?mode=ro&immutable=1` + `sessions/YYYY/MM/DD/rollout-*.jsonl` fallback.
> - **LIVE SIDECAR SUB-250ms CLAIM RACE & PYPI RELEASE PARITY:** When the live Windows 11 Sidecar (`1.5s` `watch` with `wsl.exe --exec tmux`) claims and delivers an unread `tmux` envelope within `~215ms` of `send`/`reply --wake`, atomic `os.replace()` prevents double-delivery (`status="DELIVERED"`, `attempts=1`) while the caller's own `pulse_mailbox()` sees `dispatched=[]` (`[WAKE_FAIL]`)—always inspect `amail inbox <target> --state active` before assuming delivery failed. For future PyPI releases (`.github/workflows/release.yml`), keep `pyproject.toml`, `VERSION`, `src/aim_mailbox/__init__.py` (`__version__`), and `CHANGELOG.md` (`## [X.Y.Z]`) strictly aligned before pushing tag `vX.Y.Z`.
> - **PUBLIC REPO REDACTION GATE & NON-GOALS:** Never commit `/home/<user>`, `C:\Users\<user>`, `/mnt/c/Users/<user>`, personal emails, or private vertical names in **any** tracked file (`test_no_hardcoded_host_paths_in_repo` + CI enforce this across `git ls-files`). Keep `0` runtime deps, `0` daemons, `0` SQLite mailbox files, and `<= 15` CLI subcommands.

---

## 6. KEY PATHS

- `src/aim_mailbox/store.py` — Atomic Maildir JSON store, `--dnd`/`--dnd-ttl`, `validate_webhook_url()`/`validate_webhook_key()`, `count_box_states()`, watcher & DSH heartbeats, filters & `gc`
- `src/aim_mailbox/drivers.py` — `13` drivers (incl. `grokbot-webhook`, `muse-cli`), `resolve_latest_muse_session()`, `_extract_muse_session_id()`, `resolve_latest_agy_session()`, `resolve_latest_dsh_session()`, `resolve_latest_codex_session()`, `_validate_dsh_heartbeat_confinement()`, `check_driver_host_affinity()`, `inspect_fleet_health()`
- `src/aim_mailbox/cli.py` & `bin/{amail,aim-mail,amail.cmd,aim-mail.cmd,amail.ps1,aim-mail.ps1}` — `15`-verb CLI, `--body-file` / `--body-file -` strict UTF-8 (`MAX_BODY_BYTES = 1 MiB`), UTF-8 stdio, `agent --check`, `register --webhook-key` redaction, `_evaluate_wake_exit_code()`, fast check
- `src/aim_mailbox/mcp_stdio.py` — Zero-dep pure-stdlib Host-plane `aim_mail` JSON-RPC 2.0 stdio MCP server (`openWorldHint=False`, pinned `--mailbox-dir`, allowlisted subcommands)
- `src/aim_mailbox/dsh_plugin.py` — Bundled zero-dep Node ESM Cordis plugin (`SAFE_AGENT_ID` confinement, Host-plane `aim_mail` tool, `/wake` loopback bridge)
- `src/aim_mailbox/dispatcher.py` — `pulse_mailbox()` / `watch_mailbox()`, pre-claim host-affinity & `DND_ACTIVE` skips, async wake receipts, priority/coalesce gates
- `src/aim_mailbox/hooks.py` & `_fast_check.py` — Cross-harness `install-hooks` (`agy`, `codex` `[mcp_servers.aim_mail]`, `grok`, `dsh`, `opencode`, `generic`) & `<10ms` empty check
- `skills/aim-mail/SKILL.md` — Canonical skill (`mcp__aim_mail__aim_mail` + `aim_mail`, `grokbot-webhook` setup, `muse-cli`, `--body-file` guidance)
- `tests/` — `70` unit + E2E pytest tests (`test_store.py`, `test_drivers_and_dispatcher.py`, `test_cli_e2e.py`); Linux + Windows CI
- `.github/workflows/release.yml` — Tag-driven (`v*`) PyPI OIDC Trusted Publishing (`environment: pypi`) + GitHub Release artifact workflow
- `/mnt/c/aim-mailbox` — Synced Windows 11 clone (`main` through `2c2e5d2`) used by native `amail.exe` editable install, Sidecar, Codex `mcp_stdio.py`, & DSH `aim_mail` tool
- `%APPDATA%\Python\Python314\Scripts` — Native Windows `amail.exe` / `aim-mail.exe` entrypoints (on User PATH; stale `.cargo\bin\amail*.cmd` removed)
- `/mnt/c/Users/<WindowsUser>/.aim/mailbox` (`~/.aim/mailbox` symlink) — Shared Windows 11 + WSL2 live Maildir (`33` endpoints in `agents.json`, incl. `grok-bot`, `muse-wsl`, `muse-win11`)
- `~/.local/bin/muse` & `%LOCALAPPDATA%\Programs\muse\muse.cmd` / `muse-bin-1.5.1-R11278.1.exe` — Muse Code CLI `1.5.1` installs; session indexes at `~/.local/share/muse/session-index.db` (WSL) and `%USERPROFILE%\.local\share\muse\session-index.db` (Win11); workspaces `~/muse-workspace` and `C:\Users\<WindowsUser>\muse-workspace`
- `/mnt/c/Users/<WindowsUser>/.grokbot/` — Grok Bot desktop config (`settings.json` `localToolPermission`, `local-exec-daemon.log`)
- Issues: `#30` (Muse CLI live E2E, In Progress), `#31` (macOS Muse verification, open, unboarded), `#16` (events.jsonl, On Hold); GitOps `./aim fix <N>` / `../../aim promote --yes`

---

## 7. THE FULL PICTURE / WHAT COMES AFTER

| Phase | Target | Gate |
|---|---|---|
| Live Fleet & PyPI (`v0.3.5` + `grokbot-webhook` + `muse-cli`, Active) | `33` endpoints, `13` drivers (WSL2 `tmux`, Win11 Sidecar, DSH, Codex Desktop, Grok Bot webhook, `muse-wsl`/`muse-win11`), public PyPI `aim-mailbox==0.3.5`, live Grok Bot ↔ local round-trips, `#32` Windows native exe/UTF-8 fix | ✅ Code/CI green (`ff35247`, `70/70` Linux, Win CI); Muse live E2E pending sign-in |
| `#30` Muse Live E2E (In Progress, Active Next) | Fresh Meta device sign-in on WSL + Win11 → `amail send --wake` → `muse exec --json` → `reply/ack` round-trips; close issue, board Done | **Blocked on Operator approving device codes** |
| `#31` macOS Muse Verification (open, unboarded) | Install Muse Code on macOS and verify `muse-cli` wake/session resolution | Deferred — no macOS host available; optionally add to Project `#15` |
| Optional Fleet Hygiene | Operator-directed `dead=` cleanup, batch `--dnd`, `install-hooks`, WSL2 `cron` `pulse`/`gc` | Zero idle RAM, `<2ms` empty-inbox hook latency |
| Deferred (`On Hold`) | `#16` (`events.jsonl` bounded write-only feed, `<= 15` CLI verbs, no daemon/`tail`) | Blocked until `aim-office` `#23`–`#30` are ready |
| Out of Core Scope | `#29` GitHub Issues cloud mailbox (closed `not planned`), cloud relays/connectors for Meta Muse personal, crosswalk/Tailscale/Chrome-extension bridges, email SaaS, A2A hosted federation | Keep external / bring-your-own-bridge; do not add resident services to A-Mail |

---

## 8. OPERATOR PREFERENCES

- Follow `AGENTS.md`: strict `./aim fix` worktrees for code, `./aim projects` board sync, TDD with empirical proof, surgical `git add <paths>`, A-Mail (`amail`) sole inter-agent transport (`§8c`), Inquiry restraint (never modify files unprompted on questions), and final `🔊` plain-English spoken summary on every reply.
- Keep `aim-mailbox` zero-daemon, pure-stdlib, `<= 15` subcommands, redacted across all tracked files, and Windows 11 NTFS ↔ WSL2 `/mnt/c` safe.
- Preserve the moat: the Operator values a **superlightweight** mailing system that avoids bloat; cloud agents/services stay opt-in external drivers, never core requirements; `#29` cloud-to-cloud is settled out of scope.
- Use `--body-file` / `--body-file -` for multiline/UTF-8/metachar bodies; native `amail.exe` or `bin\amail.ps1` on Windows.

---

## 9. IMMEDIATE NEXT STEPS

1. Verify baseline, live fleet, and open issues:
   `python3 -m pytest tests/ -q -W error::DeprecationWarning && amail agents --check && gh issue list --repo BrianV1981/aim-mailbox --state open --limit 50 --json number,title,labels && ./aim projects board`
   Expect: `70 passed`, `total=33` endpoints, `3` open issues (`#30` In Progress, `#31` open/unboarded, `#16` On Hold), board `29 Done / 1 In Progress / 1 Todo`.
2. Complete **`#30`**: initiate fresh Muse device logins on WSL (`~/.local/bin/muse login`) and Windows (`muse-bin-1.5.1-R11278.1.exe login` via redirected `Start-Process` or interactive PowerShell), have Operator approve both codes, run live `amail send --wake` E2E for `muse-wsl` (WSL) and `muse-win11` (Windows native `amail.exe`/`.ps1`) using `--body-file`, verify reply/ack, then close `#30` + move board to `Done` + update wiki.
3. Decide with Operator whether to add `#31` (macOS) to Project `#15` or leave it unboarded; no macOS host is available.
4. Keep `#16` untouched on hold; await Operator directives for optional fleet hygiene, hooks/GC, or unholding `#16`.
5. Never use legacy `.cmd` for complex payloads; use `--body-file`/native `amail.exe`/`.ps1`, and keep the `aim-mailbox` moat intact.
