# 변경 기록

## 0.1.0 (2026-12-31)

- 라우터 1개, 작업별 플레이북, 공용 모듈, 판단 원칙, 결정적 게이트 스크립트, JSON 스키마 기반의 독자 플러그인 제작 아키텍처를 구현했다.
- 단일 코어 원본(`source/`)에서 5개 환경(`claude-code`, `codex`, `agy`, `opencode`, `grok-build`) 래퍼 꾸러미(`dist/`)와 마켓플레이스를 결정적으로 빌드하는 파이프라인을 구축했다.
- 전체 생애주기 플레이북 9종(`build-verify`, `create`, `extend`, `audit-refactor`, `install`, `eval`, `rustify`, `improve`, `release`)과 Python 3.12+ 표준 라이브러리 기반 게이트·스캐폴더·벤치마크·RSI 검증 도구를 구현했다.
