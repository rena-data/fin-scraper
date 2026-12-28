# fin-scraper

국내 주식시장(KOSPI · KOSDAQ) 전종목 데이터를 HTTP 스크래핑으로 수집하고, 투자지표 기반 스크리닝·시계열 스냅샷 변동 추적·독립 실행형 인터랙티브 HTML 리포트 생성까지 수행하는 프로젝트입니다.

## 주요 기능

- **KOSPI + KOSDAQ 전종목 비동기 수집** — 네이버 금융 시가총액 순위 페이지를 파싱하여 **4,286종목** 수집 (`asyncio.Semaphore` + 공유 `_AsyncRateLimiter` 기반 요청 속도 직렬화, `--async`)
- **결측치 및 적자 종목 정밀 처리** — `N/A` 결측치를 `0.0` 대신 명시적 `None`으로 파싱하고, 저PER 스크리닝 시 적자/비양수(`PER ≤ 0`) 및 결측치를 자동 제외
- **시장 대비 상대 밸류에이션** — `KOSPI`/`KOSDAQ` 시장별 양수 PER 중앙값(`compute_market_median_per`) 및 개별 종목의 시장 대비 PER 할인율(`per_discount_pct`) 자동 산출
- **시계열 스냅샷 변동 추적 (`snapshot_diff.py`)** — 두 시점의 스냅샷(JSON/CSV)을 비교해 저평가 우량주(`0 < PER ≤ 10`, `ROE ≥ 10%`) 신규 진입·이탈, 외국인 보유비율 순유입 TOP N, PER 압축(하락) TOP N, 시가총액 순위 상승 TOP N 탐지 (`--prev` CLI 지원)
- **독립 실행형 다크 인터랙티브 HTML 스크리너 리포트 (`report_generator.py`)** — 외부 CDN/라이브러리 의존성 없는 단일 HTML 파일 생성:
  - 요약 KPI 카드 (전체/시장별 종목 수, KOSPI·KOSDAQ PER 중앙값, 저PER·고ROE 가치주 수)
  - Canvas 기반 **PER × ROE 4사분면 산점도** (저PER·고ROE 가치주 영역 강조 + 호버 툴팁)
  - 검색, 다중 컬럼 정렬, 원클릭 프리셋 필터(`전체`, `저PER (0<PER≤10)`, `고ROE (≥15%)`, `적자 제외`, `외국인 20%+`)
  - 브라우저 `localStorage` 기반 **⭐ 관심종목(Watchlist) 필터**
  - 종목 클릭 시 우측에서 열리는 **슬라이드오버 종목 상세 드로어(Slide-over Detail Drawer)**
  - `--prev` 지정 시 **스냅샷 변동 추적 섹션** 통합 표시
  - `<script>` JSON 이스케이프 및 HTML 이스케이프를 적용한 **XSS-safe** 렌더링
- **주간 자동 리포트 & CI 파이프라인** — GitHub Actions로 매주 금요일 18:00 KST 자동 수집·HTML 리포트 아티팩트 업로드(`.github/workflows/weekly-report.yml`) 및 Python 3.11 / 3.12 환경 CI(`.github/workflows/ci.yml`: `ruff` 0 errors, `pytest` **33 passed**)
- **CSV / JSON 저장** — 수집 데이터를 구조화된 파일로 저장 (`None` → JSON `null` / CSV 빈 값 유지)

### 수집 항목

| 항목 | 설명 |
|------|------|
| 종목코드 / 종목명 | 6자리 코드 + 종목명 |
| 현재가 / 전일비 / 등락률 | 시세 정보 (`<img alt="상승/하락">` 부호 파싱) |
| 시가총액 | 억원 단위 |
| 상장주식수 / 외국인비율 | 수급 지표 |
| PER / ROE | 투자 밸류에이션 지표 (`N/A` 결측치는 `None` 처리) |
| 시장 대비 PER 할인율 (`per_discount_pct`) | 시장별(`KOSPI`/`KOSDAQ`) 중앙값 PER 대비 할인/프리미엄 비율 (리포트 생성 시 산출) |
| 거래량 | 유동성 지표 |

## 프로젝트 구조

```
fin-scraper/
├── .github/workflows/
│   ├── ci.yml                     # GitHub Actions CI (Python 3.11/3.12, ruff + pytest)
│   └── weekly-report.yml          # 주간 자동 수집 및 HTML 스크리너 리포트 아티팩트 업로드
├── 01_http_analysis/
│   └── http_basics.py             # HTTP 요청/응답, 세션, 쿠키, 리다이렉트 실습
├── 02_login_scraping/
│   └── scraper.py                 # 로그인 기반 스크래핑 (CSRF 토큰, 세션 관리)
├── 03_js_crypto_analysis/
│   └── crypto_practice.py         # JS 암호화 Python 재현 (Base64, AES, RSA)
├── 04_krx_scraper/
│   ├── scraper.py                 # 네이버 금융 전종목 수집기 (동기/비동기 + _AsyncRateLimiter + HTML 리포트 연동)
│   ├── data_processor.py          # 데이터 분석 및 종목 스크리닝
│   ├── snapshot_diff.py           # 시계열 스냅샷 비교 및 변동 감지 엔진
│   ├── report_generator.py        # 독립형 다크 인터랙티브 HTML 스크리너 리포트 생성기
│   ├── practice_notebook.ipynb    # 단계별 실습 노트북 (59셀)
│   ├── analysis.md                # KRX 분석 → 네이버 금융 피벗 과정 문서
│   └── output/                    # 수집 결과 (CSV, JSON, HTML 리포트)
├── tests/
│   ├── test_scraper.py            # HTML 파싱, 결측치, 비동기 수집/_AsyncRateLimiter 단위 테스트 (7개)
│   ├── test_data_processor.py     # 스크리닝 필터 및 결측치/적자 제외 단위 테스트 (4개)
│   ├── test_snapshot_diff.py      # 시계열 스냅샷 로드 및 변동 감지 단위 테스트 (9개)
│   ├── test_report_generator.py   # HTML 리포트 생성, KPI, XSS 방어 단위 테스트 (6개)
│   └── test_report_enhancements.py# 상대 밸류에이션, Watchlist, 상세 드로어, diff 연동 테스트 (7개)
├── pyproject.toml                 # 프로젝트 메타데이터 및 pytest / ruff 설정
├── requirements.txt
├── LICENSE                        # PolyForm Noncommercial License 1.0.0
└── .gitignore
```

## 실행 방법

### 설치

```bash
pip install -r requirements.txt
# 개발/테스트 도구(pytest, ruff) 포함 설치
pip install -e ".[dev]"
```

### 전종목 데이터 수집

```bash
# 기본 순차 수집
python 04_krx_scraper/scraper.py

# 비동기 동시 수집 (Semaphore + 공유 _AsyncRateLimiter 적용)
python 04_krx_scraper/scraper.py --async --concurrency 4

# 테스트용 페이지 제한 + 수집 직후 HTML 스크리너 리포트 자동 생성
python 04_krx_scraper/scraper.py --async --max-pages 5 --html-report
# 또는 출력 경로 직접 지정
python 04_krx_scraper/scraper.py --async --html-report 04_krx_scraper/output/custom_report.html
```

KOSPI + KOSDAQ 전종목(**4,286종목**)을 수집하여 `04_krx_scraper/output/` 폴더에 `market_data_{YYYYMMDD}.csv` 및 `.json`으로 저장합니다. `--html-report` 옵션을 추가하면 인터랙티브 HTML 리포트(`screener_report_{YYYYMMDD}.html`)까지 한 번에 생성됩니다.

### 독립형 HTML 스크리너 리포트 및 시계열 스냅샷 비교

```bash
# 단일 스냅샷(JSON 또는 CSV)으로 다크 인터랙티브 HTML 리포트 생성
python 04_krx_scraper/report_generator.py \
  --input 04_krx_scraper/output/full_market_data_20260529.json \
  --output 04_krx_scraper/output/screener_report.html

# 이전 스냅샷(--prev)과 비교하여 시계열 변동 추적 섹션 포함 생성
python 04_krx_scraper/report_generator.py \
  --input 04_krx_scraper/output/full_market_data_20260529.json \
  --prev 04_krx_scraper/output/market_data_20260527.json \
  --output 04_krx_scraper/output/screener_report_diff.html \
  --title "KRX 주간 스크리너 리포트" \
  --top-n 10
```

`--prev` 옵션을 지정하면 `snapshot_diff.py` 엔진이 두 시점의 데이터를 비교해 다음 변동을 리포트에 자동 반영합니다:

- **저평가 우량주 신규 진입 / 이탈**: `0 < PER ≤ 10` 및 `ROE ≥ 10%` 조건 충족 여부 변동 종목
- **외국인 보유비율 순유입 TOP N**: 직전 스냅샷 대비 외국인 지분율 상승폭 상위 종목
- **PER 압축(하락) TOP N**: 양수 PER을 유지하면서 PER이 가장 크게 하락한 종목
- **시가총액 순위 상승 TOP N**: 전체 시가총액 순위 급상승 종목

### 데이터 분석 및 스크리닝

```bash
python 04_krx_scraper/data_processor.py
```

수집된 데이터를 기반으로 아래 스크리닝을 수행합니다:

- 시가총액 TOP 30
- 저PER 종목 (`0 < PER ≤ 10`, `ROE > 0`, 시총 1조 이상 — 결측치 및 적자 종목 제외)
- 고ROE 종목 (`ROE ≥ 15%`, `PER > 0`, 시총 5천억 이상)
- 외국인 보유비율 TOP 20

### 테스트, 린트 및 GitHub Actions 자동화

- **CI (`.github/workflows/ci.yml`)**: `main` / `feat/**` 푸시 및 PR 시 Python **3.11**, **3.12** 매트릭스 환경에서 `ruff` 린트(**0 errors**)와 `pytest` 단위 테스트(**33 passed**)를 자동 실행합니다.
- **주간 자동 리포트 (`.github/workflows/weekly-report.yml`)**: 매주 금요일 18:00 KST(`cron: "0 9 * * 5"`) 또는 수동 실행(`workflow_dispatch`, `max_pages` 입력 지원)으로 비동기 수집 후 HTML 스크리너 리포트를 생성하여 GitHub Actions 아티팩트(30일 보관)로 업로드합니다.

```bash
ruff check .
pytest -q
```

### 실습 노트북

```bash
cd 04_krx_scraper
jupyter notebook practice_notebook.ipynb
```

한 셀씩 실행하며 HTTP 요청 → HTML 파싱 → 데이터 정제 → 분석 과정을 직접 확인할 수 있습니다.

## 주요 개선 및 업그레이드 내역

- **비동기 동시 수집 + 공유 `_AsyncRateLimiter`**: 외부 비동기 HTTP 라이브러리 없이 `asyncio.Semaphore`와 코루틴 간 요청 시작 시각을 직렬화하는 `_AsyncRateLimiter`를 적용해 서버 부하를 제어하면서 **4,286종목**을 안정적으로 수집합니다.
- **PER/ROE 결측치(`N/A → None`) 및 적자 종목 필터링 강화**: 기존 `N/A` 문자열을 `0.0`으로 변환하던 문제를 `None`으로 명시적 파싱하도록 수정하고, `per is None` 또는 `per <= 0`인 적자 종목을 저PER 스크리닝에서 제외했습니다.
- **시계열 스냅샷 변동 추적 (`snapshot_diff.py`)**: JSON/CSV 스냅샷 간 저평가 우량주 진입·이탈, 외국인 순유입, PER 압축, 시가총액 순위 상승을 계산하는 비교 엔진과 `--prev` CLI 연동을 추가했습니다.
- **시장 대비 상대 밸류에이션**: `KOSPI`/`KOSDAQ` 시장별 양수 PER 중앙값 및 개별 종목 `per_discount_pct`(시장 대비 할인율)를 산출해 절대 지표의 한계를 보완했습니다.
- **독립 실행형 다크 인터랙티브 HTML 스크리너 리포트 (`report_generator.py`)**: 제로 의존성 단일 HTML에 PER×ROE 4사분면 산점도, 프리셋 필터, `localStorage` ⭐ 관심종목 필터, 슬라이드오버 종목 상세 드로어, 스냅샷 변동 추적 섹션 및 XSS 방어 이스케이프를 구현했습니다.
- **주간 자동화 & 테스트 품질 강화**: 주간 리포트 워크플로우(`.github/workflows/weekly-report.yml`), Python 3.11/3.12 CI, 단위 테스트 **47개 통과(`pytest`)** 및 `ruff` **0 errors**, PolyForm Noncommercial 1.0.0 라이선스를 정비했습니다.

## 단계별 학습 경로

| 단계 | 폴더 | 핵심 개념 |
|------|------|-----------|
| Step 1 | `01_http_analysis/` | GET/POST 요청, 헤더, 세션, 쿠키, 리다이렉트 |
| Step 2 | `02_login_scraping/` | CSRF 토큰, 로그인 세션 유지, 페이지네이션, 재시도 로직 |
| Step 3 | `03_js_crypto_analysis/` | Base64, SHA-256, AES-CBC, RSA 암호화/복호화 |
| Step 4 | `04_krx_scraper/` | 실전 금융 데이터 수집(동기/비동기), KRX 분석, 시계열 변동 추적, 독립형 HTML 리포트 |

## 기술 스택

- **Python 3.11+** (`asyncio`, `dataclasses`, `argparse`)
- **requests** — HTTP 통신, 세션 관리
- **BeautifulSoup4** — HTML 파싱
- **PyCryptodome** — 암호화 알고리즘 (AES, RSA)
- **Vanilla HTML5 Canvas / CSS / JS** — 제로 의존성 다크 인터랙티브 스크리너 리포트 (`localStorage` 포함)
- **pytest / Ruff / GitHub Actions** — 단위 테스트(33 passed), 린트(0 errors), CI & 주간 자동 리포트

## 분석 과정 요약

### KRX 정보데이터시스템 (data.krx.co.kr)

원래 타겟이었으나, 전면 로그인 필수로 전환된 상태를 확인:

- 페이지 접속 시 `alert('로그인 또는 회원가입이 필요합니다.')` 반환
- OTP/JSON API 호출 시 `LOGOUT` 문자열만 반환

→ 분석 과정을 문서화하고 네이버 금융으로 피벗

### 네이버 금융 (finance.naver.com)

시가총액 순위 페이지를 분석하여 전종목 수집기 구현:

- `GET /sise/sise_market_sum.naver?sosok={0|1}&page={N}` 구조
- `<table class="type_2">` 테이블 파싱
- 전일비의 "상승"/"하락" 텍스트 및 `<img alt>` 부호 처리, 구분행 필터링, `N/A` 결측치(`None`) 처리 등 실전 이슈 해결

## 라이선스

이 프로젝트는 [PolyForm Noncommercial License 1.0.0](LICENSE)을 따릅니다 (개인 학습·연구 등 비상업적 용도 허용, 상업적 이용 금지).
