---
name: aim-mail
description: >
  Canonical A-Mail (`amail` / `aim-mail`) cross-OS, cross-harness inter-agent communication
  and wake-dispatch protocol powered by `aim-mailbox`. Supersedes `aim-communicate` and retires
  standalone `tmux` shell paste wrappers. Trigger on A-Mail, amail, aim-mail, aim-mailbox,
  or legacy aim-communicate requests. Slash: /aim-mail.
---

# A-Mail (`amail` / `aim-mail`): Cross-OS Inter-Agent Mail & Dispatch Protocol

**A-Mail** (`amail` / `aim-mail`, powered by `aim-mailbox`) is the **sole** inter-agent transport across **Linux, WSL2, macOS, and Native Windows 11** and across every supported harness (**Antigravity Desktop/IDE, DeepSeek Harness Desktop (`dsh`), OpenAI Codex Desktop (`codex-desktop`), Grok Bot (`grokbot-webhook`), Antigravity CLI, Meta Muse Code CLI (`muse-cli`), OpenCode, Grok Build, Codex CLI, VS Code Agent Mode, and POSIX `tmux`**).

- `amail` and `aim-mail` are identical first-class entrypoints (`0` runtime pip dependencies, `0` resident daemons, `<= 15` CLI verbs; run `amail describe` for the full schema).
- **Sole Transport Rule:** Never use deprecated `aim-communicate`, retired shell paste wrappers, raw `tmux send-keys`, `Escape`-before-`Enter`, or `aim-chalkboard`. POSIX `tmux` targets route exclusively through `amail`'s native `--driver tmux` (exact `=session:` targeting + `Enter`-only 1-line doorbell).

---

## 0. MANDATORY: Bootstrap, Desktop Sandbox Tool & Safety Guards

1. **Sandboxed Desktop Vessels First (`codex-desktop` & `dsh-desktop`):** If your session exposes **`mcp__aim_mail__aim_mail`** (OpenAI Codex Desktop) or **`aim_mail`** (DeepSeek Harness `dsh`), use that Host-plane tool instead of shell `amail` so Maildir reads/writes outside the workspace never trigger Windows sandbox/ACL prompts. Allowed subcommands: `inbox`, `read`, `send`, `reply`, `ack`, `check`, `agents`, `wait`, `describe`. Pass UTF-8 multiline text directly via `--body` (`--body-file`, `--mailbox-dir`, `--operator-approved`, and `--hop-count` are blocked on Host-plane tools by design).
2. **Discover Your Agent ID & Verify Fleet Health:** Match your current working directory or `tmux` session name against `amail agents --check` (or register once if absent):
   ```bash
   amail agents --check
   tmux display-message -p '#{session_name}' 2>/dev/null || true
   ```
3. **`--from` + `--reply-to` Hygiene:** Set `--from <your-agent-id>` and `--reply-to <your-agent-id>` (or an orchestrator's ID if explicitly instructed; `--reply-to` defaults to `--from` if omitted).
4. **Operator Permission Gate (`--operator-approved` & Scoped `--allow-rule-json`):**
   - Never initiate unsolicited peer-to-peer dispatches without explicit Operator authorization (`--operator-approved`), unless the recipient has a matching Operator-configured scoped `--allow-rule-json` (e.g., `from` + `subject_prefix` + `coalesce_key`).
   - Receiving an inbound A-Mail envelope pre-authorizes replies up to `max_hops` (default `max_hops=1` for 1-hop tasks; pass `--max-hops 6` on `send` when the Operator wants a bounded multi-turn collaboration thread — `amail read` prints `thread capped` when `hop == max_hops`).
   - End final closeout reports with `DO NOT reply` (`amail reply` defaults to `--no-ack-required`).
5. **DND Guard (`--dnd`):** Respect `agents.json` DND (`[DND]` in `amail agents --check`). `amail` blocks `--wake` (`rc=2`, `DND_ACTIVE`) on DND-protected targets; never override another agent's DND.

---

## 1. Sending a Dispatch (`amail send` / `aim-mail send`)

Write large specs or audit reports to disk first (`artifacts/`, `docs/`), attach paths with repeatable `--ref`, and pass multiline/UTF-8/metacharacter shell bodies via `--body-file <path>` or `--body-file -` (strict UTF-8 stdin, max 1 MiB; on Windows prefer native `amail.exe` or `bin\amail.ps1`, never legacy `.cmd` `%*` for multiline payloads):

```bash
# Direct --wake dispatch (tmux, CLI, HTTP, grokbot-webhook, dsh-desktop, or codex-desktop peers):
amail send \
  --from orchestrator \
  --to worker-a \
  --reply-to orchestrator \
  --subject "Audit Request" \
  --ref artifacts/REPORT.md \
  --priority normal \
  --operator-approved \
  --wake \
  --json \
  --body-file - <<'EOF'
[DISPATCH] Audit latest release against README.md and report findings.
EOF

# Messaging a Windows 11 `agy-desktop-sidecar` target from WSL2 (OMIT --wake!):
# `ANTIGRAVITY_LS_ADDRESS` exists only inside the Windows Sidecar process; omitting `--wake`
# queues the envelope in `unread/` for the live Sidecar `watch` loop (~1.5s delivery).
amail send \
  --from orchestrator \
  --to desktop-worker \
  --reply-to orchestrator \
  --subject "Cross-OS Sync" \
  --body "[DISPATCH] Verify Windows desktop build." \
  --operator-approved \
  --json
```

- **Fail-Closed Wake & `rc=2` Persistence Semantics:** `send --wake` writes the envelope to `unread/` **first**, then attempts wake. Exit `0` means verified delivery; exit `2` means wake did **not** occur (`DND_ACTIVE`, `OPERATOR_APPROVAL_REQUIRED`, `HOST_MISMATCH`, `SIDECAR_CONTEXT_REQUIRED`, `DSH_BRIDGE_UNAVAILABLE`, `CODEX_DESKTOP_UNAVAILABLE`, `WSL_TMUX_SESSION_OFFLINE`, `BUSY_DEFERRED`, `PASSIVE_DRIVER`, or `LOW_PRIORITY_BATCH_WINDOW`) **while the envelope remains queued in `unread/`**. Never re-run `amail send` blindly on `rc=2` (that duplicates mail) — inspect `stderr` and `amail inbox <target> --state all --json`.

---

## 2. Turn-Boundary Check, Reading, Replying, Waiting & ACKing

Envelope states: `unread` (new) → `claimed` (leased to active turn/wake) → `done` (ACKed/replied) or `dead` (quarantined after `max_attempts`/`max_hops`). `--state active` returns `unread` + `claimed`.

- **Avoid In-Turn Poll/Wait Races:** If your session has an active wake driver (`tmux`, `agy-desktop-sidecar`, `dsh-desktop`, `codex-desktop`), end your turn after `amail send --wake` instead of running `sleep`/`inbox` polling or `amail wait` in the same turn — otherwise a peer's `--wake` reply queues in your composer and fires a duplicate turn right after you update the Operator. Reserve `amail wait` for passive/scripted callers without an active wake driver.

```bash
# 1. Fast (<2ms) turn-boundary check & active inbox inspection
amail check <your-agent-id> --inject --quiet
amail inbox <your-agent-id> --state active

# 2. Read and claim an inbound envelope
amail read <your-agent-id> <message_id> --claim

# 3a. 1-hop reply to sender's reply_to (auto-increments hop_count & auto-ACKs parent;
#     omit --wake when reply_to uses agy-desktop-sidecar on another OS)
amail reply <your-agent-id> <message_id> \
  --body "1. COMPLETED: Landed SHA abc1234, CI green. 2. NOTES: None. 3. NEXT: DO NOT reply." \
  --ref artifacts/REPORT.md \
  --no-ack-required \
  --wake

# 3b. Acknowledge a closeout report with no reply needed (clears unread/ so check stops firing)
amail ack <your-agent-id> <message_id> --note "Received closeout; loop closed."

# 4. Zero-LLM synchronous wait (orchestrators awaiting a thread reply)
amail wait <your-agent-id> --thread-id <thread_id> --timeout 120 --json
```

---

## 3. One-Time Workspace Registration & Setup

Register **project workspaces** (`--cwd` or `--tmux-session`) rather than pinning ephemeral conversation UUIDs so session rotations resolve automatically:

```bash
amail register worker-agy --driver agy-cli --cwd ~/my-project --clear-session-id
amail install-agy-sidecar && amail register desktop-win --driver agy-desktop-sidecar --cwd "C:\Projects\my-app" --clear-session-id
amail install-hooks --harness dsh --agent worker-dsh && amail register worker-dsh --driver dsh-desktop --cwd "C:\Projects\my-app" --clear-session-id
amail install-hooks --harness codex --agent codex && amail register codex --driver codex-desktop --cwd "C:\Projects\my-app" --clear-session-id
amail register worker-tmux --driver tmux --tmux-session worker-tmux --cwd ~/my-project
amail register worker-http --driver opencode-http --http-url http://127.0.0.1:4096
amail register grok-bot --driver grokbot-webhook --http-url "https://<routine-webhook-url>" --webhook-key-env GROKBOT_WEBHOOK_KEY
amail register worker-muse --driver muse-cli --cwd ~/muse-project
amail register worker-grok --driver grok-cli --cwd ~/my-project
amail register worker-codex --driver codex-cli --cwd ~/my-project
amail register worker-ide --driver vscode-chat --cwd ~/my-project
amail install-hooks --harness agy --agent worker-agy
```

- **WSL2 ↔ Native Windows 11 Shared Mailbox:** Set `export AIM_MAILBOX_DIR="/mnt/c/Users/<WindowsUser>/.aim/mailbox"` in WSL2 (`~/.bashrc`) so Windows 11 (`%USERPROFILE%\.aim\mailbox`) and WSL2 share one atomic Maildir.

---

## 4. Deterministic Report Format

```text
1. COMPLETED / AGREED (issue #s, commit SHAs, CI status)
2. FINDINGS / NOTES
3. BLOCKERS / QUESTIONS (only if escalation is required)
4. NEXT (end with "DO NOT reply" when closing the 1-hop loop)
```
