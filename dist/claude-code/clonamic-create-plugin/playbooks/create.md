---
name: 새 플러그인 설계와 제작
kind: playbook
when: Create a brand-new service-grade agent plugin from requirements using a verified blueprint, pilot-first implementation, and multi-host wrapper build.
---

# 새 플러그인 설계와 제작

Treat every plugin as a standalone service with explicit failure recovery, resource budgets, deterministic gates, and multi-host wrapper parity. Never write plugin files before **S2** approval.

## S1. 요구사항 분해와 설계표 JSON 작성

- Trigger: Request to build a new plugin from scratch.
- Modules and principles: `modules/blueprint-authoring.md`, `principles/split-by-trigger-and-reuse.md`, `principles/code-over-prose-gates.md`.
- Schema: `schemas/blueprint.schema.json`.
- Gate command:

```bash
python3 <plugin-root>/scripts/gate_blueprint.py --blueprint <blueprint.json> --json
```

- Pass condition: `gate_blueprint.py` exits `0` with valid schema, valid rollback targets (`on_fail_goto`), explicit numeric budgets, zero prose-only numeric checks, and documented merge rationale when compact.
- On failure (`exit 1`): Repair `<blueprint.json>` using the reported JSON paths and re-run **S1**.

## S2. 사용자 설계표 확인

- Trigger: **S1** exits `0`.
- Modules and principles: `principles/pilot-before-fanout.md`.
- Procedure: Present the 6-column design table (`작업 종류`, `단계`, `분기 조건`, `부를 스킬`, `통과 조건`, `스크립트 여부`), budgets, merged decisions, and selected pilot workflow to the user. Wait for explicit approval or targeted edits.
- Pass condition: User approves the blueprint, or edits are incorporated and re-validated via **S1**.
- On failure (user requests changes): Update `<blueprint.json>` and return to **S1**.

## S3. 파일럿 워크플로 1개 구현과 실전 검증

- Trigger: **S2** approved.
- Modules and principles: `modules/pilot-verification.md`, `modules/gate-contract.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/scaffold_plugin.py --blueprint <blueprint.json> --target <repo> --pilot <workflow-id> --json
python3 <plugin-root>/scripts/gate_graph.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_core_hygiene.py --repo <repo> --json
```

- Pass condition: Pilot workflow scaffolded and fully implemented with unit and mutation tests, real input executed once, and all gates exit `0`.
- On failure (`exit 1`): Fix the pilot implementation or test gaps and re-run **S3**. Do not create other workflows until **S3** passes.

## S4. 나머지 항목 순차 구현

- Trigger: **S3** exits `0`.
- Modules and principles: `modules/gate-contract.md`, `principles/split-by-trigger-and-reuse.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/scaffold_plugin.py --blueprint <blueprint.json> --target <repo> --add-workflow <workflow-id> --json
python3 -m unittest discover -s <repo>/tests -v
python3 <plugin-root>/scripts/gate_graph.py --repo <repo> --json
```

- Pass condition: Each remaining workflow is added one at a time, implemented with unit and mutation tests, and passes `unittest` and `gate_graph.py` with exit code `0` before starting the next.
- On failure (`exit 1`): Fix the active workflow and re-run **S4** for that workflow.

## S5. 전체 래퍼 빌드와 최종 검증

- Trigger: 100% of blueprint workflows implemented and **S4** green.
- Modules and principles: `modules/gate-contract.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --json
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --check --json
python3 <plugin-root>/scripts/gate_dist_validate.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_publish.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_all.py --repo <repo> --json
```

- Pass condition: All configured host bundles build cleanly with zero drift, installed host validators pass, and publish hygiene exits `0`.
- On failure (`exit 1`): Return to **S3** or **S4** to fix source defects, then re-run **S5**.

## S6. 행동 평가와 초기 RSI 기준선 고정

- Trigger: **S5** exits `0`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/scaffold_eval.py --init --repo <repo> --out <repo>/tests/evals --json
python3 <plugin-root>/scripts/scaffold_eval.py --validate <repo>/tests/evals --json
python3 <repo>/tests/evals/eval_runner.py --self-check --json
python3 <plugin-root>/scripts/gate_rsi.py --snapshot --repo <repo> --out <repo>/local_docs/rsi-baseline.json --json
```

- Pass condition: Behavioral eval cases cover all playbooks and four required categories, `eval_runner.py --self-check` exits `0`, and the initial quantitative baseline snapshot saves cleanly.
- On failure (`exit 1`): Repair failing eval cases or baseline metrics and re-run **S6**.

## 보고

보고에는 생성한 플러그인 이름, 파일럿 검증 결과, 구현한 워크플로·모듈·게이트 수, 전체 단위·변이·행동 평가 통과 수와 호스트 검증 결과를 평문 한국어로 적는다.
