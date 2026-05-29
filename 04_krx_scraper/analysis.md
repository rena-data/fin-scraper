# 금융 데이터 스크래핑 분석 보고서

## 1. 프로젝트 개요

- 목표: 국내 주식시장 전종목 데이터를 HTTP 스크래핑으로 수집하고 투자지표 기반 스크리닝 수행
- 결과: KOSPI 2,464종목 + KOSDAQ 1,822종목 = **총 4,286종목** 수집 성공
- 수집 항목: 종목코드, 종목명, 현재가, 등락률, 시가총액, PER, ROE, 외국인비율, 거래량

---

## 2. 타겟 분석: KRX 정보데이터시스템 (실패 -> 피벗)

### 2-1. 초기 타겟: data.krx.co.kr

KRX 정보데이터시스템은 한국거래소 공식 데이터 제공 사이트로, 기존에는 아래 방식으로 공개 데이터 수집이 가능했다:

```
[기존 방식 - OTP 기반 CSV 다운로드]

Step 1: POST /comm/fileDn/GenerateOTP/generate.cmd
  -> Body: mktId=STK, trdDd=20260527, bld=dbms/MDC/STAT/standard/MDCSTAT01501, ...
  -> Response: OTP 코드 (일회용 토큰)

Step 2: POST /comm/fileDn/download_csv/download.cmd
  -> Body: code={OTP코드}
  -> Response: CSV 파일 (전종목 시세 데이터)
```

### 2-2. 분석 결과: 로그인 필수 전환

실제 분석 과정에서 아래 사실을 확인:

1. **메인 페이지 접속**: GET 요청 시 200 응답이지만, HTML 내용이 JavaScript `alert('로그인 또는 회원가입이 필요합니다.')` + 리다이렉트
2. **OTP API 호출**: 세션 쿠키(JSESSIONID) 획득 후 요청해도 `LOGOUT` 문자열 반환 (6바이트)
3. **JSON API 호출**: `getJsonData.cmd` 엔드포인트도 동일하게 400 + `LOGOUT` 반환

```python
# 실제 테스트 결과
main_resp = session.get('http://data.krx.co.kr/contents/MDC/MDI/mdiLoader/index.cmd?menuId=MDC0201020101')
# -> Status: 200, Body: "<script>alert('로그인 또는 회원가입이 필요합니다.'); location.href=..."

otp_resp = session.post('http://data.krx.co.kr/comm/fileDn/GenerateOTP/generate.cmd', data={...})
# -> Status: 200, Body: "LOGOUT" (6 bytes)
```

### 2-3. 판단 및 피벗

- KRX 데이터시스템은 2024년 이후 전면 로그인 필수로 전환
- 회원가입 없이는 OTP, JSON, CSV 다운로드 모든 엔드포인트가 차단됨
- **피벗 결정**: 동일한 데이터를 제공하는 네이버 금융으로 전환
- 포트폴리오 관점: 장벽 분석 → 대안 탐색 → 실행이라는 실무 문제해결 과정 자체가 가치 있음

---

## 3. 실행 타겟: 네이버 금융 (finance.naver.com)

### 3-1. 대상 페이지

시가총액 순위 페이지:
- KOSPI: `https://finance.naver.com/sise/sise_market_sum.naver?sosok=0&page={N}`
- KOSDAQ: `https://finance.naver.com/sise/sise_market_sum.naver?sosok=1&page={N}`

### 3-2. 통신 흐름

```
GET /sise/sise_market_sum.naver?sosok=0&page=1
  -> 로그인 불필요
  -> 응답: 200 OK, text/html (약 100KB)
  -> 인코딩: EUC-KR (BeautifulSoup 자동 처리)
  -> 데이터: <table class="type_2"> 내 50종목
  -> 페이지네이션: <td class="pgRR"> 에서 마지막 페이지 번호 추출
```

요청 헤더 (필수):
```
User-Agent: Mozilla/5.0 ... Chrome/125.0.0.0  (없으면 403 차단)
Referer: https://finance.naver.com/sise/        (권장)
```

### 3-3. HTML 파싱 구조

```html
<table class="type_2">
  <thead>
    <tr>
      <th>N</th><th>종목명</th><th>현재가</th><th>전일비</th>
      <th>등락률</th><th>액면가</th><th>시가총액</th><th>상장주식수</th>
      <th>외국인비율</th><th>거래량</th><th>PER</th><th>ROE</th><th>토론</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>1</td>
      <td><a href="/item/main.naver?code=005930">삼성전자</a></td>
      <td>312,500</td>
      <td><img alt="상승">13,500</td>  <!-- 주의: "상승"/"하락" 텍스트 포함 -->
      <td>+4.52%</td>
      <td>100</td>
      <td>18,269,621</td>
      <td>5,846,279</td>
      <td>48.37</td>
      <td>26,859,414</td>
      <td>25.26</td>
      <td>10.85</td>
      <td></td>
    </tr>
    <!-- 행 사이에 td 1개짜리 빈 구분행이 존재 (5개 행마다) -->
    <tr><td colspan="13"></td></tr>
    ...
  </tbody>
</table>
```

파싱 시 주의사항:
- **전일비 컬럼**: `<img alt="상승">` 또는 `<img alt="하락">` + 숫자가 합쳐진 텍스트. `get_text()`하면 "상승15,500" 형태. 숫자만 추출 후 img alt로 부호 판별 필요
- **구분행**: 5종목마다 td 1개짜리 빈 행이 삽입됨. `len(tds) < 12` 필터로 제거
- **N/A 값**: PER, ROE가 없는 종목은 "N/A" 표시. float 변환 시 예외 처리 필요
- **종목코드**: `<a href="/item/main.naver?code=005930">`에서 정규식으로 추출

### 3-4. 페이지네이션

- 페이지당 50종목
- KOSPI: 약 50페이지 (2,464종목)
- KOSDAQ: 약 37페이지 (1,822종목)
- 마지막 페이지: `<td class="pgRR"><a href="?sosok=0&page=50">` 에서 추출

---

## 4. 구현 핵심 포인트

### 4-1. 세션 관리
```python
session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 ...",  # 필수: 없으면 403
    "Referer": "https://finance.naver.com/sise/",
})
```
Session 객체 사용으로 쿠키 자동 유지, 커넥션 재사용으로 성능 향상.

### 4-2. 안티봇 대응
- User-Agent 헤더 설정 (브라우저 위장)
- 요청 간 0.3초 딜레이 (서버 부하 방지)
- 재시도 로직 (3회, exponential backoff)

### 4-3. 데이터 정제
- 쉼표 제거 후 숫자 변환: `"18,269,621"` -> `18269621`
- 한글 텍스트 제거: `"상승15,500"` -> 정규식 `[^\d]` 로 숫자만 추출
- 부호 판별: img alt 속성의 "상승"/"하락"으로 양/음수 결정
- N/A 처리: PER/ROE 미제공 종목은 0.0으로 처리

### 4-4. 수집 성능
- 전종목 수집 시간: 약 36초 (87페이지, 0.3초 간격)
- 데이터 크기: JSON 약 1.5MB, CSV 약 500KB

---

## 5. 수집 결과 요약

### 시장별 통계
| 시장 | 종목수 | 총시가총액 | 평균PER | 평균ROE |
|------|--------|-----------|---------|---------|
| KOSPI | 2,464 | 7,328조원 | 37.40 | 13.92% |
| KOSDAQ | 1,822 | 635조원 | 91.37 | 14.45% |

### 시가총액 TOP 5
1. 삼성전자 (005930) - 1,827조원, PER 25.3
2. SK하이닉스 (000660) - 1,628조원, PER 22.1
3. SK스퀘어 (402340) - 169조원, PER 19.2
4. 삼성전자우 (005935) - 156조원
5. 현대차 (005380) - 141조원, PER 21.2

### 스크리닝 결과
- 저PER 종목 (PER<=10, 시총 1조+): 53건
- 고ROE 종목 (ROE>=15%, 시총 5천억+): 102건
- 외국인 보유비율 TOP 20: S-Oil(78.3%), 삼성전자우(77.1%), KB금융(75.9%) 등

---

## 6. 트러블슈팅 기록

### 이슈 1: KRX "LOGOUT" 응답
- 증상: OTP/JSON API 요청 시 "LOGOUT" 문자열만 반환
- 원인: KRX 데이터시스템 전면 로그인 필수 전환
- 해결: 네이버 금융으로 피벗

### 이슈 2: 전일비 파싱 실패
- 증상: 모든 페이지에서 0종목 수집 (파싱 에러가 except로 무시됨)
- 원인: `tds[3].get_text(strip=True)`가 "상승15,500" 반환 -> int() 변환 실패
- 해결: `re.sub(r"[^\d]", "", text)`로 숫자만 추출하는 방식으로 변경

### 이슈 3: 등락률 부호
- 증상: 하락 종목도 양수로 표시
- 원인: 등락률 텍스트에 "-"가 없고 별도 이미지 태그로 부호 표시
- 해결: `<img alt="하락">` 존재 여부로 부호 판별

---

## 7. 파일 구조

```
04_krx_scraper/
├── analysis.md          <- 이 문서
├── scraper.py           <- 스크래퍼 모듈 (NaverFinanceScraper)
├── data_processor.py    <- 데이터 가공/분석/스크리닝
└── output/
    ├── market_data_YYYYMMDD.csv   <- 전종목 원본 데이터
    ├── market_data_YYYYMMDD.json  <- 전종목 원본 데이터 (메타 포함)
    ├── screen_low_per.csv         <- 저PER 스크리닝 결과
    ├── screen_high_roe.csv        <- 고ROE 스크리닝 결과
    └── screen_foreign_top.csv     <- 외국인 보유비율 TOP
```

---

## 8. 사용한 기술 스택

- Python 3.x
- requests: HTTP 통신, 세션 관리
- BeautifulSoup4: HTML 파싱
- dataclass: 구조화된 데이터 모델
- 정규표현식: 데이터 정제, 코드 추출
