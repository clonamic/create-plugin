# clonamic-create-plugin

서비스 수준의 정교함과 고성능을 목표로 에이전트 플러그인을 설계·제작·확장·개편·검증·설치·평가·최적화·자가 회귀 개선(RSI)·릴리스하는 플러그인입니다.

단일 코어 원본(`source/clonamic-create-plugin/`)을 유지하면서 5개 환경(`claude-code`, `codex`, `agy`, `opencode`, `grok-build`) 래퍼 꾸러미(`dist/<환경>/clonamic-create-plugin/`)와 마켓플레이스를 결정적으로 빌드합니다.

## 아키텍처

- **라우터 1개 (`skills/clonamic-create-plugin/SKILL.md`)**: 요청을 작업 종류별 플레이북으로 분기합니다. 절차는 적지 않습니다.
- **플레이북 9개 (`playbooks/`)**: `build-verify`, `create`, `extend`, `audit-refactor`, `install`, `eval`, `rustify`, `improve`, `release`. 단계마다 분기 조건, 호출 모듈·원칙, 결정적 코드 게이트, 실패 복귀 경로(`On failure`)를 선언합니다.
- **공용 모듈 4개 (`modules/`) · 판단 원칙 7개 (`principles/`)**: 두 곳 이상에서 재사용되는 절차와 기준을 1단계 깊이의 리프 문서로 유지합니다.
- **JSON 스키마 6개 (`schemas/`) · Python 3.12+ 게이트 CLI 10개 (`scripts/`)**: 외부 의존성 없이 참조 무결성, 고아 파일, 참조 깊이(`<= 1`), 호스트/모델/도구 고유명 누출, 설계표 6칸·실패 복구·예산 규칙, 5개 환경 래퍼 빌드 드리프트, 호스트 CLI 검증, 공개 범위, 행동 평가 채점기, Rust 실측·동등성, RSI 정량 회귀 차단, 패치 릴리스 정합성을 종료 코드(`0` 통과 / `1` 실패 / `2` 오류)와 JSON 리포트로 강제합니다.

## 설치 (공식 방식)

```bash
# 드라이런 및 상태 확인
python3 source/clonamic-create-plugin/scripts/host_install.py --repo . --action status
python3 source/clonamic-create-plugin/scripts/host_install.py --repo . --action install --dry-run

# Claude Code (마켓플레이스)
claude plugin marketplace add .
claude plugin install clonamic-create-plugin@clonamic-create-plugin

# Codex (마켓플레이스)
codex plugin marketplace add .
codex plugin add clonamic-create-plugin@clonamic-create-plugin

# Antigravity (agy)
agy plugin install ./dist/agy/clonamic-create-plugin

# OpenCode (v2.5+)
mkdir -p ~/.config/opencode/plugins
cp -R ./dist/opencode/clonamic-create-plugin ~/.config/opencode/plugins/clonamic-create-plugin

# Grok Build
grok plugin install ./dist/grok-build/clonamic-create-plugin --trust
grok plugin enable clonamic-create-plugin
```

## 검증과 RSI 자가 개선

```bash
S=source/clonamic-create-plugin/scripts
python3 "$S/gate_graph.py" --repo .
python3 "$S/gate_core_hygiene.py" --repo .
python3 "$S/build_wrappers.py" --repo . --check
python3 "$S/gate_dist_validate.py" --repo .
python3 "$S/gate_publish.py" --repo .
python3 "$S/release_helper.py" --check --repo .
python3 -m unittest discover -s tests -v
```
