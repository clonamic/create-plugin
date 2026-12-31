import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));

function readJson(relPath) {
  try {
    return JSON.parse(fs.readFileSync(path.join(HERE, relPath), "utf8"));
  } catch {
    return null;
  }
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

    return async () => {
      await Promise.allSettled(registrations.map((reg) => reg?.dispose?.()));
    };
  },
};
