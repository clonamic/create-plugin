---
name: 호출 조건과 재사용 기준 분할
kind: principle
when: Deciding whether to split a workflow, module, or principle into separate files or merge them.
---

# 호출 조건과 재사용 기준 분할

Split files by distinct trigger conditions and reuse boundaries—never to hit an arbitrary file count target and never collapsing distinct workflows into one monolith.

## 기준

- Create a separate playbook when a task has a distinct entry condition, step sequence, or failure rollback graph.
- Extract a file into `modules/` or `principles/` only when two or more playbooks need it, or when it defines a reusable cross-cutting judgment rule.
- Do not split single-use notes out of a playbook; keep single-playbook guidance inline and record the merge decision in the blueprint's `merged_decisions`.
- When a plugin legitimately ends up with few workflows (`<= 2`), explicitly justify why further splitting would add indirection without value.
