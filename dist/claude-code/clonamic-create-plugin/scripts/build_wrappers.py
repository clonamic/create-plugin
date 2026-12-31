#!/usr/bin/env python3
"""Deterministic multi-host wrapper builder (source/ + hosts/*.json -> dist/<host>/<plugin>/).

Exit codes:
  0: built cleanly or --check found zero drift
  1: schema failure, missing prerequisite, or --check drift detected
  2: usage or runtime error
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("build_wrappers.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.report import Finding, build_report, emit_report, find_plugin_sources, plugin_root_from, rel_path
from lib.schema_check import load_schema, validate_data

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
SKIP_PATTERNS = shutil.ignore_patterns("plugin.json", "__pycache__", "*.pyc", "*.pyo", ".DS_Store")
USER_ONLY_LINE = "user-only: true\n"


def _dump_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _is_skipped_path(rel_parts: tuple[str, ...]) -> bool:
    if len(rel_parts) == 1 and rel_parts[0] == "plugin.json":
        return True
    for part in rel_parts:
        if part in {"__pycache__", ".DS_Store"} or part.endswith((".pyc", ".pyo")):
            return True
    return False


def _build_hooks_payload(host: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any] | None:
    declared_modes = meta.get("hooks", [])
    hooks_cfg = host.get("hooks")
    if not declared_modes or not isinstance(hooks_cfg, dict):
        return None
    events_map = hooks_cfg.get("events", {})
    grouped: dict[str, list[dict[str, Any]]] = {}
    wrap_mode = hooks_cfg.get("wrap", "always")

    for mode in declared_modes:
        spec = events_map.get(mode)
        if not spec:
            continue
        event_name = spec["event"]
        handler = {"type": "command", "command": hooks_cfg["command"].replace("{mode}", mode)}
        matcher = spec.get("matcher")
        if wrap_mode == "matcher-only" and not matcher:
            entry: dict[str, Any] = handler
        else:
            entry = {"hooks": [handler]}
            if matcher:
                entry["matcher"] = matcher
        grouped.setdefault(event_name, []).append(entry)

    if not grouped:
        return None
    root_key = hooks_cfg.get("root", "hooks").replace("{plugin}", meta["name"])
    return {root_key: grouped}


def _expected_hashes_in_memory(
    repo: Path,
    hosts: list[dict[str, Any]],
    sources: list[Path],
    version: str,
    findings: list[Finding],
) -> tuple[dict[str, str], dict[str, str], int]:
    """Compute exact expected SHA-256 maps for dist/ and marketplaces without disk copies."""
    expected_dist: dict[str, str] = {}
    expected_mkt: dict[str, str] = {}
    built_bundles = 0

    legal_bytes: dict[str, bytes] = {}
    for legal in ("LICENSE", "NOTICE"):
        lp = repo / legal
        if lp.is_file():
            legal_bytes[legal] = lp.read_bytes()

    plugins_meta: list[dict[str, Any]] = []
    source_files: list[dict[str, bytes]] = []
    for src in sources:
        plugins_meta.append(json.loads((src / "plugin.json").read_text(encoding="utf-8")))
        file_map: dict[str, bytes] = {}
        for f in sorted(src.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(src)
            if _is_skipped_path(rel.parts):
                continue
            file_map[rel.as_posix()] = f.read_bytes()
        source_files.append(file_map)

    extra_cache: dict[str, bytes] = {}
    for host in hosts:
        host_id = host["host"]
        user_only_cfg = host["skill"]["user-only"]
        fm_lines = "".join(
            f"{k}: {json.dumps(v)}\n" for k, v in user_only_cfg.get("frontmatter", {}).items()
        )
        sidecar_cfg = user_only_cfg.get("file")
        supports_agents = host.get("supports_agents", True)
        always_on_dest = host.get("always_on", {}).get("path") if isinstance(host.get("always_on"), dict) else None

        for base_meta, file_map in zip(plugins_meta, source_files, strict=True):
            meta = dict(base_meta)
            meta["version"] = version
            prefix = f"{host_id}/{meta['name']}"

            for rel_posix, raw_bytes in file_map.items():
                if not supports_agents and rel_posix.startswith("agents/"):
                    continue
                if rel_posix == "always-on.md" and always_on_dest:
                    expected_dist[f"{prefix}/{always_on_dest}"] = _sha256_bytes(raw_bytes)
                    continue
                out_bytes = raw_bytes
                if rel_posix.startswith("skills/") and rel_posix.endswith("/SKILL.md"):
                    text = raw_bytes.decode("utf-8")
                    if USER_ONLY_LINE in text:
                        out_bytes = text.replace(USER_ONLY_LINE, fm_lines, 1).encode("utf-8")
                        if sidecar_cfg:
                            skill_parent = rel_posix.rsplit("/", 1)[0]
                            expected_dist[f"{prefix}/{skill_parent}/{sidecar_cfg['path']}"] = _sha256_bytes(
                                sidecar_cfg["text"].encode("utf-8")
                            )
                expected_dist[f"{prefix}/{rel_posix}"] = _sha256_bytes(out_bytes)

            for legal, lbytes in legal_bytes.items():
                expected_dist[f"{prefix}/{legal}"] = _sha256_bytes(lbytes)

            manifest_data = {k: meta[k] for k in host["manifest"]["fields"] if k in meta}
            expected_dist[f"{prefix}/{host['manifest']['path']}"] = _sha256_bytes(
                _dump_json(manifest_data).encode("utf-8")
            )

            hooks_payload = _build_hooks_payload(host, meta)
            if hooks_payload is not None:
                expected_dist[f"{prefix}/{host['hooks']['config']}"] = _sha256_bytes(
                    _dump_json(hooks_payload).encode("utf-8")
                )

            for dest_rel, src_rel in host.get("extra", {}).items():
                if src_rel not in extra_cache:
                    extra_src = repo / "hosts" / src_rel
                    if not extra_src.is_file():
                        findings.append(
                            Finding(
                                code="EXTRA_ASSET_MISSING",
                                severity="error",
                                file=f"hosts/{src_rel}",
                                line=0,
                                message=f"Declared extra file 'hosts/{src_rel}' for host '{host_id}' does not exist.",
                                fix=f"Create hosts/{src_rel} or remove the entry from hosts/{host_id}.json.",
                            )
                        )
                        continue
                    extra_cache[src_rel] = extra_src.read_bytes()
                expected_dist[f"{prefix}/{dest_rel}"] = _sha256_bytes(extra_cache[src_rel])

            built_bundles += 1

        if "marketplace" in host:
            rel_mkt = host["marketplace"]["path"]
            payload = _build_marketplace_payload(host, plugins_meta, version)
            expected_mkt[rel_mkt] = _sha256_bytes(_dump_json(payload).encode("utf-8"))

    return expected_dist, expected_mkt, built_bundles


def _tree_hashes(root: Path) -> dict[str, str]:
    if not root.exists():
        return {}
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = _sha256(p)
    return out


def _load_hosts(repo: Path, schema_path: Path, findings: list[Finding]) -> list[dict[str, Any]]:
    hosts_dir = repo / "hosts"
    if not hosts_dir.is_dir():
        findings.append(
            Finding(
                code="HOSTS_DIR_MISSING",
                severity="error",
                file="hosts",
                line=0,
                message="hosts/ directory is missing.",
                fix="Create hosts/<host>.json declarations for target hosts.",
            )
        )
        return []

    schema = load_schema(schema_path)
    loaded: list[dict[str, Any]] = []
    for path in sorted(hosts_dir.glob("*.json")):
        rel = rel_path(path, repo)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            findings.append(
                Finding(
                    code="INVALID_HOST_JSON",
                    severity="error",
                    file=rel,
                    line=exc.lineno,
                    message=f"Invalid JSON in host declaration: {exc.msg}",
                    fix=f"Fix JSON syntax in {rel}.",
                )
            )
            continue
        violations = validate_data(data, schema)
        for v in violations:
            findings.append(
                Finding(
                    code="HOST_SCHEMA_VIOLATION",
                    severity="error",
                    file=rel,
                    line=1,
                    message=f"{v.path}: {v.message}",
                    fix=f"Update {rel} to satisfy schemas/host-manifest.schema.json.",
                )
            )
        if not violations:
            loaded.append(data)
    if not loaded and not findings:
        findings.append(
            Finding(
                code="NO_HOST_FILES",
                severity="error",
                file="hosts",
                line=0,
                message="No hosts/*.json declarations found.",
                fix="Add at least one host declaration JSON under hosts/.",
            )
        )
    return loaded


def _build_marketplace_payload(
    host: dict[str, Any],
    plugins_meta: list[dict[str, Any]],
    version: str,
) -> dict[str, Any]:
    mkt = host["marketplace"]
    fmt = mkt["format"]
    mkt_name = host.get("install", {}).get("marketplace_name") or plugins_meta[0]["name"]
    owner_name = (
        plugins_meta[0].get("author", {}).get("name")
        if isinstance(plugins_meta[0].get("author"), dict)
        else "Clonamic"
    ) or "Clonamic"

    if fmt == "claude":
        return {
            "name": mkt_name,
            "owner": {"name": owner_name},
            "description": plugins_meta[0].get("description", ""),
            "plugins": [
                {
                    "name": meta["name"],
                    "source": f"./dist/{host['host']}/{meta['name']}",
                    "version": version,
                }
                for meta in plugins_meta
            ],
        }

    display_name = " ".join(part.capitalize() for part in mkt_name.split("-"))
    return {
        "name": mkt_name,
        "interface": {"displayName": display_name},
        "plugins": [
            {
                "name": meta["name"],
                "source": {"source": "local", "path": f"./dist/{host['host']}/{meta['name']}"},
                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            }
            for meta in plugins_meta
        ],
    }


def _build_into(
    repo: Path,
    hosts: list[dict[str, Any]],
    sources: list[Path],
    version: str,
    dist_root: Path,
    mkt_root: Path,
    findings: list[Finding],
) -> tuple[int, list[str]]:
    built_bundles = 0
    mkt_paths: list[str] = []
    plugins_meta: list[dict[str, Any]] = []

    for src in sources:
        meta = json.loads((src / "plugin.json").read_text(encoding="utf-8"))
        plugins_meta.append(meta)

    for host in hosts:
        host_id = host["host"]
        for src, base_meta in zip(sources, plugins_meta, strict=True):
            meta = dict(base_meta)
            meta["version"] = version
            out_dir = dist_root / host_id / meta["name"]
            if out_dir.exists():
                shutil.rmtree(out_dir)
            out_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, out_dir, ignore=SKIP_PATTERNS, copy_function=shutil.copyfile)

            if not host.get("supports_agents", True) and (out_dir / "agents").is_dir():
                shutil.rmtree(out_dir / "agents")

            always_on_cfg = host.get("always_on")
            if isinstance(always_on_cfg, dict) and (out_dir / "always-on.md").is_file():
                dest_rule = out_dir / always_on_cfg["path"]
                dest_rule.parent.mkdir(parents=True, exist_ok=True)
                (out_dir / "always-on.md").replace(dest_rule)

            for legal in ("LICENSE", "NOTICE"):
                src_legal = repo / legal
                if src_legal.is_file():
                    shutil.copyfile(src_legal, out_dir / legal)

            manifest_data = {
                key: meta[key]
                for key in host["manifest"]["fields"]
                if key in meta
            }
            manifest_path = out_dir / host["manifest"]["path"]
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(_dump_json(manifest_data), encoding="utf-8")

            hooks_payload = _build_hooks_payload(host, meta)
            if hooks_payload is not None:
                hooks_path = out_dir / host["hooks"]["config"]
                hooks_path.parent.mkdir(parents=True, exist_ok=True)
                hooks_path.write_text(_dump_json(hooks_payload), encoding="utf-8")

            for dest_rel, src_rel in host.get("extra", {}).items():
                extra_src = repo / "hosts" / src_rel
                if not extra_src.is_file():
                    findings.append(
                        Finding(
                            code="EXTRA_ASSET_MISSING",
                            severity="error",
                            file=f"hosts/{src_rel}",
                            line=0,
                            message=f"Declared extra file 'hosts/{src_rel}' for host '{host_id}' does not exist.",
                            fix=f"Create hosts/{src_rel} or remove the entry from hosts/{host_id}.json.",
                        )
                    )
                    continue
                extra_dest = out_dir / dest_rel
                extra_dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(extra_src, extra_dest)

            user_only_cfg = host["skill"]["user-only"]
            fm_lines = "".join(
                f"{k}: {json.dumps(v)}\n" for k, v in user_only_cfg.get("frontmatter", {}).items()
            )
            for skill_md in sorted(out_dir.glob("skills/*/SKILL.md")):
                text = skill_md.read_text(encoding="utf-8")
                if USER_ONLY_LINE not in text:
                    continue
                skill_md.write_text(text.replace(USER_ONLY_LINE, fm_lines, 1), encoding="utf-8")
                if "file" in user_only_cfg:
                    sidecar = skill_md.parent / user_only_cfg["file"]["path"]
                    sidecar.parent.mkdir(parents=True, exist_ok=True)
                    sidecar.write_text(user_only_cfg["file"]["text"], encoding="utf-8")

            built_bundles += 1

        if "marketplace" in host:
            rel_mkt = host["marketplace"]["path"]
            payload = _build_marketplace_payload(host, plugins_meta, version)
            mkt_file = mkt_root / rel_mkt
            mkt_file.parent.mkdir(parents=True, exist_ok=True)
            mkt_file.write_text(_dump_json(payload), encoding="utf-8")
            mkt_paths.append(rel_mkt)

    return built_bundles, mkt_paths


def run(repo: Path, *, out: Path | None, check: bool) -> tuple[list[Finding], dict[str, Any], bool]:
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
                message="VERSION file is missing at repository root.",
                fix="Create VERSION containing a semantic version such as 0.1.0.",
            )
        )
        return findings, {}, False

    version = version_file.read_text(encoding="utf-8").strip()
    if not SEMVER_RE.match(version):
        findings.append(
            Finding(
                code="INVALID_VERSION",
                severity="error",
                file="VERSION",
                line=1,
                message=f"VERSION '{version}' is not valid MAJOR.MINOR.PATCH.",
                fix="Set VERSION to three dot-separated integers (e.g., 0.1.0).",
            )
        )
        return findings, {}, False

    sources = find_plugin_sources(repo)
    if not sources:
        findings.append(
            Finding(
                code="NO_PLUGIN_SOURCE",
                severity="error",
                file="source",
                line=0,
                message="No source/<plugin>/plugin.json found.",
                fix="Create source/<plugin>/plugin.json.",
            )
        )
        return findings, {}, False

    schema_path = plugin_root_from(__file__) / "schemas" / "host-manifest.schema.json"
    hosts = _load_hosts(repo, schema_path, findings)
    if findings:
        return findings, {"version": version, "hosts": len(hosts), "plugins": len(sources)}, False

    if check:
        expected, expected_mkt, built = _expected_hashes_in_memory(repo, hosts, sources, version, findings)
        if findings:
            return findings, {"version": version, "bundles": built}, False

        target_dist = out.resolve() if out else repo / "dist"
        actual = _tree_hashes(target_dist)

        for rel_f in sorted(set(expected) | set(actual)):
            if rel_f not in actual:
                findings.append(
                    Finding(
                        code="BUILD_DRIFT",
                        severity="error",
                        file=f"dist/{rel_f}",
                        line=0,
                        message="Expected built file is missing from dist/.",
                        fix="Run build_wrappers.py to regenerate dist/.",
                    )
                )
            elif rel_f not in expected:
                findings.append(
                    Finding(
                        code="BUILD_DRIFT",
                        severity="error",
                        file=f"dist/{rel_f}",
                        line=0,
                        message="Unexpected stale file present in dist/.",
                        fix="Run build_wrappers.py to clean and regenerate dist/.",
                    )
                )
            elif expected[rel_f] != actual[rel_f]:
                findings.append(
                    Finding(
                        code="BUILD_DRIFT",
                        severity="error",
                        file=f"dist/{rel_f}",
                        line=0,
                        message="Built file in dist/ differs from fresh source/ + hosts/ output.",
                        fix="Run build_wrappers.py without hand-editing dist/.",
                    )
                )

        for rel_mkt, exp_hash in expected_mkt.items():
            act_file = repo / rel_mkt
            if not act_file.is_file() or _sha256(act_file) != exp_hash:
                findings.append(
                    Finding(
                        code="MARKETPLACE_DRIFT",
                        severity="error",
                        file=rel_mkt,
                        line=0,
                        message=f"Marketplace file '{rel_mkt}' is missing or out of sync with VERSION/hosts.",
                        fix="Run build_wrappers.py to regenerate marketplace manifests.",
                    )
                )

        return (
            findings,
            {
                "mode": "check",
                "version": version,
                "hosts": len(hosts),
                "plugins": len(sources),
                "bundles": built,
                "files_compared": len(expected),
            },
            False,
        )

    dist_root = out.resolve() if out else repo / "dist"
    mkt_root = dist_root.parent if out else repo
    # Clean stale host directories inside dist_root so removed hosts do not linger.
    if dist_root.exists():
        valid_host_ids = {h["host"] for h in hosts}
        for child in list(dist_root.iterdir()):
            if child.is_dir() and child.name not in valid_host_ids:
                shutil.rmtree(child)

    built, mkt_paths = _build_into(repo, hosts, sources, version, dist_root, mkt_root, findings)
    return (
        findings,
        {
            "mode": "build",
            "version": version,
            "hosts": len(hosts),
            "plugins": len(sources),
            "bundles": built,
            "marketplaces": mkt_paths,
        },
        False,
    )


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target plugin repository root")
    parser.add_argument("--out", type=Path, default=None, help="Override dist/ output directory")
    parser.add_argument("--check", action="store_true", help="Verify dist/ matches a fresh build without modifying files")
    parser.add_argument("--json", action="store_true", help="Emit JSON conforming to gate-report.schema.json")
    args = parser.parse_args(argv)

    findings, metrics, err = run(args.repo, out=args.out, check=args.check)
    report = build_report("build_wrappers", args.repo, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
