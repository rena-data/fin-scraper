import json
import urllib.request
from pathlib import Path

import pytest
from alert_notifier import (
    detect_alerts,
    format_slack_payload,
    format_telegram_payload,
    send_alerts,
)
from live_server import LiveRefreshService
from report_generator import generate_screener_html
from strategy_backtest import ScreenerRule, run_strategy_backtest, select_qualifying_stocks
from timeseries_db import (
    TimeSeriesStore,
    classify_sector,
    enrich_sector_relative_valuation,
    summarize_sectors,
)


def _snapshot_day1() -> list[dict]:
    return [
        {
            "code": "005930",
            "name": "삼성전자",
            "market": "KOSPI",
            "price": 100000,
            "change": 1000,
            "change_pct": 1.0,
            "market_cap": 6000000,
            "foreign_ratio": 52.0,
            "volume": 10000000,
            "per": 8.0,
            "roe": 18.0,
        },
        {
            "code": "000660",
            "name": "SK하이닉스",
            "market": "KOSPI",
            "price": 200000,
            "change": 2000,
            "change_pct": 1.0,
            "market_cap": 1500000,
            "foreign_ratio": 54.0,
            "volume": 3000000,
            "per": 12.0,
            "roe": 14.0,
        },
        {
            "code": "042700",
            "name": "한미반도체",
            "market": "KOSPI",
            "price": 100000,
            "change": -500,
            "change_pct": -0.5,
            "market_cap": 100000,
            "foreign_ratio": 15.0,
            "volume": 500000,
            "per": 16.0,
            "roe": 10.0,
        },
        {
            "code": "105560",
            "name": "KB금융",
            "market": "KOSPI",
            "price": 80000,
            "change": 500,
            "change_pct": 0.63,
            "market_cap": 320000,
            "foreign_ratio": 75.0,
            "volume": 1200000,
            "per": 6.0,
            "roe": 12.0,
        },
        {
            "code": "055550",
            "name": "신한지주",
            "market": "KOSPI",
            "price": 50000,
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 250000,
            "foreign_ratio": 60.0,
            "volume": 900000,
            "per": 12.0,
            "roe": 8.0,
        },
        {
            "code": "196170",
            "name": "알테오젠",
            "market": "KOSDAQ",
            "price": 200000,
            "change": 4000,
            "change_pct": 2.0,
            "market_cap": 110000,
            "foreign_ratio": 20.0,
            "volume": 400000,
            "per": 30.0,
            "roe": 22.0,
        },
        {
            "code": "247540",
            "name": "에코프로비엠",
            "market": "KOSDAQ",
            "price": 150000,
            "change": -1500,
            "change_pct": -1.0,
            "market_cap": 140000,
            "foreign_ratio": 10.0,
            "volume": 700000,
            "per": -5.0,
            "roe": -4.0,
        },
    ]


def _snapshot_day2() -> list[dict]:
    """Day 2: 삼성전자 +20%, KB금융 -10%, SK하이닉스 +5%, 한미반도체 +0%, 신한지주 +10% (저평가 진입), 알테오젠 -5%, 에코프로비엠 +0%."""
    return [
        {
            "code": "005930",
            "name": "삼성전자",
            "market": "KOSPI",
            "price": 120000,  # +20%
            "change": 20000,
            "change_pct": 20.0,
            "market_cap": 7200000,
            "foreign_ratio": 55.5,  # +3.5%p surge
            "volume": 12000000,
            "per": 9.0,
            "roe": 18.0,
        },
        {
            "code": "000660",
            "name": "SK하이닉스",
            "market": "KOSPI",
            "price": 210000,  # +5%
            "change": 10000,
            "change_pct": 5.0,
            "market_cap": 1575000,
            "foreign_ratio": 54.4,  # +0.4%p (below 1.0%p surge threshold)
            "volume": 3100000,
            "per": 11.5,
            "roe": 14.5,
        },
        {
            "code": "042700",
            "name": "한미반도체",
            "market": "KOSPI",
            "price": 100000,  # 0%
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 100000,
            "foreign_ratio": 15.0,
            "volume": 500000,
            "per": 15.5,
            "roe": 10.0,
        },
        {
            "code": "105560",
            "name": "KB금융",
            "market": "KOSPI",
            "price": 72000,  # -10%
            "change": -8000,
            "change_pct": -10.0,
            "market_cap": 288000,
            "foreign_ratio": 75.0,
            "volume": 1100000,
            "per": 5.4,
            "roe": 12.0,
        },
        {
            "code": "055550",
            "name": "신한지주",
            "market": "KOSPI",
            "price": 55000,  # +10%
            "change": 5000,
            "change_pct": 10.0,
            "market_cap": 275000,
            "foreign_ratio": 62.2,  # +2.2%p surge
            "volume": 950000,
            "per": 8.5,  # newly entered undervalued (0 < PER <= 10, ROE >= 10)
            "roe": 11.5,
        },
        {
            "code": "196170",
            "name": "알테오젠",
            "market": "KOSDAQ",
            "price": 190000,  # -5%
            "change": -10000,
            "change_pct": -5.0,
            "market_cap": 104500,
            "foreign_ratio": 20.0,
            "volume": 380000,
            "per": 28.0,
            "roe": 22.0,
        },
        {
            "code": "247540",
            "name": "에코프로비엠",
            "market": "KOSDAQ",
            "price": 150000,  # 0%
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 140000,
            "foreign_ratio": 10.0,
            "volume": 700000,
            "per": -5.0,
            "roe": -4.0,
        },
    ]


def _snapshot_day3() -> list[dict]:
    """Day 3: 전략 보유 종목(삼성전자, KB금융, 신한지주) 모두 하락해 MDD 발생 확인."""
    return [
        {
            "code": "005930",
            "name": "삼성전자",
            "market": "KOSPI",
            "price": 108000,  # -10%
            "change": -12000,
            "change_pct": -10.0,
            "market_cap": 6480000,
            "foreign_ratio": 55.0,
            "volume": 11000000,
            "per": 8.1,
            "roe": 18.0,
        },
        {
            "code": "000660",
            "name": "SK하이닉스",
            "market": "KOSPI",
            "price": 210000,  # 0%
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 1575000,
            "foreign_ratio": 54.4,
            "volume": 3000000,
            "per": 11.5,
            "roe": 14.5,
        },
        {
            "code": "042700",
            "name": "한미반도체",
            "market": "KOSPI",
            "price": 100000,  # 0%
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 100000,
            "foreign_ratio": 15.0,
            "volume": 500000,
            "per": 15.5,
            "roe": 10.0,
        },
        {
            "code": "105560",
            "name": "KB금융",
            "market": "KOSPI",
            "price": 64800,  # -10%
            "change": -7200,
            "change_pct": -10.0,
            "market_cap": 259200,
            "foreign_ratio": 75.0,
            "volume": 1000000,
            "per": 4.9,
            "roe": 12.0,
        },
        {
            "code": "055550",
            "name": "신한지주",
            "market": "KOSPI",
            "price": 49500,  # -10%
            "change": -5500,
            "change_pct": -10.0,
            "market_cap": 247500,
            "foreign_ratio": 62.0,
            "volume": 900000,
            "per": 7.7,
            "roe": 11.5,
        },
        {
            "code": "196170",
            "name": "알테오젠",
            "market": "KOSDAQ",
            "price": 190000,  # 0%
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 104500,
            "foreign_ratio": 20.0,
            "volume": 350000,
            "per": 28.0,
            "roe": 22.0,
        },
        {
            "code": "247540",
            "name": "에코프로비엠",
            "market": "KOSDAQ",
            "price": 150000,  # 0%
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 140000,
            "foreign_ratio": 10.0,
            "volume": 650000,
            "per": -5.0,
            "roe": -4.0,
        },
    ]


# ---------------------------------------------------------------------------
# 1. 섹터 분류 및 섹터 상대 밸류에이션 검증
# ---------------------------------------------------------------------------
def test_sector_classification_and_relative_valuation_math():
    assert classify_sector("삼성전자", "005930") == "반도체/IT"
    assert classify_sector("KODEX 200", "069500") == "ETF/ETN"
    assert classify_sector("커스텀바이오제약", "999001") == "바이오/헬스케어"
    assert classify_sector("임의종목", "999002", explicit_sector="우주항공") == "우주항공"

    enriched = enrich_sector_relative_valuation(_snapshot_day1())
    by_code = {s["code"]: s for s in enriched}

    # 반도체/IT: PER=[8.0, 12.0, 16.0] -> median=12.0, ROE=[18.0, 14.0, 10.0] -> median=14.0
    samsung = by_code["005930"]
    assert samsung["sector"] == "반도체/IT"
    assert samsung["sector_median_per"] == pytest.approx(12.0)
    assert samsung["sector_median_roe"] == pytest.approx(14.0)
    # discount = (1 - 8/12) * 100 = 33.33%
    assert samsung["sector_per_discount_pct"] == pytest.approx(33.33)
    # quality: val = 25 + 33.33 * 0.5 = 41.665, roe = 25 + (18 - 14) * 1.25 = 30.0 -> round(71.665, 2) = 71.66
    assert samsung["sector_quality_score"] == pytest.approx(71.66)

    # 적자 종목(에코프로비엠, PER=-5.0)은 섹터 할인율 None
    ecopro = by_code["247540"]
    assert ecopro["sector"] == "2차전지/소재"
    assert ecopro["sector_per_discount_pct"] is None


# ---------------------------------------------------------------------------
# 2. SQLite 시계열 저장소 적재 및 이력 조회 검증
# ---------------------------------------------------------------------------
def test_sqlite_timeseries_store_ingestion_and_queries(tmp_path: Path):
    db_file = tmp_path / "krx_timeseries.sqlite"
    with TimeSeriesStore(db_file) as store:
        n1 = store.ingest_snapshot("2026-05-27", _snapshot_day1(), source="day1.json")
        n2 = store.ingest_snapshot("2026-05-29", _snapshot_day2(), source="day2.json")
        assert n1 == 7
        assert n2 == 7

        snaps = store.list_snapshots()
        assert [s["snapshot_date"] for s in snaps] == ["2026-05-27", "2026-05-29"]

        history = store.get_stock_history("005930")
        assert len(history) == 2
        assert history[0]["price"] == 100000
        assert history[1]["price"] == 120000
        assert history[0]["sector"] == "반도체/IT"
        assert history[0]["sector_per_discount_pct"] == pytest.approx(33.33)

        sector_summary = store.get_sector_summary("2026-05-29")
        sector_names = {row["sector"] for row in sector_summary}
        assert "반도체/IT" in sector_names
        assert "금융/지주" in sector_names


def test_sqlite_ingest_directory_deduplicates_same_date_by_largest_snapshot(tmp_path: Path):
    sample_file = tmp_path / "practice_sample_20260529.json"
    full_file = tmp_path / "full_market_data_20260529.json"
    sample_file.write_text(
        json.dumps({"collected_at": "2026-05-29T10:00:00+09:00", "stocks": _snapshot_day2()[:2]}),
        encoding="utf-8",
    )
    full_file.write_text(
        json.dumps({"collected_at": "2026-05-29T15:30:00+09:00", "stocks": _snapshot_day2()}),
        encoding="utf-8",
    )

    with TimeSeriesStore(":memory:") as store:
        ingested = store.ingest_directory(tmp_path)
        assert ingested == [("2026-05-29", 7)]
        snaps = store.list_snapshots()
        assert snaps[0]["source"] == "full_market_data_20260529.json"


# ---------------------------------------------------------------------------
# 3. 전략 백테스팅 엔진 수익률 / 승률 / MDD 검증
# ---------------------------------------------------------------------------
def test_strategy_backtest_return_hit_rate_and_mdd():
    with TimeSeriesStore(":memory:") as store:
        store.ingest_snapshot("2026-05-27", _snapshot_day1())
        store.ingest_snapshot("2026-05-29", _snapshot_day2())
        store.ingest_snapshot("2026-06-02", _snapshot_day3())

        rule = ScreenerRule(
            name="저평가 우량주 전략",
            max_per=10.0,
            min_roe=10.0,
            min_foreign_ratio=50.0,
            top_n=10,
        )
        result = run_strategy_backtest(store, rule)

    assert result["period_count"] == 2
    assert result["dates"] == ["2026-05-27", "2026-05-29", "2026-06-02"]

    # Period 1 (Day1 -> Day2): 삼성전자(+20%), KB금융(-10%) 선정 -> 전략 +5.0%, 승률 50.0%
    p1 = result["periods"][0]
    assert p1["selected_count"] == 2
    assert p1["matched_count"] == 2
    assert p1["strategy_return_pct"] == pytest.approx(5.0)
    assert p1["hit_rate_pct"] == pytest.approx(50.0)
    # Benchmark Day1->Day2: (20 + 5 + 0 - 10 + 10 - 5 + 0) / 7 = 20 / 7 = 2.86%
    assert p1["benchmark_return_pct"] == pytest.approx(2.86)
    assert p1["alpha_pct"] == pytest.approx(2.14)

    # Period 2 (Day2 -> Day3): 삼성전자(-10%), KB금융(-10%), 신한지주(-10%) -> 전략 -10.0%, 승률 0.0%
    p2 = result["periods"][1]
    assert p2["selected_count"] == 3
    assert p2["strategy_return_pct"] == pytest.approx(-10.0)
    assert p2["hit_rate_pct"] == pytest.approx(0.0)

    # Cumulative: 1.0 * 1.05 * 0.90 = 0.945 -> -5.50%
    assert result["cumulative_return_pct"] == pytest.approx(-5.5)
    # Overall hit rate: 1 win / 5 total trades = 20.0%
    assert result["total_trades"] == 5
    assert result["winning_trades"] == 1
    assert result["hit_rate_pct"] == pytest.approx(20.0)
    # MDD from peak 1.05 to 0.945 = -10.0%
    assert result["max_drawdown_pct"] == pytest.approx(-10.0)


def test_strategy_backtest_single_snapshot_returns_empty_periods():
    selected = select_qualifying_stocks(_snapshot_day1(), ScreenerRule(max_per=10.0, min_roe=10.0))
    assert len(selected) == 2

    res = run_strategy_backtest({"2026-05-27": _snapshot_day1()})
    assert res["period_count"] == 0
    assert res["cumulative_return_pct"] == 0.0
    assert res["periods"] == []


# ---------------------------------------------------------------------------
# 4. 알림 엔진 (Slack / Telegram dry_run) 검증
# ---------------------------------------------------------------------------
def test_alert_notifier_detects_signals_and_dry_run_formats_payloads(monkeypatch):
    def _forbid_network(*args, **kwargs):
        raise AssertionError("dry_run=True에서는 네트워크 호출이 발생하면 안 됩니다.")

    monkeypatch.setattr(urllib.request, "urlopen", _forbid_network)

    alerts = detect_alerts(
        _snapshot_day1(),
        _snapshot_day2(),
        min_foreign_surge_pct=1.0,
        max_items=5,
    )
    assert alerts["has_alerts"] is True
    # 신한지주가 저평가 우량주 신규 진입
    entered_codes = [s["code"] for s in alerts["undervalued_entries"]]
    assert "055550" in entered_codes
    # 삼성전자(+3.5%p), 신한지주(+2.2%p) 외국인 급증 감지, SK하이닉스(+0.4%p) 제외
    surge_codes = [s["code"] for s in alerts["foreign_surges"]]
    assert surge_codes == ["005930", "055550"]

    slack = format_slack_payload(alerts, snapshot_date="2026-05-29")
    assert "blocks" in slack
    assert "신한지주" in json.dumps(slack, ensure_ascii=False)
    assert "삼성전자" in json.dumps(slack, ensure_ascii=False)

    telegram = format_telegram_payload(alerts, chat_id="123456", snapshot_date="2026-05-29")
    assert telegram["chat_id"] == "123456"
    assert telegram["parse_mode"] == "HTML"
    assert "신한지주" in telegram["text"]
    assert "+3.50%p" in telegram["text"]

    delivery = send_alerts(
        alerts,
        slack_webhook_url="https://hooks.slack.com/services/DUMMY/DUMMY/DUMMY",
        telegram_bot_token="DUMMY_TOKEN",
        telegram_chat_id="123456",
        snapshot_date="2026-05-29",
        dry_run=True,
    )
    assert delivery["dry_run"] is True
    assert delivery["sent"] is False
    assert delivery["slack"]["sent"] is False
    assert delivery["telegram"]["sent"] is False
    assert "blocks" in delivery["slack"]["payload"]
    assert delivery["telegram"]["payload"]["chat_id"] == "123456"


# ---------------------------------------------------------------------------
# 5. HTML 리포트 및 LiveRefreshService 통합 검증
# ---------------------------------------------------------------------------
def test_report_html_includes_sector_valuation_and_backtest_summary(tmp_path: Path):
    snapshots = {
        "2026-05-27": _snapshot_day1(),
        "2026-05-29": _snapshot_day2(),
        "2026-06-02": _snapshot_day3(),
    }
    backtest = run_strategy_backtest(snapshots, ScreenerRule(max_per=10.0, min_roe=10.0))
    sector_summary = summarize_sectors(_snapshot_day2())

    html_doc = generate_screener_html(
        _snapshot_day2(),
        sector_summary=sector_summary,
        backtest_result=backtest,
    )
    assert "http://" not in html_doc
    assert "https://" not in html_doc
    assert 'id="sector-backtest-section"' in html_doc
    assert "섹터 상대 밸류에이션 &amp; 전략 백테스트 요약" in html_doc
    assert 'id="sector-valuation-table"' in html_doc
    assert 'id="backtest-periods-table"' in html_doc
    assert "반도체/IT" in html_doc
    assert "2026-05-27 → 2026-05-29" in html_doc

    # LiveRefreshService가 디렉토리 스냅샷으로부터 자동 백테스트 및 리포트 생성 확인
    (tmp_path / "market_data_20260527.json").write_text(
        json.dumps({"collected_at": "2026-05-27T15:30:00+09:00", "stocks": _snapshot_day1()}),
        encoding="utf-8",
    )
    (tmp_path / "full_market_data_20260529.json").write_text(
        json.dumps({"collected_at": "2026-05-29T15:30:00+09:00", "stocks": _snapshot_day2()}),
        encoding="utf-8",
    )
    svc = LiveRefreshService(output_dir=tmp_path)
    generated = svc.ensure_report_html()
    assert 'id="sector-backtest-section"' in generated
    assert 'id="backtest-periods-table"' in generated
    assert "2026-05-27 → 2026-05-29" in generated
