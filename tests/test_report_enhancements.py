import json
import re
from pathlib import Path

import pytest
from data_processor import analyze_market_summary
from data_processor import compute_market_median_per as dp_compute_market_median_per
from data_processor import enrich_relative_valuation as dp_enrich_relative_valuation
from report_generator import (
    compute_market_median_per,
    compute_summary_kpis,
    enrich_relative_valuation,
    generate_screener_html,
)
from snapshot_diff import diff_snapshots


def _sample_market_stocks() -> list[dict]:
    return [
        {
            "code": "005930",
            "name": "삼성전자",
            "market": "KOSPI",
            "price": 75000,
            "change": 1500,
            "change_pct": 2.04,
            "market_cap": 4477336,
            "shares": 5969783,
            "foreign_ratio": 55.12,
            "volume": 12345678,
            "per": 8.0,
            "roe": 18.2,
        },
        {
            "code": "000660",
            "name": "SK하이닉스",
            "market": "KOSPI",
            "price": 190000,
            "change": -3000,
            "change_pct": -1.55,
            "market_cap": 1383204,
            "shares": 728002,
            "foreign_ratio": 54.3,
            "volume": 3210000,
            "per": 10.0,
            "roe": 12.0,
        },
        {
            "code": "035420",
            "name": "NAVER",
            "market": "KOSPI",
            "price": 180000,
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 295000,
            "shares": 162408,
            "foreign_ratio": 45.0,
            "volume": 500000,
            "per": 15.0,
            "roe": 9.0,
        },
        {
            "code": "000000",
            "name": "코스피결측",
            "market": "KOSPI",
            "price": 10000,
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 50000,
            "shares": 5000,
            "foreign_ratio": 5.0,
            "volume": 10000,
            "per": None,
            "roe": None,
        },
        {
            "code": "247540",
            "name": "에코프로비엠",
            "market": "KOSDAQ",
            "price": 150000,
            "change": -2000,
            "change_pct": -1.32,
            "market_cap": 146000,
            "shares": 97800,
            "foreign_ratio": 11.2,
            "volume": 800000,
            "per": -5.4,
            "roe": -3.1,
        },
        {
            "code": "196170",
            "name": "알테오젠",
            "market": "KOSDAQ",
            "price": 210000,
            "change": 5000,
            "change_pct": 2.44,
            "market_cap": 110000,
            "shares": 53000,
            "foreign_ratio": 21.5,
            "volume": 650000,
            "per": 12.0,
            "roe": 22.4,
        },
        {
            "code": "086520",
            "name": "에코프로",
            "market": "KOSDAQ",
            "price": 90000,
            "change": 1000,
            "change_pct": 1.12,
            "market_cap": 105000,
            "shares": 116000,
            "foreign_ratio": 18.0,
            "volume": 450000,
            "per": 28.0,
            "roe": 16.0,
        },
    ]


def _extract_json_script(html_doc: str, script_id: str):
    pattern = rf'<script id="{re.escape(script_id)}" type="application/json">(.*?)</script>'
    match = re.search(pattern, html_doc, re.DOTALL)
    assert match is not None, f"script#{script_id} not found"
    return json.loads(match.group(1))


def test_compute_market_median_per_excludes_non_positive_and_none():
    stocks = _sample_market_stocks()
    medians = compute_market_median_per(stocks)

    # KOSPI positive PERs: [8.0, 10.0, 15.0] -> median 10.0
    # KOSDAQ positive PERs: [12.0, 28.0] (-5.4 excluded) -> median 20.0
    assert medians["KOSPI"] == pytest.approx(10.0)
    assert medians["KOSDAQ"] == pytest.approx(20.0)
    assert dp_compute_market_median_per(stocks) == medians


def test_compute_market_median_per_returns_none_when_no_positive_per():
    stocks = [
        {"code": "001", "name": "적자A", "market": "KOSDAQ", "per": -3.0, "roe": -1.0},
        {"code": "002", "name": "제로B", "market": "KOSDAQ", "per": 0.0, "roe": 2.0},
        {"code": "003", "name": "결측C", "market": "KOSDAQ", "per": None, "roe": None},
    ]
    medians = compute_market_median_per(stocks)
    assert medians == {"KOSDAQ": None}


def test_enrich_relative_valuation_calculates_per_discount_pct_and_does_not_mutate():
    stocks = _sample_market_stocks()
    original_keys = [set(s.keys()) for s in stocks]

    enriched = enrich_relative_valuation(stocks)
    by_code = {s["code"]: s for s in enriched}

    # Caller input dicts must remain untouched
    assert [set(s.keys()) for s in stocks] == original_keys

    # KOSPI median = 10.0
    assert by_code["005930"]["market_median_per"] == pytest.approx(10.0)
    assert by_code["005930"]["per_discount_pct"] == pytest.approx(20.0)  # (1 - 8/10)*100
    assert by_code["000660"]["per_discount_pct"] == pytest.approx(0.0)   # (1 - 10/10)*100
    assert by_code["035420"]["per_discount_pct"] == pytest.approx(-50.0) # (1 - 15/10)*100
    assert by_code["000000"]["per_discount_pct"] is None                 # PER is None

    # KOSDAQ median = 20.0
    assert by_code["196170"]["market_median_per"] == pytest.approx(20.0)
    assert by_code["196170"]["per_discount_pct"] == pytest.approx(40.0)  # (1 - 12/20)*100
    assert by_code["086520"]["per_discount_pct"] == pytest.approx(-40.0) # (1 - 28/20)*100
    assert by_code["247540"]["per_discount_pct"] is None                 # PER < 0

    assert dp_enrich_relative_valuation(stocks) == enriched


def test_analyze_market_summary_and_kpis_include_market_median_per():
    stocks = _sample_market_stocks()
    summary = analyze_market_summary(stocks)
    assert summary["KOSPI"]["median_per"] == pytest.approx(10.0)
    assert summary["KOSDAQ"]["median_per"] == pytest.approx(20.0)

    kpis = compute_summary_kpis(stocks)
    assert kpis["kospi_median_per"] == pytest.approx(10.0)
    assert kpis["kosdaq_median_per"] == pytest.approx(20.0)
    assert kpis["market_median_per"] == {"KOSPI": 10.0, "KOSDAQ": 20.0}


def test_html_report_includes_relative_valuation_watchlist_and_detail_drawer():
    stocks = _sample_market_stocks()
    html_doc = generate_screener_html(stocks)

    # Standalone zero external CDN/URLs
    assert "http://" not in html_doc
    assert "https://" not in html_doc

    # Per-market median PER shown in KPI subtitle
    assert "KOSPI 10.00x · KOSDAQ 20.00x" in html_doc

    # Embedded JSON enriched with per_discount_pct and market_median_per
    embedded = _extract_json_script(html_doc, "screener-data")
    by_code = {s["code"]: s for s in embedded}
    assert by_code["005930"]["per_discount_pct"] == pytest.approx(20.0)
    assert by_code["196170"]["per_discount_pct"] == pytest.approx(40.0)
    assert by_code["247540"]["per_discount_pct"] is None

    # Watchlist UI & localStorage persistence
    assert 'id="watchlist-toggle"' in html_doc
    assert "⭐ 관심종목만 보기" in html_doc
    assert "krx_screener_watchlist_v1" in html_doc
    assert "localStorage" in html_doc

    # Detail Drawer markup & relative PER discount bar
    assert 'id="stock-drawer"' in html_doc
    assert 'id="drawer-backdrop"' in html_doc
    assert 'id="drawer-star-btn"' in html_doc
    assert 'id="drawer-close"' in html_doc
    assert 'data-sort="per_discount_pct"' in html_doc
    assert "discount-bar-track" in html_doc
    assert "openDrawer" in html_doc

    # Diff JSON defaults to null when diff_data is omitted
    assert _extract_json_script(html_doc, "screener-diff-data") is None

    # Ensure client JS avoids innerHTML (XSS safety)
    script_body = html_doc.split("<script>")[-1]
    assert "innerHTML" not in script_body


def test_html_report_embeds_escaped_diff_data_for_drawer():
    xss_name = '</script><script>alert("drawer-xss")</script>'
    prev = [
        {
            "code": "005930",
            "name": xss_name,
            "market": "KOSPI",
            "price": 70000,
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 4000000,
            "shares": 5969783,
            "foreign_ratio": 50.0,
            "volume": 1000000,
            "per": 14.0,
            "roe": 12.0,
        }
    ]
    curr = [
        {
            "code": "005930",
            "name": xss_name,
            "market": "KOSPI",
            "price": 75000,
            "change": 5000,
            "change_pct": 7.14,
            "market_cap": 4500000,
            "shares": 5969783,
            "foreign_ratio": 55.5,
            "volume": 2000000,
            "per": 8.0,
            "roe": 16.0,
        }
    ]

    diff_data = diff_snapshots(prev, curr)
    html_doc = generate_screener_html(curr, diff_data=diff_data)

    # Raw XSS payload must never appear unescaped anywhere in HTML
    assert '<script>alert("drawer-xss")</script>' not in html_doc

    embedded_diff = _extract_json_script(html_doc, "screener-diff-data")
    assert embedded_diff is not None
    assert embedded_diff["entered_undervalued"][0]["code"] == "005930"
    assert embedded_diff["entered_undervalued"][0]["name"] == xss_name
    assert embedded_diff["top_foreign_inflow"][0]["foreign_diff"] == pytest.approx(5.5)


def test_weekly_report_workflow_exists_and_is_gracefully_non_failing():
    repo_root = Path(__file__).resolve().parent.parent
    workflow = repo_root / ".github" / "workflows" / "weekly-report.yml"
    assert workflow.exists()

    text = workflow.read_text(encoding="utf-8")
    assert "workflow_dispatch:" in text
    assert "schedule:" in text
    assert "cron:" in text
    assert "actions/upload-artifact@v4" in text
    assert "set +e" in text
    assert "exit 0" in text
    assert "screener_report.html" in text
    # Validates collected JSON contains > 0 stocks before generating/uploading report
    assert 'data.get("stocks")' in text
    assert "len(stocks)" in text
    assert "count > 0" in text
    assert "report_generator.py" in text
