"""
포트폴리오 프로젝트 1: 로그인 기반 사이트 스크래핑

대상: quotes.toscrape.com (스크래핑 연습용 사이트)
핵심: 브라우저 없이 HTTP 요청만으로 로그인 -> 데이터 추출

[ 분석 과정 ]

1. DevTools > Network 탭에서 로그인 요청 캡처:
   - URL: https://quotes.toscrape.com/login
   - Method: POST
   - Content-Type: application/x-www-form-urlencoded
   - Form Data: csrf_token=xxx&username=xxx&password=xxx

2. 로그인 흐름:
   GET /login  -> HTML에서 csrf_token 추출
   POST /login -> csrf_token + username + password 전송
   302 Redirect -> / (메인 페이지, 로그인 성공)

3. 데이터 수집:
   GET /page/1 ~ /page/N -> 각 페이지에서 명언+저자 파싱
"""

import csv
import json
import logging
import time
from dataclasses import dataclass, asdict

import requests
from bs4 import BeautifulSoup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 데이터 모델
# ---------------------------------------------------------------------------
@dataclass
class Quote:
    text: str
    author: str
    tags: list[str]


# ---------------------------------------------------------------------------
# 스크래퍼 모듈
# ---------------------------------------------------------------------------
class QuoteScraper:
    """
    HTTP 직접 통신 방식의 스크래퍼.

    실무 스크래핑 모듈과 동일한 구조:
    - 세션 관리 (쿠키 자동 유지)
    - CSRF 토큰 처리
    - 에러 핸들링 및 재시도
    - 로깅
    """

    BASE_URL = "https://quotes.toscrape.com"
    MAX_RETRIES = 3
    RETRY_DELAY = 2  # seconds

    def __init__(self):
        self.session = requests.Session()
        # 실제 브라우저와 동일한 헤더 설정 (안티봇 우회 기본)
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
        })
        self._logged_in = False

    # ----- 인증 -----

    def _extract_csrf_token(self, html: str) -> str:
        """
        로그인 페이지 HTML에서 CSRF 토큰 추출.

        분석 포인트:
        - <input type="hidden" name="csrf_token" value="...">
        - 금융 사이트도 동일한 패턴 (hidden 필드에 토큰)
        - 이 토큰 없이 POST하면 403 발생
        """
        soup = BeautifulSoup(html, "html.parser")
        token_input = soup.find("input", {"name": "csrf_token"})
        if not token_input:
            raise ValueError("CSRF 토큰을 찾을 수 없음 - 사이트 구조 변경 확인 필요")
        return token_input["value"]

    def login(self, username: str = "admin", password: str = "admin") -> bool:
        """
        로그인 수행.

        통신 흐름:
        1) GET /login -> 페이지 로드 + CSRF 토큰 획득 + 세션 쿠키 수신
        2) POST /login -> CSRF 토큰 + 인증정보 전송
        3) 302 -> / 리다이렉트 = 로그인 성공
        """
        logger.info("로그인 시도: GET /login")

        # Step 1: 로그인 페이지에서 CSRF 토큰 추출
        resp = self._request_with_retry("GET", f"{self.BASE_URL}/login")
        csrf_token = self._extract_csrf_token(resp.text)
        logger.info(f"CSRF 토큰 획득: {csrf_token[:20]}...")

        # Step 2: 로그인 POST 요청
        login_data = {
            "csrf_token": csrf_token,
            "username": username,
            "password": password,
        }
        logger.info("로그인 시도: POST /login")
        resp = self._request_with_retry(
            "POST",
            f"{self.BASE_URL}/login",
            data=login_data,
            # Referer 헤더: 실제 브라우저 동작 모방
            headers={"Referer": f"{self.BASE_URL}/login"},
        )

        # Step 3: 로그인 성공 여부 확인
        # 방법 1: 응답에 "Logout" 링크 존재 여부
        # 방법 2: 리다이렉트 히스토리 확인
        if "Logout" in resp.text:
            logger.info("로그인 성공")
            logger.info(f"세션 쿠키: {dict(self.session.cookies)}")
            self._logged_in = True
            return True

        logger.error("로그인 실패 - 응답에 Logout 링크 없음")
        return False

    # ----- 데이터 수집 -----

    def scrape_quotes(self, max_pages: int = 5) -> list[Quote]:
        """
        명언 데이터 수집.

        실무 패턴:
        - 페이지네이션 처리
        - 다음 페이지 존재 여부 확인 후 순회
        - 각 항목을 구조화된 데이터로 파싱
        """
        if not self._logged_in:
            logger.warning("로그인되지 않은 상태 - 로그인 먼저 수행")
            self.login()

        all_quotes: list[Quote] = []
        page = 1

        while page <= max_pages:
            url = f"{self.BASE_URL}/page/{page}/"
            logger.info(f"페이지 수집 중: {url}")

            resp = self._request_with_retry("GET", url)
            quotes, has_next = self._parse_quotes_page(resp.text)
            all_quotes.extend(quotes)

            logger.info(f"  -> {len(quotes)}개 수집 (누적: {len(all_quotes)}개)")

            if not has_next:
                logger.info("마지막 페이지 도달")
                break

            page += 1
            # 요청 간 딜레이 (서버 부하 방지, 차단 방지)
            time.sleep(0.5)

        return all_quotes

    def _parse_quotes_page(self, html: str) -> tuple[list[Quote], bool]:
        """단일 페이지에서 명언 데이터 파싱."""
        soup = BeautifulSoup(html, "html.parser")
        quotes = []

        for div in soup.find_all("div", class_="quote"):
            text = div.find("span", class_="text").get_text(strip=True)
            author = div.find("small", class_="author").get_text(strip=True)
            tags = [
                tag.get_text(strip=True)
                for tag in div.find_all("a", class_="tag")
            ]
            quotes.append(Quote(text=text, author=author, tags=tags))

        # 다음 페이지 존재 여부
        has_next = soup.find("li", class_="next") is not None
        return quotes, has_next

    # ----- HTTP 통신 (재시도 로직) -----

    def _request_with_retry(self, method: str, url: str, **kwargs) -> requests.Response:
        """
        HTTP 요청 + 자동 재시도.

        실무에서 필수인 이유:
        - 금융 사이트는 간헐적 타임아웃 발생
        - 세션 만료 시 재로그인 필요
        - 네트워크 일시 장애 대응
        """
        for attempt in range(1, self.MAX_RETRIES + 1):
            try:
                resp = self.session.request(method, url, timeout=30, **kwargs)

                if resp.status_code == 403:
                    logger.warning(f"403 Forbidden (시도 {attempt}/{self.MAX_RETRIES})")
                    time.sleep(self.RETRY_DELAY * attempt)
                    continue

                if resp.status_code == 302 and "login" in resp.headers.get("Location", ""):
                    logger.warning("세션 만료 감지 - 재로그인 필요")
                    self._logged_in = False
                    self.login()
                    continue

                resp.raise_for_status()
                return resp

            except requests.exceptions.Timeout:
                logger.warning(f"타임아웃 (시도 {attempt}/{self.MAX_RETRIES})")
                time.sleep(self.RETRY_DELAY * attempt)
            except requests.exceptions.ConnectionError:
                logger.warning(f"연결 실패 (시도 {attempt}/{self.MAX_RETRIES})")
                time.sleep(self.RETRY_DELAY * attempt)

        raise RuntimeError(f"{self.MAX_RETRIES}회 재시도 후에도 요청 실패: {url}")

    # ----- 결과 저장 -----

    @staticmethod
    def save_to_json(quotes: list[Quote], filepath: str = "result.json"):
        data = [asdict(q) for q in quotes]
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info(f"JSON 저장 완료: {filepath} ({len(quotes)}건)")

    @staticmethod
    def save_to_csv(quotes: list[Quote], filepath: str = "result.csv"):
        with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["text", "author", "tags"])
            for q in quotes:
                writer.writerow([q.text, q.author, ", ".join(q.tags)])
        logger.info(f"CSV 저장 완료: {filepath} ({len(quotes)}건)")


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------
def main():
    scraper = QuoteScraper()

    # 1. 로그인
    print("\n" + "=" * 60)
    print("STEP 1: 로그인 (HTTP 직접 통신)")
    print("=" * 60)
    success = scraper.login(username="admin", password="admin")
    if not success:
        print("로그인 실패. 종료합니다.")
        return

    # 2. 데이터 수집
    print("\n" + "=" * 60)
    print("STEP 2: 데이터 수집 (페이지네이션)")
    print("=" * 60)
    quotes = scraper.scrape_quotes(max_pages=3)

    # 3. 결과 출력
    print("\n" + "=" * 60)
    print(f"STEP 3: 수집 결과 ({len(quotes)}건)")
    print("=" * 60)
    for i, q in enumerate(quotes[:5], 1):
        print(f"\n[{i}] {q.text[:60]}...")
        print(f"    - 저자: {q.author}")
        print(f"    - 태그: {', '.join(q.tags)}")

    if len(quotes) > 5:
        print(f"\n  ... 외 {len(quotes) - 5}건")

    # 4. 저장
    scraper.save_to_json(quotes, "result.json")
    scraper.save_to_csv(quotes, "result.csv")

    print("\n완료!")


if __name__ == "__main__":
    main()
