#!/usr/bin/env python3
"""Gate: check tracked files, secrets, .gitignore coverage, and deployable path visibility.

Exit codes:
  0: clean
  1: publish or ignore findings
  2: usage or git error
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("gate_publish.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.report import Finding, build_report, emit_report, plugin_root_from

SECRET_GLOBS = (".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*")
SECRET_SAMPLES = frozenset({".env.example", ".env.sample", ".env.template"})
PRIVATE_FILES = frozenset({"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "GEMINI.md", ".cursorrules", ".windsurfrules"})
PRIVATE_DIRS = frozenset({"local_docs", "Docs", "tests", "test", ".claude", ".codex", ".cursor", ".grok", ".gemini", ".opencode", ".antigravity"})

SECRET_PROBES = (".env", ".env.local", "server.pem", "server.key", "id_rsa", "id_ed25519")
PRIVATE_PROBES = (
    "local_docs/note.md",
    "Docs/internal.md",
    "tests/test_sample.py",
    "CLAUDE.md",
    "CLAUDE.local.md",
    "AGENTS.md",
    "GEMINI.md",
    ".claude/settings.json",
    ".codex/config.toml",
    ".cursor/rules",
    ".grok/settings.json",
    ".gemini/settings.json",
    ".opencode/config.json",
)
DEPLOY_MUST_TRACK_PROBES = (
    "VERSION",
    "LICENSE",
    "README.md",
    "CHANGELOG.md",
    ".claude-plugin/marketplace.json",
    ".agents/plugins/marketplace.json",
    "hosts/sample.json",
    "source/sample/plugin.json",
    "dist/sample/plugin/LICENSE",
)


def _git(repo: Path, *args: str, ok: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if proc.returncode not in ok:
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc


def _classify(path_str: str) -> str | None:
    parts = PurePosixPath(path_str).parts
    if not parts:
        return None
    name = parts[-1]
    if any(fnmatch.fnmatchcase(name, g) for g in SECRET_GLOBS) and name not in SECRET_SAMPLES and not name.endswith(".pub"):
        return "secret"
    if name in PRIVATE_FILES:
        return "ai-instructions"
    if any(p in PRIVATE_DIRS for p in parts[:-1]):
        return "private-dir"
    return None


def _ignored_set(repo: Path, probes: tuple[str, ...]) -> set[str]:
    proc = _git(repo, "check-ignore", "--no-index", "--", *probes, ok=(0, 1))
    return {line.strip() for line in proc.stdout.splitlines() if line.strip()}


def run(repo: Path, *, public: bool = True) -> tuple[list[Finding], dict[str, Any], bool]:
    if not repo.is_dir():
        return (
            [
                Finding(
                    code="REPO_NOT_FOUND",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=f"Target repository does not exist: {repo}",
                    fix="Pass a valid git repository path via --repo.",
                )
            ],
            {},
            True,
        )

    try:
        top = Path(_git(repo, "rev-parse", "--show-toplevel").stdout.strip())
    except RuntimeError as exc:
        return (
            [
                Finding(
                    code="NOT_A_GIT_REPO",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=str(exc),
                    fix="Initialize a git repository before running gate_publish.py.",
                )
            ],
            {},
            True,
        )

    findings: list[Finding] = []
    tracked = [p for p in _git(top, "ls-files", "-z").stdout.split("\0") if p]
    for path_str in tracked:
        kind = _classify(path_str)
        if kind == "secret":
            findings.append(
                Finding(
                    code="SECRET_TRACKED",
                    severity="error",
                    file=path_str,
                    line=0,
                    message="Secret or key file is tracked in git.",
                    fix=f"Remove '{path_str}' from git index (`git rm --cached`) and rotate if exposed.",
                )
            )
        elif kind and public:
            findings.append(
                Finding(
                    code="PRIVATE_TRACKED",
                    severity="error",
                    file=path_str,
                    line=0,
                    message=f"Non-publishable file ({kind}) is tracked in git.",
                    fix=f"Untrack '{path_str}' and ensure .gitignore blocks it.",
                )
            )

    if not (top / ".gitignore").is_file():
        findings.append(
            Finding(
                code="GITIGNORE_MISSING",
                severity="error",
                file=".gitignore",
                line=0,
                message="Repository root .gitignore is missing.",
                fix="Create a root .gitignore covering secrets, local_docs/, tests/, and AI tool folders.",
            )
        )
        return findings, {"tracked_files": len(tracked)}, False

    probes = (SECRET_PROBES + PRIVATE_PROBES) if public else SECRET_PROBES
    # Single git check-ignore invocation for both ignore-required and deploy-required probes
    all_ignored = _ignored_set(top, probes + DEPLOY_MUST_TRACK_PROBES)
    for probe in probes:
        if probe not in all_ignored:
            findings.append(
                Finding(
                    code="GITIGNORE_GAP",
                    severity="error",
                    file=".gitignore",
                    line=0,
                    message=f"Sensitive or local path '{probe}' is not ignored by .gitignore.",
                    fix=f"Add a rule to .gitignore blocking '{probe}'.",
                )
            )

    for probe in DEPLOY_MUST_TRACK_PROBES:
        if probe in all_ignored:
            findings.append(
                Finding(
                    code="DEPLOY_PATH_IGNORED",
                    severity="error",
                    file=".gitignore",
                    line=0,
                    message=f"Deployable path '{probe}' is currently ignored by .gitignore.",
                    fix=f"Allow '{probe}' in .gitignore (e.g., via `!/{probe.split('/')[0]}/`).",
                )
            )

    metrics = {
        "mode": "public" if public else "private",
        "tracked_files": len(tracked),
        "ignore_probes": len(probes),
        "deploy_probes": len(DEPLOY_MUST_TRACK_PROBES),
    }
    return findings, metrics, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target git repository root")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--public", action="store_true", help="Check with strict public publish policy (default)")
    group.add_argument("--private", action="store_true", help="Check secrets and deploy paths only")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(args.repo, public=not args.private)
    report = build_report("gate_publish", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
