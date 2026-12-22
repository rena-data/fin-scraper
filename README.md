# fin-scraper

국내 주식시장 전종목 데이터를 HTTP 스크래핑으로 수집하고, 투자지표 기반 종목 스크리닝을 수행하는 프로젝트입니다.

## 주요 기능

- **KOSPI + KOSDAQ 전종목 수집** — 네이버 금융 시가총액 순위 페이지를 파싱하여 **4,286종목** 데이터 수집
- **비동기 동시 수집 지원** — 표준 라이브러리 `asyncio.Semaphore` + polite delay 기반 동시 수집(`async_scrape_all`, `--async`)
- **투자지표 스크리닝** — 저PER, 고ROE, 외국인 보유비율 기준 종목 필터링 (결측치 `None` 및 적자 `PER ≤ 0` 자동 제외)
- **CSV / JSON 저장** — 수집 데이터를 구조화된 파일로 저장 (`None` → JSON `null` / CSV 빈 값 유지)

### 수집 항목

| 항목 | 설명 |
|------|------|
| 종목코드 / 종목명 | 6자리 코드 + 종목명 |
| 현재가 / 전일비 / 등락률 | 시세 정보 (`<img alt="상승/하락">` 부호 파싱) |
| 시가총액 | 억원 단위 |
| 상장주식수 / 외국인비율 | 수급 지표 |
| PER / ROE | 투자 밸류에이션 지표 (`N/A` 결측치는 `None` 처리) |
| 거래량 | 유동성 지표 |

## 프로젝트 구조

```
fin-scraper/
├── .github/workflows/
│   └── ci.yml                   # GitHub Actions CI (ruff + pytest)
├── 01_http_analysis/
│   └── http_basics.py           # HTTP 요청/응답, 세션, 쿠키, 리다이렉트 실습
├── 02_login_scraping/
│   └── scraper.py               # 로그인 기반 스크래핑 (CSRF 토큰, 세션 관리)
├── 03_js_crypto_analysis/
│   └── crypto_practice.py       # JS 암호화 Python 재현 (Base64, AES, RSA)
├── 04_krx_scraper/
│   ├── scraper.py               # 네이버 금융 전종목 수집기 (동기/비동기)
│   ├── data_processor.py        # 데이터 분석 및 종목 스크리닝
│   ├── practice_notebook.ipynb  # 단계별 실습 노트북 (59셀)
│   ├── analysis.md              # KRX 분석 → 네이버 금융 피벗 과정 문서
│   └── output/                  # 수집 결과 (CSV, JSON)
├── tests/
│   ├── test_scraper.py          # HTML 파싱, 결측치, 비동기 수집 단위 테스트
│   └── test_data_processor.py   # 스크리닝 필터 및 결측치 처리 단위 테스트
├── pyproject.toml               # pytest / ruff 설정
├── requirements.txt
├── LICENSE                      # MIT License
└── .gitignore
```

## 실행 방법

### 설치

```bash
pip install -r requirements.txt
# 개발/테스트 도구 포함 설치
pip install -e ".[dev]"
```

### 전종목 데이터 수집

```bash
# 기본 순차 수집
python 04_krx_scraper/scraper.py

# 비동기 동시 수집 (동시성 제어 + 요청 간 딜레이 적용)
python 04_krx_scraper/scraper.py --async --concurrency 4
```

KOSPI + KOSDAQ 전종목(**4,286종목**)을 수집하여 `04_krx_scraper/output/` 폴더에 CSV와 JSON으로 저장합니다.

### 데이터 분석 및 스크리닝

```bash
python 04_krx_scraper/data_processor.py
```

수집된 데이터를 기반으로 아래 스크리닝을 수행합니다:

- 시가총액 TOP 30
- 저PER 종목 (`0 < PER ≤ 10`, `ROE > 0`, 시총 1조 이상 — 결측치 및 적자 종목 제외)
- 고ROE 종목 (`ROE ≥ 15%`, `PER > 0`, 시총 5천억 이상)
- 외국인 보유비율 TOP 20

### 테스트 및 린트 (CI)

GitHub Actions(`.github/workflows/ci.yml`)에서 `ruff` 린트와 `pytest` 단위 테스트를 자동 실행합니다.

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

## 주요 개선 및 버그 수정 내역

- **PER/ROE 결측치 강제 변환 버그 수정**: 기존 `N/A` 문자열을 `0.0`으로 변환하던 문제를 `None`으로 파싱하도록 수정하여 저PER 스크리닝 왜곡 및 출력 포맷 오류를 제거했습니다.
- **적자/비양수 PER 필터링 강화**: 저PER 가치주 스크리닝 시 `per is None` 또는 `per <= 0`인 종목을 명시적으로 제외하도록 개선했습니다.
- **비동기 동시 수집 추가**: 외부 의존성 추가 없이 `asyncio.Semaphore`와 요청 딜레이를 결합한 `async_scrape_market` / `async_scrape_all` 메서드를 제공합니다.

## 단계별 학습 경로

| 단계 | 폴더 | 핵심 개념 |
|------|------|-----------|
| Step 1 | `01_http_analysis/` | GET/POST 요청, 헤더, 세션, 쿠키, 리다이렉트 |
| Step 2 | `02_login_scraping/` | CSRF 토큰, 로그인 세션 유지, 페이지네이션, 재시도 로직 |
| Step 3 | `03_js_crypto_analysis/` | Base64, SHA-256, AES-CBC, RSA 암호화/복호화 |
| Step 4 | `04_krx_scraper/` | 실전 금융 데이터 수집, KRX 분석, 네이버 금융 스크래핑 |

## 기술 스택

- **Python 3.11+**
- **requests** — HTTP 통신, 세션 관리
- **BeautifulSoup4** — HTML 파싱
- **PyCryptodome** — 암호화 알고리즘 (AES, RSA)
- **pytest / Ruff / GitHub Actions** — 단위 테스트, 린트 및 CI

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
- 전일비의 "상승"/"하락" 텍스트 및 `<img alt>` 부호 처리, 구분행 필터링, `N/A` 결측치 처리 등 실전 이슈 해결

## 라이선스

이 프로젝트는 [MIT License](LICENSE)를 따릅니다.
