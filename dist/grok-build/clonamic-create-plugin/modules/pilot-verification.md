---
name: 파일럿 끝까지 검증 절차
kind: module
when: Implementing and proving the first pilot workflow end-to-end before fanning out to remaining workflows.
---

# 파일럿 끝까지 검증 절차

Prove one complete vertical slice end-to-end—router entry, playbook, referenced modules and principles, schemas, deterministic gate scripts, real contract/mutation tests, and multi-host wrapper build—before creating workflow #2.

## 1. 파일럿 워크플로 선정 기준

1. **기반 우선**: If the plugin builds, verifies, or lints artifacts used by every other workflow (such as `build-verify`), select that foundational workflow as the pilot so every subsequent workflow immediately inherits automated verification.
2. **최고 위험 우선**: Otherwise, select the workflow exercising the trickiest integration boundary (file mutation, schema validation, hook execution, or external CLI invocation).
3. **깨끗한 라우터 경계**: During the pilot phase, list **only** the implemented pilot playbook in the router table so graph and orphan gates remain strictly `exit 0` from the very first commit.

## 2. 수직 슬라이스 5단계 완료 프로토콜

A pilot is complete only when all five checks pass **after the last edit**:

1. **실행 가능한 단위·변이 테스트 통과 (`100%`, 0 skipped)**:
   - Generated pilot tests must execute the real gate scripts (never `assertTrue(True)` or `pass`) on clean pass (`exit 0`), targeted defect (`exit 1`), and missing input (`exit 2`).
   - If the pilot declares `hooks`, execute `hooks/hook.py` across every declared mode with sample JSON stdin and assert valid output and exit status.
2. **정적 무결성 게이트 전원 통과 (`exit 0`)**:
   - Reference graph, depth `<= 1`, zero orphans, CLI flag AST cross-check, path escape check, and core hygiene (zero host/model/tool leakage, valid frontmatter, budget compliance) all return `0`.
3. **실제 대상 1회 이상 E2E 실행**:
   - Execute the pilot workflow on a real fixture or repository—never rely solely on mocked subprocess outputs—and confirm schema-valid JSON output.
4. **다중 환경 래퍼 빌드와 0-드리프트 확인**:
   - Build all declared host bundles, verify `--check` returns `0` drift, and run every locally installed host CLI validator (`--strict` where supported).
5. **독립 설치본 스모크 검증**:
   - Copy one built bundle to an isolated temporary directory outside the source repository and confirm scripts still locate bundled `schemas/` and `assets/` without broken relative paths.

## 3. 파일럿 단계에서 자주 적발되는 6대 초기 결함

Fix these in the pilot before fanning out so they never multiply across remaining workflows:
- **상대 경로 하드코딩**: Using `Path.cwd()` instead of `Path(__file__)` breaks standalone installed bundles.
- **스키마·코드 불일치**: Emitted JSON report fields drift from `schemas/*.schema.json`.
- **호스트 래퍼 제약 위반**: Hook event missing a required `matcher`, oversized `always-on.md` (> 24KB), or unsupported `agents/` left in a bundle.
- **CLI 플래그 오타**: Bash examples in the playbook pass a flag not declared via `add_argument`.
- **단일 사용 모듈 남발**: Extracting a helper module before a second workflow actually reuses it (inline until reused, or document the pending reuse clearly in the blueprint).
- **오탐(False Positive) 유발 정규식**: Overly broad regex flagging documentation examples, glob patterns, or code fences.

## 4. 팬아웃 게이트 (다음 워크플로로 넘어가는 조건)

- **Advance**: All five checks in Section 2 exit `0` with zero skipped tests and zero unresolved findings. Add workflow #2 next, then re-run the full suite before workflow #3.
- **Stop and Fix**: Any non-zero exit code, skipped test, or manual workaround halts fan-out immediately. Repair the pilot root cause, add a regression test proving the flaw is caught, and re-verify before expanding.

Return to the calling playbook step once every pilot check is green.
