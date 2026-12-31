#!/usr/bin/env python3
"""Benchmark Python gates, scaffold zero-dependency Rust gates, build bundled native crates, and verify golden output parity.

Modes:
  --measure      --cmd "..." [--runs 10] [--threshold-ms 150] [--fail-if-below]
  --scaffold     --name <gate> --out <dir>
  --verify       --python-cmd "..." --rust-cmd "..." [--runs 10]
  --build-native --repo <repo> [--out <dir>] [--runs 5]

Exit codes:
  0: pass
  1: parity mismatch, threshold gate failure, or build check failure
  2: usage or execution error
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

if sys.version_info < (3, 12):
    sys.exit("bench_rustify.py requires Python 3.12+.")

sys.dont_write_bytecode = True

from lib.report import Finding, build_report, emit_report, plugin_root_from
from lib.schema_check import load_schema, validate_data

VOLATILE_KEYS = frozenset({"duration_ms"})

CARGO_TOML = """[package]
name = "{crate_name}"
version = "0.1.0"
edition = "2021"

[profile.release]
opt-level = 3
lto = true
codegen-units = 1
strip = true
"""

RUST_MAIN_RS = r'''use std::env;
use std::path::Path;
use std::process;
use std::time::Instant;

fn escape_json(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 8);
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

fn main() {
    let started = Instant::now();
    let args: Vec<String> = env::args().skip(1).collect();
    let mut target = String::from(".");
    let mut as_json = false;

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--repo" if i + 1 < args.len() => {
                target = args[i + 1].clone();
                i += 2;
            }
            "--json" => {
                as_json = true;
                i += 1;
            }
            _ => {
                i += 1;
            }
        }
    }

    let resolved = Path::new(&target)
        .canonicalize()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_else(|_| target.clone());
    let exists = Path::new(&target).is_dir();
    let elapsed_ms = (started.elapsed().as_secs_f64() * 100000.0).round() / 100.0;

    let (status, exit_code, findings) = if exists {
        ("pass", 0, String::from("[]"))
    } else {
        (
            "error",
            2,
            format!(
                "[{{\"code\":\"REPO_NOT_FOUND\",\"severity\":\"error\",\"file\":\"{}\",\"line\":0,\"message\":\"Target repository does not exist: {}\",\"fix\":\"Pass a valid directory via --repo.\"}}]",
                escape_json(&target),
                escape_json(&target)
            ),
        )
    };

    if as_json {
        println!(
            "{{\"gate\":\"{gate_name}\",\"status\":\"{}\",\"exit_code\":{},\"target\":\"{}\",\"duration_ms\":{:.2},\"metrics\":{{\"engine\":\"rust\"}},\"findings\":{}}}",
            status,
            exit_code,
            escape_json(&resolved),
            elapsed_ms,
            findings
        );
    } else {
        println!("[{gate_name}] {} (exit={}, {:.2}ms)", status.to_uppercase(), exit_code, elapsed_ms);
    }
    process::exit(exit_code);
}
'''

DISPATCHER_PY = '''#!/usr/bin/env python3
"""Zero-import fast-path dual dispatcher for {gate_name}: execs native Rust binary if present, else Python."""

from __future__ import annotations

import os
import sys

sys.dont_write_bytecode = True


def _platform_tag() -> str:
    sys_name = "windows" if sys.platform == "win32" else ("darwin" if sys.platform == "darwin" else "linux")
    raw_mach = os.uname().machine.lower() if hasattr(os, "uname") else os.environ.get("PROCESSOR_ARCHITECTURE", "").lower()
    if raw_mach in ("x86_64", "amd64"):
        mach = "x86_64"
    elif raw_mach in ("arm64", "aarch64"):
        mach = "arm64"
    else:
        mach = raw_mach
    return f"{{sys_name}}-{{mach}}"


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    ext = ".exe" if sys.platform == "win32" else ""
    native = os.path.join(os.path.dirname(here), "bin", _platform_tag(), "{crate_name}" + ext)
    if os.path.isfile(native) and os.access(native, os.X_OK):
        cmd = [native, *sys.argv[1:]]
        if sys.platform != "win32":
            os.execv(native, cmd)
        import subprocess
        return subprocess.run(cmd, check=False).returncode
    fallback = os.path.join(here, "{gate_name}.py")
    cmd = [sys.executable, fallback, *sys.argv[1:]]
    if sys.platform != "win32":
        os.execv(sys.executable, cmd)
    import subprocess
    return subprocess.run(cmd, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
'''


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _time_command(cmd_str: str, runs: int, *, env: dict[str, str] | None = None) -> tuple[list[float], int, str, str]:
    argv = shlex.split(cmd_str)
    # 1 warmup run to stabilize filesystem/OS cache
    warm = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=60, env=env)
    samples: list[float] = []
    last_rc = warm.returncode
    last_out = warm.stdout
    last_err = warm.stderr
    for _ in range(runs):
        t0 = time.perf_counter()
        proc = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=60, env=env)
        samples.append((time.perf_counter() - t0) * 1000.0)
        last_rc = proc.returncode
        last_out = proc.stdout
        last_err = proc.stderr
    return samples, last_rc, last_out, last_err


def _strip_volatile(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_volatile(v) for k, v in obj.items() if k not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [_strip_volatile(v) for v in obj]
    return obj


def _normalize_output(raw: str) -> Any:
    text = raw.strip()
    if text.startswith("{") or text.startswith("["):
        try:
            data = json.loads(text)
            if isinstance(data, dict) and isinstance(data.get("metrics"), dict):
                data = dict(data)
                data["metrics"] = {k: v for k, v in data["metrics"].items() if k != "engine"}
            return _strip_volatile(data)
        except json.JSONDecodeError:
            pass
    return text


def run_measure(cmd_str: str, runs: int, threshold_ms: float, fail_if_below: bool) -> tuple[list[Finding], dict[str, Any], bool]:
    try:
        samples, rc, _, stderr = _time_command(cmd_str, runs)
    except (OSError, subprocess.SubprocessError) as exc:
        return (
            [
                Finding(
                    code="BENCH_EXEC_ERROR",
                    severity="error",
                    file=cmd_str,
                    line=0,
                    message=f"Failed to execute command: {exc}",
                    fix="Verify the command string passed to --cmd.",
                )
            ],
            {},
            True,
        )

    p50 = _percentile(samples, 50)
    p95 = _percentile(samples, 95)
    exceeds = p95 > threshold_ms
    bench = {
        "command": cmd_str,
        "runs": runs,
        "p50_ms": p50,
        "p95_ms": p95,
        "min_ms": round(min(samples), 2),
        "max_ms": round(max(samples), 2),
        "threshold_ms": threshold_ms,
        "exceeds_threshold": exceeds,
        "recommendation": "upgrade-rust" if exceeds else "keep-python",
    }

    schema = load_schema(plugin_root_from(__file__) / "schemas" / "rust-bench.schema.json")
    violations = validate_data(bench, schema)
    findings: list[Finding] = []
    for v in violations:
        findings.append(
            Finding(
                code="BENCH_SCHEMA_VIOLATION",
                severity="error",
                file="schemas/rust-bench.schema.json",
                line=1,
                message=f"{v.path}: {v.message}",
                fix="Fix benchmark output structure.",
            )
        )
    if rc == 2:
        findings.append(
            Finding(
                code="TARGET_COMMAND_ERROR",
                severity="error",
                file=cmd_str,
                line=0,
                message=f"Benchmarked command exited with error code 2: {stderr[:200]}",
                fix="Fix target command invocation before measuring.",
            )
        )
    if fail_if_below and not exceeds:
        findings.append(
            Finding(
                code="BELOW_RUST_THRESHOLD",
                severity="error",
                file=cmd_str,
                line=0,
                message=f"Measured p95 {p95}ms <= threshold {threshold_ms}ms; Rust conversion is not justified.",
                fix="Keep Python 3.12+ implementation per principles/measure-before-rust.md.",
            )
        )

    return findings, bench, False


def run_scaffold(name: str, out_dir: Path) -> tuple[list[Finding], dict[str, Any], bool]:
    crate_name = name.replace("_", "-")
    gate_name = name.replace("-", "_")
    src_dir = out_dir / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "Cargo.toml").write_text(CARGO_TOML.format(crate_name=crate_name), encoding="utf-8")
    (src_dir / "main.rs").write_text(RUST_MAIN_RS.replace("{gate_name}", gate_name), encoding="utf-8")
    dispatcher = out_dir / f"dispatch_{gate_name}.py"
    dispatcher.write_text(
        DISPATCHER_PY.format(gate_name=gate_name, crate_name=crate_name),
        encoding="utf-8",
    )
    return (
        [],
        {
            "crate_name": crate_name,
            "out_dir": str(out_dir),
            "files": ["Cargo.toml", "src/main.rs", dispatcher.name],
        },
        False,
    )


def run_verify(py_cmd: str, rust_cmd: str, runs: int) -> tuple[list[Finding], dict[str, Any], bool]:
    py_env = os.environ.copy()
    py_env["CLONAMIC_NO_RUST"] = "1"
    try:
        py_samples, py_rc, py_out, _ = _time_command(py_cmd, runs, env=py_env)
        rs_samples, rs_rc, rs_out, _ = _time_command(rust_cmd, runs)
    except (OSError, subprocess.SubprocessError) as exc:
        return (
            [
                Finding(
                    code="VERIFY_EXEC_ERROR",
                    severity="error",
                    file=rust_cmd,
                    line=0,
                    message=f"Failed to execute verify commands: {exc}",
                    fix="Confirm both --python-cmd and --rust-cmd are executable.",
                )
            ],
            {},
            True,
        )

    py_p50, py_p95 = _percentile(py_samples, 50), _percentile(py_samples, 95)
    rs_p50, rs_p95 = _percentile(rs_samples, 50), _percentile(rs_samples, 95)
    speedup = round(py_p95 / rs_p95, 2) if rs_p95 > 0 else 0.0
    exit_parity = py_rc == rs_rc
    output_parity = _normalize_output(py_out) == _normalize_output(rs_out)

    findings: list[Finding] = []
    if not exit_parity:
        findings.append(
            Finding(
                code="EXIT_CODE_MISMATCH",
                severity="error",
                file=rust_cmd,
                line=0,
                message=f"Exit code mismatch: python={py_rc}, rust={rs_rc}.",
                fix="Align Rust binary exit codes (0/1/2) with the Python reference gate.",
            )
        )
    if not output_parity:
        findings.append(
            Finding(
                code="PARITY_MISMATCH",
                severity="error",
                file=rust_cmd,
                line=0,
                message="Normalized JSON/stdout output differs between Python reference and Rust binary.",
                fix="Match every non-volatile JSON field (`gate`, `status`, `exit_code`, `target`, `findings`).",
            )
        )

    bench = {
        "command": py_cmd,
        "runs": runs,
        "p50_ms": py_p50,
        "p95_ms": py_p95,
        "min_ms": round(min(py_samples), 2),
        "max_ms": round(max(py_samples), 2),
        "threshold_ms": 0.0,
        "exceeds_threshold": True,
        "recommendation": "upgrade-rust" if (exit_parity and output_parity and speedup >= 1.0) else "keep-python",
        "rust_comparison": {
            "rust_p50_ms": rs_p50,
            "rust_p95_ms": rs_p95,
            "speedup_ratio": speedup,
            "output_parity": output_parity,
            "exit_code_parity": exit_parity,
        },
    }
    return findings, bench, False


def _platform_tag() -> str:
    sys_name = "windows" if sys.platform == "win32" else ("darwin" if sys.platform == "darwin" else "linux")
    raw_mach = platform.machine().lower()
    if raw_mach in ("x86_64", "amd64"):
        mach = "x86_64"
    elif raw_mach in ("arm64", "aarch64"):
        mach = "arm64"
    else:
        mach = raw_mach
    return f"{sys_name}-{mach}"


BUNDLED_NATIVE_CRATES: tuple[tuple[str, str, str], ...] = (
    ("gate-graph", "clonamic-gate-graph", "gate_graph.py"),
    ("gate-hygiene", "clonamic-gate-hygiene", "gate_core_hygiene.py"),
)


def run_build_native(repo: Path, out_dir: Path | None, runs: int) -> tuple[list[Finding], dict[str, Any], bool]:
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
    if not shutil.which("cargo"):
        return (
            [
                Finding(
                    code="CARGO_NOT_INSTALLED",
                    severity="error",
                    file="cargo",
                    line=0,
                    message="Rust toolchain (`cargo`) is not installed on PATH.",
                    fix="Install rustup/cargo or keep using the Python 3.12+ fallback gates.",
                )
            ],
            {},
            True,
        )

    own_root = plugin_root_from(__file__)
    rust_root = own_root / "assets" / "rust"
    scripts_root = own_root / "scripts"
    dest_dir = out_dir if out_dir is not None else (repo / "target" / "clonamic-bin" / _platform_tag())
    dest_dir.mkdir(parents=True, exist_ok=True)
    ext = ".exe" if sys.platform == "win32" else ""

    findings: list[Finding] = []
    built: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        cargo_target = Path(tmp) / "cargo-target"
        for crate_dir_name, bin_name, py_script in BUNDLED_NATIVE_CRATES:
            manifest = rust_root / crate_dir_name / "Cargo.toml"
            if not manifest.is_file():
                findings.append(
                    Finding(
                        code="NATIVE_CRATE_MISSING",
                        severity="error",
                        file=str(manifest),
                        line=0,
                        message=f"Bundled Rust crate manifest missing: {manifest}",
                        fix="Restore assets/rust/<crate>/Cargo.toml before building.",
                    )
                )
                continue
            build = subprocess.run(
                [
                    "cargo",
                    "build",
                    "--release",
                    "--manifest-path",
                    str(manifest),
                    "--target-dir",
                    str(cargo_target),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=180,
            )
            if build.returncode != 0:
                findings.append(
                    Finding(
                        code="CARGO_BUILD_FAILED",
                        severity="error",
                        file=str(manifest),
                        line=0,
                        message=f"cargo build failed for {bin_name}: {(build.stderr or build.stdout)[:300]}",
                        fix="Fix Rust compiler errors and re-run --build-native.",
                    )
                )
                continue
            built_bin = cargo_target / "release" / f"{bin_name}{ext}"
            final_bin = dest_dir / f"{bin_name}{ext}"
            shutil.copy2(built_bin, final_bin)

            py_cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(scripts_root / py_script))} --repo {shlex.quote(str(repo))} --json"
            rs_cmd = f"{shlex.quote(str(final_bin))} --repo {shlex.quote(str(repo))} --json"
            v_findings, v_metrics, v_err = run_verify(py_cmd, rs_cmd, runs)
            findings.extend(v_findings)
            if v_err:
                return findings, {"out_dir": str(dest_dir), "built": built}, True
            cmp = v_metrics.get("rust_comparison", {})
            built.append(
                {
                    "crate": crate_dir_name,
                    "binary": str(final_bin),
                    "py_p95_ms": v_metrics.get("p95_ms", 0.0),
                    "rust_p95_ms": cmp.get("rust_p95_ms", 0.0),
                    "speedup_ratio": cmp.get("speedup_ratio", 0.0),
                    "output_parity": cmp.get("output_parity", False),
                    "exit_code_parity": cmp.get("exit_code_parity", False),
                }
            )

    return findings, {"out_dir": str(dest_dir), "platform": _platform_tag(), "built": built}, False


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--measure", action="store_true")
    mode.add_argument("--scaffold", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--build-native", action="store_true", help="Build and parity-verify bundled Rust gate binaries")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target repository for --build-native verification")
    parser.add_argument("--cmd", type=str, help="Command to measure")
    parser.add_argument("--python-cmd", type=str, help="Python reference gate command")
    parser.add_argument("--rust-cmd", type=str, help="Compiled Rust gate command")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--threshold-ms", type=float, default=150.0)
    parser.add_argument("--fail-if-below", action="store_true")
    parser.add_argument("--name", type=str, help="Gate name for Rust crate scaffold")
    parser.add_argument("--out", type=Path, help="Output directory for Rust crate scaffold or native binaries")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.measure:
        if not args.cmd:
            parser.error("--measure requires --cmd")
        findings, metrics, err = run_measure(args.cmd, args.runs, args.threshold_ms, args.fail_if_below)
        target = Path(args.cmd.split()[0])
    elif args.scaffold:
        if not args.name or not args.out:
            parser.error("--scaffold requires --name and --out")
        findings, metrics, err = run_scaffold(args.name, args.out)
        target = args.out
    elif args.build_native:
        findings, metrics, err = run_build_native(args.repo, args.out, args.runs)
        target = args.out or (args.repo / "target" / "clonamic-bin" / _platform_tag())
    else:
        if not args.python_cmd or not args.rust_cmd:
            parser.error("--verify requires --python-cmd and --rust-cmd")
        findings, metrics, err = run_verify(args.python_cmd, args.rust_cmd, args.runs)
        target = Path(args.rust_cmd.split()[0])

    report = build_report("bench_rustify", target, findings, metrics, started, error_mode=err)
    schema = plugin_root_from(__file__) / "schemas" / "gate-report.schema.json"
    return emit_report(report, as_json=args.json, schema_path=schema)


if __name__ == "__main__":
    sys.exit(main())
