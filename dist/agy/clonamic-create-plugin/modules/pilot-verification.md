---
name: 파일럿 끝까지 검증 절차
kind: module
when: Implementing and proving the first pilot workflow end-to-end before fanning out to remaining workflows.
---

# 파일럿 끝까지 검증 절차

Build one vertical slice completely—router entry, playbook, referenced modules and principles, schemas, gate scripts, and mutation tests—and prove it works on a real target before writing the next workflow.

## 파일럿 선정 기준

1. Prefer the workflow that builds or verifies the plugin's own foundation (such as wrapper build and graph validation), or the highest-risk core workflow.
2. Keep the router table limited to already-implemented playbooks during the pilot so orphan and broken-reference gates stay strictly green (`exit 0`) at every step.

## 완료 판정

A pilot passes only when all four checks succeed after the last edit:
1. Unit and mutation tests for the pilot pass (`100%` of collected cases, zero skipped).
2. Graph and hygiene gates pass on the plugin itself (`exit 0`).
3. At least one real end-to-end invocation runs against an actual fixture or repository (not only mocked return values) and produces schema-valid output.
4. Any friction discovered during the real run is fixed in the pilot before fanning out to workflow #2.

Return to the calling playbook step once the pilot passes every check.
