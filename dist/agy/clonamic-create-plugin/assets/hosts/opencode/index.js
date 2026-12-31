import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const HOOK_TIMEOUT_MS = 15_000;
const MAX_STEP_BYTES = 256 * 1024;
const HOOK_MODES = {
  SessionStart: "session-start",
  Prompt: "prompt-submit",
  Stop: "stop",
  ToolExecuteBefore: "pre-tool",
  ToolExecuteAfter: "post-tool",
};

function readJson(relPath) {
  try {
    return JSON.parse(fs.readFileSync(path.join(HERE, relPath), "utf8"));
  } catch {
    return null;
  }
}

function readAlwaysOn() {
  const file = path.join(HERE, "always-on.md");
  if (!fs.existsSync(file)) return "";
  try {
    return fs.readFileSync(file, "utf8").trim();
  } catch {
    return "";
  }
}

function configuredHookModes() {
  const cfg = readJson("hooks/hooks.json");
  const root = cfg && typeof cfg.hooks === "object" ? cfg.hooks : null;
  if (!root) return new Set();
  const modes = new Set();
  for (const eventName of Object.keys(root)) {
    if (HOOK_MODES[eventName]) modes.add(HOOK_MODES[eventName]);
  }
  return modes;
}

function runHookScript(mode, payload) {
  const script = path.join(HERE, "hooks", "hook.py");
  if (!fs.existsSync(script)) return Promise.resolve({ ok: false, output: "" });
  return new Promise((resolve) => {
    let stdout = "";
    let settled = false;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve({ ok, output: stdout.trim() });
    };
    const child = spawn("python3", ["-I", script, mode], {
      cwd: HERE,
      stdio: ["pipe", "pipe", "pipe"],
    });
    const timer = setTimeout(() => {
      try { child.kill("SIGTERM"); } catch {}
      finish(false);
    }, HOOK_TIMEOUT_MS);
    child.stdout?.on("data", (chunk) => {
      if (stdout.length < 65_536) stdout += chunk.toString("utf8");
    });
    child.on("error", () => finish(false));
    child.on("close", (code) => finish(code === 0));
    try {
      child.stdin?.end(JSON.stringify(payload || {}));
    } catch {
      finish(false);
    }
  });
}

function parseFrontmatter(raw) {
  const normalized = raw.replace(/\r\n/g, "\n");
  if (!normalized.startsWith("---\n")) {
    return { meta: {}, body: normalized };
  }
  const end = normalized.indexOf("\n---\n", 4);
  if (end === -1) {
    return { meta: {}, body: normalized };
  }
  const meta = {};
  for (const line of normalized.slice(4, end).split("\n")) {
    const idx = line.indexOf(":");
    if (idx === -1) continue;
    const key = line.slice(0, idx).trim();
    let val = line.slice(idx + 1).trim();
    if (
      (val.startsWith('"') && val.endsWith('"')) ||
      (val.startsWith("'") && val.endsWith("'"))
    ) {
      val = val.slice(1, -1);
    }
    meta[key] = val;
  }
  return { meta, body: normalized.slice(end + 5).replace(/^\n+/, "") };
}

function discoverSkills() {
  const dir = path.join(HERE, "skills");
  if (!fs.existsSync(dir)) return [];
  const skills = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const file = path.join(dir, entry.name, "SKILL.md");
    if (!fs.existsSync(file)) continue;
    try {
      const { meta, body } = parseFrontmatter(fs.readFileSync(file, "utf8"));
      const userOnly = meta["disable-model-invocation"] === "true";
      skills.push({
        id: entry.name,
        name: meta.name || entry.name,
        description: meta.description || "",
        path: file,
        content: body,
        autoinvoke: !userOnly,
        userOnly,
      });
    } catch {
      // Skip unreadable skill files without blocking startup.
    }
  }
  return skills;
}

function discoverAgents() {
  const dir = path.join(HERE, "agents");
  if (!fs.existsSync(dir)) return [];
  const agents = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".md")) continue;
    const file = path.join(dir, entry.name);
    const id = entry.name.slice(0, -3);
    try {
      const { meta, body } = parseFrontmatter(fs.readFileSync(file, "utf8"));
      agents.push({
        id: meta.name || id,
        name: meta.name || id,
        description: meta.description || "",
        system: body,
      });
    } catch {
      // Skip unreadable agent files without blocking startup.
    }
  }
  return agents;
}

const META = readJson(".opencode-plugin/plugin.json") || {};
const PLUGIN_ID = META.name || path.basename(HERE);

export default {
  id: PLUGIN_ID,
  async setup(ctx) {
    if (!ctx) return () => {};
    const skills = discoverSkills();
    const agents = discoverAgents();
    const alwaysOn = readAlwaysOn();
    const hookModes = configuredHookModes();
    const registrations = [];

    if (skills.length > 0 && typeof ctx.skill?.transform === "function") {
      registrations.push(
        await ctx.skill.transform((editor) => {
          for (const skill of skills) {
            editor.add({
              id: skill.id,
              name: skill.name,
              description: skill.description,
              path: skill.path,
              content: skill.content,
              autoinvoke: skill.autoinvoke,
            });
          }
        }),
      );
    }

    const userOnlySkills = skills.filter((s) => s.userOnly);
    if (userOnlySkills.length > 0 && typeof ctx.command?.transform === "function") {
      registrations.push(
        await ctx.command.transform((editor) => {
          for (const skill of userOnlySkills) {
            editor.add({
              name: skill.id,
              description: skill.description,
              execute: async ({ sessionID, prompt, delivery }) => {
                const raw = prompt?.text || "";
                const sep = raw && !raw.startsWith("\n") && !raw.startsWith("\r") ? " " : "";
                const text = raw ? `/${skill.id}${sep}${raw}` : `/${skill.id}`;
                const nextSkills = [...(prompt?.skills || [])];
                if (!nextSkills.some((s) => s?.id === skill.id)) {
                  nextSkills.push({ id: skill.id });
                }
                await ctx.session.prompt({
                  ...prompt,
                  sessionID,
                  text,
                  skills: nextSkills,
                  delivery,
                });
              },
            });
          }
        }),
      );
    }

    if (agents.length > 0 && typeof ctx.agent?.transform === "function") {
      registrations.push(
        await ctx.agent.transform((editor) => {
          for (const agentDef of agents) {
            editor.update(agentDef.id, (agent) => {
              agent.name = agentDef.name;
              agent.description = agentDef.description;
              agent.mode = "subagent";
              agent.system = agentDef.system;
            });
          }
        }),
      );
    }

    const startedSessions = new Set();
    const alwaysOnKey = `${PLUGIN_ID}:always-on`;
    if (
      typeof ctx.session?.hook === "function" &&
      (alwaysOn || hookModes.has("session-start") || hookModes.has("prompt-submit"))
    ) {
      registrations.push(
        await ctx.session.hook("prompt", async (event) => {
          const sid = event?.sessionID;
          if (sid && !startedSessions.has(sid)) {
            startedSessions.add(sid);
            if (alwaysOn && typeof ctx.session?.instructions?.entry?.put === "function") {
              try {
                await ctx.session.instructions.entry.put({
                  sessionID: sid,
                  key: alwaysOnKey,
                  value: alwaysOn,
                });
              } catch {}
            }
            if (hookModes.has("session-start")) {
              await runHookScript("session-start", { session_id: sid });
            }
          }
          if (hookModes.has("prompt-submit")) {
            await runHookScript("prompt-submit", {
              session_id: sid || "",
              prompt: event?.prompt?.text || "",
            });
          }
        }),
      );
    }

    if (typeof ctx.session?.hook === "function" && hookModes.has("pre-tool")) {
      registrations.push(
        await ctx.session.hook("tool.execute.before", async (event) => {
          await runHookScript("pre-tool", {
            session_id: event?.sessionID || "",
            tool_name: event?.tool || "",
          });
        }),
      );
    }

    if (typeof ctx.session?.hook === "function" && hookModes.has("post-tool")) {
      registrations.push(
        await ctx.session.hook("tool.execute.after", async (event) => {
          await runHookScript("post-tool", {
            session_id: event?.sessionID || "",
            tool_name: event?.tool || "",
          });
        }),
      );
    }

    const controller = new AbortController();
    const steps = new Map();
    const pendingStops = new Set();
    let consuming = Promise.resolve();

    if (hookModes.has("stop") && typeof ctx.event?.subscribe === "function") {
      const types = [
        "session.deleted",
        "session.step.started",
        "session.tool.called",
        "session.text.ended",
        "session.step.ended",
      ];
      const myDir = ctx.location?.directory;
      consuming = (async () => {
        try {
          for await (const ev of ctx.event.subscribe({ types, signal: controller.signal })) {
            if (controller.signal.aborted) break;
            if (ev?.location?.directory && myDir && ev.location.directory !== myDir) continue;
            const sid = ev?.data?.sessionID || ev?.sessionID;
            if (!sid) continue;
            if (ev.type === "session.deleted") {
              steps.delete(sid);
              startedSessions.delete(sid);
              continue;
            }
            if (ev.type === "session.step.started") {
              steps.set(sid, { text: "", bytes: 0 });
            } else if (ev.type === "session.tool.called") {
              steps.delete(sid);
            } else if (ev.type === "session.text.ended") {
              const step = steps.get(sid);
              const text = ev?.data?.text;
              if (step && typeof text === "string" && step.bytes <= MAX_STEP_BYTES) {
                step.bytes += Buffer.byteLength(text);
                step.text = step.bytes <= MAX_STEP_BYTES ? step.text + text : "";
              }
            } else if (ev.type === "session.step.ended") {
              const step = steps.get(sid);
              steps.delete(sid);
              if (step && ev?.data?.finish === "stop") {
                const task = runHookScript("stop", {
                  session_id: sid,
                  last_assistant_message: step.text,
                });
                pendingStops.add(task);
                task.finally(() => pendingStops.delete(task));
              }
            }
          }
        } catch {
          // Subscription ended or aborted during shutdown.
        }
      })();
    }

    return async () => {
      controller.abort();
      await Promise.allSettled([
        consuming,
        ...pendingStops,
        ...registrations.map((reg) => reg?.dispose?.()),
      ]);
      steps.clear();
      startedSessions.clear();
    };
  },
};
