#!/usr/bin/env python3
"""Multi-host official installer, updater, uninstaller, and status checker.

Defaults to --dry-run for mutating actions; pass --apply to execute.

Exit codes:
  0: pass
  1: missing dist/, host failure, or invalid host selection
  2: usage or repository error
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("host_install.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from


def _semver_key(ver: str) -> tuple[int, ...]:
    parts: list[int] = []
    for seg in ver.split("."):
        try:
            parts.append(int(seg))
        except ValueError:
            parts.append(-1)
    return tuple(parts)


def _opencode_plugins_dir(host_cfg: dict[str, Any]) -> Path:
    env_dir = os.environ.get("OPENCODE_CONFIG_DIR")
    if env_dir:
        return Path(env_dir).expanduser() / "plugins"
    raw = host_cfg.get("install", {}).get("target_dir", "~/.config/opencode/plugins")
    return Path(raw).expanduser()


def _detect_installed_version(host_cfg: dict[str, Any], plugin_name: str) -> str | None:
    host_id = host_cfg["host"]
    method = host_cfg["install"]["method"]
    manifest_rel = host_cfg["manifest"]["path"]

    if method == "opencode-dir":
        mf = _opencode_plugins_dir(host_cfg) / plugin_name / manifest_rel
        if mf.is_file():
            try:
                return json.loads(mf.read_text(encoding="utf-8")).get("version")
            except json.JSONDecodeError:
                return "corrupt"
        return None

    if method == "agy-folder":
        mf = Path.home() / ".gemini" / "config" / "plugins" / plugin_name / manifest_rel
        if mf.is_file():
            try:
                return json.loads(mf.read_text(encoding="utf-8")).get("version")
            except json.JSONDecodeError:
                return "corrupt"
        return None

    if host_id == "claude-code":
        cfg_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()
        mkt = host_cfg["install"].get("marketplace_name", plugin_name)
        cache_dir = cfg_dir / "plugins" / "cache" / mkt / plugin_name
        if cache_dir.is_dir():
            versions = sorted((p.name for p in cache_dir.iterdir() if p.is_dir()), key=_semver_key)
            return versions[-1] if versions else None
        return None

    if host_id == "codex":
        codex_home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
        mkt = host_cfg["install"].get("marketplace_name", plugin_name)
        cache_dir = codex_home / "plugins" / "cache" / mkt / plugin_name
        if cache_dir.is_dir():
            versions = sorted((p.name for p in cache_dir.iterdir() if p.is_dir()), key=_semver_key)
            return versions[-1] if versions else None
        return None

    if method == "grok-folder":
        grok_home = Path(os.environ.get("GROK_HOME", "~/.grok")).expanduser()
        inst_root = grok_home / "installed-plugins"
        if not inst_root.is_dir():
            return None
        found_versions: list[str] = []
        # Grok Build installs into hashed dirs like `<plugin>-<8hex>/` as well as `<plugin>/`.
        for cand_dir in sorted(inst_root.iterdir()):
            if not cand_dir.is_dir():
                continue
            mf = cand_dir / manifest_rel
            if not mf.is_file():
                continue
            try:
                mdata = json.loads(mf.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                if cand_dir.name == plugin_name or cand_dir.name.startswith(f"{plugin_name}-"):
                    found_versions.append("corrupt")
                continue
            if mdata.get("name") == plugin_name and isinstance(mdata.get("version"), str):
                found_versions.append(mdata["version"])
        if not found_versions:
            return None
        valid_vers = [v for v in found_versions if v != "corrupt"]
        return sorted(valid_vers, key=_semver_key)[-1] if valid_vers else "corrupt"

    return None


def _plan_for_host(
    repo: Path,
    host_cfg: dict[str, Any],
    plugin_name: str,
    action: str,
    *,
    is_first_plugin: bool = True,
    is_last_plugin: bool = True,
) -> dict[str, Any]:
    host_id = host_cfg["host"]
    method = host_cfg["install"]["method"]
    cli = host_cfg["detect"]["command"]
    bundle = repo / "dist" / host_id / plugin_name
    mkt = host_cfg["install"].get("marketplace_name", plugin_name)

    commands: list[list[str]] = []
    rollback: list[list[str]] = []
    notes: list[str] = []

    if method == "marketplace" and host_id == "claude-code":
        if action == "install":
            commands = (
                [["claude", "plugin", "marketplace", "add", str(repo)]] if is_first_plugin else []
            ) + [["claude", "plugin", "install", f"{plugin_name}@{mkt}"]]
            rollback = [["claude", "plugin", "uninstall", f"{plugin_name}@{mkt}"]] + (
                [["claude", "plugin", "marketplace", "remove", mkt]] if is_last_plugin else []
            )
        elif action == "update":
            commands = (
                [["claude", "plugin", "marketplace", "update", mkt]] if is_first_plugin else []
            ) + [["claude", "plugin", "update", f"{plugin_name}@{mkt}"]]
            rollback = [["claude", "plugin", "uninstall", f"{plugin_name}@{mkt}"]]
        elif action == "uninstall":
            commands = [["claude", "plugin", "uninstall", f"{plugin_name}@{mkt}"]] + (
                [["claude", "plugin", "marketplace", "remove", mkt]] if is_last_plugin else []
            )
            rollback = (
                [["claude", "plugin", "marketplace", "add", str(repo)]] if is_first_plugin else []
            ) + [["claude", "plugin", "install", f"{plugin_name}@{mkt}"]]

    elif method == "marketplace" and host_id == "codex":
        if action == "install":
            commands = (
                [["codex", "plugin", "marketplace", "add", str(repo)]] if is_first_plugin else []
            ) + [["codex", "plugin", "add", f"{plugin_name}@{mkt}"]]
            rollback = [["codex", "plugin", "remove", f"{plugin_name}@{mkt}"]] + (
                [["codex", "plugin", "marketplace", "remove", mkt]] if is_last_plugin else []
            )
        elif action == "update":
            commands = [
                ["codex", "plugin", "remove", f"{plugin_name}@{mkt}"],
                ["codex", "plugin", "add", f"{plugin_name}@{mkt}"],
            ]
            rollback = [["codex", "plugin", "remove", f"{plugin_name}@{mkt}"]]
        elif action == "uninstall":
            commands = [["codex", "plugin", "remove", f"{plugin_name}@{mkt}"]] + (
                [["codex", "plugin", "marketplace", "remove", mkt]] if is_last_plugin else []
            )
            rollback = (
                [["codex", "plugin", "marketplace", "add", str(repo)]] if is_first_plugin else []
            ) + [["codex", "plugin", "add", f"{plugin_name}@{mkt}"]]

    elif method == "agy-folder":
        if action in ("install", "update"):
            commands = [["agy", "plugin", "install", str(bundle)]]
            rollback = [["agy", "plugin", "uninstall", plugin_name]]
        elif action == "uninstall":
            commands = [["agy", "plugin", "uninstall", plugin_name]]
            rollback = [["agy", "plugin", "install", str(bundle)]]

    elif method == "opencode-dir":
        dest = _opencode_plugins_dir(host_cfg) / plugin_name
        if action in ("install", "update"):
            commands = [["copy-dir", str(bundle), str(dest)]]
            rollback = [["remove-dir", str(dest)]]
        elif action == "uninstall":
            commands = [["remove-dir", str(dest)]]
            rollback = [["copy-dir", str(bundle), str(dest)]]

    elif method == "grok-folder":
        if action == "install":
            commands = [
                ["grok", "plugin", "install", str(bundle), "--trust"],
                ["grok", "plugin", "enable", plugin_name],
            ]
            rollback = [["grok", "plugin", "uninstall", "--confirm", plugin_name]]
            notes.append("Grok Build uninstall may leave an entry in ~/.grok/config.toml [plugins].enabled.")
        elif action == "update":
            commands = [
                ["grok", "plugin", "uninstall", "--confirm", plugin_name],
                ["grok", "plugin", "install", str(bundle), "--trust"],
                ["grok", "plugin", "enable", plugin_name],
            ]
            rollback = [["grok", "plugin", "uninstall", "--confirm", plugin_name]]
            notes.append("Grok Build local updates require uninstall before reinstall to refresh the installed bundle.")
        elif action == "uninstall":
            commands = [["grok", "plugin", "uninstall", "--confirm", plugin_name]]
            rollback = [
                ["grok", "plugin", "install", str(bundle), "--trust"],
                ["grok", "plugin", "enable", plugin_name],
            ]
            notes.append("Remove any lingering name from ~/.grok/config.toml [plugins].enabled if present.")

    return {
        "host": host_id,
        "display_name": host_cfg["display_name"],
        "cli": cli,
        "cli_available": shutil.which(cli) is not None,
        "bundle": str(bundle),
        "bundle_exists": bundle.is_dir(),
        "installed_version": _detect_installed_version(host_cfg, plugin_name),
        "action": action,
        "commands": commands,
        "rollback_commands": rollback,
        "notes": notes,
    }


def _execute_plan(plan: dict[str, Any], findings: list[Finding]) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for cmd in plan["commands"]:
        op = cmd[0]
        if op == "copy-dir":
            src, dst = Path(cmd[1]), Path(cmd[2])
            if not src.is_dir():
                findings.append(
                    Finding(
                        code="BUNDLE_MISSING",
                        severity="error",
                        file=str(src),
                        line=0,
                        message=f"Cannot install missing bundle: {src}",
                        fix="Run build_wrappers.py before host_install.py.",
                    )
                )
                return {"host": plan["host"], "applied": False, "steps": results}
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
            results.append({"cmd": cmd, "exit_code": 0, "output": f"copied to {dst}"})
            continue

        if op == "remove-dir":
            dst = Path(cmd[1])
            if dst.exists():
                shutil.rmtree(dst)
            results.append({"cmd": cmd, "exit_code": 0, "output": f"removed {dst}"})
            continue

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        results.append({"cmd": cmd, "exit_code": proc.returncode, "output": combined[:400]})
        # Marketplace add may exit non-zero if already added; treat only final install/remove failure as fatal
        is_already_added = (
            len(cmd) >= 4
            and cmd[1:4] == ["plugin", "marketplace", "add"]
            and "already" in combined.lower()
        )
        is_uninstall_missing = (
            len(cmd) >= 3
            and cmd[0] == "grok"
            and cmd[1:3] == ["plugin", "uninstall"]
            and ("not found" in combined.lower() or "not installed" in combined.lower())
        )
        if proc.returncode != 0 and not is_already_added and not is_uninstall_missing:
            findings.append(
                Finding(
                    code="HOST_INSTALL_FAILED",
                    severity="error",
                    file=plan["host"],
                    line=0,
                    message=f"Command `{' '.join(cmd)}` exited {proc.returncode}: {combined[:240]}",
                    fix=f"Inspect host CLI output or run rollback: {plan['rollback_commands']}",
                )
            )
            return {"host": plan["host"], "applied": False, "steps": results}

    return {"host": plan["host"], "applied": True, "steps": results}


def run(
    repo: Path,
    *,
    action: str,
    selected_hosts: list[str],
    apply: bool,
) -> tuple[list[Finding], dict[str, Any], bool]:
    repo = repo.resolve()
    if not repo.is_dir():
        return (
            [
                Finding(
                    code="REPO_NOT_FOUND",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message=f"Repository does not exist: {repo}",
                    fix="Pass a valid repository path via --repo.",
                )
            ],
            {},
            True,
        )

    sources = find_plugin_sources(repo)
    hosts_dir = repo / "hosts"
    version_file = repo / "VERSION"
    if not sources or not hosts_dir.is_dir() or not version_file.is_file():
        return (
            [
                Finding(
                    code="MISSING_REPO_ARTIFACTS",
                    severity="error",
                    file=str(repo),
                    line=0,
                    message="VERSION, source/<plugin>/plugin.json, and hosts/*.json are required.",
                    fix="Ensure repository structure is intact and run build_wrappers.py.",
                )
            ],
            {},
            False,
        )

    version = version_file.read_text(encoding="utf-8").strip()
    all_hosts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(hosts_dir.glob("*.json"))]
    host_by_id = {h["host"]: h for h in all_hosts}

    findings: list[Finding] = []
    if selected_hosts:
        unknown = [h for h in selected_hosts if h not in host_by_id]
        if unknown:
            return (
                [
                    Finding(
                        code="UNKNOWN_HOST",
                        severity="error",
                        file="hosts",
                        line=0,
                        message=f"Unknown host(s): {unknown}. Available: {sorted(host_by_id)}",
                        fix=f"Pass --host using one of {sorted(host_by_id)}.",
                    )
                ],
                {},
                False,
            )
        targets = [host_by_id[h] for h in selected_hosts]
    else:
        targets = all_hosts

    plans: list[dict[str, Any]] = []
    applied_results: list[dict[str, Any]] = []

    for idx, src in enumerate(sources):
        plugin_name = src.name
        is_first = idx == 0
        is_last = idx == len(sources) - 1
        for host_cfg in targets:
            plan = _plan_for_host(
                repo,
                host_cfg,
                plugin_name,
                action,
                is_first_plugin=is_first,
                is_last_plugin=is_last,
            )
            plan["plugin"] = plugin_name
            plans.append(plan)
            if action in ("install", "update") and not plan["bundle_exists"]:
                findings.append(
                    Finding(
                        code="DIST_BUNDLE_MISSING",
                        severity="error",
                        file=f"dist/{host_cfg['host']}/{plugin_name}",
                        line=0,
                        message=f"Built bundle missing for host '{host_cfg['host']}'.",
                        fix="Run build_wrappers.py before installing.",
                    )
                )

    if action == "status" or not apply or findings:
        return (
            findings,
            {
                "action": action,
                "mode": "status" if action == "status" else "dry-run",
                "version": version,
                "plans": plans,
            },
            False,
        )

    for plan in plans:
        if plan["host"] != "opencode" and not plan["cli_available"]:
            findings.append(
                Finding(
                    code="HOST_CLI_NOT_FOUND",
                    severity="error",
                    file=plan["host"],
                    line=0,
                    message=f"Host CLI '{plan['cli']}' is not installed on PATH.",
                    fix=f"Install '{plan['cli']}' or exclude --host {plan['host']}.",
                )
            )
            continue
        applied_results.append(_execute_plan(plan, findings))

    return (
        findings,
        {
            "action": action,
            "mode": "apply",
            "version": version,
            "plans": plans,
            "results": applied_results,
        },
        False,
    )


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository root")
    parser.add_argument(
        "--action",
        choices=("status", "install", "update", "uninstall"),
        default="status",
    )
    parser.add_argument("--host", action="append", default=[], help="Limit to specific host id(s)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Plan only without changing host files (default)")
    mode.add_argument("--apply", action="store_true", help="Execute planned installation/update/uninstall")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(
        args.repo,
        action=args.action,
        selected_hosts=args.host,
        apply=args.apply,
    )
    report = build_report("host_install", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
