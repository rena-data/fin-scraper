"""
스크리너 전략 백테스팅 엔진 (Multi-Snapshot Forward Return Backtester).

다중 일자 스냅샷(딕셔너리 또는 TimeSeriesStore)과 스크리닝 규칙
(`max_per`, `min_roe`, `min_foreign_ratio`, `top_n` 등)을 입력받아:
1. 각 과거 리밸런싱 시점(entry_date)에 조건을 충족하는 상위 종목을 선정하고,
2. 다음 스냅샷 시점(exit_date)까지의 동일가중(equal-weight) 포워드 수익률,
   승률(Hit Rate), 시장 동일가중 벤치마크 대비 초과수익(Alpha),
   누적 수익률 및 최대 낙폭(Max Drawdown, MDD)을 계산한다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from timeseries_db import TimeSeriesStore, enrich_sector_relative_valuation


def _to_float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


@dataclass(frozen=True)
class ScreenerRule:
    """스크리너 백테스트 전략 규칙."""

    name: str = "저평가 우량주 전략"
    max_per: float | None = 10.0
    min_per: float = 0.0
    min_roe: float | None = 10.0
    min_foreign_ratio: float | None = None
    min_market_cap: int | None = None
    min_sector_per_discount_pct: float | None = None
    top_n: int = 20
    rank_by: str = "sector_quality_score"
    exclude_etf: bool = True


def select_qualifying_stocks(
    stocks: Sequence[Mapping[str, Any]],
    rule: ScreenerRule,
) -> list[dict[str, Any]]:
    """단일 스냅샷에서 스크리너 규칙을 충족하는 상위 top_n 종목을 선정한다."""
    enriched = enrich_sector_relative_valuation(stocks)
    qualified: list[dict[str, Any]] = []

    for s in enriched:
        if rule.exclude_etf and s.get("sector") == "ETF/ETN":
            continue

        price = _to_float_or_none(s.get("price"))
        if price is None or price <= 0:
            continue

        per = _to_float_or_none(s.get("per"))
        if rule.max_per is not None:
            if per is None or per <= rule.min_per or per > rule.max_per:
                continue
        elif rule.min_per > 0:
            if per is None or per <= rule.min_per:
                continue

        roe = _to_float_or_none(s.get("roe"))
        if rule.min_roe is not None:
            if roe is None or roe < rule.min_roe:
                continue

        foreign_ratio = _to_float_or_none(s.get("foreign_ratio"))
        if rule.min_foreign_ratio is not None:
            if foreign_ratio is None or foreign_ratio < rule.min_foreign_ratio:
                continue

        market_cap = _to_float_or_none(s.get("market_cap"))
        if rule.min_market_cap is not None:
            if market_cap is None or market_cap < rule.min_market_cap:
                continue

        sec_disc = _to_float_or_none(s.get("sector_per_discount_pct"))
        if rule.min_sector_per_discount_pct is not None:
            if sec_disc is None or sec_disc < rule.min_sector_per_discount_pct:
                continue

        qualified.append(s)

    def _sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
        code = str(item.get("code") or "")
        per_val = _to_float_or_none(item.get("per"))
        roe_val = _to_float_or_none(item.get("roe"))
        q_val = _to_float_or_none(item.get("sector_quality_score"))
        disc_val = _to_float_or_none(item.get("sector_per_discount_pct"))

        if rule.rank_by == "per":
            return (per_val if per_val is not None else float("inf"), -(roe_val or 0.0), code)
        if rule.rank_by == "roe":
            return (-(roe_val if roe_val is not None else float("-inf")), per_val or float("inf"), code)
        if rule.rank_by == "sector_per_discount_pct":
            return (
                -(disc_val if disc_val is not None else float("-inf")),
                -(roe_val or 0.0),
                code,
            )
        # 기본: sector_quality_score 내림차순, 동률 시 저PER·고ROE 우선
        return (
            -(q_val if q_val is not None else float("-inf")),
            per_val if per_val is not None else float("inf"),
            -(roe_val or 0.0),
            code,
        )

    qualified.sort(key=_sort_key)
    limit = max(0, int(rule.top_n))
    return qualified[:limit] if limit > 0 else qualified


def _compute_max_drawdown_pct(equity_curve: Sequence[float]) -> float:
    """자산곡선(1.0 기준)에서 최대 낙폭(MDD, % 단위, 0 이하)을 계산한다."""
    if not equity_curve:
        return 0.0
    peak = equity_curve[0]
    max_dd = 0.0
    for eq in equity_curve:
        if eq > peak:
            peak = eq
        if peak > 0:
            dd = ((eq - peak) / peak) * 100.0
            if dd < max_dd:
                max_dd = dd
    return round(max_dd, 2)


def _index_by_code(stocks: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    indexed: dict[str, Mapping[str, Any]] = {}
    for s in stocks:
        code = str(s.get("code") or "").strip() or str(s.get("name") or "").strip()
        if code:
            indexed[code] = s
    return indexed


def run_strategy_backtest(
    snapshots: Mapping[str, Sequence[Mapping[str, Any]]] | TimeSeriesStore,
    rule: ScreenerRule | None = None,
) -> dict[str, Any]:
    """다중 일자 스냅샷에 대해 스크리너 전략 포워드 수익률 백테스트를 실행한다.

    Args:
        snapshots: `{snapshot_date: [stocks...]}` 매핑 또는 `TimeSeriesStore` 인스턴스.
        rule: 적용할 `ScreenerRule` (미지정 시 기본 저평가 우량주 전략).

    Returns:
        전략 요약 지표(`cumulative_return_pct`, `benchmark_cumulative_return_pct`,
        `excess_return_pct`, `hit_rate_pct`, `max_drawdown_pct`, `benchmark_max_drawdown_pct`,
        `period_count`, `total_trades`, `winning_trades`), 구간별 상세(`periods`),
        자산곡선(`equity_curve`)을 포함한 딕셔너리.
    """
    active_rule = rule or ScreenerRule()

    if isinstance(snapshots, TimeSeriesStore):
        dates = [row["snapshot_date"] for row in snapshots.list_snapshots()]
        by_date: dict[str, list[dict[str, Any]]] = {
            d: snapshots.get_snapshot_stocks(d) for d in dates
        }
    else:
        dates = sorted(snapshots.keys())
        by_date = {d: [dict(s) for s in snapshots[d]] for d in dates}

    if len(dates) < 2:
        return {
            "rule": asdict(active_rule),
            "dates": dates,
            "period_count": 0,
            "total_trades": 0,
            "winning_trades": 0,
            "cumulative_return_pct": 0.0,
            "benchmark_cumulative_return_pct": 0.0,
            "excess_return_pct": 0.0,
            "hit_rate_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "benchmark_max_drawdown_pct": 0.0,
            "equity_curve": [
                {"date": dates[0], "strategy_equity": 1.0, "benchmark_equity": 1.0}
            ]
            if dates
            else [],
            "periods": [],
        }

    strategy_equity = 1.0
    benchmark_equity = 1.0
    strategy_curve = [1.0]
    benchmark_curve = [1.0]
    equity_points: list[dict[str, Any]] = [
        {"date": dates[0], "strategy_equity": 1.0, "benchmark_equity": 1.0}
    ]

    periods: list[dict[str, Any]] = []
    total_trades = 0
    winning_trades = 0

    for idx in range(len(dates) - 1):
        entry_date = dates[idx]
        exit_date = dates[idx + 1]
        entry_stocks = by_date[entry_date]
        exit_stocks = by_date[exit_date]

        entry_map = _index_by_code(entry_stocks)
        exit_map = _index_by_code(exit_stocks)

        # 1. 벤치마크(동일가중 시장 전체) 수익률 계산
        bench_returns: list[float] = []
        for code, e_stock in entry_map.items():
            x_stock = exit_map.get(code)
            if x_stock is None:
                continue
            p0 = _to_float_or_none(e_stock.get("price"))
            p1 = _to_float_or_none(x_stock.get("price"))
            if p0 is not None and p0 > 0 and p1 is not None and p1 > 0:
                bench_returns.append(((p1 - p0) / p0) * 100.0)

        benchmark_ret = (
            round(sum(bench_returns) / len(bench_returns), 2) if bench_returns else 0.0
        )

        # 2. 전략 선정 종목 포워드 수익률 계산
        selected = select_qualifying_stocks(entry_stocks, active_rule)
        trade_details: list[dict[str, Any]] = []
        for s in selected:
            code = str(s.get("code") or "").strip() or str(s.get("name") or "").strip()
            x_stock = exit_map.get(code)
            if x_stock is None:
                continue
            p0 = _to_float_or_none(s.get("price"))
            p1 = _to_float_or_none(x_stock.get("price"))
            if p0 is None or p0 <= 0 or p1 is None or p1 <= 0:
                continue
            ret_pct = ((p1 - p0) / p0) * 100.0
            trade_details.append(
                {
                    "code": code,
                    "name": str(s.get("name") or code),
                    "sector": s.get("sector"),
                    "entry_price": int(round(p0)),
                    "exit_price": int(round(p1)),
                    "return_pct": round(ret_pct, 2),
                }
            )

        matched_count = len(trade_details)
        period_wins = sum(1 for t in trade_details if t["return_pct"] > 0)
        total_trades += matched_count
        winning_trades += period_wins

        if matched_count > 0:
            strategy_ret = round(
                sum(t["return_pct"] for t in trade_details) / matched_count, 2
            )
            period_hit_rate = round((period_wins / matched_count) * 100.0, 2)
        else:
            strategy_ret = 0.0
            period_hit_rate = 0.0

        alpha = round(strategy_ret - benchmark_ret, 2)

        strategy_equity *= 1.0 + (strategy_ret / 100.0)
        benchmark_equity *= 1.0 + (benchmark_ret / 100.0)
        strategy_curve.append(strategy_equity)
        benchmark_curve.append(benchmark_equity)
        equity_points.append(
            {
                "date": exit_date,
                "strategy_equity": round(strategy_equity, 4),
                "benchmark_equity": round(benchmark_equity, 4),
            }
        )

        trade_details.sort(key=lambda t: (-t["return_pct"], t["code"]))
        periods.append(
            {
                "entry_date": entry_date,
                "exit_date": exit_date,
                "selected_count": len(selected),
                "matched_count": matched_count,
                "strategy_return_pct": strategy_ret,
                "benchmark_return_pct": benchmark_ret,
                "alpha_pct": alpha,
                "hit_rate_pct": period_hit_rate,
                "top_contributors": trade_details[:5],
            }
        )

    cum_strategy = round((strategy_equity - 1.0) * 100.0, 2)
    cum_benchmark = round((benchmark_equity - 1.0) * 100.0, 2)
    excess = round(cum_strategy - cum_benchmark, 2)
    overall_hit_rate = (
        round((winning_trades / total_trades) * 100.0, 2) if total_trades > 0 else 0.0
    )

    return {
        "rule": asdict(active_rule),
        "dates": dates,
        "period_count": len(periods),
        "total_trades": total_trades,
        "winning_trades": winning_trades,
        "cumulative_return_pct": cum_strategy,
        "benchmark_cumulative_return_pct": cum_benchmark,
        "excess_return_pct": excess,
        "hit_rate_pct": overall_hit_rate,
        "max_drawdown_pct": _compute_max_drawdown_pct(strategy_curve),
        "benchmark_max_drawdown_pct": _compute_max_drawdown_pct(benchmark_curve),
        "equity_curve": equity_points,
        "periods": periods,
    }
