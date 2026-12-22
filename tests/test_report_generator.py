import json
import re

import pytest
from data_processor import main as processor_main
from report_generator import compute_summary_kpis, generate_screener_html
from scraper import StockData


def _sample_stocks() -> list[dict]:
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
            "per": 8.5,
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
            "per": 15.0,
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
            "per": 6.0,
            "roe": 22.4,
        },
    ]


def _extract_embedded_stocks(html_doc: str) -> list[dict]:
    match = re.search(
        r'<script id="screener-data" type="application/json">(.*?)</script>',
        html_doc,
        re.DOTALL,
    )
    assert match is not None, "embedded JSON script tag not found"
    return json.loads(match.group(1))


def test_generate_screener_html_contains_kpis_scatter_and_presets():
    stocks = _sample_stocks()
    html_doc = generate_screener_html(stocks)

    assert html_doc.startswith("<!DOCTYPE html>")
    # Zero external CDN dependencies
    assert "http://" not in html_doc
    assert "https://" not in html_doc

    # KPI values: total=5, KOSPI=3, KOSDAQ=2, valid PERs=[6.0, 8.5, 15.0] -> median=8.50x, low PER=2
    assert 'id="kpi-total">5<' in html_doc
    assert 'id="kpi-markets">3 / 2<' in html_doc
    assert 'id="kpi-median-per">8.50x<' in html_doc
    assert 'id="kpi-low-per">2<' in html_doc

    # Scatter plot & preset filter pills
    assert 'id="scatter-canvas"' in html_doc
    assert 'data-preset="all"' in html_doc
    assert 'data-preset="low_per"' in html_doc
    assert 'data-preset="high_roe"' in html_doc
    assert 'data-preset="no_deficit"' in html_doc
    assert 'data-preset="foreign_20"' in html_doc

    embedded = _extract_embedded_stocks(html_doc)
    assert len(embedded) == 5


def test_compute_summary_kpis_counts_accurately():
    kpis = compute_summary_kpis(_sample_stocks())

    assert kpis["total_count"] == 5
    assert kpis["kospi_count"] == 3
    assert kpis["kosdaq_count"] == 2
    assert kpis["valid_per_count"] == 3
    assert kpis["median_per"] == pytest.approx(8.5)
    assert kpis["low_per_count"] == 2
    assert kpis["high_roe_count"] == 2
    assert kpis["value_quadrant_count"] == 2


def test_xss_escaping_on_stock_names_and_title():
    payload = '</script><script>alert("xss")</script><img src=x onerror=alert(1)>'
    stocks = [
        {
            "code": "999999",
            "name": payload,
            "market": "KOSPI",
            "price": 10000,
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 10000,
            "shares": 1000,
            "foreign_ratio": 10.0,
            "volume": 1000,
            "per": 7.5,
            "roe": 16.0,
        }
    ]

    html_doc = generate_screener_html(stocks, title=f'Report {payload}')

    # Raw payload must never appear unescaped in HTML
    assert '<script>alert("xss")</script>' not in html_doc
    assert "<img src=x onerror=alert(1)>" not in html_doc
    assert "\\u003c/script\\u003e" in html_doc

    # JSON data round-trips the original stock name intact for safe textContent rendering
    embedded = _extract_embedded_stocks(html_doc)
    assert embedded[0]["name"] == payload


def test_handles_none_per_roe_and_empty_stocks():
    none_only = [
        {
            "code": "000001",
            "name": "결측전용",
            "market": "KOSPI",
            "price": 5000,
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 1000,
            "shares": 200,
            "foreign_ratio": None,
            "volume": 100,
            "per": None,
            "roe": None,
        }
    ]
    html_none = generate_screener_html(none_only)
    assert 'id="kpi-median-per">-<' in html_none
    assert 'id="kpi-low-per">0<' in html_none
    embedded = _extract_embedded_stocks(html_none)
    assert embedded[0]["per"] is None
    assert embedded[0]["roe"] is None

    html_empty = generate_screener_html([])
    assert 'id="kpi-total">0<' in html_empty
    assert 'id="kpi-median-per">-<' in html_empty
    assert _extract_embedded_stocks(html_empty) == []


def test_accepts_stockdata_dataclass_and_writes_file(tmp_path):
    stocks = [
        StockData(
            code="005930",
            name="삼성전자",
            market="KOSPI",
            price=75000,
            change=1000,
            change_pct=1.35,
            market_cap=4500000,
            shares=5969783,
            foreign_ratio=55.0,
            volume=10000000,
            per=9.2,
            roe=16.5,
        )
    ]
    out_file = tmp_path / "nested" / "screener.html"
    html_doc = generate_screener_html(stocks, output_path=out_file)

    assert out_file.exists()
    assert out_file.read_text(encoding="utf-8") == html_doc
    assert 'id="kpi-total">1<' in html_doc


def test_data_processor_cli_html_report_flag(tmp_path, monkeypatch):
    input_json = tmp_path / "market_data_20260601.json"
    input_json.write_text(
        json.dumps(
            {
                "collected_at": "2026-06-01T15:30:00+09:00",
                "total_count": len(_sample_stocks()),
                "stocks": _sample_stocks(),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    report_path = tmp_path / "custom_report.html"

    # Avoid mutating repo output CSVs during test
    import data_processor

    monkeypatch.setattr(data_processor, "save_screening_csv", lambda *args, **kwargs: None)

    processor_main(["--input", str(input_json), "--html-report", str(report_path)])

    assert report_path.exists()
    content = report_path.read_text(encoding="utf-8")
    assert 'id="kpi-total">5<' in content
    assert 'id="scatter-canvas"' in content
