# clonamic-create-plugin

서비스 수준의 정교함과 고성능을 목표로 에이전트 플러그인을 설계·제작·확장·개편·검증·설치·평가·최적화·자가 회귀 개선(RSI)·릴리스하는 플러그인입니다.

단일 코어 원본(`source/clonamic-create-plugin/`)을 유지하면서 5개 환경(`claude-code`, `codex`, `agy`, `opencode`, `grok-build`) 래퍼 꾸러미(`dist/<환경>/clonamic-create-plugin/`)와 마켓플레이스를 결정적으로 빌드합니다.

## 아키텍처

- **초경량 라우터 1개 (`skills/clonamic-create-plugin/SKILL.md`)**: 26줄·1,865B(Claude Code 실측 상시 약 126토큰)로 요청을 작업 종류별 플레이북으로 분기합니다. 절차는 적지 않습니다.
- **플레이북 9개 (`playbooks/`)**: `build-verify`, `create`, `extend`, `audit-refactor`, `install`, `eval`, `rustify`, `improve`, `release`. 단계마다 분기 조건, 호출 모듈·원칙, 결정적 코드 게이트, 실패 복귀 경로(`On failure`)를 선언합니다.
- **공용 모듈 4개 (`modules/`) · 판단 원칙 7개 (`principles/`)**: 7축 서비스 설계 명세, 4대 도메인 아키텍처 설계 카탈로그(코드 분석·문서 변환·외부 자동화·멀티에이전트 리뷰), 안티패턴 대조표, 풀스택 래퍼 규격, 호스트별 함정 체크리스트를 1단계 깊이 리프 문서로 제공합니다.
- **설계표 심층 감사 및 풀스택 스캐폴더 (`scripts/gate_blueprint.py`, `scripts/scaffold_plugin.py`, `scripts/audit_plugin.py`)**:
  - 5종 아키텍처 심층 감사(순방향 롤백 교착, 무검증 상태 변경, 미검증 스키마 계약, 8단계 초과 모놀리스, 설계표 호스트·모델·도구 누출)와 0~100 정량 설계 성숙도 점수를 검증합니다.
  - 신규 플러그인마다 파일럿 우선 절차로 훅 실행기(`hooks/hook.py`), 상시 규칙, 서브에이전트, `user-only` 스킬, 스키마 기반 게이트, 자체 병렬 마스터 게이트(`scripts/gate_all.py`), 워크플로별 스키마 변이·계약 테스트까지 일괄 생성합니다.
  - `audit_plugin.py --emit-blueprint`로 레거시 플러그인을 검증 통과 설계표로 자동 변환합니다.
- **보안 불변식 및 컨텍스트 토큰 예산 게이트 (`scripts/gate_core_hygiene.py`, `scripts/gate_all.py`)**:
  - `shell=True`, `os.system`/`os.popen`, 내장 `eval`/`exec`, 기계별 홈 경로 하드코딩을 정적 차단합니다.
  - 라우터 + 상시 규칙 + 플레이북 + 참조 리프 합산 최악 경로 토큰 예산(`worst_path_est_tokens <= 8000`)을 Python·Rust 정수 동등 알고리즘으로 감시합니다.
  - `gate_dist_validate.py`와 `gate_all.py`가 외부 호스트 검증기와 6종 정적 게이트를 `ThreadPoolExecutor`로 병렬 실행합니다.
- **듀얼 순수 Rust 네이티브 가속 (`assets/rust/gate-graph/`, `assets/rust/gate-hygiene/`)**:
  - 외부 크레이트 0개의 `std` 전용 Rust 바이너리 2종(`clonamic-gate-graph` 12.6배 가속, `clonamic-gate-hygiene` 8.9배 가속, 경고 0건)과 최상단 무임포트 `os.execv` 디스패처(`CLONAMIC_NO_RUST=1` 강제 Python 폴백 지원)를 제공합니다.
  - `bench_rustify.py --build-native`로 두 Rust 바이너리를 한 번에 빌드하고 Python 기준선 대비 골든 출력 동등성과 속도 배수를 자동 검증합니다.

## 설치 및 업데이트 (공식 방식)

```bash
# 5개 환경 설치 상태 확인 및 드라이런
python3 source/clonamic-create-plugin/scripts/host_install.py --repo . --action status
python3 source/clonamic-create-plugin/scripts/host_install.py --repo . --action install --dry-run

# Claude Code (마켓플레이스 설치 / 패치 갱신)
claude plugin marketplace add .
claude plugin install clonamic-create-plugin@clonamic-create-plugin
claude plugin update clonamic-create-plugin@clonamic-create-plugin

# Codex (마켓플레이스 설치 / 패치 갱신)
codex plugin marketplace add .
codex plugin add clonamic-create-plugin@clonamic-create-plugin

# Antigravity (agy)
agy plugin install ./dist/agy/clonamic-create-plugin

# OpenCode (v2.5+)
mkdir -p ~/.config/opencode/plugins
cp -R ./dist/opencode/clonamic-create-plugin ~/.config/opencode/plugins/clonamic-create-plugin

# Grok Build (명시적 신뢰 필요)
grok plugin install ./dist/grok-build/clonamic-create-plugin --trust
grok plugin enable clonamic-create-plugin
```

## 검증과 듀얼 Rust 가속 빌드

```bash
S=source/clonamic-create-plugin/scripts

# 원샷 병렬 6종 마스터 게이트 (그래프·위생·래퍼 드리프트·호스트 CLI·공개 범위·릴리스 정합성)
python3 "$S/gate_all.py" --repo . --json

# 원커맨드 듀얼 Rust 네이티브 빌드 + Python 대비 골든 동등성·속도 자동 검증
python3 "$S/bench_rustify.py" --build-native --repo . --runs 5 --json

# 듀얼 Rust 가속 적용 마스터 게이트 실행
python3 "$S/gate_all.py" --repo . --native-dir target/clonamic-bin/$(uname -s | tr A-Z a-z)-$(uname -m) --json
```
