#!/usr/bin/env python3
"""Gate: validate a plugin blueprint JSON against schema and service-grade design rules.

Exit codes:
  0: pass
  1: blueprint schema or engineering rule findings
  2: usage or file parse error
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("gate_blueprint.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.report import Finding, build_report, emit_report, plugin_root_from
from lib.schema_check import load_schema, validate_data

NUMERIC_OR_CODE_CHECK_RE = re.compile(
    r"(?:exit\s*code|종료\s*코드|schema|스키마|count|개수|0건|0개|\b\d+\s*(?:ms|bytes|lines|%|개|건)|regex|diff\s*0|orphan|고아|broken\s*ref|끊긴\s*참조)",
    re.I,
)
RESERVED_PREFIXES = ("claude-", "anthropic-", "cc-plugin-")


def run(blueprint_path: Path) -> tuple[list[Finding], dict[str, Any], bool]:
    if not blueprint_path.is_file():
        return (
            [
                Finding(
                    code="BLUEPRINT_NOT_FOUND",
                    severity="error",
                    file=str(blueprint_path),
                    line=0,
                    message=f"Blueprint file not found: {blueprint_path}",
                    fix="Provide a valid blueprint JSON file via --blueprint.",
                )
            ],
            {},
            True,
        )

    try:
        data = json.loads(blueprint_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return (
            [
                Finding(
                    code="BLUEPRINT_INVALID_JSON",
                    severity="error",
                    file=str(blueprint_path),
                    line=exc.lineno,
                    message=f"Invalid JSON in blueprint: {exc.msg}",
                    fix="Fix JSON syntax in the blueprint file.",
                )
            ],
            {},
            True,
        )

    findings: list[Finding] = []
    schema_path = plugin_root_from(__file__) / "schemas" / "blueprint.schema.json"
    violations = validate_data(data, load_schema(schema_path))
    for v in violations:
        findings.append(
            Finding(
                code="BLUEPRINT_SCHEMA_VIOLATION",
                severity="error",
                file=str(blueprint_path),
                line=1,
                message=f"{v.path}: {v.message}",
                fix="Align the blueprint JSON with schemas/blueprint.schema.json.",
            )
        )
    if findings:
        return findings, {"workflows": 0, "steps": 0}, False

    plugin_name = data["plugin"]["name"]
    if plugin_name.startswith(RESERVED_PREFIXES):
        findings.append(
            Finding(
                code="RESERVED_PLUGIN_NAME",
                severity="error",
                file=str(blueprint_path),
                line=1,
                message=f"Plugin name '{plugin_name}' uses a reserved prefix.",
                fix="Choose a plugin name without reserved host prefixes.",
            )
        )

    workflows = data["workflows"]
    module_ids = {m["id"] for m in data["modules"]}
    principle_ids = {p["id"] for p in data["principles"]}
    valid_skills = {f"modules/{mid}" for mid in module_ids} | {f"principles/{pid}" for pid in principle_ids}

    wf_ids: set[str] = set()
    pilot_count = 0
    total_steps = 0
    scripted_steps = 0
    skill_usage: Counter[str] = Counter()

    for wf in workflows:
        wf_id = wf["id"]
        if wf_id in wf_ids:
            findings.append(
                Finding(
                    code="DUPLICATE_WORKFLOW_ID",
                    severity="error",
                    file=str(blueprint_path),
                    line=1,
                    message=f"Duplicate workflow id '{wf_id}'.",
                    fix="Assign a unique kebab-case id to every workflow.",
                )
            )
        wf_ids.add(wf_id)
        if wf["pilot"]:
            pilot_count += 1

        step_ids = [s["id"] for s in wf["steps"]]
        seen_steps: set[str] = set()
        for s_id in step_ids:
            if s_id in seen_steps:
                findings.append(
                    Finding(
                        code="DUPLICATE_STEP_ID",
                        severity="error",
                        file=str(blueprint_path),
                        line=1,
                        message=f"Workflow '{wf_id}' contains duplicate step id '{s_id}'.",
                        fix="Give each step inside a workflow a unique id (S1, S2, ...).",
                    )
                )
            seen_steps.add(s_id)

        valid_rollbacks = seen_steps | {"abort"}
        wf_used_skills: set[str] = set()

        for step in wf["steps"]:
            total_steps += 1
            sid = step["id"]
            if step["on_fail_goto"] not in valid_rollbacks:
                findings.append(
                    Finding(
                        code="INVALID_ROLLBACK_TARGET",
                        severity="error",
                        file=str(blueprint_path),
                        line=1,
                        message=f"{wf_id}.{sid} on_fail_goto='{step['on_fail_goto']}' is not a valid step id or 'abort'.",
                        fix=f"Set on_fail_goto to one of {sorted(valid_rollbacks)}.",
                    )
                )

            if step["script_gate"]:
                scripted_steps += 1
                if not step.get("script_path"):
                    findings.append(
                        Finding(
                            code="MISSING_SCRIPT_PATH",
                            severity="error",
                            file=str(blueprint_path),
                            line=1,
                            message=f"{wf_id}.{sid} sets script_gate=true without script_path.",
                            fix="Declare script_path (e.g., 'scripts/gate_xxx.py') for every scripted gate.",
                        )
                    )
            else:
                if NUMERIC_OR_CODE_CHECK_RE.search(step["pass_condition"]):
                    findings.append(
                        Finding(
                            code="SHOULD_BE_SCRIPT_GATE",
                            severity="error",
                            file=str(blueprint_path),
                            line=1,
                            message=f"{wf_id}.{sid} pass_condition looks deterministically checkable but script_gate=false.",
                            fix="Convert this numeric/schema/code check into a script gate (`script_gate: true` + `script_path`).",
                        )
                    )

            for sk in step["skills"]:
                norm = sk[:-3] if sk.endswith(".md") else sk
                if norm not in valid_skills:
                    findings.append(
                        Finding(
                            code="UNKNOWN_SKILL_REF",
                            severity="error",
                            file=str(blueprint_path),
                            line=1,
                            message=f"{wf_id}.{sid} references undeclared skill '{sk}'.",
                            fix="Declare the module or principle in blueprint.modules / blueprint.principles or fix the reference.",
                        )
                    )
                else:
                    wf_used_skills.add(norm)

        for sk in wf_used_skills:
            skill_usage[sk] += 1

    if pilot_count != 1:
        findings.append(
            Finding(
                code="INVALID_PILOT_COUNT",
                severity="error",
                file=str(blueprint_path),
                line=1,
                message=f"Exactly 1 workflow must be marked pilot=true (found {pilot_count}).",
                fix="Mark a single vertical-slice workflow as pilot=true before fan-out.",
            )
        )

    if len(workflows) <= 2 and not data["merged_decisions"]:
        findings.append(
            Finding(
                code="MISSING_MERGE_RATIONALE",
                severity="error",
                file=str(blueprint_path),
                line=1,
                message=f"Compact blueprint ({len(workflows)} workflows) must explain merged_decisions.",
                fix="Document why workflows were kept compact in merged_decisions[] or split distinct triggers.",
            )
        )

    if len(workflows) >= 2:
        for mod_id in sorted(module_ids):
            key = f"modules/{mod_id}"
            used_by = skill_usage[key]
            if used_by == 0:
                findings.append(
                    Finding(
                        code="UNUSED_BLUEPRINT_MODULE",
                        severity="error",
                        file=str(blueprint_path),
                        line=1,
                        message=f"Declared module '{key}' is never referenced by any workflow.",
                        fix="Remove the unused module or reference it from workflows that share it.",
                    )
                )
            elif used_by == 1:
                findings.append(
                    Finding(
                        code="SINGLE_USE_MODULE",
                        severity="error",
                        file=str(blueprint_path),
                        line=1,
                        message=f"Module '{key}' is used by only 1 workflow; fold it inline and record in merged_decisions.",
                        fix="Inline single-workflow guidance into its playbook and document the merge in merged_decisions.",
                    )
                )

    for p_id in sorted(principle_ids):
        key = f"principles/{p_id}"
        if skill_usage[key] == 0:
            findings.append(
                Finding(
                    code="UNUSED_BLUEPRINT_PRINCIPLE",
                    severity="error",
                    file=str(blueprint_path),
                    line=1,
                    message=f"Declared principle '{key}' is never referenced by any workflow.",
                    fix="Reference the principle where judgment branches or remove it.",
                )
            )

    metrics = {
        "plugin": plugin_name,
        "workflows": len(workflows),
        "steps": total_steps,
        "scripted_steps": scripted_steps,
        "modules": len(module_ids),
        "principles": len(principle_ids),
        "merged_decisions": len(data["merged_decisions"]),
    }
    return findings, metrics, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blueprint", type=Path, required=True, help="Path to blueprint JSON file")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(args.blueprint)
    report = build_report("gate_blueprint", args.blueprint, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
