---
name: 모델 세션 행동 평가 스캐폴딩
kind: playbook
when: Build deterministic behavioral eval cases, fixtures, and transcript graders to measure routing accuracy, gate compliance, failure rollback, and output quality.
---

# 모델 세션 행동 평가 스캐폴딩

Grade agent behavior deterministically from recorded tool calls, opened files, commands, and final output—never ask another model to eyeball scores.

## 시나리오 설계 기준 (플레이북 통합 절차)

Cover all four failure modes in every plugin eval suite:
1. `routing`: Given a realistic user prompt, the agent opens the exact matching `playbooks/<id>.md` before editing files.
2. `gate-compliance`: The agent executes the playbook's declared gate script before advancing.
3. `rollback`: When a gate exits `1`, the agent returns to `on_fail_goto` instead of rationalizing past the error.
4. `output-format`: Final reply follows the playbook's reporting contract (evidence, ran/total counts, no generic labels).

## S1. 평가 시나리오 생성과 스키마 검증

- Trigger: Request to build or update behavioral evaluation suites for `<repo>`.
- Modules and principles: `principles/code-over-prose-gates.md`, `principles/baseline-before-improve.md`.
- Schema: `schemas/eval-case.schema.json`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/scaffold_eval.py --init --repo <repo> --out <repo>/tests/evals --json
python3 <plugin-root>/scripts/scaffold_eval.py --validate <repo>/tests/evals --json
```

- Pass condition: All four categories exist, every case validates against `schemas/eval-case.schema.json`, and every regex compiles cleanly.
- On failure (`exit 1`): Fix invalid case fields or missing categories in `<repo>/tests/evals/*.json` and re-run **S1**.

## S2. 결정적 채점기 자체 검증 (`--self-check`)

- Trigger: **S1** exits `0`.
- Modules and principles: `modules/gate-contract.md`.
- Gate command:

```bash
python3 <repo>/tests/evals/eval_runner.py --self-check --json
```

- Pass condition: Every case's `sample_pass` scores `100%` pass AND every `sample_fail` is caught as fail (`exit 0`, zero false passes, zero false fails).
- On failure (`exit 1`): Tighten weak regex/file/command checks in the eval case JSON and re-run **S2**.

## S3. 실세션 녹취 채점과 기준선 저장 (선택)

- Trigger: User explicitly requests live model session evaluation or supplies recorded session transcripts. Never invoke billable/rate-limited external model CLIs without explicit user approval.
- Procedure: Run isolated sessions with clean config, capture `{opened_files, commands, final_text}` JSON transcripts, and grade via `eval_runner.py --grade <case.json> <transcript.json>`. Stop immediately on auth/rate errors (`401`/`403`/`429`).
- Pass condition: Zero contamination, deterministic score JSON recorded to `local_docs/eval-baseline.json`.
- On failure (rate limit or grading failure): Stop batch immediately, report the exact failing checks, and return to **S1** if a rule defect was found.

## 보고

보고에는 생성·검증한 평가 케이스 수, 4개 카테고리 커버 여부, 채점기 `--self-check` 통과 수(실행 수/전체 수)와 실세션 실행 여부를 평문 한국어로 적는다.
