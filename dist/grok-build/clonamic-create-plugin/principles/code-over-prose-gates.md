---
name: 글보다 코드 게이트
kind: principle
when: Deciding whether a verification rule belongs in markdown prose or in a deterministic script gate.
---

# 글보다 코드 게이트

Anything checkable by counting, schema validation, path resolution, regex matching, diff comparison, or exit status must be enforced by a deterministic script—never left to prose judgment alone.

## 기준

- Reserve markdown prose for judgment calls: design trade-offs, domain modeling, naming clarity, and requirement synthesis.
- Move deterministic checks into `scripts/`: schema conformance, reference integrity, orphan detection, depth limits, forbidden identifiers, byte/line budgets, manifest version parity, build drift, and publish hygiene.
- Every gate script emits machine-readable JSON (`--json`), returns exit code `0` on pass, `1` on check failure with exact `file:line` and concrete `fix` guidance, and `2` on usage or runtime error.
- Treat a failing gate as a hard stop: never rationalize past exit code `1`.
