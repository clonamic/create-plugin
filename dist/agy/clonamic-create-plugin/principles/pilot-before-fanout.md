---
name: 팬아웃 전 파일럿 검증
kind: principle
when: Planning implementation order for multi-playbook creation or large plugin refactors.
---

# 팬아웃 전 파일럿 검증

Never scaffold and generate all N playbooks, scripts, and wrappers in one unverified batch. Build one complete vertical slice (pilot), execute it against real inputs and mutation tests until every gate exits `0`, then add remaining workflows one by one.

## 왜 파일럿이 먼저인가

Every structural flaw in workflow #1—broken relative schema resolution, overly strict regex, missing rollback target, host hook mismatch, or non-deterministic build output—multiplies by N if duplicated before verification. Catching and fixing it in the pilot keeps total rework O(1) instead of O(N).

## 실행 순서 규칙

1. **1개 선정**: Mark exactly one workflow `pilot: true` in `blueprint.json`. Choose either the foundational build/verify workflow or the highest-risk integration workflow.
2. **수직 슬라이스 완결**: Implement the pilot's router row, playbook, referenced modules/principles, schemas, gate scripts, executable contract/mutation tests, and full multi-host wrapper build.
3. **실전 증명 후 잠금**: Pass unit tests, mutation tests, graph/hygiene gates, wrapper `--check`, installed host validators, and at least one real (non-mocked) execution before creating workflow #2.
4. **1개씩 순차 팬아웃**: Add each remaining workflow individually (`--add-workflow <id>`), implement its real logic and mutation tests, and return the full test suite and graph gate to `exit 0` before touching the next workflow.

## 통과 / 실패 대조

- **실패**: Generating 6 playbooks and 6 identical stub scripts in one command, then running tests only at the very end when 40 errors overlap.
- **통과**: Proving workflow #1 end-to-end (including standalone bundle execution and host CLI validation), then expanding #2 -> #3 -> #4 with a green gate boundary after each addition.
