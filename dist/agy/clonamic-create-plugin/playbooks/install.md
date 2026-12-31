---
name: 다중 호스트 로컬 설치와 상태 점검
kind: playbook
when: Inspect installation status or install, update, or uninstall a built plugin across configured hosts using each host's official mechanism.
---

# 다중 호스트 로컬 설치와 상태 점검

Always inspect drift and run a dry-run plan first. Never touch host configuration directories outside the repository without explicit confirmation.

## S1. 환경 탐지와 드라이런 계획 생성

- Trigger: Request to check installed status, install, update, or uninstall the plugin locally.
- Modules and principles: `modules/host-wrapper-spec.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/build_wrappers.py --repo <repo> --check --json
python3 <plugin-root>/scripts/host_install.py --repo <repo> --action status --json
python3 <plugin-root>/scripts/host_install.py --repo <repo> --action <install|update|uninstall> --dry-run --json
```

- Pass condition: `build_wrappers.py --check` exits `0` (no stale `dist/`), installed host CLIs are detected, and the dry-run JSON lists exact commands, target paths, and rollback commands.
- On failure (`exit 1`): Rebuild `dist/` first via `build_wrappers.py --repo <repo>` or resolve missing host prerequisites, then re-run **S1**.

## S2. 되돌림 확인

- Trigger: Action modifies local host state (`install`, `update`, or `uninstall`). Skip for read-only `status` checks.
- Procedure: Present the dry-run target hosts, version, exact commands, and rollback commands to the user. Wait for explicit confirmation (unless already covered in confirmed `할 일`).
- Pass condition: User approves the target host list and rollback plan.
- On failure (user declines): Stop without modifying local host directories and report the dry-run plan.

## S3. 적용과 사후 상태 검증

- Trigger: **S2** confirmed.
- Modules and principles: `modules/host-wrapper-spec.md`.
- Gate commands:

```bash
python3 <plugin-root>/scripts/host_install.py --repo <repo> --action <install|update|uninstall> --apply --json
python3 <plugin-root>/scripts/host_install.py --repo <repo> --action status --json
```

- Pass condition: Every targeted host command exits `0` and post-apply `status` confirms the expected installed version (or clean removal).
- On failure (`exit 1`): Stop immediately, report which host failed, and output the rollback commands for any already-modified host.

## 보고

보고에는 대상 호스트별 적용 결과, 설치된 버전과 `VERSION` 일치 여부, 사후 상태 확인 결과, 되돌리기 명령을 평문 한국어로 적는다.
