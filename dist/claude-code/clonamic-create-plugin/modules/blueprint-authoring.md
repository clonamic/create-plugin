---
name: 설계표 작성과 분할 근거 명세
kind: module
when: Authoring or revising a service-grade plugin blueprint JSON before creating or refactoring plugin files.
---

# 설계표 작성과 분할 근거 명세

Every non-trivial plugin change begins with a structured `blueprint.json` validated against the blueprint schema before touching source files.

## 필수 설계 축

1. **도메인 경계**: Define `plugin.name` (`[a-z0-9-]+`), `plugin.summary`, and `plugin.version` (starting at `0.1.0` for new plugins).
2. **예산 선언 (`budgets`)**: Set explicit quantitative limits before writing files: `router_max_bytes` (`<= 4096`), `playbook_max_lines` (`<= 260`), and `gate_p95_ms` (target latency per gate script).
3. **6칸 워크플로 명세 (`workflows`)**: Every workflow (`id`, `title`, `trigger`, `pilot`) breaks into ordered `steps[]`, each carrying:
   - `id` (e.g. `S1`, `S2`) and `name`
   - `branch_condition`: When this step runs
   - `skills`: Modules or principles invoked (leaf names only)
   - `pass_condition`: Observable criterion to advance
   - `on_fail_goto`: Exact step ID to return to on failure, or `"abort"`
   - `script_gate`: Boolean; set `true` whenever pass/fail can be decided by counts, schema, regex, diff, or exit status
   - `script_path`: Required when `script_gate` is `true`
4. **공용 라이브러리와 통합 사유**: List shared `modules[]` and `principles[]` (each used by 2+ workflows). When keeping workflow count compact (`<= 2` workflows) or folding a step into a playbook instead of a separate module, record the concrete reason in `merged_decisions[]`.

Return to the calling playbook step and run the blueprint gate before asking for user confirmation.
