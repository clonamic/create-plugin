---
name: 게이트 성능 실측과 Rust 전환
kind: playbook
when: Benchmark a Python gate script against latency budgets, scaffold a zero-dependency Rust crate, verify golden output parity, and wire dual-dispatch fallback.
---

# 게이트 성능 실측과 Rust 전환

Upgrade a gate from Python 3.12+ to Rust only after measured p95 latency justifies the build and distribution cost. Keep Python as a transparent fallback so every platform runs out of the box.

## Rust 브리지와 배포 전략 (플레이북 통합 절차)

- Prefer zero-dependency Rust `std` crates so offline builds finish in under four seconds without external registry fetches (see the bundled reference crates `assets/rust/gate-graph/Cargo.toml` and `assets/rust/gate-hygiene/Cargo.toml`).
- Place compiled per-platform binaries under `bin/<os>-<arch>/<gate-name>` (or fetch them via release artifacts) rather than checking large multi-platform binaries indiscriminately into git.
- Route execution through a thin Python dispatcher: execute the matching platform binary when present and executable, otherwise run the Python 3.12+ reference implementation with identical arguments.

## S1. 병목 실측 게이트

- Trigger: Request to optimize gate latency or convert a Python gate to Rust.
- Modules and principles: `principles/measure-before-rust.md`, `principles/baseline-before-improve.md`.
- Schema: `schemas/rust-bench.schema.json`.
- Gate command:

```bash
python3 <plugin-root>/scripts/bench_rustify.py --measure --cmd "<python-gate-command>" --runs 10 --threshold-ms 150 --json
```

- Pass condition: Benchmark JSON conforms to `schemas/rust-bench.schema.json` and confirms `exceeds_threshold: true` (or the user explicitly approves Rust for a hot-path gate despite being below threshold).
- On failure (`exit 1` or below threshold without override): Keep the Python 3.12+ implementation and report measured p50/p95 numbers.

## S2. Rust 크레이트 구현과 동등성 검증

- Trigger: **S1** confirms bottleneck or user explicitly approves Rust conversion.
- Modules and principles: `modules/gate-contract.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/bench_rustify.py --scaffold --name <gate-name> --out <crate-dir> --json
cargo build --release --manifest-path <crate-dir>/Cargo.toml
python3 <plugin-root>/scripts/bench_rustify.py --verify --python-cmd "<python-cmd>" --rust-cmd "<rust-bin-cmd>" --runs 10 --json
python3 <plugin-root>/scripts/bench_rustify.py --build-native --repo <repo> --runs 5 --json
```

- Pass condition: `cargo build --release` exits `0`, `--verify` exits `0` with `exit_code_parity: true`, `output_parity: true`, and `speedup_ratio > 1.0`.
- On failure (`exit 1`): Fix parity mismatches or performance regressions in the Rust crate and re-run **S2**.

## S3. 듀얼 디스패치 연결과 래퍼 빌드

- Trigger: **S2** exits `0`.
- Modules and principles: `modules/host-wrapper-spec.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_dist_validate.py --repo <repo> --json
```

- Pass condition: Dispatcher falls back cleanly when the binary is absent, executes the binary when present, and all host bundles validate cleanly.
- On failure (`exit 1`): Fix dispatcher or build rules in **S2** and re-run **S3**.

## 보고

보고에는 Python 실측 p50·p95(ms), 전환 여부 판단 근거, Rust 빌드·골든 출력 동등성 검증 결과와 속도 향상 배수를 평문 한국어로 적는다.
