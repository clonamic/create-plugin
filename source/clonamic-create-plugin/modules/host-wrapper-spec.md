---
name: 다중 환경 래퍼 규격
kind: module
when: Defining hosts/*.json declarations, generating dist/<host>/<plugin>/ bundles, or keeping manifests and marketplaces synchronized across hosts.
---

# 다중 환경 래퍼 규격

Keep `source/<plugin>/` completely host-agnostic. Encode every host-specific manifest layout, hook wire format, always-on rule destination, subagent capability flag, user-only skill transform, adapter script, and marketplace format declaratively under `hosts/<host>.json` and `hosts/<host>/`.

## 1. 저장소 단일 원천 경계

- `VERSION`: Single semantic version (`MAJOR.MINOR.PATCH`) at repository root. Never hardcode `version` inside `source/<plugin>/plugin.json`; the wrapper builder injects `VERSION` into every built manifest and marketplace entry.
- `source/<plugin>/plugin.json`: Core metadata (`name`, `description`, `author`, `license`, `keywords`, optional `hooks[]`). Multiple plugins may coexist under `source/<plugin-a>/` and `source/<plugin-b>/` in a monorepo; the builder emits all of them consistently.
- `hosts/<host>.json`: Schema-validated host declaration (`schemas/host-manifest.schema.json`) containing:
  - `host`, `display_name`, `checked` (verified CLI version and date).
  - `manifest`: `path` (host manifest relative path) and `fields` (allowlist copied from core metadata + `VERSION`).
  - `marketplace` (optional): `path` and `format` (one of the schema formats declared in `schemas/host-manifest.schema.json`).
  - `supports_agents` (default `true`): When `false`, `agents/` is automatically omitted from the built bundle so incompatible loaders never choke.
  - `always_on` (optional): Target `path` (e.g., `rules/AGENTS.md`) and `max_bytes` cap (e.g., `24000` bytes).
  - `hooks` (optional): `config` file path, `root` JSON key template (`"hooks"` or `"{plugin}"`), `wrap` mode (`"always"` vs `"matcher-only"`), `command` template (`{mode}` placeholder), and `events` mapping (`{event, matcher?}`).
  - `extra` (optional): `{dest_rel: src_rel_under_hosts}` for host runtime adapters (such as a server plugin `index.js`).
  - `skill.user-only`: Either frontmatter rewrite keys (e.g., `disable-model-invocation: true`) or a generated sidecar file (`path`, `text`).
  - `tools`, `detect`, `validate`, `install`: Used for leakage scanning, host CLI validation, and official installation plans.
- `dist/<host>/<plugin>/`: Strictly deterministic build output. Never hand-edit `dist/`; always regenerate via the wrapper builder and prove zero drift via `--check`.

## 2. 결정적 래퍼 빌드 변환 규칙

1. **클린 복사**: Copy `source/<plugin>/` to `dist/<host>/<plugin>/`, excluding `plugin.json`, `__pycache__/`, `*.pyc`, `*.pyo`, and `.DS_Store`. Remove stale host directories under `dist/` that no longer exist in `hosts/*.json`.
2. **법적 고지 포함**: Copy root `LICENSE` (and `NOTICE` if present) into every built bundle so standalone installations outside the repository carry license files.
3. **매니페스트 생성**: Write only `manifest.fields` to `manifest.path`. Never place an extra root `plugin.json` in bundles whose host loader treats a root manifest with `$schema` as conflicting with hooks.
4. **상시 규칙 매핑 (`always-on.md`)**:
   - If the host declares `always_on.path`, move `always-on.md` to that exact destination and enforce `stat().st_size <= always_on.max_bytes`.
   - If the host relies on a runtime server adapter, keep `always-on.md` inside the bundle so the adapter injects it once per session.
5. **서브에이전트 필터링 (`agents/`)**:
   - Keep `agents/*.md` only when `supports_agents` is `true`; remove `agents/` completely when `supports_agents` is `false`.
   - Every subagent file must use portable `model: inherit` (or portable tier alias) and `disallowedTools:` instead of host-specific `tools:`.
6. **훅 설정 변환 (`hooks`)**:
   - Map only modes declared in both `source/<plugin>/plugin.json` (`hooks[]`) and `host.hooks.events`.
   - For `wrap: "matcher-only"`, emit bare handler objects when no `matcher` is configured, and wrap in `{"matcher": ..., "hooks": [handler]}` whenever a `matcher` is required (tool-use hooks must always carry `"matcher": ".*"` so strict validators never report dead handlers).
   - For `wrap: "always"`, wrap every event entry in `{"hooks": [handler]}` (with `matcher` when specified).
   - Never emit empty hook files; validate non-empty root keys and valid JSON in post-build checks.
7. **사용자 전용 스킬 변환 (`user-only: true`)**:
   - Replace `user-only: true\n` in `skills/*/SKILL.md` frontmatter using `skill.user-only.frontmatter` and generate `skill.user-only.file` sidecars where declared.
   - Post-build validation must reject any unconverted `user-only: true` marker or missing sidecar.
8. **추가 어댑터와 스캐폴드 템플릿 동기화**:
   - Copy all `extra` assets (and syntax-check `.js`/`.mjs` via `node --check` when available).
   - If the plugin bundles `assets/hosts/` for scaffolding new repositories, enforce **bidirectional** byte-for-byte parity between root `hosts/` and `source/<plugin>/assets/hosts/` (no drift and no stale leftover files).
9. **마켓플레이스와 모노레포 지원**:
   - Emit root marketplace manifests listing every plugin in `source/` with matching `VERSION` and verified `./dist/<host>/<plugin>` relative paths.

## 3. 호스트별 대표 함정 체크리스트

- **매니페스트 충돌**: A root `plugin.json` alongside a dotted host manifest directory can silently disable hook loading on strict loaders.
- **미지원 이벤트 무음 탈락**: Some hosts only dispatch tool-use and stop events, ignoring session-start or prompt-submit; document critical invariants in `always-on.md` or router skills when universal coverage is needed.
- **도구 훅 매처 누락**: Tool interception events without an explicit `matcher` + `hooks` list pass JSON parsing yet execute zero handlers at runtime.
- **독립 실행 경로 가정**: Standalone installed bundles run from a host cache directory outside the git repository; scripts must resolve `schemas/` and `assets/` relative to `Path(__file__)`, never `Path.cwd()`.
- **명시적 신뢰 및 제거 잔여물**: Hosts requiring `--trust` on install or leaving enabled arrays in user config files on uninstall must be surfaced transparently in install plans and rollback notes.

Return to the calling playbook step once builds, `--check` in-memory SHA-256 verification, and installed host CLI validators all exit `0`.
