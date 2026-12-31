---
name: clonamic-create-plugin
description: Route plugin engineering requests (create, extend, audit/refactor, build/verify multi-host wrappers, install, eval scaffold, Rust benchmark/upgrade, RSI self-improvement, patch release) to the matching playbook. Use whenever authoring, refactoring, verifying, installing, optimizing, or releasing an agent plugin.
---

# clonamic-create-plugin 라우터

Classify the request and open one playbook below. Keep all procedures and gates inside the selected playbook. Paths are relative to the plugin root.

| 작업 종류 | 언제 여는가 | 플레이북 |
|---|---|---|
| 래퍼 빌드·정적 검증 | Build wrappers or verify refs, orphans, depth, hygiene, CLI validators, publish scope | `playbooks/build-verify.md` |
| 새 플러그인 제작 | Design and build a new plugin via validated blueprint and pilot-first flow | `playbooks/create.md` |
| 기존 플러그인 확장 | Add a playbook, module, principle, gate, schema, or host wrapper | `playbooks/extend.md` |
| 기존 플러그인 감사·개편 | Audit and refactor a monolithic, legacy, or thin markdown plugin | `playbooks/audit-refactor.md` |
| 다중 호스트 설치·점검 | Check status or install, update, and uninstall bundles across hosts | `playbooks/install.md` |
| 행동 평가 스캐폴딩 | Scaffold, validate, and self-check behavioral eval cases and graders | `playbooks/eval.md` |
| 게이트 성능 실측·Rust 전환 | Benchmark gate latency, scaffold a Rust crate, and verify parity | `playbooks/rustify.md` |
| 자가 회귀 개선 (RSI) | Run baseline-gated self-improvement cycles with corpus probing | `playbooks/improve.md` |
| 패치 버전 릴리스·푸시 | Bump patch (`0.1.x`), sync wrappers/changelog, tag, push, and release | `playbooks/release.md` |

## 라우팅 규칙

- Read the matched playbook in full before opening modules, principles, or running scripts.
- Boundary disambiguation: new repo -> `create`; adding one unit to a structured repo -> `extend`; restructuring a legacy/monolith repo -> `audit-refactor`; verify without bumping version -> `build-verify`; bump/tag/push -> `release`; gate latency benchmark/Rust -> `rustify`; general baseline-gated cycle -> `improve`.
- For multi-category requests, run the upstream playbook first and pass its verified artifacts forward.
- Never advance past a script gate returning a non-zero exit code.
