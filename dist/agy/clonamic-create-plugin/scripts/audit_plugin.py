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
import os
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


SKIP_AUDIT_DIRS = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "venv",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    "__pycache__",
    "dist",
    "build",
    "local_docs",
    "Docs",
    "docs",
    "internal",
    "tests",
    "test",
    "target",
})
NON_CORE_DOCS = frozenset({"README.md", "CHANGELOG.md", "LICENSE.md", "NOTICE.md", "THIRD_PARTY_NOTICES.md"})
DEFAULT_MAX_FINDINGS = 200


def _walk_pruned(repo: Path) -> tuple[list[Path], list[Path]]:
    """Walk repository pruning heavy/non-core directories before descending (10x+ faster than rglob)."""
    md_files: list[Path] = []
    py_files: list[Path] = []
    for root_str, dirnames, filenames in os.walk(repo, topdown=True):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_AUDIT_DIRS and not d.startswith("."))
        root_p = Path(root_str)
        for fname in sorted(filenames):
            if fname.endswith(".md") and fname not in NON_CORE_DOCS:
                md_files.append(root_p / fname)
            elif fname.endswith(".py"):
                py_files.append(root_p / fname)
    return md_files, py_files


def _audit_legacy_or_minimal(repo: Path, layout: str, findings: list[Finding], *, max_findings: int = DEFAULT_MAX_FINDINGS) -> dict[str, Any]:
    md_files, py_files = _walk_pruned(repo)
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
    scanned_md = 0
    skipped_md_due_to_cap = 0

    for idx_md, md in enumerate(md_files):
        if max_findings > 0 and len(findings) >= max_findings:
            skipped_md_due_to_cap = len(md_files) - idx_md
            break
        scanned_md += 1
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
    total_before_cap = len(findings)
    truncated = 0
    if max_findings > 0 and (len(findings) > max_findings or skipped_md_due_to_cap > 0):
        truncated = max(0, len(findings) - max_findings)
        del findings[max_findings:]
        findings.append(
            Finding(
                code="FINDINGS_TRUNCATED",
                severity="warning",
                file=".",
                line=0,
                message=(
                    f"Stopped after --max-findings={max_findings} "
                    f"(omitted {truncated} finding(s) and {skipped_md_due_to_cap} remaining markdown file(s))."
                ),
                fix="Pass a higher --max-findings (or 0 for unlimited) or audit scoped subdirectories.",
            )
        )
    return {
        "layout": layout,
        "markdown_files": len(md_files),
        "markdown_files_scanned": scanned_md,
        "skill_files": len(skill_files),
        "script_files": len(py_files),
        "monolithic_skills": monolithic_count,
        "prose_gate_candidates": prose_gate_candidates,
        "total_findings_before_cap": total_before_cap,
        "truncated_findings": truncated,
        "skipped_files_due_to_cap": skipped_md_due_to_cap,
        "health_score": score,
    }


def run(repo: Path, *, max_findings: int = DEFAULT_MAX_FINDINGS) -> tuple[list[Finding], dict[str, Any], bool]:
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

    metrics = _audit_legacy_or_minimal(repo, layout, findings, max_findings=max_findings)
    return findings, metrics, False


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", raw.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    for bad in ("claude-", "anthropic-", "cc-plugin-"):
        if slug.startswith(bad):
            slug = "plugin-" + slug[len(bad) :]
    return slug or "migrated-plugin"


def synthesize_migration_blueprint(repo: Path, findings: list[Finding]) -> dict[str, Any]:
    """Generate a gate_blueprint-valid migration blueprint draft from an audited repository."""
    name = _slugify(repo.resolve().name)
    summary = f"Structured multi-host migration of {name} with deterministic gate verification."
    version = "0.1.0"
    author = "Clonamic"

    for rel in ("plugin.json", *LEGACY_MANIFEST_DIRS):
        mf = repo / rel
        if mf.is_file():
            try:
                mdata = json.loads(mf.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if isinstance(mdata.get("name"), str) and mdata["name"].strip():
                name = _slugify(mdata["name"])
            if isinstance(mdata.get("description"), str) and len(mdata["description"].strip()) >= 10:
                summary = mdata["description"].strip()
            if isinstance(mdata.get("version"), str) and re.match(r"^\d+\.\d+\.\d+$", mdata["version"].strip()):
                version = mdata["version"].strip()
            auth = mdata.get("author")
            if isinstance(auth, dict) and isinstance(auth.get("name"), str) and auth["name"].strip():
                author = auth["name"].strip()
            elif isinstance(auth, str) and auth.strip():
                author = auth.strip()
            break

    # Discover existing skill directories as candidate workflows
    discovered_skills: list[str] = []
    if (repo / "skills").is_dir():
        for sk in sorted((repo / "skills").glob("*/SKILL.md")):
            sid = _slugify(sk.parent.name)
            if sid not in discovered_skills and sid != "verify":
                discovered_skills.append(sid)

    workflows: list[dict[str, Any]] = [
        {
            "id": "verify",
            "title": "코어 정합성과 래퍼 검증",
            "trigger": "Verify plugin graph integrity, core hygiene, and multi-host wrappers.",
            "pilot": True,
            "steps": [
                {
                    "id": "S1",
                    "name": "정적 무결성 게이트",
                    "branch_condition": "Always run first on every source edit",
                    "skills": ["modules/verification-contract", "principles/code-over-prose"],
                    "pass_condition": "gate_core_check.py exits 0 with zero findings",
                    "on_fail_goto": "S1",
                    "script_gate": True,
                    "script_path": "scripts/gate_core_check.py",
                    "schema_path": "schemas/gate-report.schema.json",
                }
            ],
        }
    ]

    if discovered_skills:
        for sid in discovered_skills[:5]:
            workflows.append(
                {
                    "id": sid,
                    "title": f"{sid} 워크플로 이관",
                    "trigger": f"Handle migrated {sid} requests through deterministic step gates.",
                    "pilot": False,
                    "steps": [
                        {
                            "id": "S1",
                            "name": "사전 조건 검증",
                            "branch_condition": f"On {sid} request",
                            "skills": ["modules/verification-contract", "principles/code-over-prose"],
                            "pass_condition": f"gate_{sid.replace('-', '_')}.py exits 0",
                            "on_fail_goto": "abort",
                            "script_gate": True,
                            "script_path": f"scripts/gate_{sid.replace('-', '_')}.py",
                        }
                    ],
                }
            )
    else:
        workflows.append(
            {
                "id": "primary",
                "title": "핵심 작업 실행",
                "trigger": f"Execute primary migrated tasks for {name}.",
                "pilot": False,
                "steps": [
                    {
                        "id": "S1",
                        "name": "작업 전후 게이트",
                        "branch_condition": "On primary workflow invocation",
                        "skills": ["modules/verification-contract", "principles/code-over-prose"],
                        "pass_condition": "gate_primary.py exits 0",
                        "on_fail_goto": "abort",
                        "script_gate": True,
                        "script_path": "scripts/gate_primary.py",
                    }
                ],
            }
        )

    blueprint: dict[str, Any] = {
        "plugin": {
            "name": name,
            "summary": summary,
            "version": version,
            "author": author,
            "license": "MIT",
            "keywords": ["migrated", "plugin"],
        },
        "budgets": {
            "router_max_bytes": 4096,
            "playbook_max_lines": 200,
            "gate_p95_ms": 200,
        },
        "workflows": workflows,
        "modules": [
            {
                "id": "verification-contract",
                "title": "공통 검증 계약",
                "when": "Shared deterministic verification rules across all migrated workflows.",
            }
        ],
        "principles": [
            {
                "id": "code-over-prose",
                "title": "글보다 코드 게이트",
                "when": "Converting legacy prose checks into deterministic script exit codes.",
            }
        ],
        "merged_decisions": [
            {
                "target": "audit-synthesized-baseline",
                "reason": f"Auto-synthesized from {len(findings)} audit finding(s); refine workflows before pilot sign-off.",
            }
        ],
    }

    if (repo / "hooks" / "hooks.json").is_file() or (repo / "hooks.json").is_file():
        blueprint["hooks"] = {
            "modes": ["session-start", "stop"],
            "purpose": "Preserve legacy lifecycle hook behavior across all supported hosts.",
        }
    if (repo / "always-on.md").is_file() or (repo / "rules" / "AGENTS.md").is_file():
        blueprint["always_on"] = {
            "summary": f"{name} Always-On Rules",
            "rules": ["Follow migrated workflow playbooks and deterministic gate results."],
            "max_bytes": 24000,
        }
    return blueprint


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository root")
    parser.add_argument("--emit-blueprint", type=Path, default=None, help="Write a synthesized migration blueprint JSON")
    parser.add_argument("--max-findings", type=int, default=DEFAULT_MAX_FINDINGS, help="Cap emitted findings to prevent context bombs (0 = unlimited)")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(args.repo, max_findings=args.max_findings)
    if args.emit_blueprint is not None and not err:
        bp = synthesize_migration_blueprint(args.repo, findings)
        args.emit_blueprint.parent.mkdir(parents=True, exist_ok=True)
        args.emit_blueprint.write_text(json.dumps(bp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        metrics["emitted_blueprint"] = str(args.emit_blueprint)
    report = build_report("audit_plugin", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
