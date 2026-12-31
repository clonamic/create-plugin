---
name: 래퍼 빌드와 정적 검증
kind: playbook
when: Build multi-host wrapper packages from source/ and hosts/, or verify references, orphans, depth limits, core hygiene, host CLI validators, and publish coverage.
---

# 래퍼 빌드와 정적 검증

Run every gate in order against the target plugin repository (`<repo>`). Do not proceed to the next step while the current step exits non-zero.

## S1. 코어 정합성 검사

- Trigger: Any change under `source/` or an explicit verification request.
- Modules and principles: `principles/host-agnostic-core.md`, `principles/shallow-reference-depth.md`, `modules/host-wrapper-spec.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/gate_graph.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_core_hygiene.py --repo <repo> --json
```

- Pass condition: Both gates exit `0` with zero broken references, zero orphan files, maximum reference depth `<= 1`, valid frontmatter, budget compliance, and zero host/model/tool leakage in `source/`.
- On failure (`exit 1`): Inspect `findings[].file`, `findings[].line`, and `findings[].fix`, repair the source files, and re-run **S1**.

## S2. 다중 환경 래퍼 빌드

- Trigger: **S1** exits `0`.
- Modules and principles: `modules/host-wrapper-spec.md`.
- Schema: `schemas/host-manifest.schema.json`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --json
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --check --json
```

- Pass condition: All host declarations under `hosts/*.json` validate against `schemas/host-manifest.schema.json`, all `dist/<host>/<plugin>/` bundles and marketplace manifests build deterministically, and `--check` exits `0` with zero drift.
- On failure (`exit 1` or `exit 2`): Fix `hosts/*.json`, `VERSION`, or `source/` and re-run **S2** (if `source/` changed, return to **S1**).

## S3. 호스트 검증과 공개 범위 검사

- Trigger: **S2** exits `0`.
- Modules and principles: `principles/code-over-prose-gates.md`.
- Schema: `schemas/gate-report.schema.json`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/gate_dist_validate.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_publish.py --repo <repo> --json
python3 <plugin-root>/scripts/gate_all.py --repo <repo> --json
```

- Optional native acceleration: pass `--native-dir <bin-dir>` to `gate_all.py` after building binaries with `bench_rustify.py --build-native`.

- Pass condition: Every built host package matches `VERSION`, marketplace entries resolve to existing directories, every installed host CLI validator exits `0`, and zero secret or unignored local/private files exist.
- On failure (`exit 1`): Fix wrapper definitions in **S2** or repository hygiene/ignore rules in **S1**, then re-run from the modified step.

## 보고

보고에는 검사한 저장소, 통과한 게이트 수(실행 수/전체 수), 실제 실행한 호스트 검증기와 건너뛴 검증기, 실패 후 수정한 항목을 평문 한국어로 적는다.
