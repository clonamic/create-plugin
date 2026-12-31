---
name: 실측 후 Rust 전환
kind: principle
when: Deciding whether a gate or helper script should stay in Python 3.12+ or be rewritten in Rust.
---

# 실측 후 Rust 전환

Default to zero-build Python 3.12+ standard library scripts; introduce Rust only after measured latency proves a real bottleneck and maintain a transparent fallback contract.

## 기준

- Python 3.12+ standard library runs immediately across platforms without cross-compilation and keeps agent iteration fast.
- Before writing Rust, run a repeatable benchmark on representative input and confirm p95 latency exceeds the declared budget (or exceeds the user's explicit hot-path threshold).
- Any Rust gate must preserve identical CLI flags, JSON output schema, and exit codes (`0`/`1`/`2`), verified against golden Python test outputs.
- Ship Rust behind a thin dispatcher that executes the compiled binary when present for the current platform and falls back to the Python implementation otherwise.
