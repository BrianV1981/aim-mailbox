# Lock-Free Maildir Storage & Zero-LLM Dispatcher

## Overview
`aim-mailbox` strictly decouples **Layer 1 (Durable Envelope Storage)** from **Layer 2 (Pluggable Last-Mile Wake Dispatch)**. Envelopes live in a lock-free, Maildir-inspired directory hierarchy so native Windows 11 processes and WSL2/Linux processes can read and write the exact same mailbox simultaneously without a background server.

---

## 1. Why Atomic Maildir JSON Beats Cross-OS SQLite
When native Windows 11 harnesses (`Antigravity.exe`, `agy.exe`, `grok.exe`, `code.exe`) and WSL2 Linux harnesses (`agy`, `grok`, `opencode`, `codex`) share a mailbox across `%USERPROFILE%\.aim\mailbox` (`/mnt/c/Users/<user>/.aim/mailbox` in WSL2), **SQLite WAL file locks break across the WSL2 `9P` filesystem bridge**, causing `sqlite3.OperationalError: database is locked` stalls or corruption under concurrent access.

Using a **Maildir JSON layout** eliminates shared file locks completely:
```text
~/.aim/mailbox/                     # (or %USERPROFILE%\.aim\mailbox shared via AIM_MAILBOX_DIR)
├── agents.json                     # Logical agent address book, driver config & mechanical DND state
├── locks/
│   ├── _agents.lock.json           # Atomic lock for agents.json RMW
│   ├── _sidecar_heartbeat.json     # Non-fatal Sidecar liveness stamp (when ANTIGRAVITY_LS_ADDRESS is set)
│   ├── _watch_heartbeat.json       # Non-fatal standalone `watch` liveness stamp
│   ├── _dsh_heartbeat.json         # Non-fatal DeepSeek Harness Cordis plugin liveness & loopback bridge stamp
│   └── <agent_id>.lock.json        # Per-agent dispatch lease with PID + TTL expiry
├── threads/
│   └── <thread_id>.json            # O(1) per-thread hop/max_hops cache (validated thread IDs)
└── boxes/
    └── <agent_id>/
        ├── tmp/                # Staging write target (`.tmp_*`, `.claim_*`, `.stage_*`) before atomic rename
        ├── unread/             # Newly delivered envelopes waiting for wake/read
        ├── claimed/            # Envelopes currently leased to a waking agent
        ├── done/               # Acknowledged/completed envelopes + delivery receipts
        └── dead/               # Failed deliveries or hop-limit quarantined envelopes
```

### Atomic State Transitions (`os.replace`)
1. **Write (`send`):** Sender writes full JSON to `boxes/<to>/tmp/.tmp_<id>.json_<hex8>`, fsyncs, and atomically renames via `os.replace()` into `boxes/<to>/unread/<YYYYMMDDTHHMMSSffffffZ>_<hex8>.json`. Readers never observe half-written files.
2. **Claim (`pulse` / `read`):** Dispatcher or recipient atomically stages `unread/<msg>.json` → `tmp/.claim_<msg>_<hex8>.json`, mutates `attempts`/`claimed_at`, writes complete JSON to `claimed/<msg>.json`, and removes the stage file. If two processes race, exactly one wins `os.replace()`; the loser gets `FileNotFoundError` and skips cleanly.
3. **Complete (`ack`) or Quarantine (`dead`):** Atomically staged via `tmp/.stage_*` and written to `done/` (recording `acked_at` and `delivery` receipt) or `dead/` (if `hop_count > max_hops` or max retries exceeded). Note (`#37`): `reclaim_expired_claims()` (`lease_seconds=900.0`) only reclaims **undelivered** claims orphaned by a crashed dispatcher — it skips any `claimed/` envelope whose `delivery.status == "DELIVERED"` or that has `read_at` stamped by `read_message()`, preventing duplicate ghost doorbells and false `dead/` quarantines during >15-minute async turns.

---

## 2. Envelope & Agent Registry Schemas

### Envelope JSON (`<YYYYMMDDTHHMMSSffffffZ>_<hex8>.json`)
```json
{
  "id": "20261118T143655000000Z_a1b2c3d4",
  "thread_id": "thr_9f8e7d6c5b4a",
  "in_reply_to": null,
  "from": "aim-joshua",
  "to": "copy-cat",
  "reply_to": "aim-joshua",
  "subject": "Audit status check",
  "body": "Verify Episode 02 manifest schema; see attached ref.",
  "refs": ["specs/ep02.json"],
  "priority": "normal",
  "coalesce_key": null,
  "hop_count": 0,
  "max_hops": 1,
  "ack_required": true,
  "operator_approved": true,
  "attempts": 0,
  "max_attempts": 3,
  "created_at": "2026-11-18T14:36:53.000000Z",
  "delivery": {
    "driver": "agy-desktop-sidecar",
    "returncode": 0,
    "delivered_at": "2026-11-18T14:36:55.000000Z"
  }
}
```

### Logical Address Book (`agents.json`)
Maps human/agent-friendly logical names (`aim-joshua`, `aim-auditor`, `copy-cat`) to their host environment and last-mile wake driver (see [Windows 11 & Cross-OS Drivers](windows-11-and-cross-os-drivers.md)):
- `driver`: `"none"` | `"agy-desktop-sidecar"` | `"dsh-desktop"` | `"codex-desktop"` | `"grokbot-webhook"` | `"agy-cli"` | `"opencode-http"` | `"grok-cli"` | `"muse-cli"` | `"codex-cli"` | `"vscode-chat"` | `"tmux"` | `"command"`
- `cwd`: Target project workspace root (auto-resolves latest top-level session for Antigravity, DSH, Codex Desktop, and Muse Code CLI when `session_id` is omitted)
- `session_id`: Optional pinned conversation/session UUID (cleared via `--clear-session-id`)
- `dnd`, `dnd_until`, `dnd_reason`: Optional mechanical Do-Not-Disturb wake guard (`amail register <agent> --dnd [--dnd-ttl <sec>] [--dnd-reason "..."]`, `v0.3.1`) that defers wakes (`DND_ACTIVE`, `attempts=0`) and fails closed (`rc=2`) on `send --wake` unless `--allow-deferred`
- `allow_rules`: Optional list of scoped initial-dispatch rules (`amail register <agent> --allow-rule-json '{"from":"<bot>","subject_prefix":"[...]","coalesce_key":"...","require_no_ack":true}'`, `--clear-allow-rules`, `#39`) evaluated by `is_envelope_approved()` so recurring unattended bot lanes can wake a specific recipient without broad `--allow-unapproved` or bots self-asserting `--operator-approved`
- `tmux_session` / `http_url` / `webhook_key`: Optional driver-specific endpoint metadata (`grokbot-webhook` uses the routine webhook URL + Bearer key; `webhook_key` is stored `0600` and redacted in CLI JSON output)

---

## 3. Zero-Token Cron / Task Scheduler Dispatcher (`amail pulse` / `aim-mail pulse`)
Modeled after A.I.M.'s deterministic pre-flight cron pattern:
1. **Zero-Cost Idle Path (`<5ms`):** Scheduled via POSIX `cron`, macOS `launchd`, Windows Task Scheduler (`schtasks`), or an Antigravity Desktop Sidecar loop. Scans `boxes/*/unread/*.json`; if empty, exits `0` immediately with **zero LLM invocations and zero token spend**.
2. **Pre-Spawn Guardrails:** Before waking any target agent, Python enforces:
   - **Loop Gate:** Rejects and moves to `dead/` if `hop_count > max_hops` (default `max_hops = 1` for automated peer replies unless explicitly elevated by Operator).
   - **Busy/Lease Gate:** Checks `locks/<agent_id>.lock.json` (with stale-TTL recovery) plus harness-specific idle state (e.g., `CASCADE_RUN_STATUS_IDLE` in Antigravity `conversation_summaries.db`) so two turns never collide on the same session.
3. **Doorbell Separation:** Wake triggers inject only a short, deterministic instruction (`You have unread mail in aim-mailbox. Run amail inbox, process tasks, and ack.`), while the woken agent pulls the full structured JSON envelope and `--ref` files cleanly via its shell tool (see [A-Mail Standardization & Skill Migration](aim-communicate-v2-migration.md)).
