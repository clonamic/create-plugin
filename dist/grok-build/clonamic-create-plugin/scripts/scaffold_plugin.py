#!/usr/bin/env python3
"""Scaffold a service-grade plugin repository from a validated blueprint JSON.

Enforces pilot-first construction:
  --pilot <workflow-id>          Initialize repository + 1 pilot workflow only
  --add-workflow <workflow-id>   Add one remaining workflow into an existing repository

Exit codes:
  0: scaffolded cleanly
  1: blueprint validation failed or workflow selection invalid
  2: usage or filesystem error
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("scaffold_plugin.py requires Python 3.12+.")

sys.dont_write_bytecode = True

import gate_blueprint
from lib.report import Finding, build_report, emit_report, plugin_root_from

DEFAULT_GITIGNORE = """/*
!/.gitignore
!/README.md
!/LICENSE
!/VERSION
!/CHANGELOG.md
!/.claude-plugin/
/.claude-plugin/*
!/.claude-plugin/marketplace.json
!/.agents/
/.agents/*
!/.agents/plugins/
/.agents/plugins/*
!/.agents/plugins/marketplace.json
!/hosts/
!/source/
!/dist/

.DS_Store
Thumbs.db
__pycache__/
*.py[cod]
.pytest_cache/
.venv/
venv/
node_modules/
target/
*.log
tests/
test/
Docs/
local_docs/
CLAUDE.md
CLAUDE.local.md
AGENTS.md
GEMINI.md
.claude/
.codex/
.cursor/
.grok/
.gemini/
.opencode/
.env
.env.*
!.env.example
*.pem
*.key
id_rsa*
id_ed25519*
*.zip
*.tgz
*.bak
*.sqlite
*.db
"""

MIT_LICENSE = """MIT License

Copyright (c) 2026 {author}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

GATE_SCHEMA_STUB = '''#!/usr/bin/env python3
"""Deterministic schema-backed gate script: {script_name}."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

if sys.version_info < (3, 12):
    sys.exit("{script_name} requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from
from lib.schema_check import load_schema, validate_data


def run(repo: Path, *, input_json: Path | None = None) -> tuple[list[Finding], dict[str, object], bool]:
    if not repo.is_dir():
        return (
            [
                Finding(
                    code="REPO_NOT_FOUND",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=f"Target repository not found: {{repo}}",
                    fix="Pass a valid directory via --repo.",
                )
            ],
            {{}},
            True,
        )
    findings: list[Finding] = []
    schema_file = plugin_root_from(__file__) / {schema_rel!r}
    if not schema_file.is_file():
        return (
            [
                Finding(
                    code="SCHEMA_MISSING",
                    severity="error",
                    file={schema_rel!r},
                    line=0,
                    message=f"Declared contract schema missing: {{schema_file}}",
                    fix="Restore the declared schema JSON under schemas/.",
                )
            ],
            {{}},
            True,
        )
    schema = load_schema(schema_file)
    sources = find_plugin_sources(repo)
    if not sources:
        findings.append(
            Finding(
                code="NO_PLUGIN_SOURCE",
                severity="error",
                file="source",
                line=0,
                message="No source/<plugin>/plugin.json found in repository.",
                fix="Create source/<plugin>/plugin.json before running this gate.",
            )
        )
    if input_json is not None:
        if not input_json.is_file():
            return (
                [
                    Finding(
                        code="INPUT_NOT_FOUND",
                        severity="error",
                        file=str(input_json),
                        line=0,
                        message=f"Input JSON not found: {{input_json}}",
                        fix="Pass an existing JSON file via --input.",
                    )
                ],
                {{}},
                True,
            )
        try:
            data = json.loads(input_json.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return (
                [
                    Finding(
                        code="INPUT_INVALID_JSON",
                        severity="error",
                        file=str(input_json),
                        line=exc.lineno,
                        message=f"Malformed input JSON: {{exc.msg}}",
                        fix=f"Fix JSON syntax in {{input_json}}.",
                    )
                ],
                {{}},
                True,
            )
        for v in validate_data(data, schema):
            findings.append(
                Finding(
                    code="CONTRACT_SCHEMA_VIOLATION",
                    severity="error",
                    file=str(input_json),
                    line=1,
                    message=f"{{v.path}}: {{v.message}}",
                    fix=f"Align {{input_json}} with {schema_rel}.",
                )
            )
    return findings, {{"plugins_checked": len(sources), "schema": {schema_rel!r}}}, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--input", type=Path, default=None, help="Optional JSON artifact to validate against contract schema")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    findings, metrics, err = run(args.repo, input_json=args.input)
    report = build_report("{gate_name}", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
'''

GATE_STUB = '''#!/usr/bin/env python3
"""Deterministic gate script: {script_name}."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

if sys.version_info < (3, 12):
    sys.exit("{script_name} requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from


def run(repo: Path) -> tuple[list[Finding], dict[str, object], bool]:
    if not repo.is_dir():
        return (
            [
                Finding(
                    code="REPO_NOT_FOUND",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=f"Target repository not found: {{repo}}",
                    fix="Pass a valid directory via --repo.",
                )
            ],
            {{}},
            True,
        )
    findings: list[Finding] = []
    sources = find_plugin_sources(repo)
    if not sources:
        findings.append(
            Finding(
                code="NO_PLUGIN_SOURCE",
                severity="error",
                file="source",
                line=0,
                message="No source/<plugin>/plugin.json found in repository.",
                fix="Create source/<plugin>/plugin.json before running this gate.",
            )
        )
    else:
        for src in sources:
            meta = json.loads((src / "plugin.json").read_text(encoding="utf-8"))
            if not meta.get("name"):
                findings.append(
                    Finding(
                        code="MISSING_PLUGIN_NAME",
                        severity="error",
                        file=f"source/{{src.name}}/plugin.json",
                        line=1,
                        message="plugin.json is missing required 'name'.",
                        fix="Add a kebab-case 'name' field to plugin.json.",
                    )
                )
    return findings, {{"plugins_checked": len(sources)}}, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    findings, metrics, err = run(args.repo)
    report = build_report("{gate_name}", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
'''

HOOK_RUNNER_TEMPLATE = '''#!/usr/bin/env python3
"""Host-portable lifecycle hook runner for {plugin_name}.

Purpose: {purpose}
Supported modes: {modes_csv}
Exit codes: 0 (ok), 2 (invalid usage or unsupported mode).
"""

from __future__ import annotations

import json
import sys

if sys.version_info < (3, 12):
    sys.exit("hooks/hook.py requires Python 3.12+.")

sys.dont_write_bytecode = True

SUPPORTED_MODES = frozenset({modes_repr})


def handle(mode: str, payload: dict[str, object]) -> dict[str, object]:
    session_id = str(payload.get("session_id", ""))
    return {{
        "plugin": {plugin_name!r},
        "mode": mode,
        "session_id": session_id,
        "ok": True,
    }}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in SUPPORTED_MODES:
        print(json.dumps({{"ok": False, "error": "unsupported hook mode", "supported": sorted(SUPPORTED_MODES)}}))
        return 2
    mode = args[0]
    raw = sys.stdin.read().strip() if not sys.stdin.isatty() else ""
    try:
        payload = json.loads(raw) if raw else {{}}
        if not isinstance(payload, dict):
            payload = {{}}
    except json.JSONDecodeError:
        payload = {{}}
    result = handle(mode, payload)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

GATE_ALL_TEMPLATE = '''#!/usr/bin/env python3
"""Master parallel gate runner for {plugin_name}: executes every scripts/gate_*.py in one process."""

from __future__ import annotations

import argparse
import importlib.util
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("gate_all.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.report import Finding, build_report, emit_report, plugin_root_from


def _run_gate_file(gate_file: Path, repo: Path) -> tuple[str, list[Finding], bool, float]:
    t0 = time.perf_counter()
    spec = importlib.util.spec_from_file_location(gate_file.stem, gate_file)
    if spec is None or spec.loader is None:
        return gate_file.stem, [], True, 0.0
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    g_findings, _, g_err = mod.run(repo)
    return gate_file.stem, g_findings, g_err, round((time.perf_counter() - t0) * 1000.0, 2)


def run(repo: Path) -> tuple[list[Finding], dict[str, Any], bool]:
    if not repo.is_dir():
        return (
            [
                Finding(
                    code="REPO_NOT_FOUND",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=f"Target repository not found: {{repo}}",
                    fix="Pass a valid directory via --repo.",
                )
            ],
            {{}},
            True,
        )
    scripts_dir = Path(__file__).resolve().parent
    gate_files = sorted(p for p in scripts_dir.glob("gate_*.py") if p.name != "gate_all.py")
    if not gate_files:
        return [], {{"gates_total": 0, "gates_passed": 0, "stages": []}}, False

    with ThreadPoolExecutor(max_workers=min(8, len(gate_files))) as pool:
        futs = [pool.submit(_run_gate_file, gf, repo) for gf in gate_files]
        results = [f.result() for f in futs]

    findings: list[Finding] = []
    stages: list[dict[str, Any]] = []
    any_err = False
    passed = 0
    for name, g_findings, g_err, dur_ms in results:
        has_err = any(f.severity == "error" for f in g_findings)
        if g_err:
            any_err = True
            st, rc = "error", 2
        elif has_err:
            st, rc = "fail", 1
        else:
            st, rc = "pass", 0
            passed += 1
        findings.extend(g_findings)
        stages.append({{"gate": name, "status": st, "exit_code": rc, "findings": len(g_findings), "duration_ms": dur_ms}})
    return findings, {{"gates_total": len(gate_files), "gates_passed": passed, "stages": stages}}, any_err


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    findings, metrics, err = run(args.repo)
    report = build_report("gate_all", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
'''

REAL_PILOT_TEST_TEMPLATE = '''"""Executable contract, schema mutation, hook, and master-gate tests for {plugin_name} ({wf_id})."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO / "source" / "{plugin_name}"
WF_ID = {wf_id!r}
WF_SCRIPTS = {wf_scripts!r}
SCHEMA_SCRIPTS = {schema_scripts!r}
HOOK_MODES = {hook_modes!r}
IS_PILOT = {is_pilot!r}


class WorkflowContractTests(unittest.TestCase):
    def test_workflow_playbook_and_gates_pass_clean_repo(self) -> None:
        pb = PLUGIN_DIR / "playbooks" / f"{{WF_ID}}.md"
        self.assertTrue(pb.is_file())
        self.assertIn("Pass condition", pb.read_text(encoding="utf-8"))
        for rel in WF_SCRIPTS:
            proc = subprocess.run(
                [sys.executable, str(PLUGIN_DIR / rel), "--repo", str(REPO), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["findings"], [])
        if IS_PILOT:
            master = PLUGIN_DIR / "scripts" / "gate_all.py"
            self.assertTrue(master.is_file())
            mproc = subprocess.run(
                [sys.executable, str(master), "--repo", str(REPO), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(mproc.returncode, 0, mproc.stdout + mproc.stderr)
            mpayload = json.loads(mproc.stdout)
            self.assertEqual(mpayload["status"], "pass")

    def test_workflow_gates_fail_empty_repo_and_schema_mutations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in WF_SCRIPTS:
                script = PLUGIN_DIR / rel
                empty = subprocess.run(
                    [sys.executable, str(script), "--repo", str(root), "--json"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(empty.returncode, 1, empty.stdout + empty.stderr)
                missing = subprocess.run(
                    [sys.executable, str(script), "--repo", str(root / "does-not-exist"), "--json"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(missing.returncode, 2, missing.stdout + missing.stderr)

            for rel in SCHEMA_SCRIPTS:
                script = PLUGIN_DIR / rel
                good_in = root / "good.json"
                good_in.write_text("{{}}\\n", encoding="utf-8")
                ok = subprocess.run(
                    [sys.executable, str(script), "--repo", str(REPO), "--input", str(good_in), "--json"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

                bad_type = root / "wrong_type.json"
                bad_type.write_text("[]\\n", encoding="utf-8")
                viol = subprocess.run(
                    [sys.executable, str(script), "--repo", str(REPO), "--input", str(bad_type), "--json"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(viol.returncode, 1, viol.stdout + viol.stderr)
                self.assertIn("CONTRACT_SCHEMA_VIOLATION", {{f["code"] for f in json.loads(viol.stdout)["findings"]}})

                bad_json = root / "malformed.json"
                bad_json.write_text("{{broken", encoding="utf-8")
                err = subprocess.run(
                    [sys.executable, str(script), "--repo", str(REPO), "--input", str(bad_json), "--json"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(err.returncode, 2, err.stdout + err.stderr)

    def test_declared_hook_runner_handles_all_modes_and_rejects_unknown(self) -> None:
        if not HOOK_MODES or not IS_PILOT:
            self.assertTrue((PLUGIN_DIR / "plugin.json").is_file())
            return
        runner = PLUGIN_DIR / "hooks" / "hook.py"
        self.assertTrue(runner.is_file())
        for mode in HOOK_MODES:
            proc = subprocess.run(
                [sys.executable, str(runner), mode],
                input=json.dumps({{"session_id": "pilot-test"}}),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(data["mode"], mode)
        bad = subprocess.run(
            [sys.executable, str(runner), "unknown-mode"],
            input="{{}}",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
'''


def _render_playbook(wf: dict[str, Any], *, include_gate_all: bool = False) -> str:
    lines = [
        "---",
        f"name: {wf['title']}",
        "kind: playbook",
        f"when: {wf['trigger']}",
        "---",
        "",
        f"# {wf['title']}",
        "",
        "Run each step in sequence. Never advance past a failing script gate.",
        "",
    ]
    steps = wf["steps"]
    for idx, step in enumerate(steps):
        is_last = idx == len(steps) - 1
        lines.append(f"## {step['id']}. {step['name']}")
        lines.append("")
        lines.append(f"- Trigger: {step['branch_condition']}")
        if step["skills"]:
            refs = ", ".join(f"`{s if s.endswith('.md') else s + '.md'}`" for s in step["skills"])
            lines.append(f"- Modules and principles: {refs}.")
        if step.get("schema_path"):
            lines.append(f"- Schema: `{step['schema_path']}`.")
        if include_gate_all and is_last and step.get("schema_path") != "schemas/gate-report.schema.json":
            lines.append("- Report schema: `schemas/gate-report.schema.json`.")
        cmds: list[str] = []
        if step["script_gate"] and step.get("script_path"):
            cmds.append(f"python3 <plugin-root>/{step['script_path']} --repo <repo> --json")
        if include_gate_all and is_last and "python3 <plugin-root>/scripts/gate_all.py --repo <repo> --json" not in cmds:
            cmds.append("python3 <plugin-root>/scripts/gate_all.py --repo <repo> --json")
        if cmds:
            lines.append("- Gate command:")
            lines.append("")
            lines.append("```bash")
            lines.extend(cmds)
            lines.append("```")
            lines.append("")
        lines.append(f"- Pass condition: {step['pass_condition']}")
        lines.append(f"- On failure: Return to **{step['on_fail_goto']}** and fix the reported findings.")
        lines.append("")
    lines.append("## 보고")
    lines.append("")
    lines.append("보고에는 실행한 단계와 통과한 게이트 수, 남은 항목을 평문 한국어로 적는다.")
    lines.append("")
    return "\n".join(lines)


def _render_router(plugin: dict[str, Any], active_workflows: list[dict[str, Any]]) -> str:
    rows = [
        f"| {wf['title']} | {wf['trigger']} | `playbooks/{wf['id']}.md` |"
        for wf in active_workflows
    ]
    return "\n".join(
        [
            "---",
            f"name: {plugin['name']}",
            f"description: {plugin['summary']}",
            "---",
            "",
            f"# {plugin['name']} 라우터",
            "",
            "Classify the request and open exactly one playbook below. Keep all procedures and gates inside the selected playbook.",
            "",
            "| 작업 종류 | 언제 여는가 | 플레이북 |",
            "|---|---|---|",
            *rows,
            "",
            "## 라우팅 규칙",
            "",
            "- Read the matched playbook in full before running any script gate.",
            "- Never skip a gate returning a non-zero exit code.",
            "",
        ]
    )


def _write_workflow_assets(
    plugin_dir: Path,
    blueprint: dict[str, Any],
    wf: dict[str, Any],
    created: list[str],
    *,
    include_gate_all: bool = False,
) -> None:
    pb_path = plugin_dir / "playbooks" / f"{wf['id']}.md"
    pb_path.parent.mkdir(parents=True, exist_ok=True)
    pb_path.write_text(_render_playbook(wf, include_gate_all=include_gate_all), encoding="utf-8")
    created.append(f"playbooks/{wf['id']}.md")

    mod_map = {m["id"]: m for m in blueprint["modules"]}
    pr_map = {p["id"]: p for p in blueprint["principles"]}

    def _callers_for(ref_key: str) -> list[str]:
        hits: list[str] = []
        for w in blueprint["workflows"]:
            for st in w["steps"]:
                normed = [s[:-3] if s.endswith(".md") else s for s in st["skills"]]
                if ref_key in normed:
                    hits.append(f"`{w['id']}.{st['id']}` ({st['name']})")
        return hits

    for step in wf["steps"]:
        for sk in step["skills"]:
            norm = sk[:-3] if sk.endswith(".md") else sk
            if norm.startswith("modules/"):
                mid = norm.split("/", 1)[1]
                m = mod_map[mid]
                dest = plugin_dir / "modules" / f"{mid}.md"
                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    callers = ", ".join(_callers_for(norm)) or f"`{wf['id']}.{step['id']}`"
                    dest.write_text(
                        f"---\nname: {m['title']}\nkind: module\nwhen: {m['when']}\n---\n\n"
                        f"# {m['title']}\n\n"
                        f"Shared leaf procedure invoked by: {callers}.\n\n"
                        "## 입출력 계약\n\n"
                        "- **Inputs**: Validated state and file paths supplied by the calling playbook step.\n"
                        "- **Outputs**: Deterministic verification or artifact update ready for the step's pass condition.\n\n"
                        "## 실행 체크리스트\n\n"
                        "1. Confirm preconditions before modifying files or invoking external tools.\n"
                        "2. Emit actionable error locations (`file:line`) on failure rather than continuing silently.\n"
                        "3. Keep this leaf document self-contained (never chain links to other markdown files).\n\n"
                        "Return directly to the calling playbook step once this procedure completes.\n",
                        encoding="utf-8",
                    )
                    created.append(f"modules/{mid}.md")
            elif norm.startswith("principles/"):
                pid = norm.split("/", 1)[1]
                p = pr_map[pid]
                dest = plugin_dir / "principles" / f"{pid}.md"
                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    callers = ", ".join(_callers_for(norm)) or f"`{wf['id']}.{step['id']}`"
                    dest.write_text(
                        f"---\nname: {p['title']}\nkind: principle\nwhen: {p['when']}\n---\n\n"
                        f"# {p['title']}\n\n"
                        f"Decision criterion applied at: {callers}.\n\n"
                        "## 판단 기준\n\n"
                        f"1. **적용 조건**: {p['when']}\n"
                        "2. **통과 기준**: Prefer verifiable evidence and deterministic exit status over prose assumptions.\n"
                        "3. **실패 대응**: Halt progression immediately and route back to the declared `on_fail_goto` step.\n",
                        encoding="utf-8",
                    )
                    created.append(f"principles/{pid}.md")

        if step.get("schema_path"):
            sp = plugin_dir / step["schema_path"]
            if not sp.exists():
                sp.parent.mkdir(parents=True, exist_ok=True)
                sp.write_text(
                    json.dumps(
                        {
                            "$schema": "https://json-schema.org/draft/2020-12/schema",
                            "title": f"{wf['id']} {step['id']} Contract",
                            "type": "object",
                        },
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                created.append(step["schema_path"])

        if step["script_gate"] and step.get("script_path"):
            sc = plugin_dir / step["script_path"]
            if not sc.exists():
                sc.parent.mkdir(parents=True, exist_ok=True)
                sch_rel = step.get("schema_path")
                if sch_rel and sch_rel != "schemas/gate-report.schema.json":
                    sc.write_text(
                        GATE_SCHEMA_STUB.format(script_name=sc.name, gate_name=sc.stem, schema_rel=sch_rel),
                        encoding="utf-8",
                    )
                else:
                    sc.write_text(
                        GATE_STUB.format(script_name=sc.name, gate_name=sc.stem),
                        encoding="utf-8",
                    )
                created.append(step["script_path"])


def _write_workflow_test(
    target_repo: Path,
    plugin_name: str,
    wf: dict[str, Any],
    hook_modes: list[str],
    *,
    is_pilot: bool,
    created: list[str],
) -> None:
    tests_dir = target_repo / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    wf_scripts = [
        step["script_path"]
        for step in wf["steps"]
        if step["script_gate"] and step.get("script_path")
    ]
    schema_scripts = [
        step["script_path"]
        for step in wf["steps"]
        if step["script_gate"]
        and step.get("script_path")
        and step.get("schema_path")
        and step["schema_path"] != "schemas/gate-report.schema.json"
    ]
    test_file = tests_dir / f"test_{wf['id'].replace('-', '_')}.py"
    test_file.write_text(
        REAL_PILOT_TEST_TEMPLATE.format(
            plugin_name=plugin_name,
            wf_id=wf["id"],
            wf_scripts=wf_scripts,
            schema_scripts=schema_scripts,
            hook_modes=hook_modes,
            is_pilot=is_pilot,
        ),
        encoding="utf-8",
    )
    created.append(f"tests/{test_file.name}")


def run(
    blueprint_path: Path,
    target_repo: Path,
    *,
    pilot_id: str | None,
    add_workflow_id: str | None,
) -> tuple[list[Finding], dict[str, Any], bool]:
    bp_findings, _, bp_err = gate_blueprint.run(blueprint_path)
    if bp_err or any(f.severity == "error" for f in bp_findings):
        return bp_findings, {"scaffolded": False}, bp_err

    blueprint = json.loads(blueprint_path.read_text(encoding="utf-8"))
    plugin = blueprint["plugin"]
    workflows = {w["id"]: w for w in blueprint["workflows"]}
    created: list[str] = []

    if pilot_id:
        if pilot_id not in workflows:
            return (
                [
                    Finding(
                        code="UNKNOWN_PILOT_WORKFLOW",
                        severity="error",
                        file=str(blueprint_path),
                        line=1,
                        message=f"Workflow '{pilot_id}' does not exist in blueprint.",
                        fix=f"Choose one of {sorted(workflows)}.",
                    )
                ],
                {"scaffolded": False},
                False,
            )
        if not workflows[pilot_id]["pilot"]:
            return (
                [
                    Finding(
                        code="WORKFLOW_NOT_MARKED_PILOT",
                        severity="error",
                        file=str(blueprint_path),
                        line=1,
                        message=f"Workflow '{pilot_id}' is not marked pilot=true in blueprint.",
                        fix="Run --pilot with the workflow marked pilot=true.",
                    )
                ],
                {"scaffolded": False},
                False,
            )

        target_repo.mkdir(parents=True, exist_ok=True)
        (target_repo / "VERSION").write_text(f"{plugin['version']}\n", encoding="utf-8")
        (target_repo / "LICENSE").write_text(MIT_LICENSE.format(author=plugin["author"]), encoding="utf-8")
        (target_repo / ".gitignore").write_text(DEFAULT_GITIGNORE, encoding="utf-8")
        (target_repo / "CHANGELOG.md").write_text(f"# 변경 기록\n\n## {plugin['version']}\n\n- 초기 파일럿 구성.\n", encoding="utf-8")
        wf_table = "\n".join(
            f"| `{w['id']}` | {w['title']} | {w['trigger']} |"
            for w in blueprint["workflows"]
        )
        readme_text = (
            f"# {plugin['name']}\n\n"
            f"{plugin['summary']}\n\n"
            "## 워크플로\n\n"
            "| ID | 이름 | 호출 조건 |\n"
            "|---|---|---|\n"
            f"{wf_table}\n\n"
            "## 검증\n\n"
            "```bash\n"
            "python3 -m unittest discover -s tests -v\n"
            "```\n"
        )
        (target_repo / "README.md").write_text(readme_text, encoding="utf-8")
        created.extend(["VERSION", "LICENSE", ".gitignore", "CHANGELOG.md", "README.md"])

        own_root = plugin_root_from(__file__)
        hosts_src = own_root / "assets" / "hosts"
        hosts_dst = target_repo / "hosts"
        if hosts_dst.exists():
            shutil.rmtree(hosts_dst)
        shutil.copytree(hosts_src, hosts_dst)
        for hf in sorted(hosts_dst.glob("*.json")):
            hdata = json.loads(hf.read_text(encoding="utf-8"))
            if "install" in hdata and "marketplace_name" in hdata["install"]:
                hdata["install"]["marketplace_name"] = plugin["name"]
                hf.write_text(json.dumps(hdata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        created.append("hosts/")

        plugin_dir = target_repo / "source" / plugin["name"]
        plugin_dir.mkdir(parents=True, exist_ok=True)
        core_meta: dict[str, Any] = {
            "name": plugin["name"],
            "description": plugin["summary"],
            "author": {"name": plugin["author"]},
            "license": plugin.get("license", "MIT"),
            "keywords": plugin.get("keywords", []),
        }
        hooks_spec = blueprint.get("hooks")
        hook_modes: list[str] = []
        if isinstance(hooks_spec, dict) and hooks_spec.get("modes"):
            hook_modes = list(hooks_spec["modes"])
            core_meta["hooks"] = hook_modes
            hook_file = plugin_dir / "hooks" / "hook.py"
            hook_file.parent.mkdir(parents=True, exist_ok=True)
            hook_file.write_text(
                HOOK_RUNNER_TEMPLATE.format(
                    plugin_name=plugin["name"],
                    purpose=hooks_spec.get("purpose", "Lifecycle hook enforcement."),
                    modes_csv=", ".join(hook_modes),
                    modes_repr=repr(tuple(hook_modes)),
                ),
                encoding="utf-8",
            )
            created.append("hooks/hook.py")

        always_on_spec = blueprint.get("always_on")
        if isinstance(always_on_spec, dict):
            ao_lines = [f"# {always_on_spec['summary']}", ""]
            ao_lines.extend(f"- {rule}" for rule in always_on_spec["rules"])
            (plugin_dir / "always-on.md").write_text("\n".join(ao_lines) + "\n", encoding="utf-8")
            created.append("always-on.md")

        for ag in blueprint.get("agents", []):
            ag_path = plugin_dir / "agents" / f"{ag['id']}.md"
            ag_path.parent.mkdir(parents=True, exist_ok=True)
            disallowed = ag.get("disallowed_tools") or (["write_file", "edit_file"] if ag.get("role", "read-only") != "worker" else [])
            disallowed_line = f"disallowedTools: [{', '.join(disallowed)}]\n" if disallowed else ""
            role_note = (
                "Operate strictly read-only and report verifiable findings with exact file paths and line numbers."
                if ag.get("role", "read-only") != "worker"
                else "Execute only the assigned bounded task and verify all checks before reporting back."
            )
            ag_path.write_text(
                f"---\nname: {ag['id']}\ndescription: {ag['description']}\nmodel: inherit\n{disallowed_line}---\n\n"
                f"# {ag['id']}\n\n{role_note}\n",
                encoding="utf-8",
            )
            created.append(f"agents/{ag['id']}.md")

        for usk in blueprint.get("user_only_skills", []):
            usk_path = plugin_dir / "skills" / usk["id"] / "SKILL.md"
            usk_path.parent.mkdir(parents=True, exist_ok=True)
            usk_path.write_text(
                f"---\nname: {usk['id']}\ndescription: {usk['description']}\nuser-only: true\n---\n\n"
                f"# {usk['id']}\n\n{usk['instructions']}\n",
                encoding="utf-8",
            )
            created.append(f"skills/{usk['id']}/SKILL.md")

        (plugin_dir / "plugin.json").write_text(json.dumps(core_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        lib_dst = plugin_dir / "scripts" / "lib"
        lib_dst.mkdir(parents=True, exist_ok=True)
        for lib_file in ("__init__.py", "report.py", "schema_check.py"):
            shutil.copyfile(own_root / "scripts" / "lib" / lib_file, lib_dst / lib_file)
        (plugin_dir / "schemas").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(
            own_root / "schemas" / "gate-report.schema.json",
            plugin_dir / "schemas" / "gate-report.schema.json",
        )
        created.extend(["source/plugin.json", "scripts/lib/", "schemas/gate-report.schema.json"])

        wf = workflows[pilot_id]
        _write_workflow_assets(plugin_dir, blueprint, wf, created, include_gate_all=True)

        gate_all_path = plugin_dir / "scripts" / "gate_all.py"
        gate_all_path.parent.mkdir(parents=True, exist_ok=True)
        gate_all_path.write_text(GATE_ALL_TEMPLATE.format(plugin_name=plugin["name"]), encoding="utf-8")
        created.append("scripts/gate_all.py")

        router_path = plugin_dir / "skills" / plugin["name"] / "SKILL.md"
        router_path.parent.mkdir(parents=True, exist_ok=True)
        router_path.write_text(_render_router(plugin, [wf]), encoding="utf-8")
        created.append(f"skills/{plugin['name']}/SKILL.md")

        _write_workflow_test(target_repo, plugin["name"], wf, hook_modes, is_pilot=True, created=created)
        return [], {"mode": "pilot", "plugin": plugin["name"], "workflow": pilot_id, "created": created}, False

    assert add_workflow_id is not None
    if add_workflow_id not in workflows:
        return (
            [
                Finding(
                    code="UNKNOWN_WORKFLOW",
                    severity="error",
                    file=str(blueprint_path),
                    line=1,
                    message=f"Workflow '{add_workflow_id}' does not exist in blueprint.",
                    fix=f"Choose one of {sorted(workflows)}.",
                )
            ],
            {"scaffolded": False},
            False,
        )

    plugin_dir = target_repo / "source" / plugin["name"]
    if not (plugin_dir / "plugin.json").is_file():
        return (
            [
                Finding(
                    code="PILOT_NOT_INITIALIZED",
                    severity="error",
                    file=str(target_repo),
                    line=0,
                    message="Target repository has not been initialized with --pilot yet.",
                    fix="Run scaffold_plugin.py --pilot <pilot-id> first.",
                )
            ],
            {"scaffolded": False},
            False,
        )

    wf = workflows[add_workflow_id]
    _write_workflow_assets(plugin_dir, blueprint, wf, created)
    _write_workflow_test(target_repo, plugin["name"], wf, [], is_pilot=False, created=created)

    existing_ids = {p.stem for p in (plugin_dir / "playbooks").glob("*.md")}
    active = [w for w in blueprint["workflows"] if w["id"] in existing_ids]
    router_path = plugin_dir / "skills" / plugin["name"] / "SKILL.md"
    router_path.write_text(_render_router(plugin, active), encoding="utf-8")

    return [], {"mode": "add-workflow", "plugin": plugin["name"], "workflow": add_workflow_id, "created": created}, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blueprint", type=Path, required=True, help="Validated blueprint JSON")
    parser.add_argument("--target", type=Path, required=True, help="Target plugin repository root")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--pilot", type=str, help="Initialize repository with the pilot workflow id")
    group.add_argument("--add-workflow", type=str, help="Add one additional workflow id after pilot passes")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(args.blueprint, args.target, pilot_id=args.pilot, add_workflow_id=args.add_workflow)
    report = build_report("scaffold_plugin", args.target, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
