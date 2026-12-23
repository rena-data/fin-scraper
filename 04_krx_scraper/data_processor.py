"""
수집 데이터 가공 및 분석 리포트 생성

입력: scraper.py가 생성한 JSON 파일
출력: 분석 리포트 (터미널 출력 + CSV)

분석 항목:
1. 시가총액 TOP 30
2. PER 기준 저평가 종목 스크리닝 (결측치 None 및 적자 PER<=0 제외)
3. ROE 기준 고수익 종목 스크리닝 (결측치 None 제외)
4. 외국인 보유비율 TOP 종목
5. 시장별 요약 통계
"""

import argparse
import csv
import json
import os
import sys

from report_generator import (
    compute_market_median_per,
    enrich_relative_valuation,
    generate_screener_html,
)
from snapshot_diff import diff_snapshots, load_snapshot


def _is_positive(value: float | None) -> bool:
    """결측치(None)가 아닌 양수인지 판별."""
    return value is not None and value > 0


def _fmt_metric(value: float | None, decimals: int = 2, empty: str = "-") -> str:
    """결측치(None)를 안전하게 포맷팅."""
    if value is None:
        return empty
    return f"{value:.{decimals}f}"


def load_data(filepath: str) -> list[dict]:
    """JSON 파일에서 종목 데이터 로드."""
    with open(filepath, "r", encoding="utf-8") as f:
        raw = json.load(f)
    print(f"데이터 로드: {raw['total_count']}종목 (수집 시각: {raw['collected_at']})")
    return raw["stocks"]


def print_table(title: str, headers: list[str], rows: list[list], widths: list[int] | None = None):
    """포맷팅된 테이블 출력."""
    if not widths:
        widths = [max(len(str(h)), max((len(str(r[i])) for r in rows), default=4)) + 2
                  for i, h in enumerate(headers)]

    print(f"\n{'='*sum(widths)}")
    print(f"  {title}")
    print(f"{'='*sum(widths)}")
    header_line = "".join(str(h).rjust(w) if i > 0 else str(h).ljust(w)
                          for i, (h, w) in enumerate(zip(headers, widths)))
    print(header_line)
    print("-" * sum(widths))
    for row in rows:
        line = "".join(str(v).rjust(w) if i > 0 else str(v).ljust(w)
                       for i, (v, w) in enumerate(zip(row, widths)))
        print(line)


def analyze_market_summary(stocks: list[dict]):
    """시장별 요약 통계."""
    markets = {}
    for s in stocks:
        m = s["market"]
        if m not in markets:
            markets[m] = {"count": 0, "total_cap": 0, "total_volume": 0, "pers": [], "roes": []}
        info = markets[m]
        info["count"] += 1
        info["total_cap"] += s["market_cap"]
        info["total_volume"] += s["volume"]
        if _is_positive(s.get("per")):
            info["pers"].append(s["per"])
        if _is_positive(s.get("roe")):
            info["roes"].append(s["roe"])

    market_medians = compute_market_median_per(stocks)
    headers = ["시장", "종목수", "총시가총액(조)", "총거래량", "평균PER", "중앙PER", "평균ROE"]
    widths = [10, 8, 15, 15, 10, 10, 10]
    rows = []
    for m, info in markets.items():
        avg_per = sum(info["pers"]) / len(info["pers"]) if info["pers"] else 0
        avg_roe = sum(info["roes"]) / len(info["roes"]) if info["roes"] else 0
        med_per = market_medians.get(m)
        info["median_per"] = med_per
        rows.append([
            m,
            f"{info['count']:,}",
            f"{info['total_cap'] / 10000:,.1f}",
            f"{info['total_volume']:,}",
            f"{avg_per:.2f}",
            _fmt_metric(med_per),
            f"{avg_roe:.2f}",
        ])
    print_table("시장별 요약 통계", headers, rows, widths)
    return markets


def top_by_market_cap(stocks: list[dict], n: int = 30) -> list[dict]:
    """시가총액 TOP N."""
    sorted_stocks = sorted(stocks, key=lambda s: s["market_cap"], reverse=True)[:n]
    headers = ["순위", "종목명", "코드", "시장", "현재가", "시가총액(억)", "PER", "ROE(%)"]
    widths = [6, 16, 8, 8, 12, 14, 8, 8]
    rows = []
    for i, s in enumerate(sorted_stocks, 1):
        per_val = s.get("per")
        roe_val = s.get("roe")
        rows.append([
            i,
            s["name"],
            s["code"],
            s["market"],
            f"{s['price']:,}",
            f"{s['market_cap']:,}",
            _fmt_metric(per_val, decimals=1) if _is_positive(per_val) else "-",
            _fmt_metric(roe_val, decimals=1) if _is_positive(roe_val) else "-",
        ])
    print_table(f"시가총액 TOP {n}", headers, rows, widths)
    return sorted_stocks


def screen_low_per(stocks: list[dict], max_per: float = 10.0, min_cap: int = 10000) -> list[dict]:
    """저PER 종목 스크리닝 (시가총액 1조 이상, 결측치 None 및 PER<=0 제외)."""
    filtered = [
        s for s in stocks
        if _is_positive(s.get("per"))
        and s["per"] <= max_per
        and s["market_cap"] >= min_cap
        and _is_positive(s.get("roe"))
    ]
    filtered.sort(key=lambda s: s["per"])
    top = filtered[:20]

    headers = ["종목명", "코드", "시장", "현재가", "시가총액(억)", "PER", "ROE(%)", "등락률"]
    widths = [16, 8, 8, 12, 14, 8, 8, 10]
    rows = []
    for s in top:
        rows.append([
            s["name"], s["code"], s["market"],
            f"{s['price']:,}", f"{s['market_cap']:,}",
            _fmt_metric(s.get("per")), _fmt_metric(s.get("roe")),
            f"{s['change_pct']:+.2f}%",
        ])
    print_table(f"저PER 종목 (0<PER<={max_per}, 시총>=1조)", headers, rows, widths)
    return filtered


def screen_high_roe(stocks: list[dict], min_roe: float = 15.0, min_cap: int = 5000) -> list[dict]:
    """고ROE 종목 스크리닝 (시가총액 5천억 이상, 결측치 None 제외)."""
    filtered = [
        s for s in stocks
        if s.get("roe") is not None
        and s["roe"] >= min_roe
        and s["market_cap"] >= min_cap
        and _is_positive(s.get("per"))
    ]
    filtered.sort(key=lambda s: s["roe"], reverse=True)
    top = filtered[:20]

    headers = ["종목명", "코드", "시장", "현재가", "시가총액(억)", "PER", "ROE(%)", "외국인(%)"]
    widths = [16, 8, 8, 12, 14, 8, 8, 10]
    rows = []
    for s in top:
        rows.append([
            s["name"], s["code"], s["market"],
            f"{s['price']:,}", f"{s['market_cap']:,}",
            _fmt_metric(s.get("per")), _fmt_metric(s.get("roe")),
            _fmt_metric(s.get("foreign_ratio")),
        ])
    print_table(f"고ROE 종목 (ROE>={min_roe}%, 시총>=5천억)", headers, rows, widths)
    return filtered


def top_foreign_ratio(stocks: list[dict], min_cap: int = 5000, n: int = 20) -> list[dict]:
    """외국인 보유비율 TOP N (시가총액 5천억 이상)."""
    filtered = [
        s for s in stocks
        if s["market_cap"] >= min_cap
        and _is_positive(s.get("foreign_ratio"))
    ]
    filtered.sort(key=lambda s: s["foreign_ratio"], reverse=True)
    top = filtered[:n]

    headers = ["종목명", "코드", "시장", "현재가", "시가총액(억)", "외국인(%)", "PER", "ROE(%)"]
    widths = [16, 8, 8, 12, 14, 10, 8, 8]
    rows = []
    for s in top:
        rows.append([
            s["name"], s["code"], s["market"],
            f"{s['price']:,}", f"{s['market_cap']:,}",
            _fmt_metric(s.get("foreign_ratio")),
            _fmt_metric(s.get("per")),
            _fmt_metric(s.get("roe")),
        ])
    print_table(f"외국인 보유비율 TOP {n} (시총>=5천억)", headers, rows, widths)
    return filtered


def save_screening_csv(stocks: list[dict], filepath: str, label: str):
    """스크리닝 결과를 CSV로 저장."""
    fieldnames = ["code", "name", "market", "price", "change_pct",
                  "market_cap", "per", "per_discount_pct", "roe", "foreign_ratio", "volume"]
    with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for s in stocks:
            writer.writerow(s)
    print(f"  -> {label} 저장: {filepath} ({len(stocks)}건)")


# ---------------------------------------------------------------------------
# 메인
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="수집 데이터 가공 및 투자지표 분석 리포트 생성")
    parser.add_argument(
        "--input",
        type=str,
        default=None,
        help="분석할 JSON 데이터 파일 경로 (미지정 시 output/ 최신 파일 자동 탐색)",
    )
    parser.add_argument(
        "--prev",
        type=str,
        default=None,
        help="이전 스냅샷 파일 경로 (JSON 또는 CSV, HTML 리포트에 변동 추적 섹션 포함)",
    )
    parser.add_argument(
        "--html-report",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="인터랙티브 HTML 스크리너 리포트 생성 (경로 미지정 시 output/screener_report.html)",
    )
    args = parser.parse_args(argv)

    output_dir = os.path.join(os.path.dirname(__file__), "output")
    os.makedirs(output_dir, exist_ok=True)

    if args.input:
        filepath = args.input
        print(f"분석 대상: {filepath}")
    else:
        # 최신 JSON 파일 자동 탐색
        json_files = sorted(
            [f for f in os.listdir(output_dir) if f.startswith("market_data_") and f.endswith(".json")],
            reverse=True,
        )

        if not json_files:
            print("데이터 파일 없음. 먼저 scraper.py를 실행하세요.")
            sys.exit(1)

        filepath = os.path.join(output_dir, json_files[0])
        print(f"분석 대상: {json_files[0]}")

    stocks = enrich_relative_valuation(load_data(filepath))
    prev_stocks = load_snapshot(args.prev) if args.prev else None

    # 분석 실행
    print("\n" + "#" * 60)
    print("#  금융 데이터 분석 리포트")
    print("#" * 60)

    analyze_market_summary(stocks)
    top_by_market_cap(stocks, n=30)
    low_per = screen_low_per(stocks)
    high_roe = screen_high_roe(stocks)
    foreign = top_foreign_ratio(stocks)

    # 스크리닝 결과 저장
    print(f"\n{'='*40}")
    print("스크리닝 결과 저장")
    print(f"{'='*40}")
    save_screening_csv(low_per, os.path.join(output_dir, "screen_low_per.csv"), "저PER")
    save_screening_csv(high_roe, os.path.join(output_dir, "screen_high_roe.csv"), "고ROE")
    save_screening_csv(foreign[:20], os.path.join(output_dir, "screen_foreign_top.csv"), "외국인TOP")

    if args.html_report is not None:
        report_path = args.html_report or os.path.join(output_dir, "screener_report.html")
        diff_data = diff_snapshots(prev_stocks, stocks) if prev_stocks is not None else None
        generate_screener_html(stocks, output_path=report_path, diff_data=diff_data)
        print(f"  -> HTML 리포트 저장: {report_path} ({len(stocks)}건)")

    print("\n분석 완료!")


if __name__ == "__main__":
    main()
