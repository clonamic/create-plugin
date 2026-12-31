---
name: 호스트 독립 코어
kind: principle
when: Writing or reviewing any file under source/ to keep core workflows portable across all configured hosts.
---

# 호스트 독립 코어

Core workflow prose under `source/` must never depend on a specific host, vendor model name, or host-specific tool identifier.

## 기준

- Refer to host capabilities by neutral role names: "the host environment", "subagent", "question card", "todo list", "configured hosts in `hosts/*.json`".
- Never write vendor model identifiers or host-specific tool names inside `source/` markdown files; those mappings belong exclusively in `hosts/*.json`.
- Keep all scripts inside `source/` portable on standard Python 3.12+ (or an explicit dual-dispatch Rust binary with Python fallback) without host-only shell assumptions.
- When a host capability differs, encode the difference as data in `hosts/<host>.json` rather than branching by host name inside core markdown.
