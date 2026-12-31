---
name: 기존 플러그인 감사와 구조 개편
kind: playbook
when: Audit a monolithic, legacy, or thin markdown plugin repository and refactor it into the structured router, playbook, module, gate-script, and multi-host wrapper architecture.
---

# 기존 플러그인 감사와 구조 개편

Diagnose quantitative architectural flaws first, then migrate one pilot workflow at a time without breaking active users.

## S1. 현행 플러그인 정량 진단

- Trigger: Request to audit, score, or refactor an existing plugin repository (`<repo>`).
- Modules and principles: `principles/split-by-trigger-and-reuse.md`, `principles/code-over-prose-gates.md`, `principles/host-agnostic-core.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/audit_plugin.py --repo <repo> --emit-blueprint <refactor-blueprint.json> --json
python3 <plugin-root>/scripts/gate_publish.py --repo <repo> --json
```

- Pass condition: Quantitative audit report JSON is generated classifying layout type, monolithic skills, prose-only numeric rules, host/model leaks, manual manifest drift, and refactor priorities.
- On failure (`exit 2` runtime error): Verify repository path and file permissions, then re-run **S1**. (Note: `exit 1` from `audit_plugin.py` means real refactor findings were detected and should proceed to **S2**.)

## S2. 개편 설계표 작성과 확인

- Trigger: **S1** detects structural findings requiring migration.
- Modules and principles: `modules/blueprint-authoring.md`, `principles/pilot-before-fanout.md`.
- Schema: `schemas/blueprint.schema.json`.
- Gate command:

```bash
python3 <plugin-root>/scripts/gate_blueprint.py --blueprint <refactor-blueprint.json> --json
```

- Pass condition: Target refactor blueprint exits `0` in `gate_blueprint.py` and the user approves the migration plan and pilot selection.
- On failure (`exit 1` or user edit): Revise `<refactor-blueprint.json>` and re-run **S2**.

## S3. 파일럿 이관과 잔여 전환

- Trigger: **S2** approved.
- Modules and principles: `modules/pilot-verification.md`, `modules/host-wrapper-spec.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/gate_graph.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_core_hygiene.py --repo <repo> --json
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_dist_validate.py --repo <repo> --json
```

- Pass condition: Pilot workflow migrated and verified end-to-end first, remaining workflows migrated one by one, legacy duplicate files removed, and all four gates exit `0` with zero orphan files.
- On failure (`exit 1`): Fix the active migration unit and re-run **S3** before removing legacy paths.

## 보고

보고에는 진단한 레이아웃 유형, 발견한 구조 결함 수, 개편 전후 비교(모놀리식 스킬 해소·게이트 스크립트화·래퍼 자동화)와 최종 검증 통과 수를 평문 한국어로 적는다.
