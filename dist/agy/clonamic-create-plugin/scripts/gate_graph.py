#!/usr/bin/env python3
"""Gate: validate internal plugin reference graph, depth <= 1, and zero orphan files.

Exit codes:
  0: pass
  1: graph integrity findings
  2: usage or repository error
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import platform
import re
import shlex
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

if sys.version_info < (3, 12):
    sys.exit("gate_graph.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.md_refs import FENCE_RE, SHELL_SCRIPT_RE, extract_references
from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from, rel_path

CLI_FLAG_RE = re.compile(r"^--[a-z][a-z0-9-]*$")


def _parse_ast_cached(py_file: Path, cache: dict[Path, ast.AST | None]) -> ast.AST | None:
    if py_file not in cache:
        try:
            cache[py_file] = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        except SyntaxError:
            cache[py_file] = None
    return cache[py_file]


def _iter_stmts(root: ast.AST):
    """Yield every Python statement node without walking expression subtrees (10x+ faster than ast.walk)."""
    stack: list[ast.AST] = [root]
    while stack:
        node = stack.pop()
        yield node
        for attr in ("body", "orelse", "finalbody", "handlers", "cases"):
            children = getattr(node, attr, None)
            if children:
                stack.extend(children)


def _declared_cli_flags(py_file: Path, ast_cache: dict[Path, ast.AST | None]) -> set[str]:
    """Extract all `--flag` option names registered via add_argument(...) using statement-level AST scan."""
    tree = _parse_ast_cached(py_file, ast_cache)
    if tree is None:
        return set()
    flags: set[str] = {"--help"}
    for stmt in _iter_stmts(tree):
        call = None
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            call = stmt.value
        elif isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
            call = stmt.value
        if call is not None and isinstance(call.func, ast.Attribute) and call.func.attr == "add_argument":
            for arg in call.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith("--"):
                    flags.add(arg.value)
    return flags


def _extract_shell_invocations(raw: str) -> list[tuple[str, list[str], int]]:
    """Extract (scripts/<name>.py, [--flags], line) invocations from bash code fences."""
    normalized = raw.replace("\r\n", "\n")
    lines = normalized.split("\n")
    out: list[tuple[str, list[str], int]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_lang = ""

    idx = 0
    while idx < len(lines):
        line = lines[idx]
        m = FENCE_RE.match(line)
        if m:
            marker, lang = m.group(1), m.group(2).lower()
            if not in_fence:
                in_fence, fence_char, fence_len, fence_lang = True, marker[0], len(marker), lang
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence, fence_char, fence_len, fence_lang = False, "", 0, ""
            idx += 1
            continue

        if in_fence and fence_lang in ("bash", "sh", "zsh", "shell"):
            start_lineno = idx + 1
            cmd_line = line
            while cmd_line.rstrip().endswith("\\") and idx + 1 < len(lines):
                idx += 1
                cmd_line = cmd_line.rstrip()[:-1] + " " + lines[idx].strip()
            masked_line = re.sub(r"<[^>\n]+>", "PLACEHOLDER", cmd_line)
            for seg in re.split(r"(?:&&|\|\||;|\s\|\s)", masked_line):
                sm = SHELL_SCRIPT_RE.search(seg)
                if not sm:
                    continue
                script_rel = sm.group(1)
                after = re.split(r"\s>\s", seg[sm.end() :], maxsplit=1)[0]
                try:
                    tokens = shlex.split(after)
                except ValueError:
                    tokens = after.split()
                flags = []
                for tok in tokens:
                    if tok.startswith("--"):
                        name = tok.split("=", 1)[0]
                        if CLI_FLAG_RE.match(name):
                            flags.append(name)
                out.append((script_rel, flags, start_lineno))
        idx += 1
    return out


def _imported_lib_modules(py_file: Path, ast_cache: dict[Path, ast.AST | None]) -> set[str]:
    """Return module names imported from `lib` inside a Python script using statement-level AST scan."""
    tree = _parse_ast_cached(py_file, ast_cache)
    if tree is None:
        return set()
    mods: set[str] = set()
    for node in _iter_stmts(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level >= 1 and node.module:
                mods.add(node.module.split(".", 1)[0])
            elif node.module == "lib":
                for alias in node.names:
                    mods.add(alias.name)
            elif node.module and node.module.startswith("lib."):
                mods.add(node.module.split(".", 1)[1].split(".", 1)[0])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("lib."):
                    mods.add(alias.name.split(".", 1)[1].split(".", 1)[0])
    return mods


def _is_within_plugin(plugin_root_resolved: Path, target_rel: str, target_resolved: Path) -> bool:
    if ".." in Path(target_rel).parts:
        return False
    return target_resolved.is_relative_to(plugin_root_resolved)


def _check_plugin(plugin_dir: Path, repo: Path, findings: list[Finding]) -> dict[str, int]:
    plugin_name = plugin_dir.name
    plugin_root_resolved = plugin_dir.resolve()
    router = plugin_dir / "skills" / plugin_name / "SKILL.md"
    stats = {
        "playbooks": 0,
        "modules": 0,
        "principles": 0,
        "schemas": 0,
        "scripts": 0,
        "references_checked": 0,
    }

    if not router.is_file():
        findings.append(
            Finding(
                code="ROUTER_MISSING",
                severity="error",
                file=rel_path(router, repo),
                line=0,
                message=f"Router skill not found for plugin '{plugin_name}'.",
                fix=f"Create {rel_path(router, repo)} with a routing table to playbooks/*.md.",
            )
        )
        return stats

    router_refs = extract_references(router.read_text(encoding="utf-8"))
    routed_playbooks: set[Path] = set()

    for hit in router_refs:
        stats["references_checked"] += 1
        target_path = (plugin_dir / hit.target).resolve()
        if not _is_within_plugin(plugin_root_resolved, hit.target, target_path):
            findings.append(
                Finding(
                    code="PATH_ESCAPE",
                    severity="error",
                    file=rel_path(router, repo),
                    line=hit.line,
                    message=f"Reference '{hit.target}' escapes plugin root directory.",
                    fix="Keep all internal plugin references strictly inside the plugin source directory.",
                )
            )
            continue
        if not target_path.exists():
            findings.append(
                Finding(
                    code="BROKEN_REF",
                    severity="error",
                    file=rel_path(router, repo),
                    line=hit.line,
                    message=f"Broken reference '{hit.target}' in router.",
                    fix=f"Create {rel_path(plugin_dir / hit.target, repo)} or fix the path in {rel_path(router, repo)}:{hit.line}.",
                )
            )
            continue
        if hit.target.startswith("playbooks/") and hit.target.endswith(".md"):
            routed_playbooks.add(target_path)
        elif hit.target.startswith(("modules/", "principles/")):
            findings.append(
                Finding(
                    code="ROUTER_BYPASS_PLAYBOOK",
                    severity="error",
                    file=rel_path(router, repo),
                    line=hit.line,
                    message=f"Router references '{hit.target}' directly instead of routing through a playbook.",
                    fix="Move module/principle references into the relevant playbooks/*.md file.",
                )
            )

    if not routed_playbooks:
        findings.append(
            Finding(
                code="ROUTER_NO_PLAYBOOK",
                severity="error",
                file=rel_path(router, repo),
                line=1,
                message="Router does not reference any playbook under playbooks/*.md.",
                fix="Add at least one concrete `playbooks/<name>.md` entry to the router table.",
            )
        )

    reachable_targets: set[Path] = set(routed_playbooks)
    module_usage: Counter[Path] = Counter()
    cli_flag_cache: dict[Path, set[str]] = {}
    ast_cache: dict[Path, ast.AST | None] = {}

    for pb in sorted((plugin_dir / "playbooks").glob("*.md")) if (plugin_dir / "playbooks").is_dir() else []:
        stats["playbooks"] += 1
        pb_resolved = pb.resolve()
        pb_raw = pb.read_text(encoding="utf-8")
        if pb_resolved not in routed_playbooks:
            findings.append(
                Finding(
                    code="ORPHAN_FILE",
                    severity="error",
                    file=rel_path(pb, repo),
                    line=0,
                    message="Playbook is not reachable from the router SKILL.md.",
                    fix=f"Add `playbooks/{pb.name}` to {rel_path(router, repo)} or remove the unused playbook.",
                )
            )

        pb_modules_seen: set[Path] = set()
        for hit in extract_references(pb_raw):
            stats["references_checked"] += 1
            target_path = (plugin_dir / hit.target).resolve()
            if not _is_within_plugin(plugin_root_resolved, hit.target, target_path):
                findings.append(
                    Finding(
                        code="PATH_ESCAPE",
                        severity="error",
                        file=rel_path(pb, repo),
                        line=hit.line,
                        message=f"Reference '{hit.target}' escapes plugin root directory.",
                        fix="Keep all internal plugin references strictly inside the plugin source directory.",
                    )
                )
                continue
            if not target_path.exists():
                findings.append(
                    Finding(
                        code="BROKEN_REF",
                        severity="error",
                        file=rel_path(pb, repo),
                        line=hit.line,
                        message=f"Broken reference '{hit.target}' in playbook.",
                        fix=f"Create {rel_path(plugin_dir / hit.target, repo)} or correct the reference.",
                    )
                )
                continue
            if hit.target.startswith("playbooks/") and hit.target.endswith(".md"):
                findings.append(
                    Finding(
                        code="PLAYBOOK_CHAIN",
                        severity="error",
                        file=rel_path(pb, repo),
                        line=hit.line,
                        message=f"Playbook references another playbook '{hit.target}', violating shallow 1-hop depth.",
                        fix="Extract shared steps into modules/*.md or route sequentially via the router.",
                    )
                )
                continue
            if pb_resolved in routed_playbooks:
                reachable_targets.add(target_path)
                if hit.target.startswith("modules/") and hit.target.endswith(".md"):
                    pb_modules_seen.add(target_path)

        for mod_p in pb_modules_seen:
            module_usage[mod_p] += 1

        # Cross-check bash CLI flags against the target script's AST add_argument declarations.
        for script_rel, flags, lineno in _extract_shell_invocations(pb_raw):
            script_path = (plugin_dir / script_rel).resolve()
            if not script_path.is_file():
                continue
            if script_path not in cli_flag_cache:
                cli_flag_cache[script_path] = _declared_cli_flags(script_path, ast_cache)
            declared = cli_flag_cache[script_path]
            if declared:
                for flag in flags:
                    if flag not in declared:
                        findings.append(
                            Finding(
                                code="INVALID_CLI_FLAG",
                                severity="error",
                                file=rel_path(pb, repo),
                                line=lineno,
                                message=f"Playbook invokes `{script_rel}` with undeclared CLI flag `{flag}`.",
                                fix=f"Use a valid flag from {sorted(declared)} or add `{flag}` to {script_rel}.",
                            )
                        )

    for folder, key in (("modules", "modules"), ("principles", "principles")):
        folder_path = plugin_dir / folder
        if not folder_path.is_dir():
            continue
        for md_file in sorted(folder_path.glob("*.md")):
            stats[key] += 1
            resolved = md_file.resolve()
            if resolved not in reachable_targets:
                findings.append(
                    Finding(
                        code="ORPHAN_FILE",
                        severity="error",
                        file=rel_path(md_file, repo),
                        line=0,
                        message=f"{folder[:-1].capitalize()} file is not referenced by any routed playbook.",
                        fix=f"Reference `{folder}/{md_file.name}` from a routed playbook or delete the unused file.",
                    )
                )
            elif folder == "modules" and len(routed_playbooks) >= 2 and module_usage[resolved] == 1:
                findings.append(
                    Finding(
                        code="SINGLE_USE_MODULE",
                        severity="error",
                        file=rel_path(md_file, repo),
                        line=0,
                        message=f"Module 'modules/{md_file.name}' is referenced by only 1 routed playbook.",
                        fix="Inline single-playbook steps into that playbook per principles/split-by-trigger-and-reuse.md.",
                    )
                )
            for hit in extract_references(md_file.read_text(encoding="utf-8")):
                stats["references_checked"] += 1
                target_path = (plugin_dir / hit.target).resolve()
                if not _is_within_plugin(plugin_root_resolved, hit.target, target_path):
                    findings.append(
                        Finding(
                            code="PATH_ESCAPE",
                            severity="error",
                            file=rel_path(md_file, repo),
                            line=hit.line,
                            message=f"Reference '{hit.target}' escapes plugin root directory.",
                            fix="Keep all internal plugin references strictly inside the plugin source directory.",
                        )
                    )
                    continue
                if not target_path.exists():
                    findings.append(
                        Finding(
                            code="BROKEN_REF",
                            severity="error",
                            file=rel_path(md_file, repo),
                            line=hit.line,
                            message=f"Broken reference '{hit.target}' in leaf document.",
                            fix=f"Fix or remove the broken reference in {rel_path(md_file, repo)}:{hit.line}.",
                        )
                    )
                elif hit.target.endswith(".md"):
                    findings.append(
                        Finding(
                            code="DEPTH_EXCEEDED",
                            severity="error",
                            file=rel_path(md_file, repo),
                            line=hit.line,
                            message=f"Leaf document '{folder}/{md_file.name}' references markdown '{hit.target}' (depth > 1).",
                            fix="Keep modules and principles self-contained; list every needed file directly in the playbook.",
                        )
                    )

    schemas_dir = plugin_dir / "schemas"
    if schemas_dir.is_dir():
        for schema_file in sorted(schemas_dir.glob("*.json")):
            stats["schemas"] += 1
            if schema_file.resolve() not in reachable_targets:
                findings.append(
                    Finding(
                        code="ORPHAN_FILE",
                        severity="error",
                        file=rel_path(schema_file, repo),
                        line=0,
                        message="Schema file is not referenced by any routed playbook.",
                        fix=f"Reference `schemas/{schema_file.name}` from the playbook step that validates against it or remove it.",
                    )
                )

    scripts_dir = plugin_dir / "scripts"
    if scripts_dir.is_dir():
        top_scripts = sorted(p for p in scripts_dir.glob("*.py") if p.name != "__init__.py")
        used_libs: set[str] = set()
        for py_file in top_scripts:
            stats["scripts"] += 1
            if py_file.resolve() not in reachable_targets:
                findings.append(
                    Finding(
                        code="ORPHAN_FILE",
                        severity="error",
                        file=rel_path(py_file, repo),
                        line=0,
                        message="Gate/helper script is not invoked by any routed playbook.",
                        fix=f"Add `scripts/{py_file.name}` to the relevant playbook gate step or delete it.",
                    )
                )
            else:
                used_libs |= _imported_lib_modules(py_file, ast_cache)

        hooks_dir = plugin_dir / "hooks"
        if hooks_dir.is_dir():
            for hpy in sorted(hooks_dir.glob("*.py")):
                used_libs |= _imported_lib_modules(hpy, ast_cache)

        lib_dir = scripts_dir / "lib"
        if lib_dir.is_dir():
            lib_files = {p.stem: p for p in sorted(lib_dir.glob("*.py")) if p.name != "__init__.py"}
            queue = [name for name in used_libs if name in lib_files]
            visited = set(queue)
            while queue:
                cur = queue.pop()
                for nxt in _imported_lib_modules(lib_files[cur], ast_cache):
                    if nxt in lib_files and nxt not in visited:
                        visited.add(nxt)
                        queue.append(nxt)
            for stem, lib_path in sorted(lib_files.items()):
                if stem not in visited:
                    findings.append(
                        Finding(
                            code="ORPHAN_FILE",
                            severity="error",
                            file=rel_path(lib_path, repo),
                            line=0,
                            message="Library module under scripts/lib/ is never imported by any active script.",
                            fix=f"Import `lib.{stem}` from a script or remove the unused module.",
                        )
                    )

    return stats


def _resolve_rust_bin(explicit: Path | None) -> Path | None:
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    env_bin = os.environ.get("CLONAMIC_GATE_GRAPH_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    plat = f"{sys.platform}-{platform.machine().lower()}"
    exe = "clonamic-gate-graph.exe" if sys.platform == "win32" else "clonamic-gate-graph"
    candidates.append(plugin_root_from(__file__) / "bin" / plat / exe)
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def _check_python_ast_only(plugin_dir: Path, repo: Path, findings: list[Finding]) -> None:
    """Supplemental Python AST checks (CLI flag cross-checks and scripts/lib reachability)."""
    ast_cache: dict[Path, ast.AST | None] = {}
    cli_flag_cache: dict[Path, set[str]] = {}
    pb_dir = plugin_dir / "playbooks"
    if pb_dir.is_dir():
        for pb in sorted(pb_dir.glob("*.md")):
            pb_raw = pb.read_text(encoding="utf-8")
            for script_rel, flags, lineno in _extract_shell_invocations(pb_raw):
                script_path = (plugin_dir / script_rel).resolve()
                if not script_path.is_file():
                    continue
                if script_path not in cli_flag_cache:
                    cli_flag_cache[script_path] = _declared_cli_flags(script_path, ast_cache)
                declared = cli_flag_cache[script_path]
                if declared:
                    for flag in flags:
                        if flag not in declared:
                            findings.append(
                                Finding(
                                    code="INVALID_CLI_FLAG",
                                    severity="error",
                                    file=rel_path(pb, repo),
                                    line=lineno,
                                    message=f"Playbook invokes `{script_rel}` with undeclared CLI flag `{flag}`.",
                                    fix=f"Use a valid flag from {sorted(declared)} or add `{flag}` to {script_rel}.",
                                )
                            )

    scripts_dir = plugin_dir / "scripts"
    lib_dir = scripts_dir / "lib"
    if scripts_dir.is_dir() and lib_dir.is_dir():
        used_libs: set[str] = set()
        for pyf in sorted(scripts_dir.glob("*.py")):
            if pyf.name != "__init__.py":
                used_libs |= _imported_lib_modules(pyf, ast_cache)
        hooks_dir = plugin_dir / "hooks"
        if hooks_dir.is_dir():
            for hpy in sorted(hooks_dir.glob("*.py")):
                used_libs |= _imported_lib_modules(hpy, ast_cache)
        lib_files = {p.stem: p for p in sorted(lib_dir.glob("*.py")) if p.name != "__init__.py"}
        queue = [name for name in used_libs if name in lib_files]
        visited = set(queue)
        while queue:
            cur = queue.pop()
            for nxt in _imported_lib_modules(lib_files[cur], ast_cache):
                if nxt in lib_files and nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        for stem, lib_path in sorted(lib_files.items()):
            if stem not in visited:
                findings.append(
                    Finding(
                        code="ORPHAN_FILE",
                        severity="error",
                        file=rel_path(lib_path, repo),
                        line=0,
                        message="Library module under scripts/lib/ is never imported by any active script.",
                        fix=f"Import `lib.{stem}` from a script or remove the unused module.",
                    )
                )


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
                if not err_mode and repo.is_dir():
                    for plugin_dir in find_plugin_sources(repo):
                        _check_python_ast_only(plugin_dir, repo, findings)
                metrics = dict(payload.get("metrics", {}))
                metrics["engine"] = "rust+python-ast"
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
                    fix="Create source/<plugin>/plugin.json before running graph checks.",
                )
            ],
            {"engine": "python", "plugins": 0},
            False,
        )

    findings: list[Finding] = []
    totals: dict[str, object] = {
        "engine": "python",
        "plugins": len(sources),
        "playbooks": 0,
        "modules": 0,
        "principles": 0,
        "schemas": 0,
        "scripts": 0,
        "references_checked": 0,
    }
    for plugin_dir in sources:
        sub = _check_plugin(plugin_dir, repo, findings)
        for key, val in sub.items():
            totals[key] = int(totals[key]) + val
    return findings, totals, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository root")
    parser.add_argument("--rust-bin", type=Path, default=None, help="Optional native Rust clonamic-gate-graph binary path")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(args.repo, rust_bin=args.rust_bin)
    report = build_report("gate_graph", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
