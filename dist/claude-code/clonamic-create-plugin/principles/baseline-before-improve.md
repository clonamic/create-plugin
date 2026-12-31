---
name: 개선 전 기준선 실측
kind: principle
when: Before claiming any performance gain, behavioral improvement, or self-improvement pass on a plugin.
---

# 개선 전 기준선 실측

Never accept an optimization, prompt rewrite, or structural change on intuition alone. Measure a deterministic baseline first, apply one minimal change, and compare before-and-after metrics.

## 기준

- Capture baseline metrics in JSON before editing (`tests_passed`, `gate_findings`, `router_bytes`, `total_gate_p95_ms`, and eval pass rate when available).
- Change one hypothesis per cycle so metric movement has a clear cause.
- Reject and revert any change that introduces even a single test or gate regression, or fails to improve the target metric.
- Record the measured delta in the changelog or baseline history once accepted.
