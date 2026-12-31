"""Standardized gate reporting and repository discovery helpers."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .schema_check import load_schema, validate_data


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    file: str
    line: int
    message: str
    fix: str


def plugin_root_from(script_file: str | Path) -> Path:
    """Resolve the plugin root containing scripts/, schemas/, playbooks/."""
    return Path(script_file).resolve().parent.parent


def find_plugin_sources(repo: Path) -> list[Path]:
    """Return sorted plugin source directories under <repo>/source/*/plugin.json."""
    source_root = repo / "source"
    if not source_root.is_dir():
        return []
    return sorted(p.parent for p in source_root.glob("*/plugin.json"))


def rel_path(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def build_report(
    gate: str,
    target: Path,
    findings: list[Finding],
    metrics: dict[str, Any],
    started_at: float,
    *,
    error_mode: bool = False,
) -> dict[str, Any]:
    has_error = any(f.severity == "error" for f in findings)
    if error_mode:
        status = "error"
        exit_code = 2
    elif has_error:
        status = "fail"
        exit_code = 1
    else:
        status = "pass"
        exit_code = 0
    return {
        "gate": gate,
        "status": status,
        "exit_code": exit_code,
        "target": str(target.resolve()),
        "duration_ms": round((time.perf_counter() - started_at) * 1000.0, 2),
        "metrics": metrics,
        "findings": [asdict(f) for f in findings],
    }


def emit_report(report: dict[str, Any], *, as_json: bool, schema_path: Path | None = None) -> int:
    if schema_path is not None and schema_path.is_file():
        violations = validate_data(report, load_schema(schema_path))
        if violations:
            msg = "; ".join(f"{v.path}: {v.message}" for v in violations)
            print(f"internal error: gate report failed schema check: {msg}", file=sys.stderr)
            return 2

    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"[{report['gate']}] {report['status'].upper()} "
            f"(exit={report['exit_code']}, {report['duration_ms']}ms, findings={len(report['findings'])})"
        )
        for item in report["findings"]:
            loc = f"{item['file']}:{item['line']}" if item["line"] > 0 else item["file"]
            print(f"  - {item['severity'].upper()} {item['code']} {loc}: {item['message']}")
            print(f"    fix: {item['fix']}")
    return int(report["exit_code"])
