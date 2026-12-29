# Open-Source & Commercial Agent Mailer Landscape (`2026-11-28`)

## Overview
A late-2026 landscape audit of open-source and commercial inter-agent communication tools shows two distinct layers that are frequently conflated:
1. **Direct Inter-Agent Mailboxes, Relays & Protocols** (`aim-mailbox`, `aannoo/hcom`, `mcp_agent_mail_rust`, `AgentWorkforce/relay`, Claude Code `SendMessage`, `mco-org/squad`, Linux Foundation `A2A`, and external email SaaS `AgentMail.to`).
2. **Full-Stack Fleet & Company Control Planes** (`paperclipai/paperclip`, `OrchestratorInc/agent-orchestrator`, `gastownhall/gastown` + `beads`, `manaflow-ai/cmux`, `Factory Droid`, `Cursor Cloud`, `Devin`, and `Ona`), which correspond to **`aim-mailbox` + `aim-joshua` + `aim-connect` + `aim-office` combined** rather than a standalone message router.

---

## 1. Direct Inter-Agent Mailboxes, Relays & Protocols

| Project / Protocol | License / Pricing | Storage & Runtime | Wake / Delivery Mechanism | Honest Strengths & Limitations vs. `aim-mailbox` |
| :--- | :--- | :--- | :--- | :--- |
| **`aim-mailbox` — A-Mail (`amail` / `aim-mail` `v0.3.5+`)** | `Apache-2.0` (OSS) | Pure-Python 3.10+ stdlib atomic JSON Maildir (`0` deps, `0` daemons) | 12 native wake drivers (+ passive `none`: `agy` Sidecar/CLI, `dsh-desktop`, `codex-desktop`, `grokbot-webhook`, `muse-cli`, OpenCode HTTP, Grok, Codex CLI, VS Code, `Enter`-only `tmux` + Win11 `wsl.exe` bridge, `command`) + `<2ms` turn hooks | **Strongest zero-daemon cross-OS durability** (Win11 NTFS ↔ WSL2 `/mnt/c` `9P`), bidirectional Win11 ↔ WSL2 wakes, `--dnd`/`--dnd-ttl`, `--operator-approved`, `max_hops=1`, and `<50ms` `amail agents --check` on POSIX `ext4`. *Limitation:* single-host/shared-FS only (no built-in cloud/MQTT network relay). |
| **`aannoo/hcom`** (`hook-comms`) | `MIT` (OSS) | Rust CLI + TUI + local SQLite (`~/.hcom`) + optional **MQTT relay** | Wraps CLI launch (`hcom claude`, `hcom agy`) + lifecycle hooks (`agent → hooks → db → hooks`) | **Strongest terminal UX & reactive chains:** supports 14 CLIs, interactive TUI (`hcom`), transcript search, `hcom events --idle` subscriptions, and cross-device MQTT relay. *Limitations:* requires `hcom <cli>` wrapper + SQLite WAL (unsafe across `9P`); cannot wake minimized Antigravity Desktop Sidecars. |
| **`mcp_agent_mail_rust`** *(rewrote `mcp_agent_mail`)* | **Non-OSI** (`MIT` + OpenAI/Anthropic rider) | Rust HTTP MCP server (`:8765`) + SQLite + Tantivy/FrankenSearch + Git archive | Client MCP polling (`fetch_inbox`), `am robot` CLI, pre-commit conflict hook | **Richest audit archive & TUI:** 16-screen TUI, `/mail/` Web UI, `contact_policy`, `build_slots`, advisory file leases. *Limitations:* **47 MCP tools + 25 resources** risk severe startup token bloat; requires resident server; non-OSI license rider. |
| **`AgentWorkforce/relay`** (`agent-relay`) | `Apache-2.0` (+ Paid Desktop/Cloud) | Node 22+ / Rust + *Relaycast* daemon/cloud + *Relayfile* VFS | Auto-join workspaces, channels, DMs, threads & TypeScript *Flows* | **Strongest multi-developer team collaboration** + *Relayfile* webhook-to-filesystem projection. *Limitations:* heavier multi-service daemon/cloud stack vs. a zero-install stdlib CLI. |
| **Claude Code Agent Teams** (`SendMessage`) | Paid (`$20–$200/mo` Claude plan) | Local JSON array files (`~/.claude/teams/*/inboxes/*.json`) + `tasks/` | Native `<teammate-message>` context injection + `tmux`/`iTerm2` panes | **Zero-friction inside Claude** with shared task-DAG self-claiming. *Limitations:* **100% vendor-locked** to Claude Code, ~`7x` parallel token burn, and single-file JSON array RMW contention. |
| **`mco-org/squad`** & **`@juanjofuchs/agent-mail`** | `MIT` (OSS) | Rust / Python CLI + local SQLite | Passive CLI queries (`agent-mail-cli`) or basic POSIX `tmux` roles (`squad`) | Compact cognitive surface (`--ref` file pointers, `describe`). *Limitations:* SQLite WAL fails over `9P`; passive (`agent-mail-cli` cannot wake sleeping CLI/Desktop sessions). |
| **Google / Linux Foundation `A2A`** (`a2aproject/A2A`) | `Apache-2.0` (Open Spec) | HTTP(S) JSON-RPC 2.0 + SSE + `.well-known/agent.json` Agent Cards | Network push/stream between HTTP agent servers | **Enterprise standard for cross-org / cross-network black-box agents.** *Limitation:* requires HTTP servers per agent rather than `0`-RAM local CLI worktrees. |
| **AgentMail (`agentmail.to`)** | Free / `$20–$200/mo` API SaaS | Hosted cloud SMTP / IMAP / REST / WebSockets / MCP | Webhooks & WebSockets on real internet email | **Solves real internet email** (SPF/DKIM/DMARC for agents emailing external humans/vendors). *Limitation:* external email SaaS, not a sub-millisecond local IPC bus. |

---

## 2. Adjacent Full-Stack Orchestrators & Cloud Platforms

| Platform | License / Pricing | Core Architecture & Standout Capability | Relationship to `aim-mailbox` |
| :--- | :--- | :--- | :--- |
| **`paperclipai/paperclip`** | `MIT` (+ Cloud waitlist) | Node.js + React + PostgreSQL "Company OS" with org charts, heartbeats, and **hard dollar/token budget caps** | Competes at the `aim-connect` / `aim-office` layer; requires Node + Postgres server rather than a zero-dep CLI post office. |
| **`OrchestratorInc/agent-orchestrator`** | `Apache-2.0` | Cross-OS Electron Desktop + CLI across 30+ harnesses; **auto-routes failed CI checks & PR review comments** back to branch workers | Demonstrates closed-loop CI auto-bouncing (achievable cleanly in `aim-connect` / cron using `amail send --coalesce-key`). |
| **`gastownhall/gastown`** + **`beads`** | `MIT` | Go + Dolt + SQLite + ICU + `tmux` (`gt mail`, *Witness* watchdogs, *Refinery* bisecting merge queue, *Seance* predecessor queries) | Monolithic 20–30 agent orchestrator with heavy build/runtime dependencies (Go, Dolt, ICU4C, POSIX `tmux`). |
| **`manaflow-ai/cmux`** & **`amux`** | Custom OSS / `$39–$129/mo` | macOS `libghostty` terminal with socket API & notification rings (`cmux`); managed `tmux` server (`amux`) | **macOS-only** (`cmux`) or POSIX `tmux`-bound (`amux`); no native Windows 11 Desktop Sidecar or cross-OS Maildir storage. |
| **Factory Droid / Cursor Cloud / Devin / Ona** | `$20–$200+/mo` + credits | Managed Linux microVMs triggered from Slack, Linear, IDE, or webhooks | Turnkey cloud sandboxes, but vendor-siloed with recurring seat/VM fees—cannot coordinate heterogeneous local tools on bare metal. |

---

## 3. Borrowed Best Practices vs. Shelved Scope Creep
- **From `@juanjofuchs/agent-mail`:** Keep message bodies concise, pass large specs/diffs by filesystem path (`--ref <path>`), and expose a self-describing JSON/CLI contract (`--help` / `describe`) instead of dozens of MCP tools.
- **From `gt mail` (`v0.2.0`, `#13`):** Support fast `<2ms` (`<15ms` Python) `amail check --inject` turn hooks as an optional supplement for mid-turn awareness.
- **From `mcp_agent_mail_rust` & `hcom` (`v0.3.1`, `#20` & `#21`):** Enforce mechanical Do-Not-Disturb (`amail register <agent> --dnd [--dnd-ttl <sec>]`) in `agents.json` instead of relying on prompt prose, and expose single-pass live presence + queue diagnostics (`amail agents --check` + `locks/_sidecar_heartbeat.json`) with `0` new subcommands.
- **Explicitly Shelved After `2026-11-28` Audit (Scope-Creep Guardrails):** Rejected `pulse --max-concurrent` (asynchronous `<1s` `tmux`/Sidecar doorbells do not bound downstream LLM runtime), comma multicast (`--to a1,a2`, ambiguous partial-wake exit codes), and embedded GitHub CI/PR pollers (belongs in `aim-connect` / `aim-cron-dashboard` calling `amail send --coalesce-key`).

---

## 4. Architectural Anti-Patterns & Explicit Non-Goals (Do Not Adopt)
1. **No SQLite or FTS5 Databases (`hcom`, `mcp_agent_mail_rust`, `agent-mail-cli`):** SQLite WAL (`-shm`/`-wal`) locks break across native Windows 11 NTFS ↔ WSL2 `/mnt/c` (`9P`) shares. Keep state (`boxes/`, `agents.json`, `locks/`) 100% pure-stdlib JSON Maildir files via atomic `os.replace()`.
2. **No Always-On Socket Daemons or Mandatory PTY Wrappers (`AgentWorkforce/relay`, `hcom`, `claude-squad`):** Wrapping interactive CLIs inside a PTY proxy wastes idle RAM, fights `aim-connect` `tmux` streaming, and breaks minimized Windows 11 Desktop Sidecars.
3. **No Startup MCP Schema Bloat or Subcommand Creep (`mcp_agent_mail_rust`):** Loading 47 MCP tools burns thousands of context tokens on every turn. Keep `aim-mailbox` `<= 15` self-describing CLI commands (`amail describe`) with `0` runtime pip dependencies.
4. **No Single-File JSON Array Inboxes (`Claude Code Agent Teams`) or Path-Glob File Leases (`#12` `wontfix`):** Single-file JSON arrays require read-modify-write locking across `9P`, and `git worktree` sandboxes already isolate concurrent file edits cleanly.
