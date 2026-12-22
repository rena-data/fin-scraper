"""
금융 데이터 스크래퍼 - 네이버 금융 시가총액 전종목 수집

[ 프로젝트 배경 ]
원래 타겟: KRX 정보데이터시스템 (data.krx.co.kr)
  -> 2024년 이후 전 페이지 로그인 필수로 전환됨
  -> OTP/JSON API 모두 "LOGOUT" 응답 반환
  -> 분석 과정은 analysis.md에 문서화

피벗 타겟: 네이버 금융 (finance.naver.com)
  -> 로그인 없이 공개 데이터 접근 가능
  -> 시가총액 순위 전종목 + 투자지표 제공

[ 통신 흐름 ]
GET /sise/sise_market_sum.naver?sosok={0|1}&page={N}
  -> KOSPI(0) / KOSDAQ(1) 시가총액 순위
  -> 페이지당 50종목, 테이블 HTML 파싱
  -> 종목코드, 종목명, 현재가, 등락률, 시가총액, PER, ROE 등 추출
"""

import argparse
import asyncio
import csv
import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import ClassVar

import requests
from bs4 import BeautifulSoup
from report_generator import generate_screener_html

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 데이터 모델
# ---------------------------------------------------------------------------
@dataclass
class StockData:
    code: str               # 종목코드 (e.g. "005930")
    name: str               # 종목명
    market: str             # KOSPI / KOSDAQ
    price: int              # 현재가
    change: int             # 전일비 (부호 포함)
    change_pct: float       # 등락률 (%)
    market_cap: int         # 시가총액 (억원)
    shares: int             # 상장주식수
    foreign_ratio: float    # 외국인비율 (%)
    volume: int             # 거래량
    per: float | None       # PER (결측치 N/A -> None)
    roe: float | None       # ROE (%) (결측치 N/A -> None)


# ---------------------------------------------------------------------------
# 비동기 요청 속도 제한기
# ---------------------------------------------------------------------------
class _AsyncRateLimiter:
    """여러 코루틴 워커 간 요청 시작 시각을 최소 간격으로 직렬화."""

    def __init__(self, min_interval: float) -> None:
        self._min_interval = max(0.0, min_interval)
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0

    async def acquire(self) -> None:
        if self._min_interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            while now < self._next_allowed:
                await asyncio.sleep(self._next_allowed - now)
                now = time.monotonic()
            self._next_allowed = now + self._min_interval


# ---------------------------------------------------------------------------
# 스크래퍼
# ---------------------------------------------------------------------------
class NaverFinanceScraper:
    """
    네이버 금융 시가총액 순위 스크래퍼.

    실무 패턴 적용:
    - requests.Session으로 쿠키/헤더 자동 관리
    - 요청 간 딜레이 (서버 부하 방지 + 차단 방지)
    - 재시도 로직 (네트워크 오류 대응)
    - asyncio + Semaphore 기반 동시 수집 지원 (async_scrape_all)
    - 구조화된 데이터 모델 (dataclass)
    """

    BASE_URL = "https://finance.naver.com"
    MAX_RETRIES = 3
    RETRY_DELAY = 2
    REQUEST_DELAY = 0.3  # 요청 간 간격 (초)

    MARKETS: ClassVar[dict[str, int]] = {
        "KOSPI": 0,
        "KOSDAQ": 1,
    }

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
            "Referer": "https://finance.naver.com/sise/",
        })

    # ----- 데이터 수집 (동기) -----

    def scrape_market(self, market: str = "KOSPI", max_pages: int | None = None) -> list[StockData]:
        """특정 시장의 시가총액 순위 전종목 수집."""
        sosok = self.MARKETS[market]
        all_stocks: list[StockData] = []

        # 첫 페이지에서 총 페이지 수 확인
        total_pages = self._get_total_pages(sosok)
        if max_pages:
            total_pages = min(total_pages, max_pages)

        logger.info(f"[{market}] 수집 시작: 총 {total_pages}페이지")

        for page in range(1, total_pages + 1):
            url = f"{self.BASE_URL}/sise/sise_market_sum.naver?sosok={sosok}&page={page}"
            resp = self._request_with_retry(url)
            stocks = self._parse_market_page(resp.text, market)
            all_stocks.extend(stocks)

            logger.info(f"  [{market}] {page}/{total_pages}p -> {len(stocks)}종목 (누적 {len(all_stocks)})")

            if page < total_pages:
                time.sleep(self.REQUEST_DELAY)

        return all_stocks

    def scrape_all_markets(self, max_pages: int | None = None) -> list[StockData]:
        """KOSPI + KOSDAQ 전종목 수집."""
        all_stocks: list[StockData] = []
        for market in self.MARKETS:
            stocks = self.scrape_market(market, max_pages)
            all_stocks.extend(stocks)
        return all_stocks

    # ----- 데이터 수집 (비동기 / 동시성 제어) -----

    async def async_scrape_market(
        self,
        market: str = "KOSPI",
        max_pages: int | None = None,
        max_concurrency: int = 4,
        _rate_limiter: _AsyncRateLimiter | None = None,
    ) -> list[StockData]:
        """asyncio.Semaphore와 공유 rate limiter를 적용한 특정 시장 동시 수집."""
        if max_concurrency < 1:
            raise ValueError("max_concurrency는 1 이상이어야 합니다.")

        rate_limiter = _rate_limiter or _AsyncRateLimiter(self.REQUEST_DELAY)
        sosok = self.MARKETS[market]
        await rate_limiter.acquire()
        total_pages = await asyncio.to_thread(self._get_total_pages, sosok)
        if max_pages:
            total_pages = min(total_pages, max_pages)

        logger.info(f"[{market}] 비동기 수집 시작: 총 {total_pages}페이지 (동시성={max_concurrency})")

        semaphore = asyncio.Semaphore(max_concurrency)

        async def _fetch_page(page: int) -> tuple[int, list[StockData]]:
            async with semaphore:
                await rate_limiter.acquire()
                url = f"{self.BASE_URL}/sise/sise_market_sum.naver?sosok={sosok}&page={page}"
                resp = await asyncio.to_thread(self._request_with_retry, url)
                stocks = self._parse_market_page(resp.text, market)
                logger.info(f"  [{market}] {page}/{total_pages}p -> {len(stocks)}종목")
                return page, stocks

        page_results = await asyncio.gather(
            *(_fetch_page(page) for page in range(1, total_pages + 1))
        )
        page_results.sort(key=lambda item: item[0])

        all_stocks: list[StockData] = []
        for _, stocks in page_results:
            all_stocks.extend(stocks)
        return all_stocks

    async def async_scrape_all(
        self,
        max_pages: int | None = None,
        max_concurrency: int = 4,
    ) -> list[StockData]:
        """KOSPI + KOSDAQ 전종목 비동기 동시 수집."""
        rate_limiter = _AsyncRateLimiter(self.REQUEST_DELAY)
        all_stocks: list[StockData] = []
        for market in self.MARKETS:
            stocks = await self.async_scrape_market(
                market=market,
                max_pages=max_pages,
                max_concurrency=max_concurrency,
                _rate_limiter=rate_limiter,
            )
            all_stocks.extend(stocks)
        return all_stocks

    # ----- HTML 파싱 -----

    def _get_total_pages(self, sosok: int) -> int:
        """마지막 페이지 번호 추출."""
        resp = self._request_with_retry(
            f"{self.BASE_URL}/sise/sise_market_sum.naver?sosok={sosok}&page=1"
        )
        soup = BeautifulSoup(resp.text, "html.parser")
        pg_rr = soup.find("td", class_="pgRR")
        if pg_rr:
            link = pg_rr.find("a")
            if link:
                m = re.search(r"page=(\d+)", link["href"])
                if m:
                    return int(m.group(1))
        return 1

    def _parse_market_page(self, html: str, market: str) -> list[StockData]:
        """시가총액 순위 테이블 파싱."""
        soup = BeautifulSoup(html, "html.parser")
        table = soup.find("table", class_="type_2")
        if not table:
            return []

        stocks = []
        for tr in table.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 12:
                continue

            # 종목 링크가 있는 행만 처리
            link = tr.find("a", href=re.compile(r"/item/main"))
            if not link:
                continue

            code_match = re.search(r"code=(\d+)", link["href"])
            if not code_match:
                continue

            try:
                stock = self._parse_row(tds, code_match.group(1), link.get_text(strip=True), market)
                if stock:
                    stocks.append(stock)
            except (ValueError, IndexError) as e:
                logger.debug(f"파싱 실패: {e}")
                continue

        return stocks

    def _parse_row(self, tds: list, code: str, name: str, market: str) -> StockData | None:
        """테이블 행 하나를 StockData로 변환."""
        def parse_int(text: str) -> int:
            cleaned = re.sub(r"[^\d]", "", text)
            return int(cleaned) if cleaned else 0

        def parse_optional_float(text: str) -> float | None:
            stripped = text.strip()
            if not stripped or stripped.upper() in {"N/A", "NAN", "-"}:
                return None
            cleaned = re.sub(r"[^\d.\-]", "", stripped)
            if not cleaned or cleaned in {"-", ".", "-."}:
                return None
            return float(cleaned)

        def parse_float(text: str) -> float:
            val = parse_optional_float(text)
            return val if val is not None else 0.0

        # 전일비 부호 판별: "상승"/"하락" 텍스트 또는 img alt
        change_raw = tds[3].get_text(strip=True)
        change_val = parse_int(change_raw)
        is_down = "하락" in change_raw or "하한" in change_raw
        is_up = "상승" in change_raw or "상한" in change_raw
        change_img = tds[3].find("img")
        if change_img:
            alt = change_img.get("alt", "")
            if "하락" in alt or "하한" in alt:
                is_down = True
            elif "상승" in alt or "상한" in alt:
                is_up = True
        if is_down:
            change_val = -change_val

        # 등락률 부호
        pct_text = tds[4].get_text(strip=True)
        change_pct = parse_float(pct_text)
        if is_down:
            change_pct = -abs(change_pct)
        elif is_up:
            change_pct = abs(change_pct)

        return StockData(
            code=code,
            name=name,
            market=market,
            price=parse_int(tds[2].get_text(strip=True)),
            change=change_val,
            change_pct=change_pct,
            market_cap=parse_int(tds[6].get_text(strip=True)),
            shares=parse_int(tds[7].get_text(strip=True)),
            foreign_ratio=parse_float(tds[8].get_text(strip=True)),
            volume=parse_int(tds[9].get_text(strip=True)),
            per=parse_optional_float(tds[10].get_text(strip=True)),
            roe=parse_optional_float(tds[11].get_text(strip=True)),
        )

    # ----- HTTP 통신 -----

    def _request_with_retry(self, url: str) -> requests.Response:
        """HTTP GET + 재시도."""
        for attempt in range(1, self.MAX_RETRIES + 1):
            try:
                resp = self.session.get(url, timeout=15)
                resp.raise_for_status()
                return resp
            except requests.exceptions.RequestException as e:
                logger.warning(f"요청 실패 (시도 {attempt}/{self.MAX_RETRIES}): {e}")
                if attempt < self.MAX_RETRIES:
                    time.sleep(self.RETRY_DELAY * attempt)
        raise RuntimeError(f"{self.MAX_RETRIES}회 재시도 실패: {url}")

    # ----- 저장 -----

    @staticmethod
    def save_to_csv(stocks: list[StockData], filepath: str):
        fieldnames = [
            "code", "name", "market", "price", "change", "change_pct",
            "market_cap", "shares", "foreign_ratio", "volume", "per", "roe",
        ]
        with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for s in stocks:
                writer.writerow(asdict(s))
        logger.info(f"CSV 저장: {filepath} ({len(stocks)}건)")

    @staticmethod
    def save_to_json(stocks: list[StockData], filepath: str):
        data = {
            "collected_at": datetime.now().astimezone().isoformat(),
            "total_count": len(stocks),
            "stocks": [asdict(s) for s in stocks],
        }
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info(f"JSON 저장: {filepath} ({len(stocks)}건)")


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="네이버 금융 시가총액 전종목 수집기")
    parser.add_argument(
        "--async",
        dest="use_async",
        action="store_true",
        help="asyncio 기반 동시 수집 모드 사용",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="비동기 수집 시 최대 동시 요청 수 (기본값: 4)",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="시장별 최대 수집 페이지 수 (테스트용)",
    )
    parser.add_argument(
        "--html-report",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="수집 후 인터랙티브 HTML 스크리너 리포트 생성 (경로 미지정 시 output/screener_report_{YYYYMMDD}.html)",
    )
    args = parser.parse_args(argv)

    scraper = NaverFinanceScraper()

    print("=" * 60)
    print("네이버 금융 - 시가총액 전종목 수집기")
    print("=" * 60)

    # KOSPI + KOSDAQ 전종목 수집
    if args.use_async:
        all_stocks = asyncio.run(
            scraper.async_scrape_all(
                max_pages=args.max_pages,
                max_concurrency=args.concurrency,
            )
        )
    else:
        all_stocks = scraper.scrape_all_markets(max_pages=args.max_pages)

    # 결과 요약
    kospi = [s for s in all_stocks if s.market == "KOSPI"]
    kosdaq = [s for s in all_stocks if s.market == "KOSDAQ"]
    print(f"\n수집 완료: KOSPI {len(kospi)}종목 + KOSDAQ {len(kosdaq)}종목 = 총 {len(all_stocks)}종목")

    # 시가총액 TOP 10
    print(f"\n{'='*60}")
    print("시가총액 TOP 10")
    print(f"{'='*60}")
    top10 = sorted(all_stocks, key=lambda s: s.market_cap, reverse=True)[:10]
    print(f"{'순위':>4} {'종목명':<14} {'현재가':>10} {'시가총액(억)':>12} {'PER':>8} {'ROE':>8}")
    print("-" * 60)
    for i, s in enumerate(top10, 1):
        per_str = f"{s.per:>8.2f}" if s.per is not None else f"{'N/A':>8}"
        roe_str = f"{s.roe:>8.2f}" if s.roe is not None else f"{'N/A':>8}"
        print(f"{i:>4} {s.name:<14} {s.price:>10,} {s.market_cap:>12,} {per_str} {roe_str}")

    # 저장
    output_dir = os.path.join(os.path.dirname(__file__), "output")
    os.makedirs(output_dir, exist_ok=True)

    today = datetime.now().astimezone().strftime("%Y%m%d")
    scraper.save_to_csv(all_stocks, os.path.join(output_dir, f"market_data_{today}.csv"))
    scraper.save_to_json(all_stocks, os.path.join(output_dir, f"market_data_{today}.json"))

    if args.html_report is not None:
        report_path = args.html_report or os.path.join(output_dir, f"screener_report_{today}.html")
        generate_screener_html(all_stocks, output_path=report_path)
        print(f"HTML 리포트 저장: {report_path}")

    print(f"\n저장 완료: output/market_data_{today}.csv / .json")
    return all_stocks


if __name__ == "__main__":
    main()
