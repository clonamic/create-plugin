#!/usr/bin/env python3
"""Quantitative RSI (Recursive Self-Improvement) snapshot, comparison, and read-only corpus probe.

Modes:
  --snapshot --repo <repo> --out <baseline.json>
  --compare  --repo <repo> --baseline <baseline.json> [--require-improvement]
  --corpus   --repos <dir1> [<dir2> ...]

Exit codes:
  0: pass (snapshot saved, comparison passed without regression, or corpus probed without crashes)
  1: regression detected, no measured gain, or corpus crash
  2: usage or runtime error
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import unittest
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("gate_rsi.py requires Python 3.12+.")

sys.dont_write_bytecode = True

import audit_plugin
import build_wrappers
import gate_core_hygiene
import gate_dist_validate
import gate_graph
import gate_publish
from lib.md_refs import line_count
from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from
from lib.schema_check import load_schema, validate_data


def _run_unittest_suite(repo: Path) -> tuple[int, int, int]:
    tests_dir = repo / "tests"
    if not tests_dir.is_dir():
        return 0, 0, 0
    loader = unittest.TestLoader()
    # Ensure tests_dir is importable without polluting global sys.path permanently
    added = False
    tests_str = str(tests_dir.resolve())
    if tests_str not in sys.path:
        sys.path.insert(0, tests_str)
        added = True
    try:
        suite = loader.discover(start_dir=tests_str, top_level_dir=tests_str)
        result = unittest.TestResult()
        suite.run(result)
    finally:
        if added and tests_str in sys.path:
            sys.path.remove(tests_str)

    run_count = result.testsRun
    skipped = len(result.skipped)
    failed = len(result.failures) + len(result.errors)
    passed = max(0, run_count - failed - skipped)
    return run_count, passed, skipped


def measure_snapshot(repo: Path, *, skip_tests: bool = False) -> dict[str, Any]:
    version_file = repo / "VERSION"
    version = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else "0.0.0"

    # 1 warmup + 3-run median eliminates single-shot OS scheduling jitter
    g_f, _, _ = gate_graph.run(repo)
    h_f, h_m, _ = gate_core_hygiene.run(repo)
    b_f, _, _ = build_wrappers.run(repo, out=None, check=True)
    d_f, _, _ = gate_dist_validate.run(repo, skip_cli=True)
    p_f, _, p_err = gate_publish.run(repo)

    samples_ms: list[float] = []
    for _ in range(3):
        t0 = time.perf_counter()
        gate_graph.run(repo)
        gate_core_hygiene.run(repo)
        build_wrappers.run(repo, out=None, check=True)
        gate_dist_validate.run(repo, skip_cli=True)
        gate_publish.run(repo)
        samples_ms.append((time.perf_counter() - t0) * 1000.0)
    samples_ms.sort()
    gate_total_ms = round(samples_ms[1], 2)

    all_gate_errors = [
        f
        for f in (g_f + h_f + b_f + d_f + ([] if p_err else p_f))
        if f.severity == "error"
    ]
    _, audit_m, _ = audit_plugin.run(repo)

    pb_lines: list[int] = []
    for src in find_plugin_sources(repo):
        pb_dir = src / "playbooks"
        if pb_dir.is_dir():
            for pb in sorted(pb_dir.glob("*.md")):
                pb_lines.append(line_count(pb))
    avg_pb = round(sum(pb_lines) / len(pb_lines), 2) if pb_lines else 0.0

    if skip_tests:
        tests_run, tests_passed, tests_skipped = 0, 0, 0
    else:
        tests_run, tests_passed, tests_skipped = _run_unittest_suite(repo)

    return {
        "version": version,
        "router_bytes": int(h_m.get("router_bytes", 0)),
        "router_lines": int(h_m.get("router_lines", 0)),
        "router_est_tokens": int(h_m.get("router_est_tokens", 0)),
        "worst_path_est_tokens": int(h_m.get("worst_path_est_tokens", 0)),
        "avg_playbook_lines": avg_pb,
        "gate_findings": len(all_gate_errors),
        "tests_run": tests_run,
        "tests_passed": tests_passed,
        "tests_skipped": tests_skipped,
        "gate_total_ms": gate_total_ms,
        "health_score": int(audit_m.get("health_score", 0)),
    }


def run_snapshot(repo: Path, out_path: Path, *, skip_tests: bool = False) -> tuple[list[Finding], dict[str, Any], bool]:
    if not repo.is_dir():
        return (
            [
                Finding(
                    code="REPO_NOT_FOUND",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=f"Target repository not found: {repo}",
                    fix="Pass a valid repository via --repo.",
                )
            ],
            {},
            True,
        )

    snap = measure_snapshot(repo, skip_tests=skip_tests)
    schema = load_schema(plugin_root_from(__file__) / "schemas" / "rsi-baseline.schema.json")
    violations = validate_data(snap, schema)
    findings: list[Finding] = [
        Finding(
            code="BASELINE_SCHEMA_VIOLATION",
            severity="error",
            file=str(out_path),
            line=1,
            message=f"{v.path}: {v.message}",
            fix="Ensure repository VERSION and metrics conform to rsi-baseline.schema.json.",
        )
        for v in violations
    ]
    if not findings:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return findings, {"snapshot": snap, "out": str(out_path)}, False


def run_compare(
    repo: Path,
    baseline_path: Path,
    *,
    require_improvement: bool,
    max_router_growth_pct: float,
    skip_tests: bool = False,
) -> tuple[list[Finding], dict[str, Any], bool]:
    if not repo.is_dir() or not baseline_path.is_file():
        return (
            [
                Finding(
                    code="INPUT_NOT_FOUND",
                    severity="error",
                    file=str(baseline_path if not baseline_path.is_file() else repo),
                    line=0,
                    message="Both --repo directory and --baseline JSON must exist.",
                    fix="Run --snapshot first to create a baseline JSON.",
                )
            ],
            {},
            True,
        )

    try:
        base = json.loads(baseline_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return (
            [
                Finding(
                    code="BASELINE_INVALID_JSON",
                    severity="error",
                    file=str(baseline_path),
                    line=exc.lineno,
                    message=f"Malformed baseline JSON: {exc.msg}",
                    fix="Regenerate the baseline via --snapshot.",
                )
            ],
            {},
            True,
        )

    curr = measure_snapshot(repo, skip_tests=skip_tests)
    findings: list[Finding] = []

    if curr["gate_findings"] > 0:
        findings.append(
            Finding(
                code="RSI_GATE_REGRESSION",
                severity="error",
                file=str(repo),
                line=0,
                message=f"Static gates reported {curr['gate_findings']} error finding(s) (must be 0).",
                fix="Fix every static gate finding or revert the RSI edit.",
            )
        )

    if not skip_tests:
        if curr["tests_run"] == 0 or curr["tests_passed"] < curr["tests_run"] or curr["tests_skipped"] > 0:
            findings.append(
                Finding(
                    code="RSI_TEST_REGRESSION",
                    severity="error",
                    file="tests",
                    line=0,
                    message=f"Test suite not cleanly green: {curr['tests_passed']}/{curr['tests_run']} passed, {curr['tests_skipped']} skipped.",
                    fix="Fix failing or skipped tests before accepting the RSI change.",
                )
            )
        elif curr["tests_passed"] < base["tests_passed"]:
            findings.append(
                Finding(
                    code="RSI_TEST_COUNT_DROPPED",
                    severity="error",
                    file="tests",
                    line=0,
                    message=f"Passing test count dropped from {base['tests_passed']} to {curr['tests_passed']}.",
                    fix="Restore removed tests or revert the RSI edit.",
                )
            )

    if curr["health_score"] < base["health_score"]:
        findings.append(
            Finding(
                code="RSI_HEALTH_REGRESSION",
                severity="error",
                file=str(repo),
                line=0,
                message=f"Audit health score dropped from {base['health_score']} to {curr['health_score']}.",
                fix="Fix audit regressions or revert the RSI edit.",
            )
        )

    max_allowed_router = max(4096, int(base["router_bytes"] * (1.0 + max_router_growth_pct / 100.0)))
    if curr["router_bytes"] > max_allowed_router:
        findings.append(
            Finding(
                code="RSI_ROUTER_BLOAT",
                severity="error",
                file="skills",
                line=0,
                message=f"Router grew from {base['router_bytes']}B to {curr['router_bytes']}B (cap {max_allowed_router}B).",
                fix="Trim router prose; keep only routing rows inside SKILL.md.",
            )
        )

    base_worst_tok = int(base.get("worst_path_est_tokens", 0))
    curr_worst_tok = int(curr.get("worst_path_est_tokens", 0))
    deltas = {
        "gate_findings": curr["gate_findings"] - base["gate_findings"],
        "tests_passed": curr["tests_passed"] - base["tests_passed"],
        "health_score": curr["health_score"] - base["health_score"],
        "router_bytes": curr["router_bytes"] - base["router_bytes"],
        "router_est_tokens": int(curr.get("router_est_tokens", 0)) - int(base.get("router_est_tokens", 0)),
        "worst_path_est_tokens": (curr_worst_tok - base_worst_tok) if base_worst_tok > 0 else 0,
        "avg_playbook_lines": round(curr["avg_playbook_lines"] - base["avg_playbook_lines"], 2),
        "gate_total_ms": round(curr["gate_total_ms"] - base["gate_total_ms"], 2),
    }

    improved_signals: list[str] = []
    if deltas["gate_findings"] < 0:
        improved_signals.append("fewer_gate_findings")
    if deltas["tests_passed"] > 0:
        improved_signals.append("more_passing_tests")
    if deltas["health_score"] > 0:
        improved_signals.append("higher_health_score")
    if deltas["router_bytes"] < 0:
        improved_signals.append("smaller_router")
    if base_worst_tok > 0 and deltas["worst_path_est_tokens"] < 0:
        improved_signals.append("leaner_context")
    if deltas["avg_playbook_lines"] < 0:
        improved_signals.append("leaner_playbooks")
    if base["gate_total_ms"] > 0 and deltas["gate_total_ms"] <= -max(5.0, base["gate_total_ms"] * 0.05):
        improved_signals.append("faster_gates")

    if require_improvement and not findings and not improved_signals:
        findings.append(
            Finding(
                code="RSI_NO_MEASURED_GAIN",
                severity="error",
                file=str(repo),
                line=0,
                message="No measured metric improved relative to baseline (tests, findings, score, size, or latency).",
                fix="Either add a test proving a fixed defect, reduce bloat/latency, or revert the no-op edit.",
            )
        )

    return (
        findings,
        {
            "baseline": base,
            "current": curr,
            "deltas": deltas,
            "improved_signals": improved_signals,
        },
        False,
    )


def run_corpus(repos: list[Path]) -> tuple[list[Finding], dict[str, Any], bool]:
    findings: list[Finding] = []
    summaries: list[dict[str, Any]] = []
    for target in repos:
        if not target.is_dir():
            findings.append(
                Finding(
                    code="CORPUS_REPO_MISSING",
                    severity="warning",
                    file=str(target),
                    line=0,
                    message=f"Corpus path does not exist: {target}",
                    fix="Pass existing read-only plugin directories to --repos.",
                )
            )
            continue
        try:
            a_findings, a_metrics, a_err = audit_plugin.run(target)
        except Exception as exc:  # pragma: no cover - defensive crash detector
            findings.append(
                Finding(
                    code="CORPUS_AUDITOR_CRASH",
                    severity="error",
                    file=str(target),
                    line=0,
                    message=f"audit_plugin crashed on real corpus repo: {type(exc).__name__}: {exc}",
                    fix="Fix the unhandled edge case in audit_plugin.py and add a regression test.",
                )
            )
            continue
        if a_err:
            findings.append(
                Finding(
                    code="CORPUS_AUDITOR_ERROR",
                    severity="error",
                    file=str(target),
                    line=0,
                    message="audit_plugin returned error mode on existing corpus directory.",
                    fix="Investigate auditor input handling on this repository layout.",
                )
            )
        code_counts: dict[str, int] = {}
        for f in a_findings:
            code_counts[f.code] = code_counts.get(f.code, 0) + 1
        summaries.append(
            {
                "repo": target.resolve().name,
                "layout": a_metrics.get("layout", "unknown"),
                "health_score": a_metrics.get("health_score", 0),
                "findings_count": len(a_findings),
                "finding_codes": code_counts,
            }
        )
    return findings, {"repos_probed": len(summaries), "summaries": summaries}, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--snapshot", action="store_true")
    mode.add_argument("--compare", action="store_true")
    mode.add_argument("--corpus", action="store_true")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--baseline", type=Path, default=None)
    parser.add_argument("--repos", type=Path, nargs="*", default=[])
    parser.add_argument("--require-improvement", action="store_true")
    parser.add_argument("--max-router-growth-pct", type=float, default=10.0)
    parser.add_argument("--skip-tests", action="store_true", help="Skip nested unittest discovery (for unit testing gate_rsi itself)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.snapshot:
        out_path = args.out or (args.repo / "local_docs" / "rsi-baseline.json")
        findings, metrics, err = run_snapshot(args.repo, out_path, skip_tests=args.skip_tests)
        target = args.repo
    elif args.compare:
        if not args.baseline:
            parser.error("--compare requires --baseline")
        findings, metrics, err = run_compare(
            args.repo,
            args.baseline,
            require_improvement=args.require_improvement,
            max_router_growth_pct=args.max_router_growth_pct,
            skip_tests=args.skip_tests,
        )
        target = args.repo
    else:
        if not args.repos:
            parser.error("--corpus requires --repos <dir>...")
        findings, metrics, err = run_corpus(args.repos)
        target = args.repos[0]

    report = build_report("gate_rsi", target, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
