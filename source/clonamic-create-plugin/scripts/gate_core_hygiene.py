#!/usr/bin/env python3
"""Gate: check plugin metadata, frontmatter, length/byte budgets, failure paths, and host/model/tool leakage.

Exit codes:
  0: pass
  1: hygiene findings
  2: usage or repository error
"""

from __future__ import annotations

import os
import sys

if sys.version_info < (3, 12):
    sys.exit("gate_core_hygiene.py requires Python 3.12+.")

sys.dont_write_bytecode = True


def _fast_exec_rust_if_cli() -> None:
    """Zero-import fast path: replace process with native Rust binary before loading ast/argparse."""
    if __name__ != "__main__" or sys.platform == "win32" or os.environ.get("CLONAMIC_NO_RUST") == "1":
        return
    argv = sys.argv[1:]
    explicit: str | None = None
    repo_arg: str | None = None
    as_json = False
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--rust-bin" and i + 1 < len(argv):
            explicit = argv[i + 1]
            i += 2
        elif tok.startswith("--rust-bin="):
            explicit = tok.split("=", 1)[1]
            i += 1
        elif tok == "--repo" and i + 1 < len(argv):
            repo_arg = argv[i + 1]
            i += 2
        elif tok.startswith("--repo="):
            repo_arg = tok.split("=", 1)[1]
            i += 1
        elif tok == "--json":
            as_json = True
            i += 1
        elif tok in ("-h", "--help"):
            return
        else:
            return
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env_bin = os.environ.get("CLONAMIC_GATE_HYGIENE_BIN")
    if env_bin:
        candidates.append(env_bin)
    mach = os.uname().machine.lower() if hasattr(os, "uname") else ""
    if mach:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        plugin_root = os.path.dirname(script_dir)
        candidates.append(os.path.join(plugin_root, "bin", f"{sys.platform}-{mach}", "clonamic-gate-hygiene"))
    for cand in candidates:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            cmd = [cand, "--repo", repo_arg or os.getcwd()]
            if as_json:
                cmd.append("--json")
            os.execv(cand, cmd)


_fast_exec_rust_if_cli()

import argparse
import ast
import json
import platform
import re
import subprocess
import time
from pathlib import Path

from lib.md_refs import parse_frontmatter, prose_lines_without_fences
from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from, rel_path

NAME_RE = re.compile(r"^[a-z0-9-]+$")
RESERVED_PREFIXES = ("claude-", "anthropic-", "cc-plugin-")
ROUTER_STEP_RE = re.compile(r"^\s*#{2,3}\s+S\d+\b")
PLAYBOOK_STEP_HEADING_RE = re.compile(r"^##\s+(S\d+)\b.*$")
HOME_PATH_RE = re.compile(
    r"(?:(?:/" + r"Users|/" + r"home)/[A-Za-z0-9._-]+/|[A-Za-z]:\\" + r"Users\\[A-Za-z0-9._-]+\\)"
)
SUBPROCESS_FUNCS = frozenset({"run", "Popen", "call", "check_call", "check_output"})

DEFAULT_FORBIDDEN_HOSTS = (
    "claude-code",
    "claude code",
    "codex",
    "grok-build",
    "grok build",
    "opencode",
    "antigravity",
    "cursor-agent",
    "cursor",
    "agy",
)
DEFAULT_FORBIDDEN_MODELS = (
    "opus",
    "sonnet",
    "haiku",
    "fable",
    "gpt-5",
    "gpt-6",
    "gemini-4",
    "gemini-helium",
    "gemini-neon",
    "gemini-carbon",
    "grok-4",
)
DEFAULT_FORBIDDEN_TOOLS = (
    "AskUserQuestion",
    "request_user_input",
    "ask_question",
    "ask_user_question",
    "spawn_agent",
    "invoke_subagent",
    "spawn_subagent",
    "TaskCreate",
    "TaskUpdate",
    "TaskList",
    "TaskGet",
    "update_plan",
    "update_steps",
    "todowrite",
    "todo_write",
)
AMBIGUOUS_LOWERCASE_TOOLS = frozenset({"agent", "question", "subagent"})

BUDGETS = {
    "router_max_bytes": 4096,
    "router_max_lines": 80,
    "playbook_max_lines": 260,
    "module_max_lines": 200,
    "principle_max_lines": 120,
    "description_max_chars": 1024,
    "worst_path_max_tokens": 8000,
}

LEAF_REF_RE = re.compile(
    r"(?:`|\()((?:modules|principles)/[A-Za-z0-9._/-]+\.md)(?:`|\))"
)


def _estimate_tokens(text: str) -> int:
    """Deterministic integer token estimator (ASCII 0.25 tok/char, non-ASCII 0.65 tok/char)."""
    if not text:
        return 0
    ascii_cnt = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_cnt = len(text) - ascii_cnt
    return (ascii_cnt * 25 + non_ascii_cnt * 65 + 99) // 100


def _extract_leaf_refs(raw: str) -> set[str]:
    refs: set[str] = set()
    for _, line in prose_lines_without_fences(raw):
        for m in LEAF_REF_RE.finditer(line):
            target = m.group(1)
            if not any(ch in target for ch in ("*", "<", ">", "{", "}")):
                refs.add(target)
    return refs


DEFAULT_VALID_HOOK_MODES = frozenset({"session-start", "prompt-submit", "stop", "pre-tool", "post-tool"})


def _collect_valid_hook_modes(repo: Path) -> set[str]:
    modes = set(DEFAULT_VALID_HOOK_MODES)
    hosts_dir = repo / "hosts"
    if hosts_dir.is_dir():
        for host_file in sorted(hosts_dir.glob("*.json")):
            try:
                data = json.loads(host_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            events = data.get("hooks", {}).get("events", {}) if isinstance(data.get("hooks"), dict) else {}
            if isinstance(events, dict):
                modes.update(k for k in events if isinstance(k, str))
    return modes


def _compile_union(terms: set[str] | tuple[str, ...], *, boundary: str, ignore_case: bool) -> re.Pattern[str]:
    ordered = sorted(terms, key=lambda s: (-len(s), s))
    body = "|".join(re.escape(t) for t in ordered)
    flags = re.I if ignore_case else 0
    return re.compile(rf"(?<!{boundary})(?:{body})(?!{boundary})", flags)


def _collect_forbidden(repo: Path) -> tuple[re.Pattern[str], re.Pattern[str], re.Pattern[str]]:
    hosts = set(DEFAULT_FORBIDDEN_HOSTS)
    tools = set(DEFAULT_FORBIDDEN_TOOLS)
    hosts_dir = repo / "hosts"
    if hosts_dir.is_dir():
        for host_file in sorted(hosts_dir.glob("*.json")):
            try:
                data = json.loads(host_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if isinstance(data.get("host"), str) and data["host"]:
                hosts.add(data["host"])
            tool_map = data.get("tools", {})
            if isinstance(tool_map, dict):
                for val in tool_map.values():
                    items = val if isinstance(val, list) else [val]
                    for item in items:
                        if isinstance(item, str) and item.lower() not in AMBIGUOUS_LOWERCASE_TOOLS:
                            tools.add(item)

    host_rx = _compile_union(hosts, boundary="[A-Za-z0-9_-]", ignore_case=True)
    model_rx = _compile_union(DEFAULT_FORBIDDEN_MODELS, boundary="[A-Za-z0-9_-]", ignore_case=True)
    tool_rx = _compile_union(tools, boundary="[A-Za-z0-9_]", ignore_case=False)
    return host_rx, model_rx, tool_rx


def _scan_leakage(
    md_file: Path,
    repo: Path,
    host_rx: re.Pattern[str],
    model_rx: re.Pattern[str],
    tool_rx: re.Pattern[str],
    findings: list[Finding],
) -> None:
    raw = md_file.read_text(encoding="utf-8")
    rel = rel_path(md_file, repo)
    for lineno, line in prose_lines_without_fences(raw):
        for m in host_rx.finditer(line):
            findings.append(
                Finding(
                    code="HOST_LEAK",
                    severity="error",
                    file=rel,
                    line=lineno,
                    message=f"Host-specific identifier '{m.group(0)}' found in host-agnostic core.",
                    fix="Replace with neutral wording (e.g., 'configured hosts in hosts/*.json' or 'the host environment').",
                )
            )
        for m in model_rx.finditer(line):
            findings.append(
                Finding(
                    code="MODEL_LEAK",
                    severity="error",
                    file=rel,
                    line=lineno,
                    message=f"Vendor model identifier '{m.group(0)}' found in host-agnostic core.",
                    fix="Refer to model capability roles instead of hardcoded vendor model names.",
                )
            )
        for m in tool_rx.finditer(line):
            findings.append(
                Finding(
                    code="TOOL_LEAK",
                    severity="error",
                    file=rel,
                    line=lineno,
                    message=f"Host-specific tool name '{m.group(0)}' found in host-agnostic core.",
                    fix="Use neutral tool names (subagent, question card, todo list) and keep tool IDs in hosts/*.json.",
                )
            )


def _iter_stmts(root: ast.AST):
    """Yield every Python statement node without walking expression subtrees."""
    stack: list[ast.AST] = [root]
    while stack:
        node = stack.pop()
        yield node
        for attr in ("body", "orelse", "finalbody", "handlers", "cases"):
            children = getattr(node, attr, None)
            if children:
                stack.extend(children)


def _iter_calls_in_tree(tree: ast.AST):
    """Yield ast.Call nodes for security invariant checks (shell=True, os.system, eval/exec)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            yield node


def _scan_home_paths(file_path: Path, repo: Path, findings: list[Finding]) -> None:
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    rel = rel_path(file_path, repo)
    for lineno, line in enumerate(raw.replace("\r\n", "\n").splitlines(), start=1):
        m = HOME_PATH_RE.search(line)
        if m:
            findings.append(
                Finding(
                    code="HARDCODED_HOME_PATH",
                    severity="error",
                    file=rel,
                    line=lineno,
                    message=f"Machine-local home path '{m.group(0)}' hardcoded inside portable plugin source.",
                    fix="Resolve paths relative to Path(__file__), --repo, or Path.home() / environment variables.",
                )
            )


def _check_plugin(
    plugin_dir: Path,
    repo: Path,
    host_rx: re.Pattern[str],
    model_rx: re.Pattern[str],
    tool_rx: re.Pattern[str],
    findings: list[Finding],
) -> dict[str, int]:
    metrics = {
        "markdown_files": 0,
        "router_bytes": 0,
        "router_lines": 0,
        "router_est_tokens": 0,
        "worst_path_est_tokens": 0,
    }
    always_on_tokens = 0
    leaf_tokens: dict[str, int] = {}
    playbook_entries: list[tuple[str, int, set[str]]] = []
    meta_file = plugin_dir / "plugin.json"
    rel_meta = rel_path(meta_file, repo)

    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        findings.append(
            Finding(
                code="INVALID_PLUGIN_JSON",
                severity="error",
                file=rel_meta,
                line=exc.lineno,
                message=f"Invalid JSON in plugin.json: {exc.msg}",
                fix="Fix the JSON syntax in plugin.json.",
            )
        )
        return metrics

    name = meta.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        findings.append(
            Finding(
                code="INVALID_PLUGIN_NAME",
                severity="error",
                file=rel_meta,
                line=1,
                message=f"Plugin name {name!r} must match ^[a-z0-9-]+$.",
                fix="Rename plugin using lowercase ASCII letters, digits, and hyphens only.",
            )
        )
    elif name.startswith(RESERVED_PREFIXES):
        findings.append(
            Finding(
                code="RESERVED_PLUGIN_NAME",
                severity="error",
                file=rel_meta,
                line=1,
                message=f"Plugin name {name!r} uses a reserved host prefix.",
                fix="Choose a plugin name without reserved prefixes.",
            )
        )
    elif name != plugin_dir.name:
        findings.append(
            Finding(
                code="PLUGIN_DIR_MISMATCH",
                severity="error",
                file=rel_meta,
                line=1,
                message=f"plugin.json name {name!r} does not match directory name {plugin_dir.name!r}.",
                fix="Align source/<dir> name with plugin.json 'name'.",
            )
        )

    if "version" in meta:
        findings.append(
            Finding(
                code="HARDCODED_VERSION",
                severity="error",
                file=rel_meta,
                line=1,
                message="source/<plugin>/plugin.json must not hardcode 'version'; VERSION at repo root is the single source.",
                fix="Remove 'version' from source/<plugin>/plugin.json so build_wrappers.py injects VERSION.",
            )
        )

    if not isinstance(meta.get("description"), str) or not meta["description"].strip():
        findings.append(
            Finding(
                code="MISSING_DESCRIPTION",
                severity="error",
                file=rel_meta,
                line=1,
                message="plugin.json requires a non-empty 'description'.",
                fix="Add a concise description to plugin.json.",
            )
        )

    declared_hooks = meta.get("hooks")
    if isinstance(declared_hooks, list) and declared_hooks:
        valid_hook_modes = _collect_valid_hook_modes(repo)
        for mode in declared_hooks:
            if not isinstance(mode, str) or mode not in valid_hook_modes:
                findings.append(
                    Finding(
                        code="UNKNOWN_HOOK_MODE",
                        severity="error",
                        file=rel_meta,
                        line=1,
                        message=f"Declared hook mode {mode!r} is not supported by any host ({sorted(valid_hook_modes)}).",
                        fix=f"Use valid hook mode names from {sorted(valid_hook_modes)} in plugin.json.",
                    )
                )
        hook_runner = plugin_dir / "hooks" / "hook.py"
        if not hook_runner.is_file():
            findings.append(
                Finding(
                    code="HOOK_RUNNER_MISSING",
                    severity="error",
                    file=rel_path(hook_runner, repo),
                    line=0,
                    message="plugin.json declares hooks, but hooks/hook.py runner is missing.",
                    fix=f"Create {rel_path(hook_runner, repo)} handling the declared hook modes.",
                )
            )

    always_on_file = plugin_dir / "always-on.md"
    if always_on_file.is_file():
        metrics["markdown_files"] += 1
        ao_raw = always_on_file.read_text(encoding="utf-8")
        always_on_tokens = _estimate_tokens(ao_raw)
        if not ao_raw.strip():
            findings.append(
                Finding(
                    code="EMPTY_ALWAYS_ON",
                    severity="error",
                    file=rel_path(always_on_file, repo),
                    line=1,
                    message="always-on.md exists but is empty.",
                    fix="Write concise always-on rules or remove the empty always-on.md file.",
                )
            )
        else:
            _scan_leakage(always_on_file, repo, host_rx, model_rx, tool_rx, findings)

    skills_dir = plugin_dir / "skills"
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            metrics["markdown_files"] += 1
            raw = skill_md.read_text(encoding="utf-8")
            fm = parse_frontmatter(raw)
            rel = rel_path(skill_md, repo)
            if not fm.has_frontmatter or fm.error:
                findings.append(
                    Finding(
                        code="INVALID_FRONTMATTER",
                        severity="error",
                        file=rel,
                        line=1,
                        message=fm.error or "SKILL.md is missing YAML frontmatter.",
                        fix="Add `---` YAML frontmatter with `name` and `description`.",
                    )
                )
            else:
                if fm.meta.get("name") != skill_md.parent.name:
                    findings.append(
                        Finding(
                            code="SKILL_NAME_MISMATCH",
                            severity="error",
                            file=rel,
                            line=2,
                            message=f"Skill frontmatter name {fm.meta.get('name')!r} != directory {skill_md.parent.name!r}.",
                            fix="Set frontmatter `name` to match the skill directory name.",
                        )
                    )
                desc = fm.meta.get("description", "")
                if not desc:
                    findings.append(
                        Finding(
                            code="SKILL_MISSING_DESC",
                            severity="error",
                            file=rel,
                            line=2,
                            message="SKILL.md frontmatter is missing `description`.",
                            fix="Add a trigger-oriented description (<= 1024 chars).",
                        )
                    )
                elif len(desc) > BUDGETS["description_max_chars"]:
                    findings.append(
                        Finding(
                            code="SKILL_DESC_TOO_LONG",
                            severity="error",
                            file=rel,
                            line=2,
                            message=f"SKILL.md description is {len(desc)} chars (limit {BUDGETS['description_max_chars']}).",
                            fix="Shorten description to <= 1024 characters.",
                        )
                    )

            is_router = skill_md.parent.name == plugin_dir.name
            if is_router:
                size_bytes = len(raw.encode("utf-8"))
                num_lines = len(raw.replace("\r\n", "\n").splitlines())
                metrics["router_bytes"] = size_bytes
                metrics["router_lines"] = num_lines
                metrics["router_est_tokens"] = _estimate_tokens(raw)
                if size_bytes > BUDGETS["router_max_bytes"] or num_lines > BUDGETS["router_max_lines"]:
                    findings.append(
                        Finding(
                            code="ROUTER_BUDGET_EXCEEDED",
                            severity="error",
                            file=rel,
                            line=1,
                            message=f"Router SKILL.md exceeds budget ({size_bytes}B/{num_lines}L > {BUDGETS['router_max_bytes']}B/{BUDGETS['router_max_lines']}L).",
                            fix="Keep only the routing table and classification rules in the router; move procedures to playbooks.",
                        )
                    )
                for lineno, line in prose_lines_without_fences(raw):
                    if ROUTER_STEP_RE.match(line):
                        findings.append(
                            Finding(
                                code="ROUTER_HAS_PROCEDURE",
                                severity="error",
                                file=rel,
                                line=lineno,
                                message="Router SKILL.md appears to contain procedural step headings (S1, S2...).",
                                fix="Move multi-step procedures out of the router into playbooks/*.md.",
                            )
                        )
            _scan_leakage(skill_md, repo, host_rx, model_rx, tool_rx, findings)

    folder_rules = (
        ("playbooks", "playbook", BUDGETS["playbook_max_lines"]),
        ("modules", "module", BUDGETS["module_max_lines"]),
        ("principles", "principle", BUDGETS["principle_max_lines"]),
    )
    for folder, expected_kind, max_lines in folder_rules:
        folder_path = plugin_dir / folder
        if not folder_path.is_dir():
            continue
        for md_file in sorted(folder_path.glob("*.md")):
            metrics["markdown_files"] += 1
            raw = md_file.read_text(encoding="utf-8")
            fm = parse_frontmatter(raw)
            rel = rel_path(md_file, repo)
            if not fm.has_frontmatter or fm.error:
                findings.append(
                    Finding(
                        code="INVALID_FRONTMATTER",
                        severity="error",
                        file=rel,
                        line=1,
                        message=fm.error or f"{expected_kind} document is missing YAML frontmatter.",
                        fix=f"Add frontmatter with `name`, `kind: {expected_kind}`, and `when`.",
                    )
                )
            else:
                for key in ("name", "kind", "when"):
                    if not fm.meta.get(key):
                        findings.append(
                            Finding(
                                code="MISSING_FRONTMATTER_KEY",
                                severity="error",
                                file=rel,
                                line=2,
                                message=f"Missing required frontmatter key '{key}'.",
                                fix=f"Add `{key}: ...` to the YAML frontmatter.",
                            )
                        )
                if fm.meta.get("kind") and fm.meta.get("kind") != expected_kind:
                    findings.append(
                        Finding(
                            code="FRONTMATTER_KIND_MISMATCH",
                            severity="error",
                            file=rel,
                            line=2,
                            message=f"Frontmatter kind '{fm.meta.get('kind')}' does not match '{expected_kind}'.",
                            fix=f"Set `kind: {expected_kind}` in frontmatter.",
                        )
                    )

            num_lines = len(raw.replace("\r\n", "\n").splitlines())
            doc_tok = _estimate_tokens(raw)
            if folder in ("modules", "principles"):
                leaf_tokens[f"{folder}/{md_file.name}"] = doc_tok
            elif folder == "playbooks":
                playbook_entries.append((rel, doc_tok, _extract_leaf_refs(raw)))
            if num_lines > max_lines:
                findings.append(
                    Finding(
                        code="DOC_BUDGET_EXCEEDED",
                        severity="error",
                        file=rel,
                        line=1,
                        message=f"{expected_kind} length {num_lines} lines exceeds budget ({max_lines}).",
                        fix="Split repeated logic into modules/*.md or trim redundant prose.",
                    )
                )

            if expected_kind == "playbook":
                lines_list = raw.replace("\r\n", "\n").splitlines()
                step_bounds: list[tuple[str, int, int]] = []
                for idx, line in enumerate(lines_list):
                    m_step = PLAYBOOK_STEP_HEADING_RE.match(line)
                    if m_step:
                        if step_bounds:
                            prev_id, prev_start, _ = step_bounds[-1]
                            step_bounds[-1] = (prev_id, prev_start, idx)
                        step_bounds.append((m_step.group(1), idx, len(lines_list)))
                    elif line.startswith("## ") and step_bounds:
                        prev_id, prev_start, prev_end = step_bounds[-1]
                        if prev_end == len(lines_list):
                            step_bounds[-1] = (prev_id, prev_start, idx)

                if not step_bounds:
                    if "On failure" not in raw and "실패" not in raw:
                        findings.append(
                            Finding(
                                code="MISSING_FAILURE_PATH",
                                severity="error",
                                file=rel,
                                line=1,
                                message="Playbook does not declare an explicit failure/rollback path (`On failure`).",
                                fix="Add an `On failure` rollback rule to every step.",
                            )
                        )
                    if "Pass condition" not in raw and "통과 조건" not in raw:
                        findings.append(
                            Finding(
                                code="MISSING_PASS_CONDITION",
                                severity="error",
                                file=rel,
                                line=1,
                                message="Playbook does not declare explicit step pass conditions.",
                                fix="Add a `Pass condition` line to every step.",
                            )
                        )
                else:
                    for sid, start_i, end_i in step_bounds:
                        block = "\n".join(lines_list[start_i:end_i])
                        if "Pass condition" not in block and "통과 조건" not in block:
                            findings.append(
                                Finding(
                                    code="STEP_MISSING_PASS_CONDITION",
                                    severity="error",
                                    file=rel,
                                    line=start_i + 1,
                                    message=f"Playbook step {sid} is missing an explicit `Pass condition`.",
                                    fix=f"Add `- Pass condition: ...` inside section {sid}.",
                                )
                            )
                        if "On failure" not in block and "실패" not in block:
                            findings.append(
                                Finding(
                                    code="STEP_MISSING_FAILURE_PATH",
                                    severity="error",
                                    file=rel,
                                    line=start_i + 1,
                                    message=f"Playbook step {sid} is missing an explicit `On failure` rollback rule.",
                                    fix=f"Add `- On failure: ...` inside section {sid}.",
                                )
                            )

            _scan_leakage(md_file, repo, host_rx, model_rx, tool_rx, findings)

    # Validate schemas/*.json syntax and required meta keys
    schemas_dir = plugin_dir / "schemas"
    if schemas_dir.is_dir():
        for sf in sorted(schemas_dir.glob("*.json")):
            rel_s = rel_path(sf, repo)
            try:
                sdata = json.loads(sf.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                findings.append(
                    Finding(
                        code="INVALID_SCHEMA_JSON",
                        severity="error",
                        file=rel_s,
                        line=exc.lineno,
                        message=f"Invalid JSON in schema: {exc.msg}",
                        fix=f"Fix JSON syntax in {rel_s}.",
                    )
                )
                continue
            if not isinstance(sdata, dict) or "type" not in sdata:
                findings.append(
                    Finding(
                        code="SCHEMA_MISSING_META",
                        severity="error",
                        file=rel_s,
                        line=1,
                        message="Schema JSON must be an object declaring at least 'type'.",
                        fix=f"Add top-level 'type' and '$schema' fields to {rel_s}.",
                    )
                )

    # Validate scripts/**/*.py and hooks/**/*.py syntax, stdlib-only imports, and stub checks
    scripts_dir = plugin_dir / "scripts"
    hooks_dir = plugin_dir / "hooks"
    py_files_to_check: list[Path] = []
    local_mods = {"lib"}
    if scripts_dir.is_dir():
        local_mods |= {p.stem for p in scripts_dir.glob("*.py")}
        if (scripts_dir / "lib").is_dir():
            local_mods |= {p.stem for p in (scripts_dir / "lib").glob("*.py")}
        py_files_to_check.extend(sorted(scripts_dir.rglob("*.py")))
    if hooks_dir.is_dir():
        local_mods |= {p.stem for p in hooks_dir.glob("*.py")}
        py_files_to_check.extend(sorted(hooks_dir.rglob("*.py")))
    if py_files_to_check:
        stdlib = sys.stdlib_module_names | {"__future__"}
        for pyf in py_files_to_check:
            rel_p = rel_path(pyf, repo)
            py_raw = pyf.read_text(encoding="utf-8")
            _scan_home_paths(pyf, repo, findings)
            try:
                tree = ast.parse(py_raw, filename=rel_p)
            except SyntaxError as exc:
                findings.append(
                    Finding(
                        code="PYTHON_SYNTAX_ERROR",
                        severity="error",
                        file=rel_p,
                        line=exc.lineno or 1,
                        message=f"Python syntax error: {exc.msg}",
                        fix=f"Fix Python syntax in {rel_p}:{exc.lineno or 1}.",
                    )
                )
                continue
            for node in _iter_stmts(tree):
                if isinstance(node, ast.Raise) and (
                    (
                        isinstance(node.exc, ast.Call)
                        and isinstance(node.exc.func, ast.Name)
                        and node.exc.func.id == "NotImplementedError"
                    )
                    or (isinstance(node.exc, ast.Name) and node.exc.id == "NotImplementedError")
                ):
                    findings.append(
                        Finding(
                            code="PLACEHOLDER_STUB",
                            severity="error",
                            file=rel_p,
                            line=node.lineno,
                            message="Unimplemented NotImplementedError stub left in gate/helper script.",
                            fix="Implement the deterministic check before shipping.",
                        )
                    )
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        if top not in stdlib and top not in local_mods:
                            findings.append(
                                Finding(
                                    code="NON_STDLIB_IMPORT",
                                    severity="error",
                                    file=rel_p,
                                    line=node.lineno,
                                    message=f"Third-party import '{top}' violates zero-dependency Python 3.12+ stdlib contract.",
                                    fix="Replace with Python standard library or move behind an explicit external runtime.",
                                )
                            )
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    top = node.module.split(".", 1)[0]
                    if top not in stdlib and top not in local_mods:
                        findings.append(
                            Finding(
                                code="NON_STDLIB_IMPORT",
                                severity="error",
                                file=rel_p,
                                line=node.lineno,
                                message=f"Third-party import '{top}' violates zero-dependency Python 3.12+ stdlib contract.",
                                fix="Replace with Python standard library or move behind an explicit external runtime.",
                            )
                        )
            # Security invariants: forbid shell=True, os.system/popen, and bare eval()/exec()
            if (
                "shell=" in py_raw
                or "system(" in py_raw
                or "popen(" in py_raw
                or "eval(" in py_raw
                or "exec(" in py_raw
            ):
                for call in _iter_calls_in_tree(tree):
                    if isinstance(call.func, ast.Name) and call.func.id in ("eval", "exec"):
                        findings.append(
                            Finding(
                                code="UNSAFE_EVAL_EXEC",
                                severity="error",
                                file=rel_p,
                                line=call.lineno,
                                message=f"Forbidden dynamic code execution `{call.func.id}(...)` in plugin script.",
                                fix="Replace dynamic eval/exec with explicit safe parsing (json.loads, ast.literal_eval, or dispatch table).",
                            )
                        )
                    elif isinstance(call.func, ast.Attribute):
                        if (
                            isinstance(call.func.value, ast.Name)
                            and call.func.value.id == "os"
                            and call.func.attr in ("system", "popen")
                        ):
                            findings.append(
                                Finding(
                                    code="SHELL_INJECTION_RISK",
                                    severity="error",
                                    file=rel_p,
                                    line=call.lineno,
                                    message=f"Forbidden shell call `os.{call.func.attr}(...)` risks command injection.",
                                    fix="Use subprocess.run([...], shell=False) with an explicit argument list.",
                                )
                            )
                        elif call.func.attr in SUBPROCESS_FUNCS:
                            for kw in call.keywords:
                                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                                    findings.append(
                                        Finding(
                                            code="SHELL_INJECTION_RISK",
                                            severity="error",
                                            file=rel_p,
                                            line=call.lineno,
                                            message=f"`{call.func.attr}(..., shell=True)` risks shell command injection.",
                                            fix="Pass an explicit argv list with shell=False.",
                                        )
                                    )

    # Validate subagent definitions under agents/*.md for cross-host portability
    agents_dir = plugin_dir / "agents"
    allowed_agent_models = frozenset({"inherit", "flash_lite", "flash", "pro"})
    if agents_dir.is_dir():
        for ag in sorted(agents_dir.glob("*.md")):
            metrics["markdown_files"] += 1
            raw_ag = ag.read_text(encoding="utf-8")
            fm_ag = parse_frontmatter(raw_ag)
            rel_ag = rel_path(ag, repo)
            if not fm_ag.has_frontmatter or fm_ag.error:
                findings.append(
                    Finding(
                        code="INVALID_FRONTMATTER",
                        severity="error",
                        file=rel_ag,
                        line=1,
                        message=fm_ag.error or "Subagent definition missing YAML frontmatter.",
                        fix="Add YAML frontmatter with `name`, `description`, and `model: inherit`.",
                    )
                )
            else:
                for key in ("name", "description"):
                    if not fm_ag.meta.get(key):
                        findings.append(
                            Finding(
                                code="MISSING_FRONTMATTER_KEY",
                                severity="error",
                                file=rel_ag,
                                line=2,
                                message=f"Subagent missing required frontmatter key '{key}'.",
                                fix=f"Add `{key}: ...` to {rel_ag}.",
                            )
                        )
                if "tools" in fm_ag.meta:
                    findings.append(
                        Finding(
                            code="AGENT_FORBIDDEN_TOOLS_KEY",
                            severity="error",
                            file=rel_ag,
                            line=2,
                            message="Subagent frontmatter uses host-specific `tools:` key instead of portable `disallowedTools:`.",
                            fix="Replace `tools:` with `disallowedTools:` and restate read-only limits in body prose.",
                        )
                    )
                ag_model = fm_ag.meta.get("model")
                if ag_model and ag_model not in allowed_agent_models:
                    findings.append(
                        Finding(
                            code="AGENT_INVALID_MODEL",
                            severity="error",
                            file=rel_ag,
                            line=2,
                            message=f"Subagent model '{ag_model}' is not a portable alias ({sorted(allowed_agent_models)}).",
                            fix="Set `model: inherit` and let the caller select concrete models.",
                        )
                    )
            _scan_leakage(ag, repo, host_rx, model_rx, tool_rx, findings)

    # Scan markdown files inside plugin core for machine-local home paths
    for md_sub in ("skills", "playbooks", "modules", "principles", "agents"):
        sub_dir = plugin_dir / md_sub
        if sub_dir.is_dir():
            for mdf in sorted(sub_dir.rglob("*.md")):
                _scan_home_paths(mdf, repo, findings)
    if always_on_file.is_file():
        _scan_home_paths(always_on_file, repo, findings)

    base_tokens = metrics["router_est_tokens"] + always_on_tokens
    worst_tokens = base_tokens
    for pb_rel, pb_tok, refs in playbook_entries:
        path_tok = base_tokens + pb_tok + sum(leaf_tokens.get(r, 0) for r in refs)
        if path_tok > worst_tokens:
            worst_tokens = path_tok
        if path_tok > BUDGETS["worst_path_max_tokens"]:
            findings.append(
                Finding(
                    code="CONTEXT_BUDGET_EXCEEDED",
                    severity="error",
                    file=pb_rel,
                    line=1,
                    message=f"Worst-case session load for {pb_rel} is ~{path_tok} est tokens (limit {BUDGETS['worst_path_max_tokens']}).",
                    fix="Trim router, always-on rules, playbook, or referenced leaf docs to keep per-task context compact.",
                )
            )
    metrics["worst_path_est_tokens"] = worst_tokens

    return metrics


def _is_trivial_test_stmt(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
        return True
    if isinstance(stmt, ast.Assert) and isinstance(stmt.test, ast.Constant) and stmt.test.value is True:
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        call = stmt.value
        if (
            isinstance(call.func, ast.Attribute)
            and call.func.attr == "assertTrue"
            and len(call.args) == 1
            and isinstance(call.args[0], ast.Constant)
            and call.args[0].value is True
        ):
            return True
    return False


def _check_fake_tests(repo: Path, findings: list[Finding]) -> None:
    tests_dir = repo / "tests"
    if not tests_dir.is_dir():
        return
    for tf in sorted(tests_dir.glob("test_*.py")):
        rel_t = rel_path(tf, repo)
        try:
            tree = ast.parse(tf.read_text(encoding="utf-8"), filename=rel_t)
        except SyntaxError:
            continue
        funcs: list[ast.FunctionDef] = []
        for top in tree.body:
            if isinstance(top, ast.FunctionDef) and top.name.startswith("test_"):
                funcs.append(top)
            elif isinstance(top, ast.ClassDef):
                for member in top.body:
                    if isinstance(member, ast.FunctionDef) and member.name.startswith("test_"):
                        funcs.append(member)
        for node in funcs:
            stmts = [s for s in node.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str))]
            if not stmts or all(_is_trivial_test_stmt(s) for s in stmts):
                findings.append(
                    Finding(
                        code="FAKE_TEST",
                        severity="error",
                        file=rel_t,
                        line=node.lineno,
                        message=f"Test '{node.name}' does not exercise any real behavior (pass / assert True).",
                        fix="Replace with real clean-pass, mutation-fail, and error-path assertions.",
                    )
                )


def _resolve_rust_bin(explicit: Path | None) -> Path | None:
    if os.environ.get("CLONAMIC_NO_RUST") == "1":
        return None
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    env_bin = os.environ.get("CLONAMIC_GATE_HYGIENE_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    plat = f"{sys.platform}-{platform.machine().lower()}"
    exe = "clonamic-gate-hygiene.exe" if sys.platform == "win32" else "clonamic-gate-hygiene"
    candidates.append(plugin_root_from(__file__) / "bin" / plat / exe)
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def run(repo: Path, *, rust_bin: Path | None = None) -> tuple[list[Finding], dict[str, object], bool]:
    native = _resolve_rust_bin(rust_bin)
    if native is not None:
        proc = subprocess.run(
            [str(native), "--repo", str(repo), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode in (0, 1, 2) and proc.stdout.strip():
            try:
                payload = json.loads(proc.stdout)
                findings = [
                    Finding(
                        code=f["code"],
                        severity=f["severity"],
                        file=f["file"],
                        line=int(f["line"]),
                        message=f["message"],
                        fix=f["fix"],
                    )
                    for f in payload.get("findings", [])
                ]
                err_mode = proc.returncode == 2
                metrics = dict(payload.get("metrics", {}))
                metrics["engine"] = "rust"
                return findings, metrics, err_mode
            except (json.JSONDecodeError, KeyError, TypeError):
                pass

    if not repo.is_dir():
        return (
            [
                Finding(
                    code="REPO_NOT_FOUND",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=f"Target repository does not exist: {repo}",
                    fix="Pass a valid plugin repository path via --repo.",
                )
            ],
            {},
            True,
        )

    sources = find_plugin_sources(repo)
    if not sources:
        return (
            [
                Finding(
                    code="NO_PLUGIN_SOURCE",
                    severity="error",
                    file="source",
                    line=0,
                    message="No source/<plugin>/plugin.json found in repository.",
                    fix="Create source/<plugin>/plugin.json.",
                )
            ],
            {"engine": "python", "plugins": 0},
            False,
        )

    host_rx, model_rx, tool_rx = _collect_forbidden(repo)
    findings: list[Finding] = []
    totals: dict[str, object] = {
        "engine": "python",
        "plugins": len(sources),
        "markdown_files": 0,
        "router_bytes": 0,
        "router_lines": 0,
        "router_est_tokens": 0,
        "worst_path_est_tokens": 0,
    }
    for plugin_dir in sources:
        sub = _check_plugin(plugin_dir, repo, host_rx, model_rx, tool_rx, findings)
        totals["markdown_files"] = int(totals["markdown_files"]) + sub["markdown_files"]
        totals["router_bytes"] = max(int(totals["router_bytes"]), sub["router_bytes"])
        totals["router_lines"] = max(int(totals["router_lines"]), sub["router_lines"])
        totals["router_est_tokens"] = max(int(totals["router_est_tokens"]), sub["router_est_tokens"])
        totals["worst_path_est_tokens"] = max(int(totals["worst_path_est_tokens"]), sub["worst_path_est_tokens"])
    _check_fake_tests(repo, findings)
    return findings, totals, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository root")
    parser.add_argument(
        "--rust-bin",
        type=Path,
        default=None,
        help="Optional native Rust clonamic-gate-hygiene binary path",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    if argv is None:
        native = _resolve_rust_bin(args.rust_bin)
        if native is not None:
            cmd = [str(native), "--repo", str(args.repo)]
            if args.json:
                cmd.append("--json")
            if sys.platform != "win32":
                os.execv(str(native), cmd)
            return subprocess.run(cmd, check=False).returncode

    findings, metrics, err = run(args.repo, rust_bin=args.rust_bin)
    report = build_report("gate_core_hygiene", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
