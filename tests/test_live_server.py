import email.parser
import io
import json
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from live_server import (
    LiveRefreshService,
    LiveScreenerRequestHandler,
    fetch_naver_mobile_stocks,
)
from report_generator import generate_screener_html


class _FakeHeaders:
    def __init__(self, charset: str = "utf-8") -> None:
        self._charset = charset

    def get_content_charset(self) -> str:
        return self._charset


class _FakeHTTPResponse:
    """urllib.request.urlopen 컨텍스트 매니저 모킹용 가짜 응답."""

    def __init__(self, payload: dict[str, Any], charset: str = "utf-8") -> None:
        self._body = json.dumps(payload, ensure_ascii=False).encode(charset)
        self.headers = _FakeHeaders(charset)

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class _FakeSocket:
    """소켓 바인딩 없이 BaseHTTPRequestHandler를 전체 HTTP 와이어 레벨로 테스트하는 인메모리 소켓."""

    def __init__(self, raw_request: bytes) -> None:
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, *_args, **_kwargs):
        if "r" in mode:
            return self._rfile
        return self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def close(self) -> None:
        return None

    @property
    def response_bytes(self) -> bytes:
        return self._wfile.getvalue()


class _FakeServer:
    def __init__(self, service: LiveRefreshService) -> None:
        self.service = service
        self.server_name = "127.0.0.1"
        self.server_port = 8000


def _dispatch_http(
    service: LiveRefreshService,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """LiveScreenerRequestHandler에 실제 HTTP/1.1 요청을 전달하고 상태코드/헤더/본문을 파싱한다."""
    body_bytes = b""
    headers = ["Host: 127.0.0.1:8000"]
    if json_body is not None:
        body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        headers.append("Content-Type: application/json")
        headers.append(f"Content-Length: {len(body_bytes)}")
    raw_req = (
        f"{method} {path} HTTP/1.1\r\n" + "\r\n".join(headers) + "\r\n\r\n"
    ).encode("utf-8") + body_bytes

    sock = _FakeSocket(raw_req)
    LiveScreenerRequestHandler(sock, ("127.0.0.1", 12345), _FakeServer(service))

    raw_resp = sock.response_bytes
    header_part, _, resp_body = raw_resp.partition(b"\r\n\r\n")
    status_line, _, header_lines = header_part.decode("iso-8859-1").partition("\r\n")
    status_code = int(status_line.split(" ", 2)[1])
    parsed_headers = dict(email.parser.Parser().parsestr(header_lines).items())
    return status_code, parsed_headers, resp_body


def _sample_baseline_stocks() -> list[dict[str, Any]]:
    return [
        {
            "code": "005930",
            "name": "삼성전자",
            "market": "KOSPI",
            "price": 175000,
            "change": 500,
            "change_pct": 0.29,
            "market_cap": 10200000,
            "shares": 5969783,
            "foreign_ratio": 55.12,
            "volume": 9000000,
            "per": 9.2,
            "roe": 16.5,
        },
        {
            "code": "000660",
            "name": "SK하이닉스",
            "market": "KOSPI",
            "price": 210000,
            "change": -1000,
            "change_pct": -0.47,
            "market_cap": 1528800,
            "shares": 728002,
            "foreign_ratio": 54.3,
            "volume": 3000000,
            "per": 14.8,
            "roe": 18.0,
        },
        {
            "code": "196170",
            "name": "알테오젠",
            "market": "KOSDAQ",
            "price": 200000,
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 106000,
            "shares": 53000,
            "foreign_ratio": 21.5,
            "volume": 500000,
            "per": 8.1,
            "roe": 21.0,
        },
    ]


def _write_snapshot(path: Path, stocks: list[dict[str, Any]], collected_at: str) -> None:
    path.write_text(
        json.dumps(
            {
                "collected_at": collected_at,
                "total_count": len(stocks),
                "stocks": stocks,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def _make_naver_mobile_urlopen_mock():
    """KOSPI/KOSDAQ 네이버 모바일 API 응답을 모킹하는 urlopen 함수 생성."""
    pages_data: dict[tuple[str, int], dict[str, Any]] = {
        ("KOSPI", 1): {
            "totalCount": 3,
            "marketStatus": "OPEN",
            "stocks": [
                {
                    "itemCode": "005930",
                    "stockName": "삼성전자",
                    "closePriceRaw": "180200",
                    "compareToPreviousClosePriceRaw": "1300",
                    "compareToPreviousPrice": {"name": "RISING"},
                    "fluctuationsRatio": "0.73",
                    "accumulatedTradingVolumeRaw": "10136752",
                    "marketValue": "10,534,994",
                    "localTradedAt": "2026-12-23T13:21:23+09:00",
                },
                {
                    "itemCode": "000660",
                    "stockName": "SK하이닉스",
                    "closePriceRaw": "205000",
                    "compareToPreviousClosePriceRaw": "5000",
                    "compareToPreviousPrice": {"name": "FALLING"},
                    "fluctuationsRatio": "2.38",
                    "accumulatedTradingVolumeRaw": "4120000",
                    "marketValue": "1,492,400",
                    "localTradedAt": "2026-12-23T13:21:25+09:00",
                },
            ],
        },
        ("KOSPI", 2): {
            "totalCount": 3,
            "marketStatus": "OPEN",
            "stocks": [
                {
                    "itemCode": "035420",
                    "stockName": "NAVER",
                    "closePriceRaw": "195000",
                    "compareToPreviousClosePriceRaw": "0",
                    "compareToPreviousPrice": {"name": "UNCHANGED"},
                    "fluctuationsRatio": "0.00",
                    "accumulatedTradingVolumeRaw": "612300",
                    "marketValue": "316,695",
                    "localTradedAt": "2026-12-23T13:21:20+09:00",
                },
            ],
        },
        ("KOSDAQ", 1): {
            "totalCount": 1,
            "marketStatus": "OPEN",
            "stocks": [
                {
                    "itemCode": "196170",
                    "stockName": "알테오젠",
                    "closePriceRaw": "215000",
                    "compareToPreviousClosePriceRaw": "15000",
                    "compareToPreviousPrice": {"name": "RISING"},
                    "fluctuationsRatio": "7.50",
                    "accumulatedTradingVolumeRaw": "980000",
                    "marketValue": "113,950",
                    "localTradedAt": "2026-12-23T13:21:26+09:00",
                },
            ],
        },
    }
    requested_urls: list[str] = []

    def fake_urlopen(req, timeout=15.0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        requested_urls.append(url)
        parsed = urllib.parse.urlsplit(url)
        market = parsed.path.rstrip("/").split("/")[-1]
        qs = urllib.parse.parse_qs(parsed.query)
        page = int(qs.get("page", ["1"])[0])
        payload = pages_data.get((market, page), {"totalCount": 0, "stocks": []})
        return _FakeHTTPResponse(payload)

    return fake_urlopen, requested_urls


# ---------------------------------------------------------------------------
# 1. 네이버 모바일 JSON API 수집기 단위 테스트 (100% 오프라인 모킹)
# ---------------------------------------------------------------------------
def test_fetch_naver_mobile_stocks_parses_signs_and_enriches_baseline(monkeypatch):
    fake_urlopen, requested_urls = _make_naver_mobile_urlopen_mock()
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    baseline = {
        "005930": {"per": 9.2, "roe": 16.5, "foreign_ratio": 55.12, "shares": 5969783},
        "000660": {"per": 14.8, "roe": 18.0, "foreign_ratio": 54.3, "shares": 728002},
        "196170": {"per": 8.1, "roe": 21.0, "foreign_ratio": 21.5, "shares": 53000},
    }

    stocks = fetch_naver_mobile_stocks(
        max_pages_per_market=None,
        page_size=2,
        baseline_by_code=baseline,
    )

    assert len(stocks) == 4
    by_code = {s["code"]: s for s in stocks}

    # RISING + 베이스라인 보강 확인
    samsung = by_code["005930"]
    assert samsung["market"] == "KOSPI"
    assert samsung["price"] == 180200
    assert samsung["change"] == 1300
    assert samsung["change_pct"] == pytest.approx(0.73)
    assert samsung["market_cap"] == 10534994
    assert samsung["volume"] == 10136752
    assert samsung["per"] == pytest.approx(9.2)
    assert samsung["roe"] == pytest.approx(16.5)
    assert samsung["foreign_ratio"] == pytest.approx(55.12)
    assert samsung["local_traded_at"] == "2026-12-23T13:21:23+09:00"

    # FALLING -> 음수 부호 적용 확인
    hynix = by_code["000660"]
    assert hynix["change"] == -5000
    assert hynix["change_pct"] == pytest.approx(-2.38)
    assert hynix["market_cap"] == 1492400

    # UNCHANGED + 베이스라인 미존재 종목 -> PER/ROE None
    naver = by_code["035420"]
    assert naver["change"] == 0
    assert naver["change_pct"] == pytest.approx(0.0)
    assert naver["per"] is None
    assert naver["roe"] is None

    # KOSPI 2페이지 + KOSDAQ 1페이지 총 3회 호출
    assert len(requested_urls) == 3


def test_fetch_naver_mobile_stocks_respects_max_pages_limit(monkeypatch):
    fake_urlopen, requested_urls = _make_naver_mobile_urlopen_mock()
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    stocks = fetch_naver_mobile_stocks(max_pages_per_market=1, page_size=2)
    assert len(stocks) == 3  # KOSPI page 1 (2) + KOSDAQ page 1 (1)
    assert len(requested_urls) == 2


# ---------------------------------------------------------------------------
# 2. HTTP 엔드포인트 테스트 (/health, /api/stocks, /, /api/refresh, 409 락)
# ---------------------------------------------------------------------------
def test_health_and_empty_stocks_endpoints(tmp_path):
    service = LiveRefreshService(output_dir=tmp_path)

    status, headers, body = _dispatch_http(service, "GET", "/health")
    assert status == 200
    assert "application/json" in headers["Content-Type"]
    assert json.loads(body) == {"status": "ok", "service": "fin-scraper-live"}

    status, _, body = _dispatch_http(service, "GET", "/api/stocks")
    assert status == 200
    assert json.loads(body) == {
        "updated_at": None,
        "count": 0,
        "source": None,
        "stocks": [],
    }

    # 리포트 파일이 없어도 GET / 에서 자동 생성하여 200 HTML 반환
    status, headers, body = _dispatch_http(service, "GET", "/")
    assert status == 200
    assert "text/html" in headers["Content-Type"]
    html_text = body.decode("utf-8")
    assert "실시간 네이버 금융 갱신" in html_text
    assert (tmp_path / "screener_report.html").exists()

    # 알 수 없는 경로 -> 404
    status, _, _ = _dispatch_http(service, "GET", "/unknown")
    assert status == 404


def test_api_stocks_and_report_served_from_latest_snapshot(tmp_path):
    _write_snapshot(
        tmp_path / "full_market_data_20260529.json",
        _sample_baseline_stocks(),
        "2026-05-29T15:30:00+09:00",
    )
    service = LiveRefreshService(output_dir=tmp_path)

    status, _, body = _dispatch_http(service, "GET", "/api/stocks")
    assert status == 200
    data = json.loads(body)
    assert data["updated_at"] == "2026-05-29T15:30:00+09:00"
    assert data["count"] == 3
    assert data["source"] == "full_market_data_20260529.json"
    assert len(data["stocks"]) == 3

    status, headers, body = _dispatch_http(service, "GET", "/screener_report.html")
    assert status == 200
    assert "text/html" in headers["Content-Type"]
    html_text = body.decode("utf-8")
    assert 'id="kpi-total">3<' in html_text
    assert "실시간 네이버 금융 갱신" in html_text


def test_post_api_refresh_saves_snapshot_computes_diff_and_regenerates_report(
    tmp_path, monkeypatch
):
    # 베이스라인 스냅샷 배치
    _write_snapshot(
        tmp_path / "full_market_data_20260529.json",
        _sample_baseline_stocks(),
        "2026-05-29T15:30:00+09:00",
    )

    fake_urlopen, _ = _make_naver_mobile_urlopen_mock()
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    service = LiveRefreshService(output_dir=tmp_path, page_size=2)
    status, _, body = _dispatch_http(
        service,
        "POST",
        "/api/refresh",
        json_body={"pages": 1},
    )
    assert status == 200
    res = json.loads(body)
    assert res["ok"] is True
    assert res["count"] == 3
    assert res["source"] == "naver_mobile_api"
    assert res["updated_at"] == "2026-12-23T13:21:26+09:00"
    assert res["snapshot_file"].startswith("live_market_data_")
    assert res["elapsed_sec"] >= 0

    # 새 스냅샷 파일이 저장되고 베이스라인 PER/ROE가 보강되었는지 확인
    saved_path = tmp_path / res["snapshot_file"]
    assert saved_path.exists()
    saved_payload = json.loads(saved_path.read_text(encoding="utf-8"))
    saved_by_code = {s["code"]: s for s in saved_payload["stocks"]}
    assert saved_by_code["005930"]["price"] == 180200
    assert saved_by_code["005930"]["per"] == pytest.approx(9.2)
    assert saved_by_code["000660"]["change"] == -5000

    # 재생성된 HTML 리포트에 스냅샷 변동 추적 + 라이브 모드 버튼 포함 확인
    report_html = (tmp_path / "screener_report.html").read_text(encoding="utf-8")
    assert 'id="snapshot-diff-section"' in report_html
    assert 'id="live-refresh-controls"' in report_html
    assert "실시간 네이버 금융 갱신" in report_html

    # 전종목 갱신 (pages=null) 호출 -> 4종목 전체 수집 확인
    status_full, _, body_full = _dispatch_http(
        service,
        "POST",
        "/api/refresh",
        json_body={"pages": None},
    )
    assert status_full == 200
    res_full = json.loads(body_full)
    assert res_full["ok"] is True
    assert res_full["count"] == 4
    assert res_full["pages"] is None

    # 잘못된 pages 파라미터 -> 400 Bad Request
    bad_status, _, bad_body = _dispatch_http(
        service,
        "POST",
        "/api/refresh?pages=invalid",
    )
    assert bad_status == 400
    assert json.loads(bad_body)["ok"] is False


def test_post_api_refresh_returns_409_when_concurrent_refresh_running(tmp_path):
    entered = threading.Event()
    release = threading.Event()

    def slow_fetcher(**_kwargs) -> list[dict[str, Any]]:
        entered.set()
        release.wait(timeout=5)
        return _sample_baseline_stocks()

    service = LiveRefreshService(output_dir=tmp_path, fetcher=slow_fetcher)
    first_result: dict[str, Any] = {}

    def run_first():
        status, _, body = _dispatch_http(
            service,
            "POST",
            "/api/refresh",
            json_body={"pages": 1},
        )
        first_result["status"] = status
        first_result["body"] = json.loads(body)

    t1 = threading.Thread(target=run_first)
    t1.start()
    assert entered.wait(timeout=3), "first refresh did not enter fetcher"

    # 첫 번째 갱신이 진행 중일 때 두 번째 요청 -> HTTP 409 Conflict
    status2, _, body2 = _dispatch_http(
        service,
        "POST",
        "/api/refresh",
        json_body={"pages": 1},
    )
    assert status2 == 409
    payload2 = json.loads(body2)
    assert payload2["ok"] is False
    assert "진행 중" in payload2["error"]

    release.set()
    t1.join(timeout=5)
    assert first_result["status"] == 200
    assert first_result["body"]["ok"] is True


# ---------------------------------------------------------------------------
# 3. report_generator live_mode 렌더링 테스트 (standalone 하위 호환 검증)
# ---------------------------------------------------------------------------
def test_report_generator_live_mode_true_vs_false():
    stocks = _sample_baseline_stocks()

    standalone_html = generate_screener_html(stocks)
    assert "(Standalone)" in standalone_html
    assert 'id="live-refresh-controls"' not in standalone_html
    assert "/api/refresh" not in standalone_html
    assert "실시간 네이버 금융 갱신" not in standalone_html

    live_html = generate_screener_html(stocks, live_mode=True)
    assert "(Live Refresh)" in live_html
    assert 'id="live-refresh-controls"' in live_html
    assert "🔄 실시간 네이버 금융 갱신" in live_html
    assert "⚡ 상위 600종목 빠른 갱신" in live_html
    assert "🌐 전종목 갱신" in live_html
    assert 'fetch("/api/refresh"' in live_html
    assert "window.location.reload()" in live_html
    # 외부 CDN 의존성 없음 유지
    assert "http://" not in live_html
    assert "https://" not in live_html
