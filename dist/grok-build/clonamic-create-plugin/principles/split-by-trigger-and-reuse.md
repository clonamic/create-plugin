---
name: 호출 조건과 재사용 기준 분할
kind: principle
when: Deciding whether to split a workflow, module, or principle into separate files or merge them.
---

# 호출 조건과 재사용 기준 분할

Split files strictly by distinct trigger conditions, rollback graphs, and genuine multi-workflow reuse—never to chase an arbitrary file count and never collapsing unrelated workflows into one bloated monolith.

## 분할 의사결정표

| 대상 | 분리할 때 (Split) | 합쳐 둘 때 (Keep Inline / Merge) |
|---|---|---|
| `playbooks/<id>.md` | 진입 조건(사용자 요청 유형), 단계 순서, 또는 실패 복귀 그래프가 독립적일 때 | 앞선 워크플로의 단순 옵션 변형이어서 단계 80% 이상이 동일할 때 |
| `modules/<id>.md` | **2개 이상**의 라우팅된 플레이북이 동일한 하위 절차/계약을 공유할 때 | 단 1개 플레이북에서만 쓰는 절차일 때 (`SINGLE_USE_MODULE` 차단 대상) |
| `principles/<id>.md` | 여러 단계나 설계 리뷰에서 반복 적용되는 판단 기준(Pass/Fail 경계)일 때 | 특정 단계의 1회성 주의사항일 때 |
| `scripts/<id>.py` | 독립적인 실행 트리거, 스키마, 또는 종료 코드 책임을 가질 때 | 여러 스크립트가 공통으로 쓰는 헬퍼일 때 (`scripts/lib/`로 분리) |

## 판단 기준

1. **파일 수 목표 금지**: High craftsmanship comes from crisp boundaries and deterministic gates, not inflated file counts. If a focused plugin legitimately has only 1–2 workflows, keep it compact and document the rationale in `merged_decisions[]`.
2. **단일 사용 모듈 차단**: A module referenced by only one playbook (when the plugin has 2+ playbooks) adds indirection without reuse. Inline it into that playbook until a second playbook genuinely needs it.
3. **모놀리스 상한 준수**: Keep the router under `80` lines (`4096` bytes), playbooks under `260` lines, modules under `200` lines, and principles under `120` lines. When a playbook approaches its cap, extract shared sub-procedures into `modules/` or split by distinct trigger rather than deleting crucial failure rules.
4. **리팩터링 시 경계 우선**: When auditing a legacy monolith (`SKILL.md > 220` lines), first list distinct user intents (playbooks), then extract deterministic checks (scripts), and only last extract shared prose (`modules/`, `principles/`).
