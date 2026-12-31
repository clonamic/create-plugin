---
name: 설계표 작성과 분할 근거 명세
kind: module
when: Authoring or revising a service-grade plugin blueprint JSON before creating or refactoring plugin files.
---

# 설계표 작성과 분할 근거 명세

Every non-trivial plugin creation or refactor starts with a machine-validated `blueprint.json` before creating a single source file. Design each plugin as a standalone production service with explicit boundaries, resource budgets, deterministic gates, failure state machines, and host-portable capabilities.

## 1. 필수 설계 축 (7-Axis Service Specification)

1. **도메인 경계 (`plugin`)**:
   - `name`: Lowercase kebab-case (`^[a-z0-9-]+$`), never using reserved vendor prefixes or dots.
   - `summary`: Trigger-oriented single sentence stating what jobs the plugin routes (used directly in router frontmatter; keep under 300 chars for low always-on token cost).
   - `version`: Start at `0.1.0`; subsequent releases increment patch (`0.1.x`) unless breaking contracts change.
2. **정량 예산 선언 (`budgets`)**:
   - `router_max_bytes`: Default `4096` (aim `< 2500` bytes so always-on session overhead stays under ~200 tokens).
   - `playbook_max_lines`: Default `200` (hard cap `260`); keeps each workflow readable in one pass without context truncation.
   - `gate_p95_ms`: Default `150`–`200` ms; defines the objective trigger for evaluating a native binary upgrade.
3. **6칸 워크플로 상태 머신 (`workflows[]`)**:
   - Every distinct user intent gets one workflow (`id`, `title`, `trigger`, `pilot`) with ordered `steps[]` (`S1`, `S2`, ...).
   - Required step fields: `id`, `name`, `branch_condition`, `skills` (leaf refs only), `pass_condition`, `on_fail_goto` (exact step ID or `"abort"`), `script_gate` (boolean), plus `script_path` when `script_gate: true`, and optional `schema_path`.
   - Select exactly **one** workflow with `pilot: true`—prefer either the foundational build/verify workflow or the highest-risk vertical slice.
   - Design rollback edges deliberately: verification steps return to the producing step (`S2 -> S1`); preflight/environment failures terminate cleanly (`"abort"`).
4. **공용 라이브러리와 분할 근거 (`modules[]`, `principles[]`, `merged_decisions[]`)**:
   - Extract a `module` only when **2 or more** workflows reuse the exact same multi-step sub-procedure.
   - Extract a `principle` when a cross-cutting judgment rule resolves recurring trade-offs across workflows.
   - Never fabricate extra workflows to hit a file count; when keeping `<= 2` workflows or inlining single-use steps, record the concrete rationale in `merged_decisions[]`.
5. **풀스택 기능 선택 매트릭스 (선택 선언)**:
   - `hooks` (`modes[]`, `purpose`): Add only when lifecycle enforcement must run automatically outside explicit skill invocation (`session-start`, `prompt-submit`, `stop`, `pre-tool`, `post-tool`). Remember that some host environments only forward a subset of lifecycle events.
   - `always_on` (`summary`, `rules[]`, `max_bytes`): Add only for short session-wide invariants that every turn must obey; keep well under `24000` bytes (prefer `< 4000` bytes) to protect context windows and host rule caps.
   - `agents[]` (`id`, `description`, `role`, `disallowed_tools`): Add for isolated review, auditing, or read-only delegation; always use portable `model: inherit` and `disallowedTools` (never host-specific `tools:` allowlists), and note that hosts with `supports_agents: false` omit `agents/`.
   - `user_only_skills[]` (`id`, `description`, `instructions`): Add for explicit user-invoked slash toggles or dangerous operations that the model must never auto-trigger (`user-only: true` in source).
6. **보안과 권한 경계**:
   - Mutating scripts (installers, releasers, migrators) must default to `--dry-run` or read-only checks and require explicit `--apply` / confirmation flags.
   - Never persist credentials, private session logs, or local machine paths inside tracked files.
7. **관측 가능성과 스키마 계약**:
   - Every inter-step handoff artifact and gate output must declare a JSON Schema under `schemas/*.schema.json`.

## 2. 도메인별 서비스 설계 카탈로그 (4대 아키텍처 패턴)

| 도메인 유형 | 권장 워크플로 분할 | 필수 결정적 게이트·스키마 | 보안·롤백 경계 |
|---|---|---|---|
| 코드·정적 분석·빌드 | `analyze` / `fix-verify` / `release` | AST·참조·보안 불변식 게이트 + `gate-report.schema.json` | 쓰기 단계 뒤 반드시 회귀 시험 게이트 배치, 실패 시 직전 단계 복귀 |
| 문서·데이터 변환 | `extract` / `validate` / `transform` | 입력/출력 계약 JSON Schema + 인코딩·무결성 검사 게이트 | 원본 파일 불변 보존, 스키마 위반 시 변환 중단(`abort`) |
| 외부 도구·설치·운영 | `status` / `plan-dryrun` / `apply` | 상태 비교·설정 스키마·권한 점검 게이트 | 기본 `--dry-run`, `--apply` 명시 시에만 반영, 실패 시 원상 복구 |
| 멀티에이전트 리뷰·창작 | `draft` / `review` / `verify` | 역할 격리(`disallowedTools`) + 독립 대조·출력 규격 게이트 | 읽기 전용 리뷰어 에이전트 분리, `always-on`은 핵심 불변 규칙만 `< 4KB` 유지 |

## 3. 흔한 설계 안티패턴 대조표 (Bad vs Good)

| 안티패턴 (Bad) | 문제점 | 장인 설계 (Good) |
|---|---|---|
| 라우터에 절차와 예시를 직접 서술 | 매 세션 상시 토큰 폭증, 분기 오판 | 라우터는 30줄 이내 분기표만 유지, 절차는 플레이북에 격리 |
| `pass_condition: "파일이 100줄 이하여야 함"` + `script_gate: false` | 에이전트가 눈대중으로 통과 판정 | `script_gate: true` + `scripts/gate_*.py`로 종료 코드 `0/1` 강제 |
| 워크플로 1개에서만 쓰는 `modules/*.md` 분리 | 불필요한 점프와 파일 파편화 | 단일 사용 절차는 플레이북에 인라인하고 `merged_decisions`에 기록 |
| 모듈 안에서 다른 모듈/원칙 `.md`를 연쇄 참조 | 2홉 이상 체인에서 에이전트가 누락 읽기 | 모든 참조를 플레이북에서 1홉 리프로 평탄하게 선언 |
| `on_fail_goto` 미기재 또는 없는 단계 지목 | 실패 시 무한 재시도나 무시 진행 | 모든 단계에 정확한 복귀 대상(`S1` 등) 또는 `"abort"` 명시 |
| 코어 문서에 특정 호스트/모델/도구명 직접 기재 | 다른 환경으로 이식 시 지시 충돌 | 중립 역할명으로 서술하고 차이는 `hosts/*.json`에 데이터화 |
| 모든 워크플로를 파일럿 검증 없이 일괄 생성 | 첫 스키마/경로 결함이 N배 복제됨 | 파일럿 1개를 실제 실행·변이 시험 통과 후 1개씩 팬아웃 |
| `hooks`만 선언하고 실행기·매처·폴백 미설계 | 런타임 무음 실패 또는 호스트 검증 탈락 | `hooks/hook.py` 구현 + 이벤트별 래핑 규약 + 계약 시험 동시 작성 |

## 4. 검증 전 최종 자가 점검

Before running the blueprint gate and presenting the 6-column table to the user, verify:
- Every declared `module` and `principle` is referenced by at least one workflow (and every `module` by 2+ workflows when the blueprint has 2+ workflows).
- Every `on_fail_goto` points to the current step, an earlier step, or `"abort"` (never forward), and every mutating or schema-producing step has a deterministic script gate at or after it.
- Each workflow stays within `<= 8` steps and `worst_path_est_tokens <= 8000` so every session path remains compact.
- Every `script_path` starts with `scripts/` and ends with `.py`; every `schema_path` starts with `schemas/` and ends with `.json`.
- Every `user_only_skills[].id` is unique and distinct from `plugin.name`.
- No host, vendor model, or host-specific tool identifiers appear anywhere in blueprint prose.

Return to the calling playbook step, execute the blueprint validation gate, and obtain user confirmation before scaffolding files.
