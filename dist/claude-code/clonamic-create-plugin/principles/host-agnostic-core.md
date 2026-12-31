---
name: 호스트 독립 코어
kind: principle
when: Writing or reviewing any file under source/ to keep core workflows portable across all configured hosts.
---

# 호스트 독립 코어

Core workflow prose, rules, subagent specs, and scripts under `source/` must never couple to a single host environment, vendor model identifier, or host-specific tool name. Encode every host variance declaratively under `hosts/*.json` and optional adapter files under `hosts/<host>/`.

## 판단 기준

1. **중립 역할명 사용**: Refer to capabilities by role—"the host environment", "configured hosts in `hosts/*.json`", "subagent", "question card", "todo list", "always-on rule file"—never by vendor product names or tool IDs.
2. **모델 추상화**: In subagent specs (`agents/*.md`), use only portable aliases (`inherit`, `flash_lite`, `flash`, `pro`) and describe required capability tiers in prose rather than hardcoding vendor model strings.
3. **권한 제한의 이식성**: Restrict subagents via portable `disallowedTools:` plus explicit body instructions ("inspect strictly read-only"), never host-only `tools:` allowlists.
4. **런타임 이식성**: Write core scripts in Python 3.12+ standard library only (no `pip` packages, no host-specific shell aliases), or ship a compiled native binary behind a transparent Python fallback.
5. **상시 규칙 중립성**: `source/<plugin>/always-on.md` is part of the core and undergoes the exact same host/model/tool leakage scan as playbooks and skills.

## 통과 / 실패 대조

| 구분 | 실패 예 (Core Leakage) | 통과 예 (Host-Agnostic Core) |
|---|---|---|
| 도구 호출 지시 | "Call the host's interactive prompt tool by its vendor API name." | "Present a multiple-choice question card if the host supports it, otherwise list numbered choices in plain text." |
| 훅 경로 분기 | "Put hooks in host-X config format inside the playbook." | "Declare hook modes in `plugin.json`; let `hosts/*.json` emit each host's wire format." |
| 서브에이전트 모델 | `model: <vendor-model-id>` + `tools: [Read]` | `model: inherit` + `disallowedTools: [write_file]` |
| 설치 안내 | Hardcoding one host's cache directory inside core markdown | Delegating install/update plans to `host_install.py` reading `hosts/*.json` |

## 예외 경계

- Concrete host names, manifest paths, CLI commands, and wire schemas belong strictly in `hosts/*.json`, `hosts/<host>/`, root `README.md`, `CHANGELOG.md`, and `tests/`.
- Inside `source/`, host-specific templates live only under `assets/hosts/` (data files synchronized bidirectionally with root `hosts/`), never in markdown prose.
