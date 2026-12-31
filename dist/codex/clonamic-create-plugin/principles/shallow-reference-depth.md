---
name: 얕은 참조 깊이
kind: principle
when: Structuring router, playbook, module, and principle links so agents read every required file completely without cascading misses.
---

# 얕은 참조 깊이

Keep plugin documentation wide and shallow with a strict maximum hop depth of one from any playbook. Deep multi-hop chains cause agents to skim or skip downstream documents silently.

## 허용·금지 방향 그래프

| 출발 노드 | 허용 도착 노드 (Depth `<= 1`) | 금지 도착 노드 |
|---|---|---|
| Router (`skills/<plugin>/SKILL.md`) | `playbooks/*.md` only | `modules/*.md`, `principles/*.md`, inline procedures |
| Playbook (`playbooks/*.md`) | `modules/*.md`, `principles/*.md`, `schemas/*.json`, `scripts/*.py` | Other `playbooks/*.md` (`PLAYBOOK_CHAIN`), `..` parent traversal (`PATH_ESCAPE`) |
| Module (`modules/*.md`) | Self-contained leaf (no `.md` links) | Any `.md` file (`DEPTH_EXCEEDED`), broken paths |
| Principle (`principles/*.md`) | Self-contained leaf (no `.md` links) | Any `.md` file (`DEPTH_EXCEEDED`), broken paths |

## 판단 기준

1. **도달성 불변식 (Zero Orphans)**: Every file under `playbooks/`, `modules/`, `principles/`, `schemas/`, top-level `scripts/*.py`, and `scripts/lib/*.py` must be reachable from the router (or imported by active `scripts/*.py` / `hooks/*.py`). Unreachable files are defects, never "reserved for later".
2. **경로 봉쇄 (`PATH_ESCAPE`)**: Every reference inside `source/<plugin>/` must resolve strictly inside that plugin's own root directory. Parent traversal (`../`) is forbidden even if the external target exists.
3. **공유 절차 승격**: If Playbook A needs part of Playbook B, never link A -> B (`PLAYBOOK_CHAIN`). Extract the shared procedure into a leaf `modules/<shared>.md` and reference it directly from both A and B.
4. **평탄한 목록 선언**: List every module, principle, schema, and script needed by a step directly inside that playbook step so an agent loading the playbook sees its full dependency set immediately.

## 예외 경계

- Code fences with non-shell languages (such as JSON or diagram examples) and glob placeholders (`playbooks/*.md`, `<repo>`) are documentation illustrations, not concrete file edges.
- Auxiliary assets under `assets/` (such as host templates or Rust crates) are validated by dedicated parity/build checks rather than requiring direct markdown links from every playbook step.
