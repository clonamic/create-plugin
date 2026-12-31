#!/usr/bin/env python3
"""Patch-only release helper: check version/changelog/dist parity, bump patch, and extract clean release notes.

Modes:
  --check      --repo <repo>
  --bump-patch --repo <repo> --note "..." [--note "..."] [--date YYYY-MM-DD]
  --notes      --repo <repo> [--version X.Y.Z]

Exit codes:
  0: pass
  1: release parity or attribution findings
  2: usage or repository error
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("release_helper.py requires Python 3.12+.")

sys.dont_write_bytecode = True

import build_wrappers
from lib.report import Finding, build_report, emit_report, plugin_root_from

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
CHANGELOG_HEADING_RE = re.compile(r"^##\s+(\d+\.\d+\.\d+)(?:\s+\([^)]+\))?\s*$", re.M)
AI_TRACE_RE = re.compile(
    r"(?:co-authored-by:.*(?:claude|anthropic|openai|codex|cursor|copilot|gemini|antigravity|grok|opencode|bot|ai)"
    r"|signed-off-by:.*(?:bot|claude|codex|gemini|copilot)"
    r"|generated\s+(?:with|by)\s+(?:claude|ai|chatgpt|codex|gemini|copilot|antigravity|grok)"
    r"|generated\s+with|assisted\s+by|🤖)",
    re.I,
)
BOT_IDENT_RE = re.compile(r"(?:anthropic|noreply@openai|claude|copilot|gemini|\[bot\]|codex)", re.I)


def _read_version(repo: Path) -> tuple[str | None, tuple[int, int, int] | None]:
    vf = repo / "VERSION"
    if not vf.is_file():
        return None, None
    raw = vf.read_text(encoding="utf-8").strip()
    m = SEMVER_RE.match(raw)
    if not m:
        return raw, None
    return raw, (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _extract_notes(changelog_text: str, version: str) -> str | None:
    lines = changelog_text.replace("\r\n", "\n").splitlines()
    start = None
    end = len(lines)
    for idx, line in enumerate(lines):
        m = CHANGELOG_HEADING_RE.match(line)
        if not m:
            continue
        if start is None and m.group(1) == version:
            start = idx + 1
        elif start is not None:
            end = idx
            break
    if start is None:
        return None
    body = "\n".join(lines[start:end]).strip()
    return body + "\n" if body else ""


def _check_git_identity(repo: Path, findings: list[Finding]) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "var", "GIT_AUTHOR_IDENT"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    ident = proc.stdout.strip()
    if BOT_IDENT_RE.search(ident):
        findings.append(
            Finding(
                code="AI_GIT_IDENTITY",
                severity="error",
                file=".git/config",
                line=0,
                message=f"Git author identity appears to be an AI/bot account: {ident}",
                fix="Configure the user's own git user.name and user.email before committing.",
            )
        )
    return ident


def run_check(repo: Path) -> tuple[list[Finding], dict[str, Any], bool]:
    if not repo.is_dir():
        return (
            [
                Finding(
                    code="REPO_NOT_FOUND",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=f"Target repository not found: {repo}",
                    fix="Pass a valid repository path via --repo.",
                )
            ],
            {},
            True,
        )

    findings: list[Finding] = []
    ver, parsed = _read_version(repo)
    if ver is None or parsed is None:
        findings.append(
            Finding(
                code="INVALID_VERSION",
                severity="error",
                file="VERSION",
                line=1,
                message=f"VERSION missing or not MAJOR.MINOR.PATCH (got {ver!r}).",
                fix="Set VERSION to valid MAJOR.MINOR.PATCH (e.g., 0.1.0).",
            )
        )
        return findings, {}, False

    cl_path = repo / "CHANGELOG.md"
    top_cl_ver = None
    if not cl_path.is_file():
        findings.append(
            Finding(
                code="CHANGELOG_MISSING",
                severity="error",
                file="CHANGELOG.md",
                line=0,
                message="CHANGELOG.md is missing.",
                fix="Create CHANGELOG.md with a top heading `## <VERSION> (YYYY-MM-DD)`.",
            )
        )
    else:
        cl_text = cl_path.read_text(encoding="utf-8")
        all_headings = CHANGELOG_HEADING_RE.findall(cl_text)
        top_cl_ver = all_headings[0] if all_headings else None
        if len(all_headings) != len(set(all_headings)):
            seen_h: set[str] = set()
            dups = sorted({h for h in all_headings if h in seen_h or seen_h.add(h)})
            findings.append(
                Finding(
                    code="DUPLICATE_CHANGELOG_VERSION",
                    severity="error",
                    file="CHANGELOG.md",
                    line=1,
                    message=f"Duplicate version heading(s) in CHANGELOG.md: {dups}",
                    fix="Merge or remove duplicate version headings in CHANGELOG.md.",
                )
            )
        if top_cl_ver != ver:
            findings.append(
                Finding(
                    code="CHANGELOG_VERSION_MISMATCH",
                    severity="error",
                    file="CHANGELOG.md",
                    line=1,
                    message=f"Top CHANGELOG.md version {top_cl_ver!r} does not match VERSION '{ver}'.",
                    fix=f"Add `## {ver} (YYYY-MM-DD)` at the top of CHANGELOG.md.",
                )
            )
        notes = _extract_notes(cl_text, ver) or ""
        if AI_TRACE_RE.search(notes):
            findings.append(
                Finding(
                    code="AI_TRACE_IN_NOTES",
                    severity="error",
                    file="CHANGELOG.md",
                    line=1,
                    message="Release notes contain forbidden AI attribution phrasing.",
                    fix="Remove AI/bot attribution lines from CHANGELOG.md.",
                )
            )

    b_findings, _, _ = build_wrappers.run(repo, out=None, check=True)
    findings.extend(b_findings)
    ident = _check_git_identity(repo, findings)

    return (
        findings,
        {
            "version": ver,
            "tag": f"v{ver}",
            "changelog_top_version": top_cl_ver,
            "git_identity": ident,
        },
        False,
    )


def run_bump_patch(repo: Path, notes: list[str], date_str: str) -> tuple[list[Finding], dict[str, Any], bool]:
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

    ver, parsed = _read_version(repo)
    if ver is None or parsed is None:
        return (
            [
                Finding(
                    code="INVALID_VERSION",
                    severity="error",
                    file="VERSION",
                    line=1,
                    message=f"Cannot bump patch: invalid VERSION {ver!r}.",
                    fix="Set VERSION to MAJOR.MINOR.PATCH first.",
                )
            ],
            {},
            False,
        )

    cleaned_notes = [line.strip() for line in notes if line.strip()]
    if not cleaned_notes:
        return (
            [
                Finding(
                    code="EMPTY_RELEASE_NOTE",
                    severity="error",
                    file="CHANGELOG.md",
                    line=0,
                    message="At least one non-empty --note bullet is required for --bump-patch.",
                    fix="Pass a descriptive technical summary via --note.",
                )
            ],
            {},
            False,
        )

    for n in cleaned_notes:
        if AI_TRACE_RE.search(n):
            return (
                [
                    Finding(
                        code="AI_TRACE_IN_NOTES",
                        severity="error",
                        file="CHANGELOG.md",
                        line=0,
                        message="Provided --note contains forbidden AI attribution text.",
                        fix="Write plain technical release notes without AI/bot attribution.",
                    )
                ],
                {},
                False,
            )

    major, minor, patch = parsed
    new_ver = f"{major}.{minor}.{patch + 1}"
    (repo / "VERSION").write_text(f"{new_ver}\n", encoding="utf-8")

    bullets = "\n".join(f"- {line}" for line in cleaned_notes)
    section = f"## {new_ver} ({date_str})\n\n{bullets}\n"
    cl_path = repo / "CHANGELOG.md"
    if cl_path.is_file():
        existing = cl_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if existing.startswith("# "):
            head, _, rest = existing.partition("\n")
            updated = f"{head}\n\n{section}\n{rest.lstrip()}"
        else:
            updated = f"# 변경 기록\n\n{section}\n{existing.lstrip()}"
    else:
        updated = f"# 변경 기록\n\n{section}"
    cl_path.write_text(updated, encoding="utf-8")

    b_findings, b_metrics, b_err = build_wrappers.run(repo, out=None, check=False)
    return (
        b_findings,
        {
            "old_version": ver,
            "new_version": new_ver,
            "tag": f"v{new_ver}",
            "bundles_rebuilt": b_metrics.get("bundles", 0),
        },
        b_err,
    )


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--bump-patch", action="store_true")
    mode.add_argument("--notes", action="store_true")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--note", action="append", default=[], help="Changelog bullet (repeatable, for --bump-patch)")
    parser.add_argument("--date", type=str, default=dt.date.today().isoformat())
    parser.add_argument("--version", type=str, default=None, help="Version to extract notes for (default: VERSION)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.notes:
        ver, _ = _read_version(args.repo)
        target_ver = args.version or ver
        cl_path = args.repo / "CHANGELOG.md"
        if not target_ver or not cl_path.is_file():
            print("error: VERSION or CHANGELOG.md missing", file=sys.stderr)
            return 2
        extracted = _extract_notes(cl_path.read_text(encoding="utf-8"), target_ver)
        if extracted is None or not extracted.strip():
            print(f"error: no changelog section found for {target_ver}", file=sys.stderr)
            return 1
        if AI_TRACE_RE.search(extracted):
            print("error: AI trace detected in release notes", file=sys.stderr)
            return 1
        sys.stdout.write(extracted)
        return 0

    if args.check:
        findings, metrics, err = run_check(args.repo)
    else:
        if not args.note:
            parser.error("--bump-patch requires at least one --note")
        findings, metrics, err = run_bump_patch(args.repo, args.note, args.date)

    report = build_report("release_helper", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
