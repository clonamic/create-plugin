---
name: 자가 회귀 개선 (RSI)
kind: playbook
when: Run a disciplined recursive self-improvement (RSI) cycle on a plugin using quantitative baselines, read-only corpus probing, minimal single-hypothesis edits, and regression-blocking comparison gates.
---

# 자가 회귀 개선 (RSI)

Self-improvement is valid only when measured against a deterministic baseline with zero regressions. Never widen rules or add prose bloat without proving a concrete metric improvement.

## S1. 정량 기준선 스냅샷과 실전 결함 탐색

- Trigger: Request to run an RSI self-improvement cycle on `<repo>`.
- Modules and principles: `principles/baseline-before-improve.md`, `principles/code-over-prose-gates.md`.
- Schema: `schemas/rsi-baseline.schema.json`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/gate_rsi.py --snapshot --repo <repo> --out <repo>/local_docs/rsi-baseline.json --json
python3 <plugin-root>/scripts/gate_rsi.py --corpus --repos <corpus-dirs...> --json
```

- Pass condition: Baseline JSON validates against `schemas/rsi-baseline.schema.json`, and corpus/mutation probing identifies concrete defects, false positives, false negatives, token bloat, or latency hotspots.
- On failure (`exit 1` or `exit 2`): Fix broken baseline tests or gates first before starting an improvement cycle, then re-run **S1**.

## S2. 단일 가설 선정과 최소 변경 구현

- Trigger: **S1** exits `0` with at least one evidence-backed improvement hypothesis.
- Modules and principles: `modules/gate-contract.md`, `principles/split-by-trigger-and-reuse.md`.
- Procedure: Pick the highest-impact single hypothesis (bug fix, false-positive/negative elimination, stronger mutation test coverage, latency reduction, or tighter router/playbook tokens). Implement the smallest clean change plus a test proving the old defect is now caught. Rebuild wrappers via `build_wrappers.py`.
- Pass condition: Hypothesis change and targeted test are implemented cleanly with `build_wrappers.py --check` exiting `0`.
- On failure: Revert the experimental edit and revise the hypothesis in **S2**.

## S3. 전후 비교 회귀 차단 게이트

- Trigger: **S2** completed.
- Modules and principles: `principles/baseline-before-improve.md`, `modules/host-wrapper-spec.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_rsi.py --compare --repo <repo> --baseline <repo>/local_docs/rsi-baseline.json --require-improvement --json
python3 <plugin-root>/scripts/gate_dist_validate.py --repo <repo> --json
```

- Pass condition: Zero gate findings, zero test regressions, zero skipped tests, router within budget, at least one measured metric strictly improved, and all host CLI validators exit `0`.
- On failure (`exit 1`): Reject and revert the change, log why the hypothesis failed in `local_docs/`, and return to **S2** with a better hypothesis (or stop if no further gain exists).

## S4. 기준선 갱신

- Trigger: **S3** exits `0`.
- Gate command:

```bash
python3 <plugin-root>/scripts/gate_rsi.py --snapshot --repo <repo> --out <repo>/local_docs/rsi-baseline.json --json
```

- Pass condition: Updated baseline snapshot saved cleanly and ready for patch version release.
- On failure (`exit 1`): Return to **S3**.

## 보고

보고에는 이번 RSI 사이클의 가설, 변경 내용, 전후 정량 수치 비교(테스트 수·결함 수·라우터 바이트·게이트 실행 시간·코퍼스 개선점)와 채택·기각 결과를 평문 한국어로 적는다.
