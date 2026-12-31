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
import sys
import time
from pathlib import Path

if sys.version_info < (3, 12):
    sys.exit("gate_graph.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.md_refs import extract_references
from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from, rel_path


def _imported_lib_modules(py_file: Path) -> set[str]:
    """Return module names imported from `lib` inside a Python script."""
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    except SyntaxError:
        return set()
    mods: set[str] = set()
    for node in ast.walk(tree):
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


def _check_plugin(plugin_dir: Path, repo: Path, findings: list[Finding]) -> dict[str, int]:
    plugin_name = plugin_dir.name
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

    for pb in sorted((plugin_dir / "playbooks").glob("*.md")) if (plugin_dir / "playbooks").is_dir() else []:
        stats["playbooks"] += 1
        pb_resolved = pb.resolve()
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

        for hit in extract_references(pb.read_text(encoding="utf-8")):
            stats["references_checked"] += 1
            target_path = (plugin_dir / hit.target).resolve()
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
            for hit in extract_references(md_file.read_text(encoding="utf-8")):
                stats["references_checked"] += 1
                target_path = (plugin_dir / hit.target).resolve()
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
                used_libs |= _imported_lib_modules(py_file)

        lib_dir = scripts_dir / "lib"
        if lib_dir.is_dir():
            lib_files = {p.stem: p for p in sorted(lib_dir.glob("*.py")) if p.name != "__init__.py"}
            queue = [name for name in used_libs if name in lib_files]
            visited = set(queue)
            while queue:
                cur = queue.pop()
                for nxt in _imported_lib_modules(lib_files[cur]):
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


def run(repo: Path) -> tuple[list[Finding], dict[str, object], bool]:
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
            {"plugins": 0},
            False,
        )

    findings: list[Finding] = []
    totals = {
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
            totals[key] += val
    return findings, totals, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository root")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(args.repo)
    report = build_report("gate_graph", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
