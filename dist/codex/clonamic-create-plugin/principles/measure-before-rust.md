---
name: 실측 후 Rust 전환
kind: principle
when: Deciding whether a gate or helper script should stay in Python 3.12+ or be rewritten in Rust.
---

# 실측 후 Rust 전환

Default to Python 3.12+ standard library scripts so every platform runs immediately with zero build toolchain. Upgrade a gate to Rust only when measured latency justifies cross-platform binary maintenance, and never ship a native wrapper that fails to deliver real end-to-end speedup.

## 전환 판단 기준

1. **사전 실측 필수**: Benchmark the Python script across repeatable runs (`>= 10` warm runs or representative large fixtures) and compare p95 against the declared `budgets.gate_p95_ms` threshold before writing any Rust code.
2. **알고리즘 최적화 우선**: Before rewriting in Rust, profile with `cProfile` and eliminate Python-level waste first (statement-only AST scanning instead of `ast.walk`, combined regexes, in-memory hashing, batched subprocess calls). Only rewrite when optimized Python still exceeds budget or when hot-path latency matters for large monorepos.
3. **무의존성 `std` 크레이트 우선**: Keep Rust crates free of external registry dependencies so offline `cargo build --release` completes in ~2 seconds and supply-chain surface stays minimal.
4. **완전 계약 동등성 (Full Feature Parity)**: The Rust binary must implement **100%** of the gate's checks (including CLI flag cross-checks, `scripts/lib/` reachability, `PATH_ESCAPE`, identical JSON schema, and exit codes `0`/`1`/`2`)—never offload half the gate to Rust while re-running slow Python AST passes that wipe out the speedup.
5. **실측 속도 검증과 투명 폴백**: Prove golden output parity across clean, failure, and error scenarios AND prove end-to-end CLI wall-time speedup (`speedup_ratio > 1.0`, targeting `>= 3x` via dispatcher and `>= 8x` standalone). Route via `os.execv` / direct passthrough when the platform binary exists, falling back transparently to Python otherwise.

## 통과 / 실패 대조

- **실패**: Rewriting half of a 100ms Python script in Rust, then invoking Rust from Python and still running Python AST afterward (end-to-end time increases from 108ms to 110ms).
- **통과**: Implementing the complete graph + CLI-flag + `scripts/lib/` gate in pure Rust `std` (~9ms standalone, ~30ms via `os.execv` dispatcher) with 100% golden parity across 10 scenarios and automatic Python fallback when no binary is installed.
