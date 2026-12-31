---
name: clonamic-create-plugin
description: Route plugin engineering requests—creating a new plugin, extending or auditing an existing plugin, building and validating multi-host wrappers, installing locally, scaffolding behavior evals, benchmarking Rust upgrades, running RSI self-improvement, or cutting patch releases—to the matching playbook. Use whenever building, refactoring, verifying, installing, optimizing, or releasing an agent plugin.
---

# clonamic-create-plugin 라우터

Classify the request and open exactly one playbook below. Do not execute inline ad-hoc steps from this file; every procedure, gate command, and failure rollback path lives in the selected playbook. Paths are relative to the plugin root.

| 작업 종류 | 언제 여는가 | 플레이북 |
|---|---|---|
| 래퍼 빌드·정적 검증 | Build multi-host wrappers, check broken references, orphan files, reference depth, host hygiene, CLI validation, or publish scope | `playbooks/build-verify.md` |
| 새 플러그인 제작 | Design and build a new service-grade plugin from scratch via validated blueprint and pilot-first workflow | `playbooks/create.md` |
| 기존 플러그인 확장 | Add a new playbook, module, principle, gate script, schema, or host wrapper to an existing plugin | `playbooks/extend.md` |
| 기존 플러그인 감사·개편 | Audit a monolithic, legacy, or thin markdown plugin and migrate it into the structured gate architecture | `playbooks/audit-refactor.md` |
| 다중 호스트 설치·점검 | Check installation status or install, update, and uninstall built bundles across configured hosts | `playbooks/install.md` |
| 행동 평가 스캐폴딩 | Scaffold, validate, and self-check deterministic behavioral eval cases and transcript graders | `playbooks/eval.md` |
| 게이트 성능 실측·Rust 전환 | Benchmark gate latency, scaffold a zero-dependency Rust crate, and verify golden output parity | `playbooks/rustify.md` |
| 자가 회귀 개선 (RSI) | Run baseline-gated self-improvement cycles with read-only corpus probing and regression checks | `playbooks/improve.md` |
| 패치 버전 릴리스·푸시 | Bump patch version (0.1.x), synchronize changelog and wrappers, verify hygiene, tag, push, and publish releases | `playbooks/release.md` |

## 라우팅 규칙

- Open the matched playbook in full before reading any module, principle, or running any script.
- If a request spans two categories, run the upstream playbook first and pass its verified artifacts to the next playbook.
- Never skip a script gate inside a playbook; a non-zero exit code blocks progression until fixed.
