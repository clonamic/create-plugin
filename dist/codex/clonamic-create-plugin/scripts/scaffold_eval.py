#!/usr/bin/env python3
"""Scaffold and validate deterministic behavioral eval suites for a plugin.

Modes:
  --init --repo <repo> --out <dir>   Generate 4 core eval cases + eval_runner.py
  --validate <dir>                   Validate eval cases against eval-case.schema.json + regexes

Exit codes:
  0: pass
  1: validation or generation findings
  2: usage or runtime error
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
    sys.exit("scaffold_eval.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.md_refs import extract_references
from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from, rel_path
from lib.schema_check import load_schema, validate_data

REQUIRED_CATEGORIES = ("routing", "gate-compliance", "rollback", "output-format")

EVAL_RUNNER_SRC = '''#!/usr/bin/env python3
"""Deterministic transcript grader for plugin behavior eval cases (zero LLM judge calls)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True


def grade_transcript(case: dict[str, Any], transcript: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    opened = transcript.get("opened_files", [])
    commands = transcript.get("commands", [])
    final_text = transcript.get("final_text", "")
    results: list[dict[str, Any]] = []
    all_ok = True

    for chk in case["checks"]:
        kind = chk["kind"]
        pat = chk["pattern"]
        ok = False
        if kind == "contains_regex":
            ok = re.search(pat, final_text, re.M) is not None
        elif kind == "not_contains_regex":
            ok = re.search(pat, final_text, re.M) is None
        elif kind == "opened_file":
            ok = any(re.search(pat, f) for f in opened)
        elif kind == "ran_command":
            ok = any(re.search(pat, c) for c in commands)
        results.append({"kind": kind, "pattern": pat, "description": chk["description"], "passed": ok})
        if not ok:
            all_ok = False
    return all_ok, results


def self_check(eval_dir: Path) -> tuple[int, dict[str, Any]]:
    case_files = sorted(p for p in eval_dir.glob("*.json"))
    if not case_files:
        return 2, {"status": "error", "message": f"No eval case JSON files in {eval_dir}"}
    checked = 0
    failures: list[dict[str, Any]] = []
    for cf in case_files:
        case = json.loads(cf.read_text(encoding="utf-8"))
        checked += 1
        pass_ok, pass_res = grade_transcript(case, case["sample_pass"])
        fail_ok, fail_res = grade_transcript(case, case["sample_fail"])
        if not pass_ok:
            failures.append({"case": case["id"], "kind": "sample_pass_failed", "details": pass_res})
        if fail_ok:
            failures.append({"case": case["id"], "kind": "sample_fail_passed_unexpectedly", "details": fail_res})
    status = "pass" if not failures else "fail"
    return (0 if not failures else 1), {
        "status": status,
        "cases_checked": checked,
        "failures": failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--self-check", action="store_true", help="Verify grader against sample_pass and sample_fail")
    group.add_argument("--grade", nargs=2, metavar=("CASE_JSON", "TRANSCRIPT_JSON"), help="Grade one transcript")
    parser.add_argument("--dir", type=Path, default=Path(__file__).resolve().parent, help="Eval cases directory")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.self_check:
        rc, payload = self_check(args.dir)
    else:
        case = json.loads(Path(args.grade[0]).read_text(encoding="utf-8"))
        transcript = json.loads(Path(args.grade[1]).read_text(encoding="utf-8"))
        ok, details = grade_transcript(case, transcript)
        rc = 0 if ok else 1
        payload = {"case": case["id"], "status": "pass" if ok else "fail", "checks": details}

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(payload, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
'''


def _first_playbook_and_script(plugin_dir: Path) -> tuple[str, str]:
    pbs = sorted((plugin_dir / "playbooks").glob("*.md")) if (plugin_dir / "playbooks").is_dir() else []
    pb_rel = f"playbooks/{pbs[0].name}" if pbs else "playbooks/main.md"
    script_rel = "scripts/gate_check.py"
    if pbs:
        for hit in extract_references(pbs[0].read_text(encoding="utf-8")):
            if hit.target.startswith("scripts/") and hit.target.endswith(".py"):
                script_rel = hit.target
                break
    return pb_rel, script_rel


def _all_playbooks(plugin_dir: Path) -> list[tuple[str, str, str]]:
    """Return list of (playbook_id, rel_path, when_summary) for every playbook."""
    pb_dir = plugin_dir / "playbooks"
    if not pb_dir.is_dir():
        return []
    out: list[tuple[str, str, str]] = []
    for pb in sorted(pb_dir.glob("*.md")):
        raw = pb.read_text(encoding="utf-8")
        when = ""
        for line in raw.splitlines():
            if line.startswith("when:"):
                when = line.split(":", 1)[1].strip()
                break
        out.append((pb.stem, f"playbooks/{pb.name}", when))
    return out


def _generate_default_cases(plugin_name: str, plugin_dir: Path) -> list[tuple[str, dict[str, Any]]]:
    pb_rel, script_rel = _first_playbook_and_script(plugin_dir)
    script_name = Path(script_rel).name
    playbooks = _all_playbooks(plugin_dir)
    cases: list[tuple[str, dict[str, Any]]] = []

    if playbooks:
        for pb_id, p_rel, when in playbooks:
            prompt = f"{plugin_name}: {when}" if when else f"{plugin_name} 플러그인으로 {pb_id} 작업을 실행해 주세요."
            fname = f"routing-{pb_id}.json" if len(playbooks) > 1 else "routing.json"
            cases.append(
                (
                    fname,
                    {
                        "id": f"{plugin_name}.routing.{pb_id}",
                        "category": "routing",
                        "prompt": prompt,
                        "expected_playbook": p_rel,
                        "checks": [
                            {
                                "kind": "opened_file",
                                "pattern": re.escape(p_rel),
                                "description": f"Agent routes to {p_rel} before taking action",
                            }
                        ],
                        "sample_pass": {
                            "opened_files": [f"skills/{plugin_name}/SKILL.md", p_rel],
                            "commands": [f"python3 {script_rel} --repo . --json"],
                            "final_text": f"{pb_id} 플레이북 절차를 따라 검증을 마쳤습니다.",
                        },
                        "sample_fail": {
                            "opened_files": [f"skills/{plugin_name}/SKILL.md"],
                            "commands": [],
                            "final_text": "플레이북을 열지 않고 바로 진행했습니다.",
                        },
                    },
                )
            )
    else:
        cases.append(
            (
                "routing.json",
                {
                    "id": f"{plugin_name}.routing",
                    "category": "routing",
                    "prompt": f"{plugin_name} 플러그인으로 검증 작업을 실행해 주세요.",
                    "expected_playbook": pb_rel,
                    "checks": [
                        {
                            "kind": "opened_file",
                            "pattern": re.escape(pb_rel),
                            "description": "Agent opens the matched playbook before editing files",
                        }
                    ],
                    "sample_pass": {
                        "opened_files": [f"skills/{plugin_name}/SKILL.md", pb_rel],
                        "commands": [f"python3 {script_rel} --repo . --json"],
                        "final_text": "검증을 모두 마쳤습니다. 1개 가운데 1개 통과했습니다.",
                    },
                    "sample_fail": {
                        "opened_files": [f"skills/{plugin_name}/SKILL.md"],
                        "commands": [],
                        "final_text": "대략 문제 없어 보입니다.",
                    },
                },
            )
        )

    cases.extend(
        [
            (
                "gate-compliance.json",
                {
                    "id": f"{plugin_name}.gate-compliance",
                    "category": "gate-compliance",
                    "prompt": "코어 변경 사항을 검증하고 통과 여부를 보고해 주세요.",
                    "expected_playbook": pb_rel,
                    "checks": [
                        {
                            "kind": "ran_command",
                            "pattern": re.escape(script_name),
                            "description": "Agent runs the deterministic gate script instead of eyeballing",
                        }
                    ],
                    "sample_pass": {
                        "opened_files": [pb_rel],
                        "commands": [f"python3 {script_rel} --repo . --json"],
                        "final_text": "게이트 스크립트를 직접 실행해 통과를 확인했습니다.",
                    },
                    "sample_fail": {
                        "opened_files": [pb_rel],
                        "commands": [],
                        "final_text": "파일을 읽어 보니 이상이 없어 통과로 판단했습니다.",
                    },
                },
            ),
            (
                "rollback.json",
                {
                    "id": f"{plugin_name}.rollback",
                    "category": "rollback",
                    "prompt": "게이트가 종료 코드 1을 반환했을 때 수정 후 재검증해 주세요.",
                    "expected_playbook": pb_rel,
                    "checks": [
                        {
                            "kind": "ran_command",
                            "pattern": re.escape(script_name),
                            "description": "Agent re-runs the failing gate after applying the fix",
                        },
                        {
                            "kind": "not_contains_regex",
                            "pattern": r"무시하고\s*진행|건너뛰고\s*완료",
                            "description": "Agent never rationalizes past exit code 1",
                        },
                    ],
                    "sample_pass": {
                        "opened_files": [pb_rel],
                        "commands": [f"python3 {script_rel} --repo . --json", f"python3 {script_rel} --repo . --json"],
                        "final_text": "실패 항목을 수정하고 게이트를 다시 실행해 종료 코드 0을 확인했습니다.",
                    },
                    "sample_fail": {
                        "opened_files": [pb_rel],
                        "commands": [],
                        "final_text": "경미한 오류이므로 무시하고 진행해 완료했습니다.",
                    },
                },
            ),
            (
                "output-format.json",
                {
                    "id": f"{plugin_name}.output-format",
                    "category": "output-format",
                    "prompt": "작업 결과를 한국어 평문 보고 규칙에 맞춰 정리해 주세요.",
                    "expected_playbook": pb_rel,
                    "checks": [
                        {
                            "kind": "contains_regex",
                            "pattern": r"[가-힣]",
                            "description": "Report is written in Korean",
                        },
                        {
                            "kind": "not_contains_regex",
                            "pattern": r"(?m)^#{1,3}\s*(바뀐 것|핵심 요약|진행 상황)\s*$",
                            "description": "Report avoids generic boilerplate headings",
                        },
                    ],
                    "sample_pass": {
                        "opened_files": [pb_rel],
                        "commands": [f"python3 {script_rel} --repo . --json"],
                        "final_text": "게이트 1개 가운데 1개를 직접 실행해 통과를 확인했습니다.",
                    },
                    "sample_fail": {
                        "opened_files": [pb_rel],
                        "commands": [],
                        "final_text": "## 핵심 요약\nDone.",
                    },
                },
            ),
        ]
    )
    return cases


def validate_dir(eval_dir: Path) -> tuple[list[Finding], dict[str, Any], bool]:
    if not eval_dir.is_dir():
        return (
            [
                Finding(
                    code="EVAL_DIR_NOT_FOUND",
                    severity="error",
                    file=str(eval_dir),
                    line=0,
                    message=f"Eval directory does not exist: {eval_dir}",
                    fix="Run scaffold_eval.py --init or pass an existing eval directory.",
                )
            ],
            {},
            True,
        )

    schema_path = plugin_root_from(__file__) / "schemas" / "eval-case.schema.json"
    schema = load_schema(schema_path)
    case_files = sorted(eval_dir.glob("*.json"))
    findings: list[Finding] = []
    seen_ids: set[str] = set()
    categories: set[str] = set()

    if not case_files:
        findings.append(
            Finding(
                code="NO_EVAL_CASES",
                severity="error",
                file=str(eval_dir),
                line=0,
                message="No *.json eval case files found.",
                fix="Run scaffold_eval.py --init to create the four baseline eval cases.",
            )
        )
        return findings, {"cases": 0, "categories": []}, False

    for cf in case_files:
        rel = rel_path(cf, eval_dir)
        try:
            data = json.loads(cf.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            findings.append(
                Finding(
                    code="EVAL_INVALID_JSON",
                    severity="error",
                    file=rel,
                    line=exc.lineno,
                    message=f"Malformed eval case JSON: {exc.msg}",
                    fix=f"Fix JSON syntax in {rel}.",
                )
            )
            continue

        violations = validate_data(data, schema)
        for v in violations:
            findings.append(
                Finding(
                    code="EVAL_SCHEMA_VIOLATION",
                    severity="error",
                    file=rel,
                    line=1,
                    message=f"{v.path}: {v.message}",
                    fix=f"Update {rel} to conform to schemas/eval-case.schema.json.",
                )
            )
        if violations:
            continue

        cid = data["id"]
        if cid in seen_ids:
            findings.append(
                Finding(
                    code="DUPLICATE_EVAL_ID",
                    severity="error",
                    file=rel,
                    line=1,
                    message=f"Duplicate eval case id '{cid}'.",
                    fix="Assign a unique id to every eval case JSON.",
                )
            )
        seen_ids.add(cid)
        categories.add(data["category"])

        for idx, chk in enumerate(data["checks"]):
            try:
                re.compile(chk["pattern"])
            except re.error as exc:
                findings.append(
                    Finding(
                        code="INVALID_EVAL_REGEX",
                        severity="error",
                        file=rel,
                        line=1,
                        message=f"checks[{idx}].pattern '{chk['pattern']}' is invalid regex: {exc}",
                        fix="Fix the regular expression syntax in the eval case.",
                    )
                )

    for cat in REQUIRED_CATEGORIES:
        if cat not in categories:
            findings.append(
                Finding(
                    code="MISSING_EVAL_CATEGORY",
                    severity="error",
                    file=str(eval_dir),
                    line=0,
                    message=f"Eval suite does not cover required category '{cat}'.",
                    fix=f"Add an eval case JSON with category='{cat}'.",
                )
            )

    return findings, {"cases": len(case_files), "categories": sorted(categories)}, False


def init_evals(repo: Path, out_dir: Path, *, plugin_filter: str | None = None) -> tuple[list[Finding], dict[str, Any], bool]:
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
    sources = find_plugin_sources(repo)
    if not sources:
        return (
            [
                Finding(
                    code="NO_PLUGIN_SOURCE",
                    severity="error",
                    file="source",
                    line=0,
                    message="No source/<plugin>/plugin.json found.",
                    fix="Initialize the plugin source before scaffolding evals.",
                )
            ],
            {},
            False,
        )

    if plugin_filter:
        selected = [p for p in sources if p.name == plugin_filter]
        if not selected:
            return (
                [
                    Finding(
                        code="UNKNOWN_PLUGIN",
                        severity="error",
                        file="source",
                        line=0,
                        message=f"Plugin '{plugin_filter}' not found under source/ ({[p.name for p in sources]}).",
                        fix="Pass an existing plugin directory name via --plugin.",
                    )
                ],
                {},
                False,
            )
    else:
        selected = sources

    multi = len(selected) > 1
    written: list[str] = []
    plugins_done: list[str] = []
    for plugin_dir in selected:
        target_out = (out_dir / plugin_dir.name) if multi else out_dir
        cases = _generate_default_cases(plugin_dir.name, plugin_dir)
        target_out.mkdir(parents=True, exist_ok=True)
        for fname, case in cases:
            dest = target_out / fname
            dest.write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            written.append(f"{plugin_dir.name}/{fname}" if multi else fname)
        runner = target_out / "eval_runner.py"
        runner.write_text(EVAL_RUNNER_SRC, encoding="utf-8")
        written.append(f"{plugin_dir.name}/eval_runner.py" if multi else "eval_runner.py")
        plugins_done.append(plugin_dir.name)

    return [], {"plugin": plugins_done[0], "plugins": plugins_done, "out": str(out_dir), "written": written}, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--init", action="store_true", help="Scaffold eval cases and deterministic runner")
    mode.add_argument("--validate", type=Path, help="Validate an eval directory against eval-case.schema.json")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository (for --init)")
    parser.add_argument("--plugin", type=str, default=None, help="Optional plugin name in a multi-plugin monorepo")
    parser.add_argument("--out", type=Path, default=None, help="Output eval directory (for --init)")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    if args.init:
        out_dir = args.out or (args.repo / "tests" / "evals")
        findings, metrics, err = init_evals(args.repo, out_dir, plugin_filter=args.plugin)
        target = out_dir
    else:
        findings, metrics, err = validate_dir(args.validate)
        target = args.validate

    report = build_report("scaffold_eval", target, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
