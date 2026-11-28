# Antigravity 스캔 텍스트·MD 재처리 프로그램 (`antigravity 재처리`)

- **목적·기술 스택**: 스캔 추출 텍스트(`.txt`) 및 마크다운(`.md`)의 목차 구조화·맞춤법·띄어쓰기·스캔노이즈 제거·단락 연결·가독성 줄바꿈·품질 검증 데스크톱/CLI 도구
- **테스트 명령**: `..\engine\venv\Scripts\python.exe -m pytest engine/tests`
- **설계 원칙**: `/project-tidy` 엔드유저 2계층 및 하이브리드 위계 체계 (User Layer vs Internal Layer) 적용

## 폴더 구조 (엔드유저 2계층 아키텍처)

| 위치 | 계층 | 내용 | 주의 |
|---|---|---|---|
| `00_START_통합재처리_GUI.bat` | **User Layer** | **[메인 관제탑]** 폴더 찾아보기 및 01~06 전체/개별 프로세스를 선택해 `[▶ 재처리 실행]`을 수행하는 메인 데스크톱 GUI | CRLF · No-BOM 유지 |
| `01_도구_목차구조화_재처리.bat` | **User Layer** | **[1단계 구조화]** `02_결과/` 미처리 원본의 목차·제목 구조화 전용 진입점 (`--mode structure`) | CRLF · No-BOM 유지 |
| `02_도구_본문편집_교정.bat` | **User Layer** | **[2단계 핵심가공]** 맞춤법·띄어쓰기·노이즈·단락연결·줄바꿈 편집 전용 진입점 (`--mode all`) | CRLF · No-BOM 유지 |
| `03_도구_품질검증_매뉴얼.bat` | **User Layer** | **[3단계 결과조회/매뉴얼]** 대화형 웹 매뉴얼(`docs/사용매뉴얼_Antigravity_재처리.html`) 즉시 열람 진입점 | CRLF · No-BOM 유지 |
| `engine/` | **Internal Layer** | 파이썬 실행 엔진 격리 폴더 (`engine/modules/`, `engine/ui/`, `engine/tests/`) | `paths.py` 동적 앵커링 |
| `docs/` | **Internal Layer** | 사용자 매뉴얼(`사용매뉴얼_Antigravity_재처리.html`, `.md`) 및 기술 문서(`README.md`) | 루트 노출 배제 |
| `legacy/런처_이전본/` | **Internal Layer** | 구버전 개별 배치 런처(01~07) 보관소 (상위 루트로 점프하도록 앵커링되어 실행 호환 유지) | 삭제 금지 |
| `_백업/` | **Internal Layer** | `/project-tidy` 파일 이동 기록(`move_log_*.tsv`) 보관소 | 롤백 기준 파일 |
