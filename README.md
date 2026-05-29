# fin-scraper

국내 주식시장 전종목 데이터를 HTTP 스크래핑으로 수집하고, 투자지표 기반 종목 스크리닝을 수행하는 프로젝트입니다.

## 주요 기능

- **KOSPI + KOSDAQ 전종목 수집** — 네이버 금융 시가총액 순위 페이지를 파싱하여 4,000+ 종목 데이터 수집
- **투자지표 스크리닝** — 저PER, 고ROE, 외국인 보유비율 기준 종목 필터링
- **CSV / JSON 저장** — 수집 데이터를 구조화된 파일로 저장

### 수집 항목

| 항목 | 설명 |
|------|------|
| 종목코드 / 종목명 | 6자리 코드 + 종목명 |
| 현재가 / 전일비 / 등락률 | 시세 정보 |
| 시가총액 | 억원 단위 |
| 상장주식수 / 외국인비율 | 수급 지표 |
| PER / ROE | 투자 밸류에이션 지표 |
| 거래량 | 유동성 지표 |

## 프로젝트 구조

```
fin-scraper/
├── 01_http_analysis/
│   └── http_basics.py           # HTTP 요청/응답, 세션, 쿠키, 리다이렉트 실습
├── 02_login_scraping/
│   └── scraper.py               # 로그인 기반 스크래핑 (CSRF 토큰, 세션 관리)
├── 03_js_crypto_analysis/
│   └── crypto_practice.py       # JS 암호화 Python 재현 (Base64, AES, RSA)
├── 04_krx_scraper/
│   ├── scraper.py               # 네이버 금융 전종목 수집기
│   ├── data_processor.py        # 데이터 분석 및 종목 스크리닝
│   ├── practice_notebook.ipynb  # 단계별 실습 노트북 (59셀)
│   ├── analysis.md              # KRX 분석 → 네이버 금융 피벗 과정 문서
│   └── output/                  # 수집 결과 (CSV, JSON)
├── requirements.txt
└── .gitignore
```

## 실행 방법

### 설치

```bash
pip install -r requirements.txt
```

### 전종목 데이터 수집

```bash
python 04_krx_scraper/scraper.py
```

KOSPI + KOSDAQ 전종목(약 4,000+ 종목)을 수집하여 `output/` 폴더에 CSV와 JSON으로 저장합니다.

### 데이터 분석 및 스크리닝

```bash
python 04_krx_scraper/data_processor.py
```

수집된 데이터를 기반으로 아래 스크리닝을 수행합니다:

- 시가총액 TOP 30
- 저PER 종목 (PER ≤ 10, 시총 1조 이상)
- 고ROE 종목 (ROE ≥ 15%, 시총 5천억 이상)
- 외국인 보유비율 TOP 20

### 실습 노트북

```bash
cd 04_krx_scraper
jupyter notebook practice_notebook.ipynb
```

한 셀씩 실행하며 HTTP 요청 → HTML 파싱 → 데이터 정제 → 분석 과정을 직접 확인할 수 있습니다.

## 단계별 학습 경로

| 단계 | 폴더 | 핵심 개념 |
|------|------|-----------|
| Step 1 | `01_http_analysis/` | GET/POST 요청, 헤더, 세션, 쿠키, 리다이렉트 |
| Step 2 | `02_login_scraping/` | CSRF 토큰, 로그인 세션 유지, 페이지네이션, 재시도 로직 |
| Step 3 | `03_js_crypto_analysis/` | Base64, SHA-256, AES-CBC, RSA 암호화/복호화 |
| Step 4 | `04_krx_scraper/` | 실전 금융 데이터 수집, KRX 분석, 네이버 금융 스크래핑 |

## 기술 스택

- **Python 3**
- **requests** — HTTP 통신, 세션 관리
- **BeautifulSoup4** — HTML 파싱
- **PyCryptodome** — 암호화 알고리즘 (AES, RSA)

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
- 전일비의 "상승"/"하락" 텍스트 처리, 구분행 필터링 등 실전 이슈 해결
