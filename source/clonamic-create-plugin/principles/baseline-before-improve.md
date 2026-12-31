---
name: 개선 전 기준선 실측
kind: principle
when: Before claiming any performance gain, behavioral improvement, or self-improvement pass on a plugin.
---

# 개선 전 기준선 실측

Never accept a refactor, prompt rewrite, performance tweak, or self-improvement (RSI) cycle on intuition. Capture a deterministic JSON baseline first, test one concrete hypothesis at a time, and keep the change only when post-edit measurements prove zero regressions and real gain.

## 기준선 지표와 회귀 차단 규칙

1. **스냅샷 고정**: Before editing, record `version`, `router_bytes`, `router_lines`, `avg_playbook_lines`, `gate_findings`, `tests_run`, `tests_passed`, `tests_skipped`, `gate_total_ms`, and `health_score` against `schemas/rsi-baseline.schema.json`.
2. **단일 가설 집중**: Change one targeted weakness per RSI cycle—a false negative caught by red-team mutation, a false positive found on a real corpus, a live host loader bug, a `cProfile`-verified hotspot, or bloated router tokens—so metric deltas map cleanly to cause.
3. **절대 회귀 금지**: Automatically reject any edit that introduces even `1` static gate finding, drops `tests_passed`, leaves any skipped test (`tests_skipped > 0`), lowers `health_score`, or pushes the router above budget.
4. **무이득 편집 기각 (`RSI_NO_MEASURED_GAIN`)**: If an "optimization" leaves latency flat or slower and adds no new verified defect coverage, treat exit code `1` as a real rejection—profile, fix the root cause, or revert.
5. **실증 근거 우선**: Prefer red-team mutation kills, real multi-host CLI validators (`--strict`), live loader checks, and real `cProfile`/wall-clock benchmarks over synthetic assumptions.

## 통과 / 실패 대조

- **실패**: Claiming "refactored regexes to be faster" without re-running `cProfile` or `--compare --require-improvement`, hiding a +1ms regression.
- **통과**: Running `cProfile`, identifying `ast.walk()` as 60% of runtime, replacing it with statement-block scanning, proving `183.7ms -> 126.51ms (-31.1%)` with `0` findings and `62/62` tests passing across Python 3.12, 3.14, and 3.15.
