# 변경 기록

## 0.1.22 (2027-01-01)

- Grok Build 로컬 업데이트 시 uninstall --confirm 후 재설치·활성화하도록 host_install.py 수정 및 회귀 테스트 추가

## 0.1.21 (2027-01-01)

- 3대 도메인 서비스 플러그인 실전 E2E 검증, 스캐폴더 gate-report.schema.json 고아 결함 수정, 최악 경로 컨텍스트 토큰 추가 감축, 100변이 레드팀 스위트 100% 사멸 및 36케이스 행동 평가 확장

## 0.1.20 (2027-01-01)

- 설계표 아키텍처 심층 감사 5종 및 설계 성숙도 점수, 4대 도메인 서비스 설계 카탈로그, 신규 플러그인 자체 병렬 gate_all.py 및 워크플로별 스키마 변이 테스트 자동 생성, 생성 워크플로 S6 행동 평가·기준선 단계 편입

## 0.1.19 (2027-01-01)

- 병렬 호스트 검증 및 6종 마스터 게이트 가속, 원커맨드 듀얼 Rust 빌드(--build-native), 상시 라우터 토큰 절감(2404B→1865B) 및 최악 경로 컨텍스트 토큰 예산 게이트(CONTEXT_BUDGET_EXCEEDED) 도입

## 0.1.18 (2027-01-01)

- 순수 Rust 위생 게이트(clonamic-gate-hygiene) zero-copy 엔진 및 25시나리오 골든 동등성, 보안 불변식 3종(shell=True/eval/홈경로), 스키마 기반 게이트 스캐폴더, Grok 해시 설치 디렉터리 버전 감지 수정

## 0.1.17 (2027-01-01)

- RSI 17차: 단일 Python 프로세스에서 6종 전체 게이트(그래프·위생·래퍼 드리프트·호스트 CLI·공개 범위·릴리스)를 통합 실행하고 단계별 지연·상태를 보고하는 원샷 마스터 CLI gate_all.py 구현 및 build-verify.md·README.md 연결
- RSI 17차: 레드팀 변이 스위트를 70개에서 80개(M01~M80, release_helper 이모지/공백노트/중복헤딩·schema_check NaN/Inf·audit_plugin 컨텍스트 폭발 캡·gate_all 실패 전파)로 확장해 80/80 사멸률 100% 달성(72/72 통과)

## 0.1.16 (2027-01-01)

- RSI 16차: 순수 Rust clonamic-gate-graph를 UTF-8 안전 정식 Python 토크나이저(주석·문자열 격리, 멀티라인 import 지원)와 canonicalize 캐시로 전면 하드닝해 150개 파일 대형 스트레스 저장소에서 9.8ms(7.3배 가속) 실측
- RSI 16차: 라우터 경계 분기 규칙 보강, bench_rustify 무임포트 os.execv 스캐폴드, release_helper AI 흔적·공백 노트·중복 헤딩 차단, schema_check NaN/Inf 차단·lru_cache, gate_rsi 3회 중앙값, audit_plugin os.walk 가지치기·조기 종료(9,259파일 코퍼스 19.4s->0.37s 51.5배 가속, 71/71 통과)

## 0.1.15 (2027-01-01)

- RSI 15차: 자체 행동 평가 스위트를 12종에서 24종(경계 혼동 라우팅 6종 + 파일럿 건너뛰기·dist 수동수정·무실측 Rust·코어 누출·AI 트레일러·건너뛴 테스트 은폐 적대적 함정 6종)으로 확장해 --validate 및 --self-check 24/24 통과
- RSI 15차: 레드팀 변이 스위트를 60개에서 70개(M01~M70, 풀스택 블루프린트·서브에이전트·Codex 사이드카·모노레포 필터 포함)로 확장해 70/70 사멸률 100% 달성 및 README.md 최종 갱신(69/69 통과)

## 0.1.14 (2027-01-01)

- RSI 14차: 순수 Rust std clonamic-gate-graph v2에 플레이북 bash 체이닝 CLI 플래그 AST 동등 검사(INVALID_CLI_FLAG)와 scripts/lib·hooks BFS 도달성 검사(ORPHAN_FILE)까지 100% 자체 구현해 10개 시나리오 완전 골든 동등성 달성
- RSI 14차: gate_graph.py 최상단에 무임포트 fast-path os.execv 부트스트랩을 구현해 --rust-bin 디스패처 실측 지연 시간을 109.91ms에서 27.94ms(순수 Python 102.36ms 대비 3.66배, 단독 Rust 10.19ms로 10.05배)로 가속하고 CLONAMIC_GATE_GRAPH_BIN 환경변수 시험 추가(68/68 통과)

## 0.1.13 (2027-01-01)

- RSI 13차: hosts/opencode/index.js에 session.step.*·session.deleted 이벤트 구독 기반 Stop 훅 실행을 구현해 5개 훅 모드(session-start·prompt-submit·stop·pre-tool·post-tool) 전체 런타임 완비
- RSI 13차: scaffold_eval.py의 다중 플러그인 sources[0] 하드코딩 결함을 수정(--plugin 필터 및 모노레포 전 플러그인 자동 스캐폴딩)하고, host_install.py의 모노레포 마켓플레이스 중복 등록을 제거(67/67 통과)

## 0.1.12 (2027-01-01)

- RSI 12차: 공용 모듈 4종과 판단 원칙 7종 전체를 7축 설계 명세·안티패턴 대조표·풀스택 래퍼 규격·호스트 함정 체크리스트·AST 문장 스캔 성능 패턴·통과/실패 사례로 전면 심화 개편
- RSI 12차: blueprint.schema.json·gate_blueprint.py·scaffold_plugin.py를 풀스택(hooks·always_on·agents·user_only_skills·호출 역참조 모듈·훅 계약 테스트)으로 확장하고, audit_plugin.py --emit-blueprint 레거시 자동 개편 설계표 추출 파이프라인 구현(65/65 통과)

## 0.1.11 (2027-01-01)

- RSI 11차: gate_graph.py에 --rust-bin·CLONAMIC_GATE_GRAPH_BIN·플랫폼 바이너리 자동 탐지 하이브리드 듀얼 디스패치(Rust 그래프 + Python AST CLI/lib 보완, 부재 시 투명 Python 폴백) 연결 및 7시나리오 동등성·듀얼 디스패치 시험 추가(62/62 통과)
- RSI 11차: cProfile 실측 기반으로 gate_graph·gate_core_hygiene의 ast.walk 표현식 순회를 문장 블록 전용 스캔으로 교체하고, 46개 개별 누출 정규식을 3개 결합 정규식으로 통합·gate_publish의 git check-ignore 2회 호출을 1회로 통합해 전체 정적 게이트 지연 시간을 183.7ms에서 126.51ms(-31.1%)로 단축 및 README.md 정비

## 0.1.10 (2027-01-01)

- RSI 10차: 4워크플로·10단계·5게이트·5종훅·상시규칙·서브에이전트·user-only·7개 eval을 포함한 대형 서비스 플러그인 풀 E2E를 구축해 Antigravity PreToolUse·PostToolUse matcher 누락 결함을 적발·수정
- RSI 10차: OpenCode index.js에 always-on.md 1회 주입과 hooks/hook.py(session-start·prompt-submit·pre-tool·post-tool) 실행 지원을 추가하고, Claude Code 토큰 비용(~145 tok)·Codex prompt-input·OpenCode 활성 로더 실측 시험을 추가(61/61 통과)

## 0.1.9 (2027-01-01)

- RSI 9차: 60개 레드팀 변이 스위트(M01~M60)로 전 게이트를 공격해 10개 실전 사각지대를 적발하고 사멸률 100% 달성(59/59 통과)
- RSI 9차: always-on.md 누출·훅 실행기 누락·미등록 훅 모드·괄호 없는 NotImplementedError·빈 pass 테스트·경로 탈출(PATH_ESCAPE)·다중 && 체이닝 CLI 플래그·assets/hosts 역방향 드리프트·빈 hooks.json·미변환 user-only 차단을 Python과 Rust 엔진에 반영

## 0.1.8 (2026-12-31)

- RSI 8차: 외부 크레이트 0개의 순수 Rust std 기반 clonamic-gate-graph 네이티브 엔진(assets/rust/gate-graph)을 구현해 Python 대비 13.18배 속도 향상(p95 119.66ms -> 9.08ms)을 실측 증명
- RSI 8차: 정상·끊긴 참조·고아·깊이 초과·단일 사용 모듈·없는 저장소(exit 2) 6개 시나리오에서 Python과 Rust의 100% 골든 출력·종료 코드 동등성 시험 추가(54/54 통과)

## 0.1.7 (2026-12-31)

- RSI 7차: hosts/*.json과 build_wrappers.py·gate_dist_validate.py를 확장해 hooks·always-on.md 상시규칙(24KB 상한 검증)·agents/*.md(Codex 자동 제외)·user-only 스킬의 5개 환경 자동 래퍼 빌드·검증을 완성
- RSI 7차: 훅·상시규칙·서브에이전트·user-only 스킬을 모두 포함한 풀스택 플러그인의 agy --strict·claude·grok·OpenCode Node.js 런타임 검증 시험 2건 추가(53/53 통과)

## 0.1.6 (2026-12-31)

- RSI 6차: gate_graph.py에 플레이북 bash 명령의 CLI 플래그 AST 정적 교차 검증(INVALID_CLI_FLAG)과 실제 소스 단일 사용 모듈 차단(SINGLE_USE_MODULE) 추가
- RSI 6차: gate_core_hygiene.py에 가짜 테스트(FAKE_TEST)·미구현 스텁(PLACEHOLDER_STUB)·서브에이전트 호스트 호환성 검사 추가, scaffold_plugin.py가 실행 가능한 계약 시험을 생성하도록 업그레이드

## 0.1.5 (2026-12-31)

- RSI 5차: host_install.py의 --repo 상대 경로를 절대 경로로 정규화하고, 0.1.9 vs 0.1.10 캐시 버전 비교 시 발생하던 문자열 정렬 버그를 SemVer 숫자 정렬로 수정
- RSI 5차: 격리 CODEX_HOME 공식 마켓플레이스 설치·제거 왕복 시험과 SemVer·절대경로 회귀 시험 3건 추가(Python 3.12·3.14·3.15 전 판에서 49개 테스트 전원 통과)

## 0.1.4 (2026-12-31)

- RSI 4차: scaffold_eval.py --init이 플러그인의 모든 플레이북(9종)에 대한 라우팅 평가 케이스를 자동 생성하도록 확장하고 자체 행동 평가 12종(tests/evals/)과 --self-check 시험 구축
- RSI 4차: 라우터 SKILL.md를 2628B에서 2084B(-20.7%)로 경량화하고, schema_check.py·md_refs.py 경계값 시험 6건 추가(총 46개 테스트 전원 통과)

## 0.1.3 (2026-12-31)

- RSI 3차: build_wrappers.py --check를 임시 디스크 복사 대신 인메모리 SHA-256 비교로 최적화해 전체 게이트 실행 시간을 166.89ms에서 135.74ms(-18.7%)로 단축
- RSI 3차: 저장소 밖 독립 설치본 E2E 시험과 OpenCode index.js Node.js 런타임 등록·해제 검증 시험 2건 추가

## 0.1.2 (2026-12-31)

- RSI 2차: gate_core_hygiene.py에 Python AST 문법·표준 라이브러리 전용 import 검사(NON_STDLIB_IMPORT), schemas/*.json 유효성 검사, 플레이북 단계별(S1..Sn) 개별 통과·실패 복구 경로 강제를 추가
- RSI 2차: gate_dist_validate.py에 루트 hosts/와 스캐폴딩 자산 assets/hosts/ 간 드리프트 차단 검사(ASSETS_HOST_DRIFT)와 변이 시험 4건 추가

## 0.1.1 (2026-12-31)

- RSI 1차: audit_plugin.py가 CHANGELOG.md·docs/·internal/에서 호스트·모델 누출 오탐을 내던 문제를 수정해 실전 코퍼스 오탐 174건 제거
- RSI 1차: gate_rsi.py --corpus가 상대 경로('.')의 저장소 이름을 빈 문자열로 출력하던 버그 수정 및 회귀 테스트 2건 추가

## 0.1.0 (2026-12-31)

- 라우터 1개, 작업별 플레이북, 공용 모듈, 판단 원칙, 결정적 게이트 스크립트, JSON 스키마 기반의 독자 플러그인 제작 아키텍처를 구현했다.
- 단일 코어 원본(`source/`)에서 5개 환경(`claude-code`, `codex`, `agy`, `opencode`, `grok-build`) 래퍼 꾸러미(`dist/`)와 마켓플레이스를 결정적으로 빌드하는 파이프라인을 구축했다.
- 전체 생애주기 플레이북 9종(`build-verify`, `create`, `extend`, `audit-refactor`, `install`, `eval`, `rustify`, `improve`, `release`)과 Python 3.12+ 표준 라이브러리 기반 게이트·스캐폴더·벤치마크·RSI 검증 도구를 구현했다.
