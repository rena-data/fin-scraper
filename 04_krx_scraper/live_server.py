"""
실시간 네이버 금융 데이터 갱신 서버 (Zero-extra-dependency Live Refresh Server).

Python 표준 라이브러리(http.server.ThreadingHTTPServer, urllib.request)만으로 동작하며
네이버 모바일 공식 시가총액 JSON API를 통해 실시간 시세를 수집하고 인터랙티브 스크리너
대시보드를 브라우저에서 원클릭으로 갱신할 수 있다.

엔드포인트:
- GET  / 또는 /screener_report.html : 최신 인터랙티브 HTML 리포트 (미생성 시 자동 생성)
- GET  /api/stocks                  : 최신 스냅샷 JSON 반환
- POST /api/refresh                 : 네이버 모바일 API 실시간 수집 + 스냅샷 저장 + 리포트 재생성
- GET  /health                      : 헬스 체크
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from report_generator import generate_screener_html
from snapshot_diff import diff_snapshots, load_snapshot
from strategy_backtest import ScreenerRule, run_strategy_backtest
from timeseries_db import TimeSeriesStore, summarize_sectors

logger = logging.getLogger(__name__)

NAVER_MOBILE_MARKET_VALUE_URL = (
    "https://m.stock.naver.com/api/stocks/marketValue/{market}?page={page}&pageSize={page_size}"
)
MARKETS: tuple[str, ...] = ("KOSPI", "KOSDAQ")
DEFAULT_QUICK_PAGES = 3
DEFAULT_PAGE_SIZE = 100

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------------------
# 숫자 파싱 유틸리티
# ---------------------------------------------------------------------------
def _parse_int(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value)) if math.isfinite(value) else default
    cleaned = re.sub(r"[^\d\-]", "", str(value).strip())
    if not cleaned or cleaned == "-":
        return default
    try:
        return int(cleaned)
    except ValueError:
        return default


def _parse_float(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else default
    cleaned = re.sub(r"[^\d.\-]", "", str(value).strip())
    if not cleaned or cleaned in {"-", ".", "-."}:
        return default
    try:
        num = float(cleaned)
        return num if math.isfinite(num) else default
    except ValueError:
        return default


def _parse_optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None
    stripped = str(value).strip()
    if not stripped or stripped.lower() in {"none", "null", "nan", "n/a", "-"}:
        return None
    cleaned = re.sub(r"[^\d.\-]", "", stripped)
    if not cleaned or cleaned in {"-", ".", "-."}:
        return None
    try:
        num = float(cleaned)
        return num if math.isfinite(num) else None
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 스냅샷 탐색 / 베이스라인 보강
# ---------------------------------------------------------------------------
def _is_snapshot_json(path: Path) -> bool:
    name = path.name
    return name.endswith(".json") and (
        name.startswith("live_market_data_")
        or name.startswith("full_market_data_")
        or name.startswith("market_data_")
        or name.startswith("practice_sample_")
    )


def list_snapshot_files(output_dir: Path) -> list[Path]:
    """output_dir 내 스냅샷 JSON 파일들을 최신순(mtime_ns, 파일명 내림차순)으로 반환한다."""
    if not output_dir.exists():
        return []
    candidates = [p for p in output_dir.iterdir() if p.is_file() and _is_snapshot_json(p)]
    candidates.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    return candidates


def find_latest_snapshot(output_dir: Path) -> Path | None:
    """가장 최신 스냅샷 JSON 경로를 반환한다."""
    files = list_snapshot_files(output_dir)
    return files[0] if files else None


def find_baseline_snapshot(output_dir: Path) -> Path | None:
    """PER/ROE/외국인비율 베이스라인 보강용 스냅샷(full_market_data_ / market_data_ 우선)을 찾는다."""
    files = list_snapshot_files(output_dir)
    for path in files:
        if path.name.startswith("full_market_data_") or path.name.startswith("market_data_"):
            return path
    return files[0] if files else None


def load_baseline_index(output_dir: Path) -> dict[str, dict[str, Any]]:
    """최신 베이스라인 스냅샷에서 종목코드별 PER/ROE/외국인비율/상장주식수 맵을 생성한다."""
    baseline_path = find_baseline_snapshot(output_dir)
    if baseline_path is None:
        return {}
    try:
        rows = load_snapshot(baseline_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("베이스라인 스냅샷 로드 실패 (%s): %s", baseline_path, exc)
        return {}

    index: dict[str, dict[str, Any]] = {}
    for row in rows:
        code = str(row.get("code") or "").strip()
        if not code:
            continue
        index[code] = {
            "per": _parse_optional_float(row.get("per")),
            "roe": _parse_optional_float(row.get("roe")),
            "foreign_ratio": _parse_optional_float(row.get("foreign_ratio")),
            "shares": _parse_int(row.get("shares"), 0),
        }
    return index


def read_snapshot_payload(path: Path) -> dict[str, Any]:
    """스냅샷 JSON 파일에서 메타데이터(updated_at, source)와 stocks 리스트를 읽는다."""
    with path.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    if isinstance(raw, dict):
        stocks = raw.get("stocks")
        if not isinstance(stocks, list):
            raise ValueError(f"JSON 스냅샷에 'stocks' 리스트가 없습니다: {path}")
        updated_at = raw.get("collected_at") or raw.get("updated_at")
        source = raw.get("source") or path.name
        return {
            "updated_at": updated_at,
            "count": len(stocks),
            "source": source,
            "stocks": stocks,
        }
    if isinstance(raw, list):
        return {
            "updated_at": datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(),
            "count": len(raw),
            "source": path.name,
            "stocks": raw,
        }
    raise ValueError(f"지원하지 않는 JSON 스냅샷 구조입니다: {path}")


# ---------------------------------------------------------------------------
# 네이버 모바일 공식 JSON API 실시간 수집기 (stdlib urllib.request)
# ---------------------------------------------------------------------------
def _parse_mobile_stock(
    item: Mapping[str, Any],
    market: str,
    baseline_by_code: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """네이버 모바일 API 개별 종목 객체를 표준 종목 딕셔너리로 변환한다."""
    code = str(item.get("itemCode") or "").strip()
    name = str(item.get("stockName") or "").strip()
    if not code and not name:
        return None

    price = _parse_int(item.get("closePriceRaw") or item.get("closePrice"), 0)
    raw_change = _parse_int(
        item.get("compareToPreviousClosePriceRaw") or item.get("compareToPreviousClosePrice"),
        0,
    )
    direction_obj = item.get("compareToPreviousPrice")
    direction_name = ""
    if isinstance(direction_obj, Mapping):
        direction_name = str(direction_obj.get("name") or "").upper()

    if direction_name in {"FALLING", "LOWER_LIMIT"}:
        change = -abs(raw_change)
    elif direction_name in {"RISING", "UPPER_LIMIT"}:
        change = abs(raw_change)
    elif direction_name == "UNCHANGED":
        change = 0
    else:
        change = raw_change

    raw_pct = _parse_float(item.get("fluctuationsRatio"), 0.0)
    if direction_name in {"FALLING", "LOWER_LIMIT"}:
        change_pct = -abs(raw_pct)
    elif direction_name in {"RISING", "UPPER_LIMIT"}:
        change_pct = abs(raw_pct)
    elif direction_name == "UNCHANGED":
        change_pct = 0.0
    else:
        change_pct = raw_pct

    volume = _parse_int(
        item.get("accumulatedTradingVolumeRaw") or item.get("accumulatedTradingVolume"),
        0,
    )
    market_cap = _parse_int(item.get("marketValue"), 0)
    local_traded_at = item.get("localTradedAt")

    base = baseline_by_code.get(code, {}) if baseline_by_code else {}
    return {
        "code": code,
        "name": name or code,
        "market": market,
        "price": price,
        "change": change,
        "change_pct": change_pct,
        "change_rate": change_pct,
        "market_cap": market_cap,
        "shares": _parse_int(base.get("shares"), 0),
        "foreign_ratio": _parse_optional_float(base.get("foreign_ratio")),
        "volume": volume,
        "per": _parse_optional_float(base.get("per")),
        "roe": _parse_optional_float(base.get("roe")),
        "local_traded_at": str(local_traded_at) if local_traded_at else None,
    }


def _request_json(url: str, timeout: float = 15.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
            "Referer": "https://m.stock.naver.com/",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        body = resp.read().decode(charset, errors="replace")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError(f"예상하지 못한 JSON 응답 형식입니다: {type(data).__name__}")
    return data


def fetch_naver_mobile_stocks(
    max_pages_per_market: int | None = DEFAULT_QUICK_PAGES,
    page_size: int = DEFAULT_PAGE_SIZE,
    *,
    baseline_by_code: Mapping[str, Mapping[str, Any]] | None = None,
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    """
    네이버 모바일 공식 시가총액 JSON API에서 KOSPI·KOSDAQ 실시간 시세를 수집한다.

    Args:
        max_pages_per_market: 시장별 최대 수집 페이지 수 (None이면 전체 페이지 수집).
        page_size: 페이지당 종목 수 (기본값 100).
        baseline_by_code: 종목코드별 PER/ROE/외국인비율 베이스라인 딕셔너리.
        timeout: HTTP 요청 타임아웃(초).

    Returns:
        표준화된 종목 딕셔너리 리스트.
    """
    if page_size < 1:
        raise ValueError("page_size는 1 이상이어야 합니다.")
    if max_pages_per_market is not None and max_pages_per_market < 1:
        raise ValueError("max_pages_per_market는 1 이상이거나 None이어야 합니다.")

    all_stocks: list[dict[str, Any]] = []
    seen_codes: set[str] = set()

    for market in MARKETS:
        first_url = NAVER_MOBILE_MARKET_VALUE_URL.format(
            market=market, page=1, page_size=page_size
        )
        first_payload = _request_json(first_url, timeout=timeout)
        total_count = _parse_int(first_payload.get("totalCount"), 0)
        total_pages = max(1, math.ceil(total_count / page_size)) if total_count > 0 else 1
        target_pages = (
            min(total_pages, max_pages_per_market)
            if max_pages_per_market is not None
            else total_pages
        )

        def _append_page(payload: Mapping[str, Any], mkt: str = market) -> int:
            raw_stocks = payload.get("stocks") or []
            if not isinstance(raw_stocks, list):
                return 0
            added = 0
            for raw_item in raw_stocks:
                if not isinstance(raw_item, Mapping):
                    continue
                parsed = _parse_mobile_stock(raw_item, mkt, baseline_by_code=baseline_by_code)
                if parsed is None:
                    continue
                dedup_key = parsed["code"] or parsed["name"]
                if dedup_key in seen_codes:
                    continue
                seen_codes.add(dedup_key)
                all_stocks.append(parsed)
                added += 1
            return added

        page1_added = _append_page(first_payload)
        if page1_added == 0:
            continue

        for page in range(2, target_pages + 1):
            url = NAVER_MOBILE_MARKET_VALUE_URL.format(
                market=market, page=page, page_size=page_size
            )
            payload = _request_json(url, timeout=timeout)
            if _append_page(payload) == 0:
                break

    return all_stocks


# ---------------------------------------------------------------------------
# 서비스 레이어 (스냅샷 관리 + 동시 갱신 락 + 리포트 생성)
# ---------------------------------------------------------------------------
class LiveRefreshConflictError(RuntimeError):
    """이미 실시간 데이터 갱신이 진행 중일 때 발생하는 예외."""


class LiveRefreshService:
    """실시간 데이터 수집, 스냅샷 저장/비교, HTML 리포트 제공을 담당하는 서비스."""

    def __init__(
        self,
        output_dir: str | Path | None = None,
        *,
        fetcher: Callable[..., list[dict[str, Any]]] = fetch_naver_mobile_stocks,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> None:
        self.output_dir = (
            Path(output_dir)
            if output_dir is not None
            else Path(__file__).resolve().parent / "output"
        )
        self._fetcher = fetcher
        self._page_size = page_size
        self._refresh_lock = threading.Lock()

    @property
    def report_path(self) -> Path:
        return self.output_dir / "screener_report.html"

    def get_latest_stocks_payload(self) -> dict[str, Any]:
        latest = find_latest_snapshot(self.output_dir)
        if latest is None:
            return {
                "updated_at": None,
                "count": 0,
                "source": None,
                "stocks": [],
            }
        return read_snapshot_payload(latest)

    def get_analytics_payload(self) -> dict[str, Any]:
        """output_dir의 다중 스냅샷을 SQLite에 적재해 섹터 요약과 전략 백테스트 결과를 반환한다."""
        with TimeSeriesStore(":memory:") as store:
            ingested = store.ingest_directory(self.output_dir)
            sector_summary = store.get_sector_summary() if ingested else []
            backtest_result = (
                run_strategy_backtest(store, ScreenerRule())
                if len(ingested) >= 2
                else None
            )
            return {
                "snapshot_dates": [date_str for date_str, _ in ingested],
                "sector_summary": sector_summary,
                "backtest": backtest_result,
            }

    def ensure_report_html(self) -> str:
        """screener_report.html이 존재하면 읽고, 없으면 최신 스냅샷으로부터 생성한다."""
        if self.report_path.exists():
            return self.report_path.read_text(encoding="utf-8")

        snapshots = list_snapshot_files(self.output_dir)
        if not snapshots:
            return generate_screener_html(
                [],
                output_path=self.report_path,
                live_mode=True,
            )

        latest_payload = read_snapshot_payload(snapshots[0])
        diff_data = None
        if len(snapshots) >= 2:
            try:
                prev_stocks = load_snapshot(snapshots[1])
                diff_data = diff_snapshots(prev_stocks, latest_payload["stocks"])
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                logger.warning("이전 스냅샷 비교 실패: %s", exc)

        analytics = self.get_analytics_payload()
        sector_summary = analytics["sector_summary"] or summarize_sectors(
            latest_payload["stocks"]
        )

        return generate_screener_html(
            latest_payload["stocks"],
            output_path=self.report_path,
            collected_at=latest_payload.get("updated_at"),
            diff_data=diff_data,
            sector_summary=sector_summary,
            backtest_result=analytics["backtest"],
            live_mode=True,
        )

    def refresh(self, max_pages_per_market: int | None = DEFAULT_QUICK_PAGES) -> dict[str, Any]:
        """네이버 모바일 API로 실시간 시세를 수집하고 스냅샷/리포트를 갱신한다."""
        if not self._refresh_lock.acquire(blocking=False):
            raise LiveRefreshConflictError("이미 실시간 데이터 갱신이 진행 중입니다.")

        try:
            started = time.monotonic()
            self.output_dir.mkdir(parents=True, exist_ok=True)

            # 저장 전 기존 최신 스냅샷을 이전 스냅샷으로 로드
            prev_snapshot_path = find_latest_snapshot(self.output_dir)
            prev_stocks: list[dict[str, Any]] | None = None
            if prev_snapshot_path is not None:
                try:
                    prev_stocks = load_snapshot(prev_snapshot_path)
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    logger.warning("이전 스냅샷 로드 실패 (%s): %s", prev_snapshot_path, exc)

            baseline_by_code = load_baseline_index(self.output_dir)
            stocks = self._fetcher(
                max_pages_per_market=max_pages_per_market,
                page_size=self._page_size,
                baseline_by_code=baseline_by_code,
            )

            now = datetime.now().astimezone()
            local_timestamps = [
                str(s["local_traded_at"])
                for s in stocks
                if s.get("local_traded_at")
            ]
            updated_at = max(local_timestamps) if local_timestamps else now.isoformat()

            today_str = now.strftime("%Y%m%d")
            snapshot_filename = f"live_market_data_{today_str}.json"
            snapshot_path = self.output_dir / snapshot_filename
            snapshot_data = {
                "collected_at": updated_at,
                "source": "naver_mobile_api",
                "total_count": len(stocks),
                "stocks": stocks,
            }
            snapshot_path.write_text(
                json.dumps(snapshot_data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            diff_data = (
                diff_snapshots(prev_stocks, stocks)
                if prev_stocks
                else None
            )

            analytics = self.get_analytics_payload()
            sector_summary = analytics["sector_summary"] or summarize_sectors(stocks)

            generate_screener_html(
                stocks,
                output_path=self.report_path,
                collected_at=updated_at,
                diff_data=diff_data,
                sector_summary=sector_summary,
                backtest_result=analytics["backtest"],
                live_mode=True,
            )

            elapsed_sec = round(time.monotonic() - started, 2)
            return {
                "ok": True,
                "count": len(stocks),
                "elapsed_sec": elapsed_sec,
                "updated_at": updated_at,
                "source": "naver_mobile_api",
                "snapshot_file": snapshot_filename,
                "pages": max_pages_per_market,
            }
        finally:
            self._refresh_lock.release()


# ---------------------------------------------------------------------------
# HTTP 요청 핸들러 / 서버 팩토리
# ---------------------------------------------------------------------------
def _parse_pages_param(raw_value: Any) -> int | None:
    """요청 파라미터(pages/max_pages)를 int 또는 None(전종목)으로 파싱한다."""
    if raw_value is None:
        return None
    if isinstance(raw_value, bool):
        raise ValueError("pages 파라미터는 정수 또는 'all'이어야 합니다.")
    if isinstance(raw_value, int):
        if raw_value == 0:
            return None
        if raw_value < 0:
            raise ValueError("pages 파라미터는 1 이상이어야 합니다.")
        return raw_value
    text = str(raw_value).strip().lower()
    if not text or text in {"all", "full", "none", "null", "0"}:
        return None
    try:
        parsed = int(text)
    except ValueError as exc:
        raise ValueError(f"유효하지 않은 pages 파라미터입니다: {raw_value}") from exc
    if parsed < 1:
        raise ValueError("pages 파라미터는 1 이상이어야 합니다.")
    return parsed


class LiveScreenerHTTPServer(ThreadingHTTPServer):
    """LiveRefreshService를 보관하는 멀티스레드 HTTP 서버."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        service: LiveRefreshService,
    ) -> None:
        self.service = service
        super().__init__(server_address, LiveScreenerRequestHandler)


class LiveScreenerRequestHandler(BaseHTTPRequestHandler):
    """스크리너 대시보드 및 실시간 갱신 API 핸들러."""

    server: LiveScreenerHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        logger.info("%s - %s", self.address_string(), format % args)

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Mapping[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, raw, "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path

        if route == "/health":
            self._send_json(
                HTTPStatus.OK,
                {"status": "ok", "service": "fin-scraper-live"},
            )
            return

        if route in {"/", "/screener_report.html"}:
            try:
                html_doc = self.server.service.ensure_report_html()
                self._send_bytes(
                    HTTPStatus.OK,
                    html_doc.encode("utf-8"),
                    "text/html; charset=utf-8",
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.exception("HTML 리포트 제공 실패")
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"ok": False, "error": str(exc)},
                )
            return

        if route == "/api/stocks":
            try:
                payload = self.server.service.get_latest_stocks_payload()
                self._send_json(HTTPStatus.OK, payload)
            except Exception as exc:
                logger.exception("/api/stocks 처리 실패")
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"ok": False, "error": str(exc)},
                )
            return

        if route == "/api/backtest":
            try:
                payload = self.server.service.get_analytics_payload()
                self._send_json(HTTPStatus.OK, payload)
            except Exception as exc:
                logger.exception("/api/backtest 처리 실패")
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"ok": False, "error": str(exc)},
                )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not Found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path

        if route != "/api/refresh":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not Found"})
            return

        try:
            max_pages = self._extract_refresh_pages(parsed.query)
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return

        try:
            result = self.server.service.refresh(max_pages_per_market=max_pages)
            self._send_json(HTTPStatus.OK, result)
        except LiveRefreshConflictError as exc:
            self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            logger.exception("/api/refresh 수집 실패")
            self._send_json(HTTPStatus.BAD_GATEWAY, {"ok": False, "error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("/api/refresh 내부 오류")
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": str(exc)},
            )

    def _extract_refresh_pages(self, query: str) -> int | None:
        query_params = urllib.parse.parse_qs(query, keep_blank_values=True)
        has_query_param = False
        raw_param: Any = None
        for key in ("pages", "max_pages"):
            if key in query_params:
                has_query_param = True
                raw_param = query_params[key][-1]
                break

        content_length = _parse_int(self.headers.get("Content-Length"), 0)
        body_data: dict[str, Any] = {}
        if content_length > 0:
            raw_body = self.rfile.read(content_length)
            try:
                decoded = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("요청 본문이 올바른 JSON 형식이 아닙니다.") from exc
            if not isinstance(decoded, dict):
                raise ValueError("요청 본문은 JSON 객체여야 합니다.")
            body_data = decoded

        for key in ("pages", "max_pages"):
            if key in body_data:
                return _parse_pages_param(body_data[key])

        if has_query_param:
            return _parse_pages_param(raw_param)

        return DEFAULT_QUICK_PAGES


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    output_dir: str | Path | None = None,
    *,
    service: LiveRefreshService | None = None,
) -> LiveScreenerHTTPServer:
    """LiveScreenerHTTPServer 인스턴스를 생성한다."""
    svc = service or LiveRefreshService(output_dir=output_dir)
    return LiveScreenerHTTPServer((host, port), svc)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="네이버 금융 실시간 갱신 스크리너 웹 서버 (stdlib ThreadingHTTPServer)"
    )
    parser.add_argument("--host", default="127.0.0.1", help="바인드 호스트 (기본값: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="바인드 포트 (기본값: 8000)")
    parser.add_argument(
        "--output-dir",
        default=None,
        help="스냅샷 및 리포트 출력 디렉토리 (기본값: 04_krx_scraper/output)",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    server = create_server(host=args.host, port=args.port, output_dir=args.output_dir)
    actual_host, actual_port = server.server_address[:2]
    print(f"fin-scraper Live Refresh Server 실행 중: http://{actual_host}:{actual_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버를 종료합니다.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
