---
name: 결정적 게이트 계약
kind: module
when: Implementing or modifying any deterministic gate, builder, auditor, or eval script inside a plugin.
---

# 결정적 게이트 계약

Every deterministic check under `scripts/` is a production CLI component with a strict machine-readable interface, predictable exit codes, zero external runtime dependencies, high throughput, and 100% mutation-tested detection accuracy.

## 1. CLI·종료 코드·출력 계약

- **런타임**: Python 3.12+ standard library only (`sys.dont_write_bytecode = True`), or a zero-dependency compiled Rust `std` binary behind the exact same CLI contract with transparent Python fallback.
- **종료 코드 경계 (`0 / 1 / 2`)**:
  - `0` (`status: "pass"`): Zero `severity == "error"` findings (warnings allowed unless `--strict` is set).
  - `1` (`status: "fail"`): One or more actionable check failures (`severity == "error"`). Every finding must provide `code` (stable `UPPER_SNAKE_CASE`), `severity`, `file` (POSIX relative path), `line` (1-indexed, or `0` for file-level), `message`, and a concrete `fix`.
  - `2` (`status: "error"`): Invalid CLI usage, missing target directory/file, malformed input JSON that prevents checking, or environment prerequisite failure. Never conflate `1` (target defect) with `2` (invocation/runtime error).
- **JSON 출력 계약 (`--json`)**: Validate emitted reports against `schemas/gate-report.schema.json` before printing so schema regressions fail immediately during development.
- **결정성 (Determinism)**: Sort all directory walks, dictionary keys, finding lists, and serialized JSON stably. Never embed wall-clock timestamps inside generated build artifacts or content hashes.
- **독립 실행 안전성**: Resolve bundled schemas, templates, and sibling `lib/` modules relative to `Path(__file__)` so the script works identically inside the source repo and inside an installed standalone bundle.

## 2. 정적 분석 정확도와 보안 불변식

- **코드 펜스 경계 존중**: Never scan prose rules (leakage, markdown links) inside fenced code blocks, and scan shell script invocations only inside shell fences (`bash`, `sh`, `zsh`, `shell`).
- **경로 탈출 차단 (`PATH_ESCAPE`)**: Normalize every referenced relative path and verify `target.resolve().is_relative_to(plugin_root.resolve())` and `".." not in Path(ref).parts` before checking `exists()`.
- **다중 명령 체이닝 파싱**: When validating CLI flags in shell fences, mask `<placeholder>` tokens first, split chained operators (`&&`, `||`, `;`, `|`), and verify every invoked script segment against AST-declared `add_argument` options.
- **가짜 구현 차단**: Reject unimplemented `NotImplementedError` stubs (both `raise NotImplementedError()` and bare `raise NotImplementedError`) and trivial tests (`pass`, `...`, `assert True`, `assertTrue(True)`).
- **비파괴 기본값**: Any script that modifies files or host state must offer `--check` or `--dry-run` by default and require explicit opt-in (`--apply`) for side effects.

## 3. 고성능 구현 패턴

- **문장 블록 전용 AST 스캔**: Imports, raises, top-level/class test definitions, and CLI `add_argument` calls live in statement blocks (`body`, `orelse`, `finalbody`, `handlers`, `cases`), never deep inside expression subtrees. Iterating only statement containers cuts AST traversal by >90% compared to `ast.walk()`.
- **결합 정규식 컴파일**: Combine multi-term leakage scanners into a single longest-first alternation regex (`(?:term1|term2|...)`) per category instead of looping dozens of patterns per line.
- **인메모리 SHA-256 비교**: For `--check` drift verification, compute expected output bytes and SHA-256 hashes in memory rather than writing temporary trees to disk.
- **서브프로세스 통합**: Batch probe queries (such as `git check-ignore`) into a single subprocess call instead of invoking per-item or repeated subprocesses.
- **진정한 Rust 가속 규칙**: Never ship a hybrid dispatcher that calls Rust and then re-runs expensive Python AST passes, negating the speedup. A native Rust binary must cover the full gate contract (including CLI flag and `scripts/lib/` checks) and be invoked via direct exec/passthrough so end-to-end CLI wall time drops decisively (`>= 3x` via dispatcher, `>= 8x` standalone).

## 4. 필수 시험 4종 + 변이 사멸률 100%

Every gate script requires automated tests covering:
1. **정상 통과 (`exit 0`)**: Clean fixture passes with `findings == []` and schema-valid JSON.
2. **변이 사멸 (`exit 1`)**: For **every** error `code` the gate can emit, inject a surgical mutation into a copied fixture and assert both `exit_code == 1` and `expected_code in {f["code"] for f in findings}` (target: 100% kill rate, zero surviving mutants).
3. **경계·오탐 방지**: Empty directories, CRLF line endings, unterminated frontmatter, glob/placeholder strings (`*.md`, `<repo>`), decoy paths inside non-shell code fences, and multi-plugin monorepos must not trigger false positives.
4. **런타임 오류 (`exit 2`)**: Missing paths, non-git directories, and corrupted JSON return exit code `2` cleanly without tracebacks.

Return to the calling playbook step once the script and all four test categories pass cleanly across supported Python versions.
