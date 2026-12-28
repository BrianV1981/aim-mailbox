from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .store import (
    MailboxError,
    _chmod_safe,
    _unlink_with_retry,
    resolve_mailbox_dir,
    validate_agent_id,
    write_json_atomic,
    write_text_atomic,
)

_PATCH_BEGIN = "# --- BEGIN AIM-MAILBOX DSH PLUGIN ---"
_PATCH_END = "# --- END AIM-MAILBOX DSH PLUGIN ---"

_DEFAULT_SKILL_FALLBACK = """---
name: aim-mail
description: Canonical A-Mail (amail / aim-mail) cross-OS, cross-harness inter-agent communication and wake-dispatch protocol powered by aim-mailbox.
---

# A-Mail (`amail` / `aim-mail`)

Use the `aim_mail` tool (or `amail` CLI) for all inter-agent Maildir communication (`inbox`, `read`, `send`, `reply`, `ack`, `check`, `agents`, `wait`).
- Set `--from <your-agent-id>` and `--reply-to <your-agent-id>`.
- Initial peer dispatches require `--operator-approved`; 1-hop replies on an inbound thread are pre-authorized.
- End final closeout reports with `DO NOT reply` (`--no-ack-required`).
"""

_DSH_PLUGIN_INDEX_JS = r"""import { execFile } from "node:child_process";
import { createHash, randomBytes, randomUUID, timingSafeEqual } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const name = "aim-mailbox";
export const inject = [
  "tools",
  "skills",
  "agents",
  "sessions",
  "sessionController",
  "workspaceRegistry",
];

const ALLOWED_SUBCOMMANDS = new Set([
  "inbox",
  "read",
  "send",
  "reply",
  "ack",
  "check",
  "agents",
  "wait",
  "describe",
]);

const MAX_WAKE_BODY_BYTES = 256 * 1024;
const MAX_TOOL_ARGS = 64;
const MAX_TOOL_ARG_CHARS = 32768;
const MAX_TOOL_WAIT_TIMEOUT_SEC = 55;
const SAFE_AGENT_ID = /^[a-z0-9][a-z0-9_.-]{0,63}$/;

function sanitizeAgentId(raw) {
  let clean = String(raw || "").trim();
  if (clean.startsWith("@")) clean = clean.slice(1);
  clean = clean.toLowerCase();
  if (!clean || clean.includes("..") || clean.endsWith(".") || !SAFE_AGENT_ID.test(clean)) {
    return null;
  }
  return clean;
}

function normalizeWorkspaceKey(raw) {
  let text = String(raw || "").trim();
  if (!text) return "";
  if (text.toLowerCase().startsWith("file://")) {
    try {
      const u = new URL(text);
      text = decodeURIComponent(u.pathname || "");
    } catch {
      // keep raw
    }
  }
  text = text.replace(/\\/g, "/");
  if (/^\/[A-Za-z]:(?:\/|$)/.test(text)) {
    text = text.slice(1);
  }
  const mWsl = /^\/mnt\/([A-Za-z])(?:\/(.*))?$/.exec(text);
  if (mWsl) {
    const rest = mWsl[2] || "";
    text = rest ? `${mWsl[1]}:/${rest}` : `${mWsl[1]}:/`;
  }
  text = text.replace(/\/+/g, "/");
  if (text.length > 1 && !/^[A-Za-z]:\/$/.test(text)) {
    text = text.replace(/\/+$/, "");
  }
  if (/^[A-Za-z]:(?:\/|$)/.test(text)) {
    text = text.toLowerCase();
  }
  return text;
}

function tryRealpathKey(rawPath) {
  const raw = String(rawPath || "").trim();
  if (!raw) return "";
  try {
    if (fs.existsSync(raw)) {
      return normalizeWorkspaceKey(fs.realpathSync(raw));
    }
  } catch {
    // ignore inaccessible or foreign-OS paths
  }
  return normalizeWorkspaceKey(raw);
}

function writeFileAtomic(dstPath, content, mode = 0o600) {
  const dir = path.dirname(dstPath);
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  const tmpPath = path.join(dir, `.tmp_${path.basename(dstPath)}_${process.pid}_${randomBytes(4).toString("hex")}`);
  try {
    fs.writeFileSync(tmpPath, content, { encoding: "utf8", mode, flag: "wx" });
    try {
      fs.chmodSync(tmpPath, mode);
    } catch {
      // chmod is best-effort on Windows NTFS
    }
    let lastErr = null;
    for (let attempt = 0; attempt < 4; attempt += 1) {
      try {
        fs.renameSync(tmpPath, dstPath);
        lastErr = null;
        break;
      } catch (err) {
        if (err && (err.code === "EPERM" || err.code === "EBUSY" || err.code === "EACCES")) {
          lastErr = err;
          continue;
        }
        throw err;
      }
    }
    if (lastErr) throw lastErr;
  } catch (err) {
    try {
      if (fs.existsSync(tmpPath)) fs.unlinkSync(tmpPath);
    } catch {
      // best-effort temp cleanup
    }
    throw err;
  }
}

function stripFrontmatter(markdown) {
  const text = String(markdown || "");
  if (!text.startsWith("---")) return text.trim();
  const end = text.indexOf("\n---", 3);
  if (end === -1) return text.trim();
  const after = text.indexOf("\n", end + 4);
  return (after === -1 ? "" : text.slice(after + 1)).trim();
}

function resolveAgentIdForCwd(mailboxDir, sessionCwd, fallbackAgentId) {
  const safeFallback = sanitizeAgentId(fallbackAgentId) || "default";
  const agentsFile = path.join(mailboxDir, "agents.json");
  const targetKey = tryRealpathKey(sessionCwd);
  if (targetKey && fs.existsSync(agentsFile)) {
    try {
      const parsed = JSON.parse(fs.readFileSync(agentsFile, "utf8"));
      const agents = parsed && typeof parsed.agents === "object" ? parsed.agents : {};
      let fallbackMatch = null;
      let sawInvalidCwdMatch = false;
      for (const [aid, cfg] of Object.entries(agents)) {
        if (!cfg || typeof cfg !== "object") continue;
        const cfgKey = tryRealpathKey(cfg.cwd || "");
        if (!cfgKey || cfgKey !== targetKey) continue;
        const safeAid = sanitizeAgentId(aid);
        if (!safeAid) {
          sawInvalidCwdMatch = true;
          continue;
        }
        if (String(cfg.driver || "") === "dsh-desktop") return safeAid;
        if (fallbackMatch === null) fallbackMatch = safeAid;
      }
      if (fallbackMatch !== null) return fallbackMatch;
      if (sawInvalidCwdMatch) return null;
      const fbCfg = agents[safeFallback];
      const fbCwdKey = fbCfg && typeof fbCfg === "object" ? tryRealpathKey(fbCfg.cwd || "") : "";
      if (fbCwdKey && fbCwdKey !== targetKey) return null;
    } catch {
      // ignore transient read/JSON errors
    }
  }
  return safeFallback;
}

function scanUnreadSummary(mailboxDir, agentId) {
  const safeId = sanitizeAgentId(agentId);
  if (!safeId) return null;
  const boxesRoot = path.resolve(mailboxDir, "boxes");
  const unreadDir = path.resolve(boxesRoot, safeId, "unread");
  if (!unreadDir.startsWith(boxesRoot + path.sep)) return null;
  if (!fs.existsSync(unreadDir)) return null;
  let entries;
  try {
    entries = fs.readdirSync(unreadDir);
  } catch {
    return null;
  }
  const jsonFiles = entries.filter((f) => f.endsWith(".json") && !f.startsWith(".")).sort();
  if (jsonFiles.length === 0) return null;

  const ids = [];
  const senders = new Set();
  for (const fn of jsonFiles) {
    try {
      const env = JSON.parse(fs.readFileSync(path.join(unreadDir, fn), "utf8"));
      ids.push(String(env.id || fn.slice(0, -5)));
      senders.add(sanitizeAgentId(env.from) || "peer");
    } catch {
      ids.push(fn.slice(0, -5));
    }
  }
  const sortedSenders = [...senders].sort();
  const digest = createHash("sha256").update(JSON.stringify(ids)).digest("hex");
  return { count: ids.length, ids, senders: sortedSenders, digest };
}

function deepFreeze(obj) {
  if (obj && typeof obj === "object" && !Object.isFrozen(obj)) {
    Object.freeze(obj);
    for (const key of Object.keys(obj)) {
      deepFreeze(obj[key]);
    }
  }
  return obj;
}

function buildReminderMessage(agentId, summary) {
  const senderList = summary.senders.join(", ") || "peer";
  const text = [
    "<system-reminder>",
    `[AIM-MAILBOX: ${summary.count} unread message(s) for '${agentId}' from ${senderList} — call the \`aim_mail\` tool with \`{"subcommand": "inbox", "args": ["${agentId}", "--state", "active"]}\` and \`{"subcommand": "read", "args": ["${agentId}", "<id>"]}\`]`,
    "</system-reminder>",
  ].join("\n");
  return deepFreeze({
    id: randomUUID(),
    role: "user",
    content: [{ type: "text", text }],
    source: {
      kind: "aim-mailbox-unread",
      agentId,
      digest: summary.digest,
    },
  });
}

function verifyBearerToken(authHeader, expectedToken) {
  if (typeof authHeader !== "string" || !authHeader.startsWith("Bearer ")) return false;
  const actual = Buffer.from(authHeader.slice(7).trim(), "utf8");
  const expected = Buffer.from(expectedToken, "utf8");
  return actual.byteLength === expected.byteLength && timingSafeEqual(actual, expected);
}

function isRegisteredDshWorkspace(mailboxDir, targetKey) {
  if (!targetKey) return false;
  const agentsFile = path.join(mailboxDir, "agents.json");
  if (!fs.existsSync(agentsFile)) return false;
  try {
    const parsed = JSON.parse(fs.readFileSync(agentsFile, "utf8"));
    const agents = parsed && typeof parsed.agents === "object" ? parsed.agents : {};
    for (const cfg of Object.values(agents)) {
      if (!cfg || typeof cfg !== "object") continue;
      if (String(cfg.driver || "") !== "dsh-desktop") continue;
      const cfgKey = tryRealpathKey(cfg.cwd || "");
      if (cfgKey && cfgKey === targetKey) return true;
    }
  } catch {
    return false;
  }
  return false;
}

async function resolveOrCreateDshSession(ctx, { sessionId, cwd, mailboxDir }) {
  const explicitSid = String(sessionId || "").trim();
  if (explicitSid) {
    return { sessionId: explicitSid, resolvedDynamically: false };
  }
  const rawCwd = String(cwd || "").trim();
  if (!rawCwd) {
    throw new Error("dsh-desktop wake requires either session_id or cwd.");
  }

  const targetKey = tryRealpathKey(rawCwd);
  const archived = new Set(ctx.workspaceRegistry?.archivedSessionIds || []);
  const liveAgentIds = new Set((ctx.agents?.list?.() || []).map((a) => a.id));

  const isEligibleSession = (sid) => {
    if (!sid || archived.has(sid)) return false;
    const sess = ctx.sessions?.get?.(sid);
    if (sess?.header?.origin === "subagent") return false;
    return true;
  };

  let matchedWorkspace = null;
  for (const ws of ctx.workspaceRegistry?.list?.() || []) {
    if (tryRealpathKey(ws.path) === targetKey) {
      matchedWorkspace = ws;
      break;
    }
  }

  if (matchedWorkspace) {
    const eligible = (matchedWorkspace.sessionIds || []).filter(isEligibleSession);
    const liveMatch = [...eligible].reverse().find((sid) => liveAgentIds.has(sid));
    if (liveMatch) {
      return { sessionId: liveMatch, resolvedDynamically: true };
    }
    if (eligible.length > 0) {
      return { sessionId: eligible[eligible.length - 1], resolvedDynamically: true };
    }
    const created = await ctx.sessionController.commands.create({ workspaceId: matchedWorkspace.id });
    return { sessionId: created.sessionId, resolvedDynamically: true };
  }

  for (const sess of ctx.sessions?.list?.() || []) {
    const hdr = sess?.header;
    if (!hdr || hdr.origin === "subagent" || archived.has(hdr.id)) continue;
    if (hdr.cwd && tryRealpathKey(hdr.cwd) === targetKey) {
      return { sessionId: hdr.id, resolvedDynamically: true };
    }
  }

  let localCwd = rawCwd;
  const mWsl = /^\/mnt\/([A-Za-z])(?:\/(.*))?$/.exec(rawCwd.replace(/\\/g, "/"));
  if (process.platform === "win32" && mWsl) {
    localCwd = `${mWsl[1].toUpperCase()}:\\${(mWsl[2] || "").replace(/\//g, "\\")}`;
  }
  if (
    isRegisteredDshWorkspace(mailboxDir, targetKey) &&
    fs.existsSync(localCwd) &&
    fs.statSync(localCwd).isDirectory()
  ) {
    const canonicalCwd = fs.realpathSync(localCwd);
    let wsCreated = null;
    if (typeof ctx.workspaceRegistry?.create === "function") {
      try {
        wsCreated = await ctx.workspaceRegistry.create(canonicalCwd);
      } catch {
        wsCreated = null;
      }
    }
    const created = wsCreated
      ? await ctx.sessionController.commands.create({ workspaceId: wsCreated.id })
      : await ctx.sessionController.commands.create({ cwd: canonicalCwd });
    return { sessionId: created.sessionId, resolvedDynamically: true };
  }

  throw new Error(`No DeepSeek Harness workspace or local directory found for cwd '${rawCwd}'.`);
}

export async function apply(ctx, config = {}) {
  const mailboxDir = path.resolve(
    String(config.mailboxDir || process.env.AIM_MAILBOX_DIR || path.join(os.homedir(), ".aim", "mailbox"))
  );
  const inferredDshHome = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
  const dshHome = path.resolve(
    String(
      config.dshHome ||
        process.env.DSH_HOME ||
        (fs.existsSync(path.join(inferredDshHome, "skills")) ? inferredDshHome : path.join(os.homedir(), ".dsh"))
    )
  );
  const defaultAgentId = sanitizeAgentId(config.agentId || "default") || "default";
  const pythonExe = String(
    config.pythonExe || (process.platform === "win32" ? "python.exe" : "python3")
  );
  const pkgSrcRoot = String(config.pkgSrcRoot || "").trim();
  const heartbeatIntervalMs =
    Number(config.heartbeatIntervalMs) > 0 ? Number(config.heartbeatIntervalMs) : 5000;

  // 1. Register canonical aim-mail skill in ctx.skills
  const skillDir = path.join(dshHome, "skills", "aim-mail");
  const skillFile = path.join(skillDir, "SKILL.md");
  if (ctx.skills && typeof ctx.skills.register === "function" && fs.existsSync(skillFile)) {
    try {
      const rawSkill = fs.readFileSync(skillFile, "utf8");
      const body = stripFrontmatter(rawSkill);
      if (body) {
        ctx.effect(() =>
          ctx.skills.register({
            name: "aim-mail",
            description:
              "Canonical A-Mail (amail / aim-mail) cross-OS, cross-harness inter-agent communication and wake-dispatch protocol powered by aim-mailbox.",
            content: body,
            resourceBase: { kind: "directory", path: skillDir },
          })
        );
      }
    } catch {
      // local skill-filesystem provider still serves ~/.dsh/skills/aim-mail
    }
  }

  // 2. Register Host-plane `aim_mail` tool (executes outside Windows pwsh ACL sandbox)
  if (ctx.tools && typeof ctx.tools.register === "function") {
    const aimMailTool = {
      name: "aim_mail",
      description:
        "Execute A-Mail (`amail` / `aim-mail`) post-office commands (`inbox`, `read`, `send`, `reply`, `ack`, `check`, `agents`, `wait`, `describe`) directly on the Host plane without triggering Windows PowerShell sandbox ACL prompts.",
      parameters: {
        type: "object",
        additionalProperties: false,
        required: ["subcommand"],
        properties: {
          subcommand: {
            type: "string",
            enum: [...ALLOWED_SUBCOMMANDS],
            description: "A-Mail subcommand to execute.",
          },
          args: {
            type: "array",
            items: { type: "string" },
            description:
              "CLI arguments passed after the subcommand (do NOT pass --mailbox-dir; mailbox root is pinned by Host config).",
          },
        },
      },
      output: {
        schema: {
          type: "object",
          additionalProperties: false,
          required: ["exitCode", "stdout", "stderr"],
          properties: {
            exitCode: { type: "integer" },
            stdout: { type: "string" },
            stderr: { type: "string" },
          },
        },
        render(_args, value) {
          const combined = [value.stdout, value.stderr].filter(Boolean).join("\n").trim();
          return [{ type: "text", text: combined || `(exit ${value.exitCode})` }];
        },
      },
      presentCall(args) {
        const sub = String(args?.subcommand || "");
        const readOnly = ["inbox", "read", "check", "agents", "describe", "wait"].includes(sub);
        return {
          card: "generic",
          title: `amail ${sub}`.trim(),
          kind: readOnly ? "read" : "other",
          rawInput: args,
        };
      },
      isConcurrencySafe(args) {
        return ["inbox", "check", "agents", "describe"].includes(String(args?.subcommand || ""));
      },
      execute(args) {
        const sub = String(args?.subcommand || "").trim();
        if (!ALLOWED_SUBCOMMANDS.has(sub)) {
          return Promise.reject(
            new Error(`Unsupported aim_mail subcommand '${sub}'. Allowed: ${[...ALLOWED_SUBCOMMANDS].join(", ")}`)
          );
        }
        const rawArgs = Array.isArray(args?.args) ? args.args : [];
        if (rawArgs.length > MAX_TOOL_ARGS) {
          return Promise.reject(new Error(`aim_mail 'args' exceeds maximum of ${MAX_TOOL_ARGS} items.`));
        }
        const cleanArgs = [];
        let sawTimeout = false;
        for (let idx = 0; idx < rawArgs.length; idx += 1) {
          const token = String(rawArgs[idx]);
          if (token.includes("\0")) {
            return Promise.reject(new Error("aim_mail arguments cannot contain NUL bytes."));
          }
          if (token.length > MAX_TOOL_ARG_CHARS) {
            return Promise.reject(new Error(`aim_mail argument exceeds ${MAX_TOOL_ARG_CHARS} characters.`));
          }
          const flagName = token.startsWith("-") ? token.split("=", 1)[0].toLowerCase() : "";
          if (
            flagName &&
            (flagName.startsWith("--mailbox") ||
              ["--m", "--ma", "--mai", "--mail", "--mailb", "--mailbo"].includes(flagName))
          ) {
            return Promise.reject(new Error("Overriding --mailbox-dir is forbidden in aim_mail tool."));
          }
          if (flagName && (flagName === "--body-file" || flagName.startsWith("--body-f") || flagName === "--body-")) {
            return Promise.reject(
              new Error("--body-file is forbidden in aim_mail tool; pass UTF-8 text directly via --body.")
            );
          }
          if (
            flagName &&
            (flagName.startsWith("--operator") ||
              flagName.startsWith("--no-operator") ||
              flagName.startsWith("--hop") ||
              flagName.startsWith("--max-h"))
          ) {
            return Promise.reject(new Error(`Flag '${flagName}' is forbidden in aim_mail tool.`));
          }
          if (sub === "wait") {
            if (flagName.startsWith("--time") && flagName !== "--timeout") {
              return Promise.reject(new Error(`Abbreviated timeout flag '${flagName}' is forbidden; use --timeout.`));
            }
            if (token === "--timeout" && idx + 1 < rawArgs.length) {
              sawTimeout = true;
              const num = Number(rawArgs[idx + 1]);
              if (!Number.isFinite(num)) {
                return Promise.reject(new Error(`Invalid wait --timeout value '${rawArgs[idx + 1]}'.`));
              }
              cleanArgs.push("--timeout", String(Math.min(Math.max(0.1, num), MAX_TOOL_WAIT_TIMEOUT_SEC)));
              idx += 1;
              continue;
            }
            if (token.startsWith("--timeout=")) {
              sawTimeout = true;
              const rawVal = token.slice("--timeout=".length);
              const num = Number(rawVal);
              if (!Number.isFinite(num)) {
                return Promise.reject(new Error(`Invalid wait --timeout value '${rawVal}'.`));
              }
              cleanArgs.push(`--timeout=${Math.min(Math.max(0.1, num), MAX_TOOL_WAIT_TIMEOUT_SEC)}`);
              continue;
            }
          }
          cleanArgs.push(token);
        }
        if (sub === "wait" && !sawTimeout) {
          cleanArgs.push("--timeout", "30");
        }

        const env = {
          ...process.env,
          PYTHONUTF8: "1",
          PYTHONIOENCODING: "utf-8",
          AIM_MAILBOX_PINNED_DIR: mailboxDir,
        };
        if (pkgSrcRoot) {
          env.PYTHONPATH = env.PYTHONPATH
            ? `${pkgSrcRoot}${path.delimiter}${env.PYTHONPATH}`
            : pkgSrcRoot;
        }
        const fullArgv = ["-X", "utf8", "-m", "aim_mailbox", "--mailbox-dir", mailboxDir, sub, ...cleanArgs];
        return new Promise((resolvePromise, rejectPromise) => {
          execFile(
            pythonExe,
            fullArgv,
            {
              env,
              timeout: 65000,
              maxBuffer: 4 * 1024 * 1024,
              windowsHide: true,
            },
            (err, stdout, stderr) => {
              if (err && typeof err.code !== "number") {
                rejectPromise(new Error(`Failed to invoke python '${pythonExe}': ${err.message}`));
                return;
              }
              resolvePromise({
                exitCode: err && typeof err.code === "number" ? err.code : 0,
                stdout: String(stdout || ""),
                stderr: String(stderr || ""),
              });
            }
          );
        });
      },
    };
    ctx.effect(() => ctx.tools.register(aimMailTool));
  }

  // 3. Turn-boundary unread Maildir hook on `agent/pre-step` (<1ms local fs check)
  const lastDigestBySession = new Map();
  if (typeof ctx.on === "function") {
    ctx.on("agent/pre-step", async ({ agent, signal }, next) => {
      const decision = await next();
      if (!decision || decision.kind === "reject") return decision;
      signal?.throwIfAborted?.();

      const sessionId = String(agent?.id || "");
      const sessionCwd =
        agent?.session?.header?.cwd || ctx.sessions?.get?.(sessionId)?.header?.cwd || "";
      const resolvedAgent = resolveAgentIdForCwd(mailboxDir, sessionCwd, defaultAgentId);
      const summary = scanUnreadSummary(mailboxDir, resolvedAgent);
      if (!summary) {
        if (sessionId) lastDigestBySession.delete(sessionId);
        return decision;
      }
      if (sessionId && lastDigestBySession.get(sessionId) === summary.digest) {
        return decision;
      }
      if (sessionId) {
        if (lastDigestBySession.size >= 512 && !lastDigestBySession.has(sessionId)) {
          const oldestKey = lastDigestBySession.keys().next().value;
          if (oldestKey !== undefined) lastDigestBySession.delete(oldestKey);
        }
        lastDigestBySession.set(sessionId, summary.digest);
      }
      const reminder = buildReminderMessage(resolvedAgent, summary);
      return {
        ...decision,
        messages: [...(decision.messages || []), reminder],
      };
    });
  }

  // 4. Loopback-only authenticated `/wake` bridge + `_dsh_heartbeat.json`
  const bridgeToken = randomBytes(32).toString("hex");
  const tokenFile = path.join(dshHome, "aim-mailbox-bridge.token");
  const heartbeatFile = path.join(mailboxDir, "locks", "_dsh_heartbeat.json");
  const recentWakeKeys = new Map();
  writeFileAtomic(tokenFile, `${bridgeToken}\n`, 0o600);

  const server = http.createServer(async (req, res) => {
    try {
      if (req.method === "GET" && req.url === "/health") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ ok: true, pid: process.pid }));
        return;
      }
      if (req.method !== "POST" || req.url !== "/wake") {
        res.writeHead(404, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ ok: false, error: "not_found" }));
        return;
      }
      if (!verifyBearerToken(req.headers.authorization, bridgeToken)) {
        res.writeHead(401, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ ok: false, error: "unauthorized" }));
        return;
      }

      const chunks = [];
      let received = 0;
      for await (const chunk of req) {
        received += chunk.length;
        if (received > MAX_WAKE_BODY_BYTES) {
          res.writeHead(413, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: false, error: "payload_too_large" }));
          return;
        }
        chunks.push(chunk);
      }
      const payload = JSON.parse(Buffer.concat(chunks).toString("utf8"));
      const promptText = String(payload?.prompt || "").trim();
      if (!promptText) {
        res.writeHead(400, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ ok: false, error: "missing_prompt" }));
        return;
      }

      const idempKey = String(payload?.idempotency_key || "").trim();
      if (idempKey && recentWakeKeys.has(idempKey)) {
        const cached = recentWakeKeys.get(idempKey);
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ ...cached, deduplicated: true }));
        return;
      }

      const target = await resolveOrCreateDshSession(ctx, {
        sessionId: payload?.session_id,
        cwd: payload?.cwd,
        mailboxDir,
      });
      await ctx.sessionController.commands.prompt(
        {
          sessionId: target.sessionId,
          requestId: randomUUID(),
          mode: "queue",
          content: [{ type: "text", text: promptText }],
        },
        {
          kind: "aim-mailbox-wake",
          rpcId: randomUUID(),
        }
      );
      const okBody = {
        ok: true,
        session_id: target.sessionId,
        resolved_dynamically: target.resolvedDynamically,
      };
      if (idempKey) {
        if (recentWakeKeys.size >= 256) {
          const firstKey = recentWakeKeys.keys().next().value;
          if (firstKey !== undefined) recentWakeKeys.delete(firstKey);
        }
        recentWakeKeys.set(idempKey, okBody);
      }
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(okBody));
    } catch (err) {
      res.writeHead(500, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ ok: false, error: String(err?.message || err) }));
    }
  });

  await new Promise((resolveListen, rejectListen) => {
    server.once("error", rejectListen);
    server.listen(0, "127.0.0.1", () => {
      server.off("error", rejectListen);
      resolveListen();
    });
  });

  const addr = server.address();
  const port = typeof addr === "object" && addr ? addr.port : 0;
  const httpUrl = `http://127.0.0.1:${port}`;
  const hostOs = process.platform === "win32" ? "nt" : "posix";

  const emitHeartbeat = () => {
    try {
      const payload = {
        pid: process.pid,
        host_os: hostOs,
        http_url: httpUrl,
        token_file: tokenFile,
        dsh_home: dshHome,
        interval: Math.round((heartbeatIntervalMs / 1000) * 100) / 100,
        updated_at: new Date().toISOString(),
      };
      writeFileAtomic(heartbeatFile, JSON.stringify(payload, null, 2) + "\n", 0o600);
    } catch {
      // non-fatal across transient NTFS/9P locks
    }
  };
  emitHeartbeat();

  const hbTimer = setInterval(emitHeartbeat, heartbeatIntervalMs);
  hbTimer.unref?.();

  ctx.effect(() => async () => {
    clearInterval(hbTimer);
    try {
      server.closeAllConnections?.();
    } catch {
      // ignore
    }
    await new Promise((resClose) => server.close(() => resClose()));
    for (const f of [heartbeatFile, tokenFile]) {
      try {
        if (fs.existsSync(f)) fs.unlinkSync(f);
      } catch {
        // ignore
      }
    }
  });
}
"""


def _strip_existing_aim_block(raw_yaml: str) -> tuple[str, bool]:
    """Remove delimited AIM-MAILBOX patch block (and any rewritten aim-mailbox-plugin insert block) from YAML text."""
    pattern = re.compile(
        rf"^[ \t]*{re.escape(_PATCH_BEGIN)}.*?^[ \t]*{re.escape(_PATCH_END)}[ \t]*\r?\n?",
        re.MULTILINE | re.DOTALL,
    )
    cleaned, count = pattern.subn("", raw_yaml)
    found = count > 0

    # Fallback: if DSH config editor rewrote cordis.patch.yml without comments, strip standalone insert block
    if not found and "aim-mailbox-plugin/index.js" in cleaned:
        lines = cleaned.splitlines(keepends=True)
        kept: list[str] = []
        i = 0
        while i < len(lines):
            if re.match(r"^- insert:\s*$", lines[i]):
                j = i + 1
                while j < len(lines) and (lines[j].startswith(" ") or lines[j].startswith("\t") or not lines[j].strip()):
                    j += 1
                chunk = "".join(lines[i:j])
                if "aim-mailbox-plugin/index.js" in chunk and chunk.count("- id:") == 1:
                    found = True
                    i = j
                    continue
            kept.append(lines[i])
            i += 1
        cleaned = "".join(kept)

    return cleaned, found


def _render_patch_block(
    *,
    mailbox_dir: Path,
    dsh_home: Path,
    agent_id: str,
    python_exe: str,
    pkg_src_root: str,
) -> str:
    cfg_lines = [
        _PATCH_BEGIN,
        "- insert:",
        "    - id: aim-mailbox",
        '      name: "./aim-mailbox-plugin/index.js"',
        "      config:",
        f"        mailboxDir: {json.dumps(str(mailbox_dir))}",
        f"        dshHome: {json.dumps(str(dsh_home))}",
        f"        agentId: {json.dumps(agent_id)}",
        f"        pythonExe: {json.dumps(python_exe)}",
        f"        pkgSrcRoot: {json.dumps(pkg_src_root)}",
        _PATCH_END,
        "",
    ]
    return "\n".join(cfg_lines)


def _merge_cordis_patch_yaml(existing_yaml: str, patch_block: str) -> str:
    cleaned, _ = _strip_existing_aim_block(existing_yaml)
    non_comment_lines = [
        ln.strip()
        for ln in cleaned.splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    if non_comment_lines == ["[]"]:
        # Replace empty YAML array sentinel `[]` while preserving leading comments
        kept_comments = [ln for ln in cleaned.splitlines() if ln.lstrip().startswith("#")]
        prefix = ("\n".join(kept_comments) + "\n") if kept_comments else ""
        return prefix + patch_block

    base = cleaned.rstrip()
    if not base:
        return patch_block
    return f"{base}\n\n{patch_block}"


def _load_canonical_skill_markdown() -> str:
    try:
        from importlib import resources as _ilr

        bundled = _ilr.files("aim_mailbox").joinpath("assets", "SKILL.md")
        if bundled.is_file():
            return bundled.read_text(encoding="utf-8")
    except Exception:
        pass
    repo_skill = Path(__file__).resolve().parent.parent.parent / "skills" / "aim-mail" / "SKILL.md"
    if repo_skill.is_file():
        return repo_skill.read_text(encoding="utf-8")
    return _DEFAULT_SKILL_FALLBACK


def install_dsh_plugin(
    *,
    agent_id: str = "default",
    mailbox_dir: Path | None = None,
    config_dir: Path | None = None,
    python_exe: str | None = None,
    pkg_src_root: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Install the A-Mail Cordis plugin, desktop `cordis.patch.yml` entry, and `aim-mail` skill into DeepSeek Harness."""
    aid = validate_agent_id(agent_id)
    dsh_home = (
        config_dir
        or Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    ).expanduser().resolve()
    resolved_mb = (mailbox_dir.expanduser().resolve() if mailbox_dir is not None else resolve_mailbox_dir(None))

    profile_dir = (dsh_home / "profiles" / "desktop").resolve()
    if not profile_dir.is_relative_to(dsh_home):
        raise MailboxError(f"Unsafe DSH profile path {profile_dir}: escapes {dsh_home}.")

    plugin_dir = profile_dir / "aim-mailbox-plugin"
    patch_path = profile_dir / "cordis.patch.yml"
    profile_pkg_path = profile_dir / "package.json"
    profile_root_yml = profile_dir / "cordis.yml"
    skill_path = dsh_home / "skills" / "aim-mail" / "SKILL.md"

    py_bin = python_exe or sys.executable
    src_root = pkg_src_root if pkg_src_root is not None else str(Path(__file__).resolve().parent.parent)

    patch_block = _render_patch_block(
        mailbox_dir=resolved_mb,
        dsh_home=dsh_home,
        agent_id=aid,
        python_exe=py_bin,
        pkg_src_root=src_root,
    )

    warnings: list[str] = []
    is_wsl = "microsoft" in platform.release().lower() or bool(os.environ.get("WSL_DISTRO_NAME"))
    if is_wsl and config_dir is None and not os.environ.get("DSH_HOME"):
        warnings.append(
            "Running under WSL without --config-dir wrote to POSIX ~/.dsh; pass --config-dir /mnt/c/Users/<WindowsUser>/.dsh for Windows 11 DeepSeek Harness Desktop."
        )
    if str(dsh_home).startswith("/mnt/") and python_exe is None and py_bin.startswith("/"):
        warnings.append(
            "Target DSH home is on /mnt/<drive> while pythonExe is a POSIX path; Windows DeepSeek Harness requires a Windows Python path in cordis.patch.yml if using the aim_mail tool."
        )

    if not dry_run:
        profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        _chmod_safe(profile_dir, 0o700)
        if not profile_pkg_path.is_file():
            write_json_atomic(
                profile_pkg_path,
                {
                    "name": "dsh-profile-desktop",
                    "private": True,
                    "dependencies": {},
                    "dsh": {
                        "profile": {
                            "bundles": [
                                "@deepseek-ai/dsh-base",
                                "@deepseek-ai/dsh-web-app",
                            ]
                        }
                    },
                },
            )
        if not profile_root_yml.is_file():
            profile_root_yml.write_text("[]\n", encoding="utf-8", newline="\n")

        plugin_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        _chmod_safe(plugin_dir, 0o700)
        write_json_atomic(
            plugin_dir / "package.json",
            {
                "name": "aim-mailbox-dsh-plugin",
                "version": __version__,
                "private": True,
                "description": "A-Mail (aim-mailbox) Cordis host plugin for DeepSeek Harness Desktop",
                "type": "module",
                "main": "./index.js",
                "exports": {".": "./index.js"},
                "engines": {"dsh": ">=0.1.0-0"},
            },
        )
        write_text_atomic(plugin_dir / "index.js", _DSH_PLUGIN_INDEX_JS, mode=0o600, newline="\n")

        existing_yaml = patch_path.read_text(encoding="utf-8") if patch_path.is_file() else ""
        merged_yaml = _merge_cordis_patch_yaml(existing_yaml, patch_block)
        write_text_atomic(patch_path, merged_yaml, mode=0o600, newline="\n")

        write_text_atomic(skill_path, _load_canonical_skill_markdown(), mode=0o600, newline="\n")

    out: dict[str, Any] = {
        "installed": not dry_run,
        "dry_run": dry_run,
        "harness": "dsh",
        "mode": "cordis_plugin",
        "agent_id": aid,
        "target_path": str(patch_path),
        "plugin_dir": str(plugin_dir),
        "skill_path": str(skill_path),
        "mailbox_dir": str(resolved_mb),
        "command": f"cordis:./aim-mailbox-plugin/index.js (agent={aid})",
    }
    if warnings:
        out["warnings"] = warnings
    return out


def uninstall_dsh_plugin(
    *,
    agent_id: str = "default",
    config_dir: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Idempotently remove the A-Mail Cordis plugin, skill bundle, and patch block from DeepSeek Harness."""
    aid = validate_agent_id(agent_id)
    dsh_home = (
        config_dir
        or Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    ).expanduser().resolve()
    profile_dir = (dsh_home / "profiles" / "desktop").resolve()
    if not profile_dir.is_relative_to(dsh_home):
        raise MailboxError(f"Unsafe DSH profile path {profile_dir}: escapes {dsh_home}.")

    plugin_dir = profile_dir / "aim-mailbox-plugin"
    patch_path = profile_dir / "cordis.patch.yml"
    token_file = dsh_home / "aim-mailbox-bridge.token"
    skill_dir = dsh_home / "skills" / "aim-mail"

    found = False
    if patch_path.is_file():
        existing_yaml = patch_path.read_text(encoding="utf-8")
        cleaned_yaml, removed_block = _strip_existing_aim_block(existing_yaml)
        if removed_block:
            found = True
            if not dry_run:
                non_comment = [
                    ln.strip()
                    for ln in cleaned_yaml.splitlines()
                    if ln.strip() and not ln.lstrip().startswith("#")
                ]
                if not non_comment and not cleaned_yaml.strip():
                    final_yaml = "[]\n"
                else:
                    final_yaml = cleaned_yaml.rstrip() + "\n"
                write_text_atomic(patch_path, final_yaml, mode=0o600, newline="\n")

    if plugin_dir.exists():
        found = True
        if not dry_run:
            shutil.rmtree(plugin_dir)

    if token_file.is_file():
        found = True
        if not dry_run:
            _unlink_with_retry(token_file)

    if skill_dir.exists():
        found = True
        if not dry_run:
            shutil.rmtree(skill_dir)

    return {
        "uninstalled": found and not dry_run,
        "found": found,
        "dry_run": dry_run,
        "harness": "dsh",
        "agent_id": aid,
        "target_path": str(patch_path),
    }
