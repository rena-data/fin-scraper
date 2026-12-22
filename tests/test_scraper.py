import asyncio
import csv
import json
import threading
import time
from types import SimpleNamespace

import pytest
from scraper import NaverFinanceScraper, StockData

SAMPLE_MARKET_HTML = """
<html>
<body>
<table class="type_2">
  <thead>
    <tr>
      <th>N</th><th>종목명</th><th>현재가</th><th>전일비</th><th>등락률</th>
      <th>액면가</th><th>시가총액</th><th>상장주식수</th><th>외국인비율</th>
      <th>거래량</th><th>PER</th><th>ROE</th><th>토론실</th>
    </tr>
  </thead>
  <tbody>
    <tr><td colspan="13" class="blank_08"></td></tr>
    <tr>
      <td class="no">1</td>
      <td><a href="/item/main.naver?code=005930" class="tltle">삼성전자</a></td>
      <td class="number">75,000</td>
      <td class="number">
        <img src="ico_up.gif" alt="상승" />
        <span class="tah p11 red02">1,500</span>
      </td>
      <td class="number"><span class="tah p11 red01">+2.04%</span></td>
      <td class="number">100</td>
      <td class="number">4,477,336</td>
      <td class="number">5,969,783</td>
      <td class="number">55.12</td>
      <td class="number">12,345,678</td>
      <td class="number">15.23</td>
      <td class="number">9.85</td>
      <td></td>
    </tr>
    <tr><td colspan="13" class="division_line"></td></tr>
    <tr>
      <td class="no">2</td>
      <td><a href="/item/main.naver?code=000660" class="tltle">SK하이닉스</a></td>
      <td class="number">190,000</td>
      <td class="number">
        <img src="ico_down.gif" alt="하락" />
        <span class="tah p11 nv01">3,000</span>
      </td>
      <td class="number"><span class="tah p11 nv01">-1.55%</span></td>
      <td class="number">5,000</td>
      <td class="number">1,383,204</td>
      <td class="number">728,002</td>
      <td class="number">54.30</td>
      <td class="number">3,210,000</td>
      <td class="number">N/A</td>
      <td class="number">N/A</td>
      <td></td>
    </tr>
    <tr>
      <td class="no">3</td>
      <td><a href="/item/main.naver?code=035420" class="tltle">NAVER</a></td>
      <td class="number">180,000</td>
      <td class="number">
        <span class="tah p11">0</span>
      </td>
      <td class="number"><span class="tah p11">0.00%</span></td>
      <td class="number">100</td>
      <td class="number">295,000</td>
      <td class="number">162,408</td>
      <td class="number">45.00</td>
      <td class="number">500,000</td>
      <td class="number">-12.40</td>
      <td class="number">-3.15</td>
      <td></td>
    </tr>
  </tbody>
</table>
<table class="Nnavi">
  <tr>
    <td class="pgRR"><a href="/sise/sise_market_sum.naver?sosok=0&page=47">맨뒤</a></td>
  </tr>
</table>
</body>
</html>
"""


def test_parse_market_page_handles_img_alt_dividers_and_na():
    scraper = NaverFinanceScraper()
    stocks = scraper._parse_market_page(SAMPLE_MARKET_HTML, "KOSPI")

    assert len(stocks) == 3

    # 상승 (<img alt="상승">)
    samsung = stocks[0]
    assert samsung.code == "005930"
    assert samsung.name == "삼성전자"
    assert samsung.market == "KOSPI"
    assert samsung.price == 75000
    assert samsung.change == 1500
    assert samsung.change_pct == pytest.approx(2.04)
    assert samsung.market_cap == 4477336
    assert samsung.foreign_ratio == pytest.approx(55.12)
    assert samsung.per == pytest.approx(15.23)
    assert samsung.roe == pytest.approx(9.85)

    # 하락 (<img alt="하락">) + N/A -> None (0.0으로 강제 변환되지 않아야 함)
    hynix = stocks[1]
    assert hynix.code == "000660"
    assert hynix.change == -3000
    assert hynix.change_pct == pytest.approx(-1.55)
    assert hynix.per is None
    assert hynix.roe is None

    # 보합 + 적자 음수 PER/ROE 유지
    naver = stocks[2]
    assert naver.code == "035420"
    assert naver.change == 0
    assert naver.change_pct == pytest.approx(0.0)
    assert naver.per == pytest.approx(-12.40)
    assert naver.roe == pytest.approx(-3.15)


def test_parse_market_page_returns_empty_when_table_missing():
    scraper = NaverFinanceScraper()
    assert scraper._parse_market_page("<html><body>no table</body></html>", "KOSPI") == []


def test_get_total_pages(monkeypatch):
    scraper = NaverFinanceScraper()
    monkeypatch.setattr(
        scraper,
        "_request_with_retry",
        lambda url: SimpleNamespace(text=SAMPLE_MARKET_HTML),
    )
    assert scraper._get_total_pages(0) == 47

    monkeypatch.setattr(
        scraper,
        "_request_with_retry",
        lambda url: SimpleNamespace(text="<html><body></body></html>"),
    )
    assert scraper._get_total_pages(0) == 1


def test_async_scrape_all_preserves_order_and_respects_concurrency(monkeypatch):
    scraper = NaverFinanceScraper()
    scraper.REQUEST_DELAY = 0.0

    def make_page_html(code: str, name: str, total_pages: int = 2) -> str:
        return f"""
        <table class="type_2">
          <tr>
            <td>1</td>
            <td><a href="/item/main.naver?code={code}">{name}</a></td>
            <td>10,000</td><td><img alt="상승" />100</td><td>+1.00%</td>
            <td>500</td><td>10,000</td><td>1,000</td><td>10.0</td>
            <td>100</td><td>8.50</td><td>12.00</td><td></td>
          </tr>
        </table>
        <td class="pgRR"><a href="?page={total_pages}">맨뒤</a></td>
        """

    pages = {
        "sosok=0&page=1": make_page_html("000001", "코스피1"),
        "sosok=0&page=2": make_page_html("000002", "코스피2"),
        "sosok=1&page=1": make_page_html("100001", "코스닥1"),
        "sosok=1&page=2": make_page_html("100002", "코스닥2"),
    }

    def fake_request(url: str):
        for key, html in pages.items():
            if key in url:
                return SimpleNamespace(text=html)
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(scraper, "_request_with_retry", fake_request)

    stocks = asyncio.run(scraper.async_scrape_all(max_pages=2, max_concurrency=2))
    assert [s.code for s in stocks] == ["000001", "000002", "100001", "100002"]
    assert [s.market for s in stocks] == ["KOSPI", "KOSPI", "KOSDAQ", "KOSDAQ"]


def test_async_scrape_market_spaces_request_starts_with_overlap(monkeypatch):
    scraper = NaverFinanceScraper()
    delay = 0.05
    scraper.REQUEST_DELAY = delay

    start_times: list[float] = []
    in_flight = 0
    max_in_flight = 0
    state_lock = threading.Lock()

    def fake_request(url: str):
        nonlocal in_flight, max_in_flight
        now = time.monotonic()
        with state_lock:
            start_times.append(now)
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
        try:
            # 응답 지연을 delay보다 길게 두어 동시 워커의 in-flight 중첩을 검증
            time.sleep(delay * 2.5)
        finally:
            with state_lock:
                in_flight -= 1
        return SimpleNamespace(text=SAMPLE_MARKET_HTML)

    monkeypatch.setattr(scraper, "_request_with_retry", fake_request)

    stocks = asyncio.run(scraper.async_scrape_market("KOSPI", max_pages=4, max_concurrency=4))
    assert len(stocks) == 12  # 4 pages * 3 sample stocks

    # _get_total_pages(1회) + 4페이지 = 총 5회 요청
    assert len(start_times) == 5
    start_times.sort()
    gaps = [b - a for a, b in zip(start_times, start_times[1:])]
    for gap in gaps:
        assert gap >= delay * 0.8, f"요청 시작 간격이 설정값({delay}s)보다 짧습니다: {gap:.4f}s"

    # Semaphore(4) 범위 내에서 요청 간 in-flight 중첩이 실제로 발생해야 함
    assert max_in_flight >= 2


def test_async_scrape_market_rejects_invalid_concurrency():
    scraper = NaverFinanceScraper()
    with pytest.raises(ValueError, match="max_concurrency"):
        asyncio.run(scraper.async_scrape_market("KOSPI", max_concurrency=0))


def test_save_to_json_and_csv_preserve_none(tmp_path):
    stocks = [
        StockData(
            code="000660",
            name="SK하이닉스",
            market="KOSPI",
            price=190000,
            change=-3000,
            change_pct=-1.55,
            market_cap=1383204,
            shares=728002,
            foreign_ratio=54.3,
            volume=3210000,
            per=None,
            roe=None,
        )
    ]

    json_path = tmp_path / "out.json"
    csv_path = tmp_path / "out.csv"

    NaverFinanceScraper.save_to_json(stocks, str(json_path))
    NaverFinanceScraper.save_to_csv(stocks, str(csv_path))

    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["total_count"] == 1
    assert loaded["stocks"][0]["per"] is None
    assert loaded["stocks"][0]["roe"] is None

    with open(csv_path, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert rows[0]["per"] == ""
    assert rows[0]["roe"] == ""
