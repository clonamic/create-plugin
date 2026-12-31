---
name: 기존 플러그인 확장
kind: playbook
when: Add a new playbook, reusable module, principle, gate script, schema, or host wrapper to an existing structured plugin without breaking existing contracts.
---

# 기존 플러그인 확장

Preserve every existing contract and test while adding one capability at a time. Never edit generated files under `dist/` directly.

## S1. 기존 구조 스캔과 확장 설계표 검증

- Trigger: Request to add a workflow, module, principle, gate, or host target to an existing plugin repository (`<repo>`).
- Modules and principles: `modules/blueprint-authoring.md`, `principles/split-by-trigger-and-reuse.md`.
- Schema: `schemas/blueprint.schema.json`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/gate_graph.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_blueprint.py --blueprint <extension-blueprint.json> --json
```

- Pass condition: Baseline graph is understood (or existing findings documented), and the updated blueprint JSON passes `gate_blueprint.py` with exit code `0`. For multi-file structural additions, confirm the change summary with the user before writing.
- On failure (`exit 1`): Fix the extension blueprint or baseline graph defects and re-run **S1**.

## S2. 신규 항목 순차 구현과 회귀 검증

- Trigger: **S1** exits `0` (and confirmed when structural).
- Modules and principles: `modules/gate-contract.md`, `principles/shallow-reference-depth.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/scaffold_plugin.py --blueprint <extension-blueprint.json> --target <repo> --add-workflow <workflow-id> --json
python3 -m unittest discover -s <repo>/tests -v
python3 <plugin-root>/scripts/gate_graph.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_core_hygiene.py --repo <repo> --json
```

- Pass condition: Each new workflow, module, principle, or gate is added individually with clean-pass, mutation, edge, and error tests; 100% of existing and new tests pass with zero regression; `gate_graph.py` and `gate_core_hygiene.py` exit `0`.
- On failure (`exit 1`): Fix the active addition and re-run **S2** before starting any next addition.

## S3. 래퍼 재빌드와 드리프트 검증

- Trigger: **S2** exits `0`.
- Modules and principles: `modules/host-wrapper-spec.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --json
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --check --json
python3 <plugin-root>/scripts/gate_dist_validate.py --repo <repo> --json
```

- Pass condition: All host wrappers rebuild cleanly, `--check` reports zero drift, and `gate_dist_validate.py` exits `0`.
- On failure (`exit 1`): Return to **S2** to fix source or host declarations, then re-run **S3**.

## 보고

보고에는 추가한 항목, 기존·신규 시험 통과 수(실행 수/전체 수), 래퍼 재빌드와 호스트 검증 결과를 평문 한국어로 적는다.
