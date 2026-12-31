# clonamic-create-plugin

서비스 수준의 정교함과 고성능을 목표로 에이전트 플러그인을 설계·제작·확장·개편·검증·설치·평가·최적화·자가 회귀 개선(RSI)·릴리스하는 플러그인입니다.

단일 코어 원본(`source/clonamic-create-plugin/`)을 유지하면서 5개 환경(`claude-code`, `codex`, `agy`, `opencode`, `grok-build`) 래퍼 꾸러미(`dist/<환경>/clonamic-create-plugin/`)와 마켓플레이스를 결정적으로 빌드합니다.

## 아키텍처

- **라우터 1개 (`skills/clonamic-create-plugin/SKILL.md`)**: 26줄·2,084B 초경량 라우터(Claude Code 실측 상시 약 145토큰)로 요청을 작업 종류별 플레이북으로 분기합니다. 절차는 적지 않습니다.
- **플레이북 9개 (`playbooks/`)**: `build-verify`, `create`, `extend`, `audit-refactor`, `install`, `eval`, `rustify`, `improve`, `release`. 단계마다 분기 조건, 호출 모듈·원칙, 결정적 코드 게이트, 실패 복귀 경로(`On failure`)를 선언합니다.
- **심화 공용 모듈 4개 (`modules/`) · 판단 원칙 7개 (`principles/`)**: 7축 서비스 설계 명세, 안티패턴 대조표, 풀스택 래퍼 규격, 호스트별 함정 체크리스트, AST 문장 스캔 성능 패턴, 통과·실패 사례를 1단계 깊이의 리프 문서로 제공합니다.
- **풀스택 멀티호스트 래퍼 (`hosts/*.json`, `hosts/opencode/index.js`)**: 스킬·`user-only` 슬래시 명령·서브에이전트(`agents/`, Codex 자동 제외)·상시 규칙(`always-on.md` → `rules/AGENTS.md` 24KB 상한 검증 및 OpenCode 세션 1회 주입)·5종 훅(`session-start`, `prompt-submit`, `stop`, `pre-tool`, `post-tool`, OpenCode `session.step.*` 이벤트 구독 포함)과 모노레포 다중 플러그인(`source/<plugin-a>`, `source/<plugin-b>`)을 단일 원본에서 자동 변환·검증합니다.
- **풀스택 스캐폴더 및 자동 개편 (`scripts/`)**: `blueprint.schema.json`·`gate_blueprint.py`·`scaffold_plugin.py`가 훅 실행기(`hooks/hook.py`)·상시규칙·서브에이전트·`user-only` 스킬·호출 역참조 모듈·실행 가능 계약 테스트까지 일괄 생성하고, `audit_plugin.py --emit-blueprint`가 레거시 플러그인을 검증 통과 설계표로 자동 변환합니다.
- **순수 Rust 네이티브 가속 (`assets/rust/gate-graph/`)**: 외부 크레이트 0개의 `std` 전용 Rust `clonamic-gate-graph` 엔진(CLI 플래그 체이닝 검증·`scripts/lib` BFS 도달성까지 10시나리오 완전 동등, 단독 10.19ms로 Python 대비 10.05배 가속)과 `gate_graph.py` 최상단 무임포트 `os.execv` 디스패처(`--rust-bin` / `CLONAMIC_GATE_GRAPH_BIN`, 실측 27.94ms로 3.66배 가속, 미설치 시 투명 Python 폴백)를 제공합니다.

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

# 선택적 순수 Rust 네이티브 가속기 빌드 및 무임포트 execv 실행
cargo build --release --manifest-path source/clonamic-create-plugin/assets/rust/gate-graph/Cargo.toml
python3 "$S/gate_graph.py" --repo . --rust-bin source/clonamic-create-plugin/assets/rust/gate-graph/target/release/clonamic-gate-graph
```
