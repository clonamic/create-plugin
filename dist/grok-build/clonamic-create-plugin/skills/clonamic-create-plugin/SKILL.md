---
name: clonamic-create-plugin
description: Route plugin engineering requests (create, extend, audit/refactor, build/verify wrappers, install, evals, Rust benchmark/build, RSI, patch release) to one playbook. Use whenever authoring, auditing, verifying, installing, optimizing, or releasing an agent plugin.
---

# clonamic-create-plugin 라우터

Classify the request and open one playbook below. Paths are relative to the plugin root.

| 작업 | 분류 조건 | 플레이북 |
|---|---|---|
| 빌드·검증 | Build wrappers; verify refs, hygiene, CLI validators, publish scope | `playbooks/build-verify.md` |
| 신규 제작 | Design and build a new plugin via blueprint + pilot-first flow | `playbooks/create.md` |
| 기능 확장 | Add a playbook, module, principle, gate, schema, or host wrapper | `playbooks/extend.md` |
| 감사·개편 | Audit or refactor a monolithic, legacy, or thin markdown plugin | `playbooks/audit-refactor.md` |
| 환경 설치 | Check status, install, update, or uninstall bundles across hosts | `playbooks/install.md` |
| 행동 평가 | Scaffold, validate, or self-check eval cases and graders | `playbooks/eval.md` |
| 성능·Rust | Benchmark gate latency, scaffold/build Rust crates, verify parity | `playbooks/rustify.md` |
| 자가 개선 | Run baseline-gated RSI cycles with corpus probing | `playbooks/improve.md` |
| 패치 배포 | Bump `0.1.x`, sync wrappers/changelog, tag, push, and release | `playbooks/release.md` |

## 규칙

- Read the matched playbook fully before opening modules, principles, or running scripts.
- Disambiguate: new repo→`create`; add unit→`extend`; refactor legacy→`audit-refactor`; check only→`build-verify`; bump/tag/push→`release`; latency/Rust→`rustify`; general RSI→`improve`.
- Multi-category: run the upstream playbook first; never advance past a non-zero gate exit.
