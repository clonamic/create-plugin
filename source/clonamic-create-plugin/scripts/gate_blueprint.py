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
MUTATING_STEP_RE = re.compile(
    r"(?:\b(?:write|edit|create|scaffold|build|deploy|publish|push|install|uninstall|delete|remove|mutate|migrate|release|bump|refactor)\b|빌드|생성|수정|개편|설치|제거|배포|푸시|삭제|반영|릴리스)",
    re.I,
)
BLUEPRINT_LEAK_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:claude-code|claude code|codex|grok-build|grok build|opencode|antigravity|cursor-agent|opus|sonnet|haiku|gpt-5|gpt-6|gemini-4|grok-4|AskUserQuestion|request_user_input|ask_question|invoke_subagent|spawn_agent|TaskCreate|update_steps|todowrite)(?![A-Za-z0-9_-])",
    re.I,
)
MAX_STEPS_PER_PLAYBOOK = 8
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
    schema_steps = 0
    distinct_rollbacks = 0
    skill_usage: Counter[str] = Counter()

    # Check host/model/tool leakage across blueprint prose before any file is created
    leak_targets: list[tuple[str, str]] = [("plugin.summary", data["plugin"]["summary"])]
    if isinstance(data.get("always_on"), dict):
        leak_targets.append(("always_on.summary", data["always_on"]["summary"]))
        for r_idx, rule in enumerate(data["always_on"]["rules"]):
            leak_targets.append((f"always_on.rules[{r_idx}]", rule))
    for ag in data.get("agents", []):
        leak_targets.append((f"agents.{ag['id']}.description", ag["description"]))
    for usk in data.get("user_only_skills", []):
        leak_targets.append((f"user_only_skills.{usk['id']}.description", usk["description"]))
        leak_targets.append((f"user_only_skills.{usk['id']}.instructions", usk["instructions"]))
    for wf in workflows:
        leak_targets.append((f"workflows.{wf['id']}.trigger", wf["trigger"]))
        for st in wf["steps"]:
            leak_targets.append((f"workflows.{wf['id']}.{st['id']}.name", st["name"]))
            leak_targets.append((f"workflows.{wf['id']}.{st['id']}.pass_condition", st["pass_condition"]))
    for loc, txt in leak_targets:
        m_leak = BLUEPRINT_LEAK_RE.search(txt)
        if m_leak:
            findings.append(
                Finding(
                    code="BLUEPRINT_HOST_MODEL_TOOL_LEAK",
                    severity="error",
                    file=str(blueprint_path),
                    line=1,
                    message=f"{loc} leaks host/model/tool identifier '{m_leak.group(0)}' into portable blueprint.",
                    fix="Replace vendor/host-specific identifiers with portable neutral terminology.",
                )
            )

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

        if len(wf["steps"]) > MAX_STEPS_PER_PLAYBOOK:
            findings.append(
                Finding(
                    code="OVERLOADED_PLAYBOOK",
                    severity="error",
                    file=str(blueprint_path),
                    line=1,
                    message=f"Workflow '{wf_id}' declares {len(wf['steps'])} steps (max {MAX_STEPS_PER_PLAYBOOK}).",
                    fix="Split distinct phases into focused workflows so each playbook stays concise and verifiable.",
                )
            )

        step_ids = [s["id"] for s in wf["steps"]]
        step_index: dict[str, int] = {}
        seen_steps: set[str] = set()
        for idx_s, s_id in enumerate(step_ids):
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
            else:
                step_index[s_id] = idx_s
            seen_steps.add(s_id)

        valid_rollbacks = seen_steps | {"abort"}
        wf_used_skills: set[str] = set()
        wf_steps = wf["steps"]

        for cur_idx, step in enumerate(wf_steps):
            total_steps += 1
            sid = step["id"]
            rb_target = step["on_fail_goto"]
            if rb_target not in valid_rollbacks:
                findings.append(
                    Finding(
                        code="INVALID_ROLLBACK_TARGET",
                        severity="error",
                        file=str(blueprint_path),
                        line=1,
                        message=f"{wf_id}.{sid} on_fail_goto='{rb_target}' is not a valid step id or 'abort'.",
                        fix=f"Set on_fail_goto to one of {sorted(valid_rollbacks)}.",
                    )
                )
            elif rb_target != "abort" and step_index.get(rb_target, cur_idx) > cur_idx:
                findings.append(
                    Finding(
                        code="FORWARD_ROLLBACK_CYCLE",
                        severity="error",
                        file=str(blueprint_path),
                        line=1,
                        message=f"{wf_id}.{sid} rolls back forward to later step '{rb_target}', risking infinite loops.",
                        fix=f"Set on_fail_goto to '{sid}', an earlier step, or 'abort'.",
                    )
                )
            else:
                distinct_rollbacks += 1

            has_gate_at_or_after = any(s["script_gate"] for s in wf_steps[cur_idx:])
            if (
                MUTATING_STEP_RE.search(f"{step['name']} {step['branch_condition']}")
                and not has_gate_at_or_after
            ):
                findings.append(
                    Finding(
                        code="MUTATING_STEP_NO_GATE",
                        severity="error",
                        file=str(blueprint_path),
                        line=1,
                        message=f"{wf_id}.{sid} mutates state ('{step['name']}') with no deterministic script gate at or after it.",
                        fix="Add a deterministic script gate (`script_gate: true`) to this step or a following verification step.",
                    )
                )

            if step["script_gate"]:
                scripted_steps += 1
                sp = step.get("script_path")
                if not sp:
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
                elif not (sp.startswith("scripts/") and sp.endswith(".py") and ".." not in Path(sp).parts):
                    findings.append(
                        Finding(
                            code="INVALID_SCRIPT_PATH",
                            severity="error",
                            file=str(blueprint_path),
                            line=1,
                            message=f"{wf_id}.{sid} script_path '{sp}' must match 'scripts/<name>.py' inside the plugin.",
                            fix="Set script_path to a safe relative path under scripts/ ending with .py.",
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

            sch_p = step.get("schema_path")
            if sch_p:
                schema_steps += 1
                if not (sch_p.startswith("schemas/") and sch_p.endswith(".json") and ".." not in Path(sch_p).parts):
                    findings.append(
                        Finding(
                            code="INVALID_SCHEMA_PATH",
                            severity="error",
                            file=str(blueprint_path),
                            line=1,
                            message=f"{wf_id}.{sid} schema_path '{sch_p}' must match 'schemas/<name>.json' inside the plugin.",
                            fix="Set schema_path to a safe relative path under schemas/ ending with .json.",
                        )
                    )
                elif not has_gate_at_or_after:
                    findings.append(
                        Finding(
                            code="SCHEMA_PRODUCER_UNVERIFIED",
                            severity="error",
                            file=str(blueprint_path),
                            line=1,
                            message=f"{wf_id}.{sid} declares schema_path '{sch_p}' without a script gate to validate it.",
                            fix="Attach a script gate at or after this step so the schema contract is actually enforced.",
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

    seen_agents: set[str] = set()
    for ag in data.get("agents", []):
        aid = ag["id"]
        if aid in seen_agents:
            findings.append(
                Finding(
                    code="DUPLICATE_AGENT_ID",
                    severity="error",
                    file=str(blueprint_path),
                    line=1,
                    message=f"Duplicate agent id '{aid}' in blueprint.agents.",
                    fix="Assign a unique kebab-case id to every subagent.",
                )
            )
        seen_agents.add(aid)

    seen_user_skills: set[str] = set()
    for usk in data.get("user_only_skills", []):
        uid = usk["id"]
        if uid == plugin_name:
            findings.append(
                Finding(
                    code="SKILL_ID_CONFLICT",
                    severity="error",
                    file=str(blueprint_path),
                    line=1,
                    message=f"user_only_skills id '{uid}' conflicts with the router skill name '{plugin_name}'.",
                    fix="Choose a distinct kebab-case id for each user-only slash command skill.",
                )
            )
        if uid in seen_user_skills:
            findings.append(
                Finding(
                    code="DUPLICATE_USER_SKILL_ID",
                    severity="error",
                    file=str(blueprint_path),
                    line=1,
                    message=f"Duplicate user-only skill id '{uid}'.",
                    fix="Assign a unique id to every user_only_skills entry.",
                )
            )
        seen_user_skills.add(uid)

    always_on = data.get("always_on")
    if isinstance(always_on, dict):
        cap = int(always_on.get("max_bytes", 24000))
        rendered_len = len(
            ("# " + always_on["summary"] + "\n\n" + "\n".join(f"- {r}" for r in always_on["rules"]) + "\n").encode("utf-8")
        )
        if rendered_len > cap:
            findings.append(
                Finding(
                    code="ALWAYS_ON_EXCEEDS_CAP",
                    severity="error",
                    file=str(blueprint_path),
                    line=1,
                    message=f"Rendered always_on rules ({rendered_len}B) exceed declared cap ({cap}B).",
                    fix="Trim always_on.rules so the rendered always-on.md stays within cap.",
                )
            )

    gate_ratio = (scripted_steps / total_steps) if total_steps else 0.0
    schema_ratio = (schema_steps / total_steps) if total_steps else 0.0
    rb_ratio = (distinct_rollbacks / total_steps) if total_steps else 0.0
    budgets = data["budgets"]
    budget_pts = (
        (5 if budgets["router_max_bytes"] <= 4096 else 0)
        + (5 if budgets["playbook_max_lines"] <= 260 else 0)
        + (5 if budgets["gate_p95_ms"] <= 250 else 0)
    )
    reuse_pts = 10 if (module_ids or principle_ids or data["merged_decisions"]) else 0
    raw_score = round(gate_ratio * 40 + min(1.0, schema_ratio * 2.0) * 20 + rb_ratio * 15 + budget_pts + reuse_pts)
    design_quality_score = max(0, min(100, raw_score - len(findings) * 15))

    metrics = {
        "plugin": plugin_name,
        "workflows": len(workflows),
        "steps": total_steps,
        "scripted_steps": scripted_steps,
        "schema_steps": schema_steps,
        "modules": len(module_ids),
        "principles": len(principle_ids),
        "merged_decisions": len(data["merged_decisions"]),
        "hooks_count": len(data.get("hooks", {}).get("modes", [])),
        "agents_count": len(data.get("agents", [])),
        "user_only_skills_count": len(data.get("user_only_skills", [])),
        "design_quality_score": design_quality_score,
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
