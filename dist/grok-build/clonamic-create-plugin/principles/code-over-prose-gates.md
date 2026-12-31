---
name: 글보다 코드 게이트
kind: principle
when: Deciding whether a verification rule belongs in markdown prose or in a deterministic script gate.
---

# 글보다 코드 게이트

Whenever pass or fail depends on counting, schema conformance, path resolution, AST inspection, regex matching, byte/line caps, hash diffing, or exit codes, enforce it with a deterministic script—never leave it to prose judgment.

## 역할 분담 기준

| 판단 유형 | 담당 계층 | 예시 |
|---|---|---|
| 결정적 불변식 (같은 입력 -> 같은 판정) | `scripts/*.py` (또는 Rust 바이너리) | JSON 스키마 검증, 끊긴 참조, 고아 파일, CLI 플래그 일치, 바이트/줄 예산, 시크릿 추적 차단, 버전 동기화, 빌드 드리프트 |
| 맥락·설계 판단 (트레이드오프·의도 해석) | `playbooks/*.md`, `principles/*.md` | 도메인 경계 분할, 네이밍 명확성, 파일럿 우선순위 선정, 사용자 요구사항 모호성 해소 |

## 실행 규칙

1. **종료 코드 강제**: Every gate exits `0` on pass, `1` on target failure (with `file`, `line`, stable `code`, and actionable `fix`), and `2` on invocation or runtime error.
2. **무시 금지**: Exit code `1` is a hard stop. Never rationalize ("minor warning, skipping") and never advance to the next playbook step until the gate is re-run and exits `0`.
3. **사각지대 적발 즉시 코드화**: Whenever a red-team test, corpus audit, or real host validator exposes a defect that prose failed to prevent, encode the check in a gate script and add a targeted mutation test proving the mutant is killed.
4. **가짜 게이트 금지**: A gate that checks nothing (`NotImplementedError` stub) or a test that asserts nothing (`pass`, `assert True`, `assertTrue(True)`) is worse than no gate because it fabricates confidence. Both are hard errors.

## 통과 / 실패 대조

- **실패**: Writing `"Make sure all scripts only use stdlib and every step has an On failure line"` in a playbook without a gate script.
- **통과**: Enforcing `NON_STDLIB_IMPORT` via Python AST statement scanning and `STEP_MISSING_FAILURE_PATH` per `## S<n>` block in a gate script, verified by mutation tests that inject each violation and assert `exit 1`.
