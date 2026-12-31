# clonamic-create-plugin

서비스 수준의 정교함과 고성능을 목표로 에이전트 플러그인을 설계·제작·확장·개편·검증·설치·평가·최적화·자가 회귀 개선(RSI)·릴리스하는 플러그인입니다.

단일 코어 원본(`source/clonamic-create-plugin/`)을 유지하면서 5개 환경(`claude-code`, `codex`, `agy`, `opencode`, `grok-build`) 래퍼 꾸러미(`dist/<환경>/clonamic-create-plugin/`)와 마켓플레이스를 결정적으로 빌드합니다.

## 아키텍처

- **라우터 1개 (`skills/clonamic-create-plugin/SKILL.md`)**: 26줄·2,084B 초경량 라우터(Claude Code 실측 상시 ~145토큰)로 요청을 작업 종류별 플레이북으로 분기합니다. 절차는 적지 않습니다.
- **플레이북 9개 (`playbooks/`)**: `build-verify`, `create`, `extend`, `audit-refactor`, `install`, `eval`, `rustify`, `improve`, `release`. 단계마다 분기 조건, 호출 모듈·원칙, 결정적 코드 게이트, 실패 복귀 경로(`On failure`)를 선언합니다.
- **공용 모듈 4개 (`modules/`) · 판단 원칙 7개 (`principles/`)**: 두 곳 이상에서 재사용되는 절차와 기준을 1단계 깊이의 리프 문서로 유지합니다.
- **풀스택 멀티호스트 래퍼 (`hosts/*.json`, `hosts/opencode/index.js`)**: 스킬·`user-only` 슬래시 명령·서브에이전트(`agents/`, Codex 자동 제외)·상시 규칙(`always-on.md` → `rules/AGENTS.md` 24KB 상한 검증 및 OpenCode 세션 1회 주입)·5종 훅(`session-start`, `prompt-submit`, `stop`, `pre-tool`, `post-tool`)을 단일 원본에서 5개 환경으로 자동 변환·검증합니다.
- **JSON 스키마 6개 (`schemas/`) · 결정적 게이트 CLI 13개 (`scripts/`)**: Python 3.12+ 표준 라이브러리 전용으로 참조 무결성·경로 탈출(`PATH_ESCAPE`)·단일 사용 모듈·플레이북 CLI 플래그 AST 교차 검증·호스트/모델/도구 누출·훅 실행기·가짜 테스트·스텁·설계표 6칸·인메모리 SHA-256 빌드 드리프트·5개 호스트 CLI 검증·공개 범위·행동 평가 채점기·RSI 정량 회귀 차단·패치 릴리스 정합성을 종료 코드(`0` 통과 / `1` 실패 / `2` 오류)와 JSON 리포트로 강제합니다.
- **순수 Rust 네이티브 가속 (`assets/rust/gate-graph/`)**: 외부 크레이트 0개의 `std` 전용 Rust `clonamic-gate-graph` 엔진(Python 대비 13배 이상 가속)과 `gate_graph.py --rust-bin` 하이브리드 듀얼 디스패치(바이너리 부재 시 Python 투명 폴백)를 제공합니다.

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

## 검증과 Rust 가속 빌드

```bash
S=source/clonamic-create-plugin/scripts
python3 "$S/gate_graph.py" --repo .
python3 "$S/gate_core_hygiene.py" --repo .
python3 "$S/build_wrappers.py" --repo . --check
python3 "$S/gate_dist_validate.py" --repo .
python3 "$S/gate_publish.py" --repo .
python3 "$S/release_helper.py" --check --repo .

# 선택적 순수 Rust 네이티브 가속기 빌드 및 하이브리드 실행
cargo build --release --manifest-path source/clonamic-create-plugin/assets/rust/gate-graph/Cargo.toml
python3 "$S/gate_graph.py" --repo . --rust-bin source/clonamic-create-plugin/assets/rust/gate-graph/target/release/clonamic-gate-graph
```
