from data_processor import (
    analyze_market_summary,
    screen_high_roe,
    screen_low_per,
    top_by_market_cap,
    top_foreign_ratio,
)


def _sample_stocks() -> list[dict]:
    return [
        {
            "code": "001",
            "name": "저평가우량",
            "market": "KOSPI",
            "price": 50000,
            "change": 500,
            "change_pct": 1.01,
            "market_cap": 20000,
            "shares": 400000,
            "foreign_ratio": 35.5,
            "volume": 100000,
            "per": 5.2,
            "roe": 12.0,
        },
        {
            "code": "002",
            "name": "고수익성장",
            "market": "KOSPI",
            "price": 120000,
            "change": 2000,
            "change_pct": 1.69,
            "market_cap": 50000,
            "shares": 416666,
            "foreign_ratio": 52.0,
            "volume": 250000,
            "per": 8.9,
            "roe": 24.5,
        },
        {
            "code": "003",
            "name": "결측PER종목",
            "market": "KOSPI",
            "price": 30000,
            "change": -500,
            "change_pct": -1.64,
            "market_cap": 30000,
            "shares": 1000000,
            "foreign_ratio": 61.2,
            "volume": 50000,
            "per": None,
            "roe": None,
        },
        {
            "code": "004",
            "name": "적자음수PER",
            "market": "KOSDAQ",
            "price": 15000,
            "change": -300,
            "change_pct": -1.96,
            "market_cap": 15000,
            "shares": 1000000,
            "foreign_ratio": 10.0,
            "volume": 80000,
            "per": -4.5,
            "roe": 18.0,
        },
        {
            "code": "005",
            "name": "제로PER왜곡",
            "market": "KOSDAQ",
            "price": 12000,
            "change": 0,
            "change_pct": 0.0,
            "market_cap": 18000,
            "shares": 1500000,
            "foreign_ratio": 5.0,
            "volume": 30000,
            "per": 0.0,
            "roe": 16.0,
        },
        {
            "code": "006",
            "name": "소형고수익",
            "market": "KOSDAQ",
            "price": 8000,
            "change": 200,
            "change_pct": 2.56,
            "market_cap": 3000,
            "shares": 375000,
            "foreign_ratio": 12.0,
            "volume": 120000,
            "per": 6.0,
            "roe": 30.0,
        },
    ]


def test_screen_low_per_excludes_none_and_non_positive_per():
    result = screen_low_per(_sample_stocks(), max_per=10.0, min_cap=10000)

    # None(003), 음수 PER(004), 0.0 PER(005), 시총 미달(006)은 모두 제외
    assert [s["code"] for s in result] == ["001", "002"]


def test_screen_high_roe_excludes_none_and_invalid_per():
    result = screen_high_roe(_sample_stocks(), min_roe=15.0, min_cap=5000)

    # 003(roe=None), 004(per<0), 005(per==0), 006(시총 미달) 제외 -> 002만 통과
    assert [s["code"] for s in result] == ["002"]


def test_top_foreign_ratio_handles_none_metrics_cleanly():
    result = top_foreign_ratio(_sample_stocks(), min_cap=5000, n=3)

    # 외국인 비율 내림차순, 결측치 PER/ROE가 있는 003도 오류 없이 포함 및 출력
    assert [s["code"] for s in result[:3]] == ["003", "002", "001"]


def test_analyze_market_summary_and_top_by_market_cap_handle_none():
    stocks = _sample_stocks()
    summary = analyze_market_summary(stocks)

    assert summary["KOSPI"]["count"] == 3
    assert summary["KOSPI"]["pers"] == [5.2, 8.9]
    assert summary["KOSDAQ"]["pers"] == [6.0]

    top = top_by_market_cap(stocks, n=3)
    assert [s["code"] for s in top] == ["002", "003", "001"]
