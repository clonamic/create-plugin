---
name: 패치 버전 릴리스와 태그·푸시
kind: playbook
when: Cut a patch release (0.1.0, 0.1.1, ...), synchronize VERSION, CHANGELOG.md, and multi-host dist/ wrappers, verify publish and git history hygiene, and push tags and GitHub releases.
---

# 패치 버전 릴리스와 태그·푸시

Bump only the third segment (patch: `MAJOR.MINOR.PATCH+1`), verify every gate and test after the bump, and never leave AI attribution traces in commits, tags, or release notes.

## S1. 패치 버전 갱신과 래퍼 동기화

- Trigger: Ready to publish a verified initial release (`0.1.0`) or increment patch after an accepted RSI/feature cycle (`0.1.1`, `0.1.2`...).
- Modules and principles: `modules/host-wrapper-spec.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/release_helper.py --bump-patch --repo <repo> --note "<change-summary>" --json
python3 <plugin-root>/scripts/release_helper.py --check --repo <repo> --json
```

- Pass condition: `VERSION` matches the top heading of `CHANGELOG.md`, every built manifest in `dist/` and marketplace entry carries the same version, and git author identity is a verified human account. (For the very first `0.1.0` release, skip `--bump-patch` and run `--check`.)
- On failure (`exit 1`): Fix `VERSION`, `CHANGELOG.md`, or `dist/` drift and re-run **S1**.

## S2. 전체 정적 게이트·시험·공개 범위 최종 확인

- Trigger: **S1** exits `0`.
- Modules and principles: `principles/code-over-prose-gates.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/gate_graph.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_core_hygiene.py --repo <repo> --json
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --check --json
python3 <plugin-root>/scripts/gate_dist_validate.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_publish.py --repo <repo> --json
python3 -m unittest discover -s <repo>/tests -v
```

- Pass condition: Every gate exits `0` and 100% of unit/integration/mutation tests pass after the last file modification.
- On failure (`exit 1`): Fix findings in source, rebuild wrappers, and re-run from **S1**.

## S3. 커밋·주석 태그·푸시·GitHub 릴리스 발행

- Trigger: **S2** exits `0` and push/release is authorized.
- Procedure: Follow the user's git commit skill (verify identity, strip any AI trailers/footers, scan unpushed commits before push). Create the commit, create annotated tag `v<VERSION>`, push branch and tag to `origin`, extract clean notes via `release_helper.py --notes`, and publish the GitHub release.
- Gate command:

```bash
python3 <plugin-root>/scripts/release_helper.py --notes --repo <repo> --version <VERSION>
```

- Pass condition: Commit, tag `v<VERSION>`, remote push, and GitHub release all succeed with zero AI attribution traces.
- On failure (`exit 1`): Do not force-push; stop and report the exact failure to the user.

## 보고

보고에는 발행한 버전과 태그, 푸시·릴리스 URL, 통과한 게이트·시험 수와 AI 흔적 검사 결과를 평문 한국어로 적는다.
