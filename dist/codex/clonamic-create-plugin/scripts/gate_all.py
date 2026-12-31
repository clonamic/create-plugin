#!/usr/bin/env python3
"""Unified single-process master gate runner (graph + hygiene + wrapper check + dist validate + publish + release).

Eliminates repeated Python interpreter startup across all 6 static gates and returns one schema-valid report.

Exit codes:
  0: all enabled gates passed
  1: one or more gates reported findings
  2: repository/usage runtime error
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("gate_all.py requires Python 3.12+.")

sys.dont_write_bytecode = True

import build_wrappers
import gate_core_hygiene
import gate_dist_validate
import gate_graph
import gate_publish
import release_helper
from lib.report import Finding, build_report, emit_report, plugin_root_from


def run(
    repo: Path,
    *,
    rust_bin: Path | None = None,
    skip_cli: bool = False,
    public: bool = True,
    include_release: bool = True,
) -> tuple[list[Finding], dict[str, Any], bool]:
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

    plan: list[tuple[str, Any]] = [
        ("gate_graph", lambda: gate_graph.run(repo, rust_bin=rust_bin)),
        ("gate_core_hygiene", lambda: gate_core_hygiene.run(repo)),
        ("build_wrappers_check", lambda: build_wrappers.run(repo, out=None, check=True)),
        ("gate_dist_validate", lambda: gate_dist_validate.run(repo, skip_cli=skip_cli)),
        ("gate_publish", lambda: gate_publish.run(repo, public=public)),
    ]
    if include_release:
        plan.append(("release_check", lambda: release_helper.run_check(repo)))

    all_findings: list[Finding] = []
    stages: list[dict[str, Any]] = []
    any_error_mode = False
    passed_gates = 0

    for name, fn in plan:
        t0 = time.perf_counter()
        g_findings, _, g_err = fn()
        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        has_err_finding = any(f.severity == "error" for f in g_findings)
        if g_err:
            any_error_mode = True
            st, rc = "error", 2
        elif has_err_finding:
            st, rc = "fail", 1
        else:
            st, rc = "pass", 0
            passed_gates += 1
        all_findings.extend(g_findings)
        stages.append(
            {
                "gate": name,
                "status": st,
                "exit_code": rc,
                "findings": len(g_findings),
                "duration_ms": dur_ms,
            }
        )

    metrics = {
        "gates_total": len(plan),
        "gates_passed": passed_gates,
        "stages": stages,
    }
    return all_findings, metrics, any_error_mode


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository root")
    parser.add_argument("--rust-bin", type=Path, default=None, help="Optional native Rust clonamic-gate-graph binary")
    parser.add_argument("--skip-cli", action="store_true", help="Skip external host CLI validators")
    parser.add_argument("--private", action="store_true", help="Run publish gate with private-repo policy")
    parser.add_argument("--skip-release", action="store_true", help="Skip release_helper --check stage")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(
        args.repo,
        rust_bin=args.rust_bin,
        skip_cli=args.skip_cli,
        public=not args.private,
        include_release=not args.skip_release,
    )
    report = build_report("gate_all", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
