#!/usr/bin/env python3
"""Gate: validate built dist/<host>/<plugin>/ bundles, marketplaces, and installed host CLI validators.

Exit codes:
  0: pass
  1: validation findings
  2: usage or repository error
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("gate_dist_validate.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from, rel_path


def _run_cmd(cmd: list[str], cwd: Path) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False, timeout=30)
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode, combined


def run(repo: Path, *, dist_override: Path | None = None, skip_cli: bool = False) -> tuple[list[Finding], dict[str, Any], bool]:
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

    findings: list[Finding] = []
    version_file = repo / "VERSION"
    if not version_file.is_file():
        findings.append(
            Finding(
                code="VERSION_MISSING",
                severity="error",
                file="VERSION",
                line=0,
                message="VERSION file is missing.",
                fix="Create VERSION at repository root.",
            )
        )
        return findings, {}, False
    version = version_file.read_text(encoding="utf-8").strip()

    sources = find_plugin_sources(repo)
    hosts_dir = repo / "hosts"
    if not sources or not hosts_dir.is_dir():
        findings.append(
            Finding(
                code="MISSING_CORE_INPUTS",
                severity="error",
                file="source",
                line=0,
                message="Both source/<plugin>/plugin.json and hosts/*.json are required.",
                fix="Ensure source/ and hosts/ exist and run build_wrappers.py.",
            )
        )
        return findings, {}, False

    hosts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(hosts_dir.glob("*.json"))]
    dist_root = dist_override.resolve() if dist_override else repo / "dist"
    ran_validators: list[str] = []
    skipped_validators: list[str] = []
    cli_jobs: list[tuple[str, list[str], str, str, str, str]] = []
    bundles_checked = 0

    for host in hosts:
        host_id = host["host"]
        for src in sources:
            plugin_name = src.name
            bundle = dist_root / host_id / plugin_name
            bundles_checked += 1
            if not bundle.is_dir():
                findings.append(
                    Finding(
                        code="DIST_BUNDLE_MISSING",
                        severity="error",
                        file=rel_path(bundle, repo),
                        line=0,
                        message=f"Built bundle missing for host '{host_id}' and plugin '{plugin_name}'.",
                        fix="Run build_wrappers.py to generate dist/.",
                    )
                )
                continue

            manifest_file = bundle / host["manifest"]["path"]
            if not manifest_file.is_file():
                findings.append(
                    Finding(
                        code="DIST_MANIFEST_MISSING",
                        severity="error",
                        file=rel_path(manifest_file, repo),
                        line=0,
                        message=f"Manifest missing at {host['manifest']['path']}.",
                        fix="Regenerate dist/ with build_wrappers.py.",
                    )
                )
            else:
                try:
                    mdata = json.loads(manifest_file.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    findings.append(
                        Finding(
                            code="DIST_MANIFEST_INVALID_JSON",
                            severity="error",
                            file=rel_path(manifest_file, repo),
                            line=exc.lineno,
                            message=f"Invalid manifest JSON: {exc.msg}",
                            fix="Regenerate dist/ with build_wrappers.py.",
                        )
                    )
                else:
                    if mdata.get("name") != plugin_name:
                        findings.append(
                            Finding(
                                code="DIST_NAME_MISMATCH",
                                severity="error",
                                file=rel_path(manifest_file, repo),
                                line=1,
                                message=f"Manifest name {mdata.get('name')!r} != {plugin_name!r}.",
                                fix="Regenerate dist/ with build_wrappers.py.",
                            )
                        )
                    if mdata.get("version") != version:
                        findings.append(
                            Finding(
                                code="VERSION_MISMATCH",
                                severity="error",
                                file=rel_path(manifest_file, repo),
                                line=1,
                                message=f"Manifest version {mdata.get('version')!r} != VERSION '{version}'.",
                                fix="Run build_wrappers.py so all manifests match VERSION.",
                            )
                        )

            if host_id == "codex" and (bundle / "plugin.json").exists():
                findings.append(
                    Finding(
                        code="CODEX_ROOT_MANIFEST_CONFLICT",
                        severity="error",
                        file=rel_path(bundle / "plugin.json", repo),
                        line=0,
                        message="Codex bundle must not contain root plugin.json (conflicts with hook loader).",
                        fix="Keep manifest only at .codex-plugin/plugin.json.",
                    )
                )

            if not host.get("supports_agents", True) and (bundle / "agents").exists():
                findings.append(
                    Finding(
                        code="UNSUPPORTED_AGENTS_PRESENT",
                        severity="error",
                        file=rel_path(bundle / "agents", repo),
                        line=0,
                        message=f"Host '{host_id}' does not support plugin agents/, but agents/ is present in dist/.",
                        fix="Rebuild dist/ with build_wrappers.py so unsupported agents/ are omitted.",
                    )
                )

            src_meta = json.loads((src / "plugin.json").read_text(encoding="utf-8"))
            if src_meta.get("hooks") and isinstance(host.get("hooks"), dict):
                events = host["hooks"].get("events", {})
                if any(m in events for m in src_meta["hooks"]):
                    hfile = bundle / host["hooks"]["config"]
                    if not hfile.is_file():
                        findings.append(
                            Finding(
                                code="DIST_HOOKS_MISSING",
                                severity="error",
                                file=rel_path(hfile, repo),
                                line=0,
                                message=f"Declared hooks config '{host['hooks']['config']}' is missing in bundle.",
                                fix="Run build_wrappers.py to generate host-specific hook configuration.",
                            )
                        )
                    else:
                        try:
                            hdata = json.loads(hfile.read_text(encoding="utf-8"))
                        except json.JSONDecodeError as exc:
                            findings.append(
                                Finding(
                                    code="DIST_HOOKS_INVALID_JSON",
                                    severity="error",
                                    file=rel_path(hfile, repo),
                                    line=exc.lineno,
                                    message=f"Malformed hooks JSON: {exc.msg}",
                                    fix="Regenerate dist/ with build_wrappers.py.",
                                )
                            )
                        else:
                            root_key = host["hooks"].get("root", "hooks").replace("{plugin}", plugin_name)
                            if (
                                not isinstance(hdata, dict)
                                or root_key not in hdata
                                or not isinstance(hdata[root_key], dict)
                                or not hdata[root_key]
                            ):
                                findings.append(
                                    Finding(
                                        code="DIST_HOOKS_MALFORMED",
                                        severity="error",
                                        file=rel_path(hfile, repo),
                                        line=1,
                                        message=f"Hooks config must contain a non-empty '{root_key}' event map.",
                                        fix="Regenerate dist/ with build_wrappers.py.",
                                    )
                                )

            always_on_cfg = host.get("always_on")
            if isinstance(always_on_cfg, dict) and (src / "always-on.md").is_file():
                rfile = bundle / always_on_cfg["path"]
                if not rfile.is_file():
                    findings.append(
                        Finding(
                            code="DIST_ALWAYS_ON_MISSING",
                            severity="error",
                            file=rel_path(rfile, repo),
                            line=0,
                            message=f"Expected host rule file '{always_on_cfg['path']}' is missing.",
                            fix="Run build_wrappers.py to map always-on.md to host rules.",
                        )
                    )
                elif "max_bytes" in always_on_cfg:
                    size = rfile.stat().st_size
                    if size > always_on_cfg["max_bytes"]:
                        findings.append(
                            Finding(
                                code="HOST_RULE_SIZE_EXCEEDED",
                                severity="error",
                                file=rel_path(rfile, repo),
                                line=0,
                                message=f"Rule file size {size}B exceeds host limit {always_on_cfg['max_bytes']}B.",
                                fix="Keep always-on.md concise under the host rule byte cap.",
                            )
                        )

            if (repo / "LICENSE").is_file() and not (bundle / "LICENSE").is_file():
                findings.append(
                    Finding(
                        code="DIST_LICENSE_MISSING",
                        severity="error",
                        file=rel_path(bundle / "LICENSE", repo),
                        line=0,
                        message="Bundle is missing LICENSE copy.",
                        fix="Run build_wrappers.py to copy root LICENSE into every bundle.",
                    )
                )

            # Verify user-only skills were converted properly for this host
            sidecar_cfg = host.get("skill", {}).get("user-only", {}).get("file")
            for src_skill in sorted((src / "skills").glob("*/SKILL.md")) if (src / "skills").is_dir() else []:
                dist_skill = bundle / "skills" / src_skill.parent.name / "SKILL.md"
                if not dist_skill.is_file():
                    continue
                dist_skill_text = dist_skill.read_text(encoding="utf-8")
                if "user-only: true\n" in dist_skill_text:
                    findings.append(
                        Finding(
                            code="USER_ONLY_UNCONVERTED",
                            severity="error",
                            file=rel_path(dist_skill, repo),
                            line=1,
                            message="Unconverted 'user-only: true' marker remains in built skill frontmatter.",
                            fix="Run build_wrappers.py to translate user-only markers into host-native settings.",
                        )
                    )
                if "user-only: true\n" in src_skill.read_text(encoding="utf-8") and isinstance(sidecar_cfg, dict):
                    sidecar = dist_skill.parent / sidecar_cfg["path"]
                    if not sidecar.is_file():
                        findings.append(
                            Finding(
                                code="USER_ONLY_SIDECAR_MISSING",
                                severity="error",
                                file=rel_path(sidecar, repo),
                                line=0,
                                message=f"Host '{host_id}' requires user-only sidecar '{sidecar_cfg['path']}'.",
                                fix="Run build_wrappers.py to generate host user-only sidecar files.",
                            )
                        )

            assets_hosts = src / "assets" / "hosts"
            if assets_hosts.is_dir() and host_id == hosts[0]["host"]:
                expected_rels: set[Path] = set()
                for root_hf in sorted(hosts_dir.rglob("*")):
                    if not root_hf.is_file() or root_hf.name == ".DS_Store":
                        continue
                    rel_h = root_hf.relative_to(hosts_dir)
                    expected_rels.add(rel_h)
                    asset_hf = assets_hosts / rel_h
                    if not asset_hf.is_file() or asset_hf.read_bytes() != root_hf.read_bytes():
                        findings.append(
                            Finding(
                                code="ASSETS_HOST_DRIFT",
                                severity="error",
                                file=rel_path(asset_hf, repo),
                                line=0,
                                message=f"Scaffold host template 'assets/hosts/{rel_h.as_posix()}' drifted from root hosts/.",
                                fix=f"Sync hosts/{rel_h.as_posix()} into {rel_path(asset_hf, repo)} and rebuild.",
                            )
                        )
                for asset_hf in sorted(assets_hosts.rglob("*")):
                    if not asset_hf.is_file() or asset_hf.name == ".DS_Store":
                        continue
                    rel_a = asset_hf.relative_to(assets_hosts)
                    if rel_a not in expected_rels:
                        findings.append(
                            Finding(
                                code="ASSETS_HOST_DRIFT",
                                severity="error",
                                file=rel_path(asset_hf, repo),
                                line=0,
                                message=f"Stale host template 'assets/hosts/{rel_a.as_posix()}' does not exist in root hosts/.",
                                fix=f"Remove stale file {rel_path(asset_hf, repo)} and rebuild.",
                            )
                        )

            for dest_rel in host.get("extra", {}):
                extra_file = bundle / dest_rel
                if not extra_file.is_file():
                    findings.append(
                        Finding(
                            code="DIST_EXTRA_MISSING",
                            severity="error",
                            file=rel_path(extra_file, repo),
                            line=0,
                            message=f"Expected extra host file '{dest_rel}' is missing in bundle.",
                            fix="Run build_wrappers.py to copy extra host assets.",
                        )
                    )
                elif extra_file.suffix in (".js", ".mjs") and not skip_cli:
                    if shutil.which("node"):
                        cli_jobs.append(
                            (
                                f"node --check ({host_id}:{dest_rel})",
                                ["node", "--check", str(extra_file)],
                                "JS_SYNTAX_ERROR",
                                rel_path(extra_file, repo),
                                "node --check failed",
                                f"Fix JavaScript syntax in hosts/{host['extra'][dest_rel]} and rebuild.",
                            )
                        )
                    else:
                        skipped_validators.append(f"node --check ({host_id}:{dest_rel})")

            validate_cmd = host.get("validate")
            if validate_cmd and not skip_cli:
                exe = validate_cmd[0]
                if shutil.which(exe):
                    cli_jobs.append(
                        (
                            f"{' '.join(validate_cmd)} ({plugin_name})",
                            [*validate_cmd, str(bundle)],
                            "HOST_CLI_VALIDATE_FAILED",
                            rel_path(bundle, repo),
                            f"Validator '{' '.join(validate_cmd)}'",
                            f"Resolve the host validator errors for {host_id} and rebuild.",
                        )
                    )
                else:
                    skipped_validators.append(f"{' '.join(validate_cmd)} (CLI not installed)")

        if "marketplace" in host and dist_override is None:
            mkt_rel = host["marketplace"]["path"]
            mkt_file = repo / mkt_rel
            if not mkt_file.is_file():
                findings.append(
                    Finding(
                        code="MARKETPLACE_MISSING",
                        severity="error",
                        file=mkt_rel,
                        line=0,
                        message=f"Declared marketplace file '{mkt_rel}' is missing.",
                        fix="Run build_wrappers.py to generate marketplace files.",
                    )
                )
            else:
                try:
                    mkt_data = json.loads(mkt_file.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    findings.append(
                        Finding(
                            code="MARKETPLACE_INVALID_JSON",
                            severity="error",
                            file=mkt_rel,
                            line=exc.lineno,
                            message=f"Invalid JSON in marketplace file: {exc.msg}",
                            fix="Regenerate marketplace manifests with build_wrappers.py.",
                        )
                    )
                else:
                    for entry in mkt_data.get("plugins", []):
                        src_val = entry.get("source")
                        src_rel = src_val.get("path") if isinstance(src_val, dict) else src_val
                        if not isinstance(src_rel, str) or not (repo / src_rel).is_dir():
                            findings.append(
                                Finding(
                                    code="MARKETPLACE_BROKEN_SOURCE",
                                    severity="error",
                                    file=mkt_rel,
                                    line=1,
                                    message=f"Marketplace source '{src_rel}' does not point to a built directory.",
                                    fix="Run build_wrappers.py to synchronize marketplace paths with dist/.",
                                )
                            )
                        if "version" in entry and entry["version"] != version:
                            findings.append(
                                Finding(
                                    code="MARKETPLACE_VERSION_MISMATCH",
                                    severity="error",
                                    file=mkt_rel,
                                    line=1,
                                    message=f"Marketplace entry version {entry['version']!r} != VERSION '{version}'.",
                                    fix="Run build_wrappers.py to synchronize marketplace versions.",
                                )
                            )

    if cli_jobs:
        workers = min(8, len(cli_jobs))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_run_cmd, job[1], repo) for job in cli_jobs]
            for job, fut in zip(cli_jobs, futures):
                label, _, err_code, file_rel, prefix_msg, fix_msg = job
                rc, out = fut.result()
                ran_validators.append(label)
                if rc != 0:
                    line_no = 1 if err_code == "JS_SYNTAX_ERROR" else 0
                    msg = f"{prefix_msg}: {out[:240]}" if err_code == "JS_SYNTAX_ERROR" else f"{prefix_msg} exited {rc}: {out[:300]}"
                    findings.append(
                        Finding(
                            code=err_code,
                            severity="error",
                            file=file_rel,
                            line=line_no,
                            message=msg,
                            fix=fix_msg,
                        )
                    )

    metrics = {
        "version": version,
        "hosts": len(hosts),
        "bundles_checked": bundles_checked,
        "ran_validators": ran_validators,
        "skipped_validators": skipped_validators,
    }
    return findings, metrics, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository root")
    parser.add_argument("--dist", type=Path, default=None, help="Optional dist directory override")
    parser.add_argument("--skip-cli", action="store_true", help="Skip external host CLI validators")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(args.repo, dist_override=args.dist, skip_cli=args.skip_cli)
    report = build_report("gate_dist_validate", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
