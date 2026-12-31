---
name: 다중 환경 래퍼 규격
kind: module
when: Defining hosts/*.json declarations, generating dist/<host>/<plugin>/ bundles, or keeping manifests and marketplaces synchronized across hosts.
---

# 다중 환경 래퍼 규격

Keep `source/<plugin>/` completely independent of host wrappers. All host-specific differences belong in declarative files under `hosts/<host>.json` and optional adapter assets under `hosts/<host>/`.

## 저장소 경계

- `VERSION`: Single semantic version (`MAJOR.MINOR.PATCH`). Never hardcode `version` inside `source/<plugin>/plugin.json`; the wrapper builder injects it into every host manifest and marketplace entry.
- `source/<plugin>/plugin.json`: Core metadata (`name`, `description`, `author`, `license`, `keywords`). Plugin names use `[a-z0-9-]` only (no dots, spaces, or reserved prefixes).
- `hosts/<host>.json`: Declares `host`, `display_name`, `checked`, `manifest` (`path`, `fields`), optional `marketplace` (`path`, `format`), `tools` (used by hygiene checks to detect leakage), `detect`, optional `validate`, `skill.user-only`, optional `extra` files, and `install`.
- `dist/<host>/<plugin>/`: Deterministic generated output. Never hand-edit files inside `dist/`; always regenerate with the wrapper builder and verify zero drift via `--check`.

## 래퍼 생성 규칙

1. Copy `source/<plugin>/` into `dist/<host>/<plugin>/`, skipping `plugin.json`, `__pycache__`, and `.DS_Store`.
2. Copy root `LICENSE` (and `NOTICE` if present) into each built bundle so standalone installs carry license terms.
3. Emit the host manifest at `manifest.path` containing only `manifest.fields` populated from core metadata plus `VERSION`. Do not place a root `plugin.json` inside host bundles whose loader conflicts with it.
4. Copy every `extra` entry (`dest: src`) from `hosts/` into the built bundle (for example, a server-side plugin adapter entrypoint).
5. Transform skills marked `user-only: true` according to `skill.user-only`: either rewrite frontmatter keys or write the declared sidecar file inside the skill directory.
6. Emit every declared root marketplace file pointing cleanly at `./dist/<host>/<plugin>` using the format declared by the host.

Return to the calling playbook step once wrapper declarations and build outputs satisfy the gate.
