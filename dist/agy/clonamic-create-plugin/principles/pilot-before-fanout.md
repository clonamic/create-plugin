---
name: 팬아웃 전 파일럿 검증
kind: principle
when: Planning implementation order for multi-playbook creation or large plugin refactors.
---

# 팬아웃 전 파일럿 검증

Never generate all playbooks and scripts in one unverified batch. Prove the first workflow end-to-end on real input, fix structural flaws immediately, then add remaining workflows one by one.

## 기준

- Every flaw in the first workflow's contract (schema shape, path layout, error reporting, wrapper build) multiplies across N workflows if copied before proof.
- Advance from pilot to workflow #2 only after real execution and mutation tests return exit code `0`.
- Add each subsequent workflow individually, keeping the full test suite and graph gate green after every single addition.
