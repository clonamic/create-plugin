---
name: 결정적 게이트 계약
kind: module
when: Implementing or modifying any deterministic gate, builder, auditor, or eval script inside a plugin.
---

# 결정적 게이트 계약

Every deterministic check in `scripts/` must behave like a reliable production CLI with strict machine-readable contracts and mutation-tested assertions.

## 실행과 출력 계약

- **Runtime**: Python 3.12+ standard library only (`sys.dont_write_bytecode = True`), unless measured latency justifies a dual-dispatch Rust binary behind the exact same CLI interface.
- **Exit codes**:
  - `0`: All checks passed (zero `severity == "error"` findings).
  - `1`: One or more check failures; every finding includes `code`, `severity`, `file`, `line`, `message`, and actionable `fix`.
  - `2`: Invalid arguments, missing repository/input file, or unparseable runtime error.
- **JSON flag**: Support `--json` outputting an object validated against `gate-report.schema.json` (`gate`, `status`, `exit_code`, `target`, `duration_ms`, `metrics`, `findings`).
- **Determinism**: Sort file walks and JSON keys/lists stably; never rely on current wall-clock timestamps inside generated artifacts or hashes.

## 필수 시험 4종

Every new or changed script requires tests covering:
1. **Clean pass** (`exit 0`, zero findings, valid JSON report).
2. **Targeted mutation fail** (`exit 1` when an intended defect is injected, asserting exact error `code` and non-zero `line` where applicable).
3. **Edge input** (empty folders, code fences containing decoy paths, glob patterns that must not trigger false positives).
4. **Runtime error** (`exit 2` on missing path or malformed JSON).

Return to the calling playbook step once both the gate script and its four test categories pass.
