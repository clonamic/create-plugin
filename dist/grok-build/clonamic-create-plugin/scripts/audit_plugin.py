#!/usr/bin/env python3
"""Quantitative plugin auditor for both structured-core and legacy/flat plugin repositories.

Exit codes:
  0: clean (no structural refactor findings)
  1: actionable architectural findings detected
  2: usage or repository error
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("audit_plugin.py requires Python 3.12+.")

sys.dont_write_bytecode = True

import gate_core_hygiene
import gate_graph
from lib.md_refs import prose_lines_without_fences
from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from, rel_path

MONOLITH_LINES = 220
PROSE_GATE_CLUE_RE = re.compile(
    r"(?:exit\s*code|종료\s*코드|must\s+match\s+schema|반드시\s+\d+\s*(?:줄|자|개|바이트)|max(?:imum)?\s+\d+\s*(?:lines|bytes|chars)|0\s*errors?)",
    re.I,
)
LEGACY_MANIFEST_DIRS = (
    ".claude-plugin/plugin.json",
    ".codex-plugin/plugin.json",
    ".antigravity-plugin/plugin.json",
    ".cursor-plugin/plugin.json",
    ".grok-plugin/plugin.json",
    ".opencode-plugin/plugin.json",
)


def _detect_layout(repo: Path) -> str:
    if find_plugin_sources(repo) and (repo / "hosts").is_dir():
        return "structured-core"
    if (repo / "plugin.json").is_file() or any((repo / rel).is_file() for rel in LEGACY_MANIFEST_DIRS):
        return "legacy-flat"
    return "minimal-docs"


SKIP_AUDIT_DIRS = frozenset({".git", "node_modules", ".venv", "dist", "local_docs", "Docs", "docs", "internal", "tests", "test", "target"})
NON_CORE_DOCS = frozenset({"README.md", "CHANGELOG.md", "LICENSE.md", "NOTICE.md", "THIRD_PARTY_NOTICES.md"})


def _audit_legacy_or_minimal(repo: Path, layout: str, findings: list[Finding]) -> dict[str, Any]:
    md_files = sorted(
        p
        for p in repo.rglob("*.md")
        if not any(part in SKIP_AUDIT_DIRS for part in p.relative_to(repo).parts)
        and p.name not in NON_CORE_DOCS
    )
    py_files = sorted(
        p
        for p in repo.rglob("*.py")
        if not any(part in SKIP_AUDIT_DIRS for part in p.relative_to(repo).parts)
    )
    skill_files = [p for p in md_files if p.name == "SKILL.md"]

    if layout == "legacy-flat":
        present_manifests = [rel for rel in LEGACY_MANIFEST_DIRS if (repo / rel).is_file()]
        if (repo / "plugin.json").is_file():
            present_manifests.insert(0, "plugin.json")
        if len(present_manifests) >= 2:
            findings.append(
                Finding(
                    code="MANUAL_MANIFEST_DUPLICATION",
                    severity="warning",
                    file=present_manifests[0],
                    line=1,
                    message=f"Found {len(present_manifests)} root host manifests without a source/+hosts/->dist/ builder.",
                    fix="Migrate to a single source/<plugin>/plugin.json + hosts/*.json + build_wrappers.py pipeline.",
                )
            )
            versions: dict[str, str] = {}
            for rel in present_manifests:
                try:
                    data = json.loads((repo / rel).read_text(encoding="utf-8"))
                    if isinstance(data.get("version"), str):
                        versions[rel] = data["version"]
                except json.JSONDecodeError:
                    findings.append(
                        Finding(
                            code="INVALID_MANIFEST_JSON",
                            severity="error",
                            file=rel,
                            line=1,
                            message=f"Malformed JSON in {rel}.",
                            fix=f"Fix JSON syntax in {rel}.",
                        )
                    )
            if len(set(versions.values())) > 1:
                findings.append(
                    Finding(
                        code="LEGACY_VERSION_DRIFT",
                        severity="error",
                        file="plugin.json",
                        line=1,
                        message=f"Version mismatch across manifests: {versions}",
                        fix="Centralize version in root VERSION and generate host manifests automatically.",
                    )
                )

        has_root_schema_manifest = False
        if (repo / "plugin.json").is_file():
            try:
                root_data = json.loads((repo / "plugin.json").read_text(encoding="utf-8"))
                has_root_schema_manifest = "$schema" in root_data
            except json.JSONDecodeError:
                pass
        has_hooks = (repo / "hooks" / "hooks.json").is_file() or (repo / "hooks.json").is_file()
        if has_root_schema_manifest and has_hooks:
            findings.append(
                Finding(
                    code="CODEX_HOOK_CONFLICT_RISK",
                    severity="error",
                    file="plugin.json",
                    line=1,
                    message="Root plugin.json with $schema coexists with hooks; Codex loader ignores hooks in this layout.",
                    fix="Split host bundles via source/ + hosts/*.json -> dist/<host>/ so Codex receives only .codex-plugin/plugin.json.",
                )
            )
    else:
        findings.append(
            Finding(
                code="UNSTRUCTURED_PLUGIN",
                severity="error",
                file=".",
                line=0,
                message="Repository has neither structured source/+hosts/ nor standard plugin manifests.",
                fix="Create a validated blueprint.json and scaffold a structured plugin layout.",
            )
        )

    monolithic_count = 0
    prose_gate_candidates = 0
    host_rx, model_rx, tool_rx = gate_core_hygiene._collect_forbidden(repo)

    for md in md_files:
        raw = md.read_text(encoding="utf-8", errors="replace")
        lines = raw.replace("\r\n", "\n").splitlines()
        rel = rel_path(md, repo)

        if md.name == "SKILL.md" and len(lines) > MONOLITH_LINES:
            monolithic_count += 1
            findings.append(
                Finding(
                    code="MONOLITHIC_SKILL",
                    severity="error",
                    file=rel,
                    line=1,
                    message=f"SKILL.md has {len(lines)} lines (> {MONOLITH_LINES}); procedures and references are bundled together.",
                    fix="Slim SKILL.md into a routing table and split distinct task flows into playbooks/ and modules/.",
                )
            )

        if not py_files and md.name != "README.md":
            for lineno, line in prose_lines_without_fences(raw):
                if PROSE_GATE_CLUE_RE.search(line):
                    prose_gate_candidates += 1
                    findings.append(
                        Finding(
                            code="PROSE_ONLY_VERIFICATION",
                            severity="warning",
                            file=rel,
                            line=lineno,
                            message="Deterministic numeric/schema/exit-code constraint appears in prose without gate scripts.",
                            fix="Encode this constraint in a Python 3.12+ gate script returning exit code 0/1.",
                        )
                    )
                    break

        if md.name != "README.md":
            gate_core_hygiene._scan_leakage(md, repo, host_rx, model_rx, tool_rx, findings)

    if not py_files:
        findings.append(
            Finding(
                code="NO_DETERMINISTIC_GATES",
                severity="error",
                file=".",
                line=0,
                message="Plugin contains zero deterministic gate/verification scripts.",
                fix="Add scripts/ gates enforcing schema, reference, and domain invariants with exit codes 0/1/2.",
            )
        )

    score = max(0, 100 - sum(15 if f.severity == "error" else 5 for f in findings))
    return {
        "layout": layout,
        "markdown_files": len(md_files),
        "skill_files": len(skill_files),
        "script_files": len(py_files),
        "monolithic_skills": monolithic_count,
        "prose_gate_candidates": prose_gate_candidates,
        "health_score": score,
    }


def run(repo: Path) -> tuple[list[Finding], dict[str, Any], bool]:
    if not repo.is_dir():
        return (
            [
                Finding(
                    code="REPO_NOT_FOUND",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=f"Target repository does not exist: {repo}",
                    fix="Pass a valid directory via --repo.",
                )
            ],
            {},
            True,
        )

    layout = _detect_layout(repo)
    findings: list[Finding] = []
    if layout == "structured-core":
        g_findings, g_metrics, g_err = gate_graph.run(repo)
        h_findings, h_metrics, h_err = gate_core_hygiene.run(repo)
        if g_err or h_err:
            return g_findings + h_findings, {"layout": layout}, True
        findings.extend(g_findings)
        findings.extend(h_findings)
        score = max(0, 100 - sum(15 if f.severity == "error" else 5 for f in findings))
        metrics = {
            "layout": layout,
            "graph": g_metrics,
            "hygiene": h_metrics,
            "health_score": score,
        }
        return findings, metrics, False

    metrics = _audit_legacy_or_minimal(repo, layout, findings)
    return findings, metrics, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository root")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(args.repo)
    report = build_report("audit_plugin", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
