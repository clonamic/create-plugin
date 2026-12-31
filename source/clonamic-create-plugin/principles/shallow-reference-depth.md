---
name: 얕은 참조 깊이
kind: principle
when: Structuring router, playbook, module, and principle links so agents read every required file completely without cascading misses.
---

# 얕은 참조 깊이

Keep document references wide and shallow with a maximum chain depth of one hop from a playbook.

## 기준

- Allowed directed reference edges:
  - Router (`skills/<plugin>/SKILL.md`) -> Playbooks (`playbooks/*.md`) only.
  - Playbook (`playbooks/*.md`) -> Modules (`modules/*.md`), Principles (`principles/*.md`), Schemas (`schemas/*.json`), Scripts (`scripts/*.py`).
- Forbidden edges:
  - Router -> Modules or Principles directly (bypasses playbook structure).
  - Modules -> other markdown files (creates 2-hop chains agents skip).
  - Principles -> other markdown files (principles must be self-contained leaves).
  - Playbook -> Playbook cycles or unindexed hidden files.
- Every file under `playbooks/`, `modules/`, `principles/`, `schemas/`, and top-level `scripts/*.py` must be reachable from the router; unreachable files are defects, not reserves.
