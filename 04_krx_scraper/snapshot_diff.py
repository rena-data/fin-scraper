"""
시계열 스냅샷 비교 및 변동 감지 엔진.

두 시점의 종목 스냅샷(JSON 또는 CSV)을 비교하여 다음 변동을 탐지한다:
- 저평가 우량주 신규 진입 / 이탈 (0 < PER <= 10, ROE >= 10)
- 외국인 보유비율 순유입 TOP N
- PER 압축(하락) TOP N (양수 PER 유지 종목 대상)
- 시가총액 순위 상승 TOP N
"""

from __future__ import annotations

import csv
import json
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

UNDERVALUED_MAX_PER = 10.0
UNDERVALUED_MIN_ROE = 10.0

_INT_FIELDS = ("price", "change", "market_cap", "shares", "volume")
_FLOAT_FIELDS = ("change_pct", "foreign_ratio", "per", "roe")


def _to_float_or_none(value: Any) -> float | None:
    """숫자 또는 숫자 문자열을 float로 안전하게 변환한다."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("%", "")
        if not cleaned or cleaned.lower() in {"none", "null", "nan", "n/a", "-"}:
            return None
        value = cleaned
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


def _to_int_or_none(value: Any) -> int | None:
    """숫자 또는 숫자 문자열을 int로 안전하게 변환한다."""
    num = _to_float_or_none(value)
    if num is None:
        return None
    return int(round(num))


def _normalize_row(item: Mapping[str, Any] | Any) -> dict[str, Any] | None:
    """종목 dict 또는 dataclass를 안전하게 정규화한다."""
    if is_dataclass(item) and not isinstance(item, type):
        raw: Mapping[str, Any] = asdict(item)
    elif isinstance(item, Mapping):
        raw = item
    else:
        return None

    raw_code = raw.get("code")
    raw_name = raw.get("name")
    code = "" if raw_code is None else str(raw_code).strip()
    name = "" if raw_name is None else str(raw_name).strip()
    if not code and not name:
        return None

    raw_market = raw.get("market")
    market = "" if raw_market is None else str(raw_market).strip()

    return {
        "code": code,
        "name": name or code,
        "market": market,
        "price": _to_int_or_none(raw.get("price")),
        "change": _to_int_or_none(raw.get("change")),
        "change_pct": _to_float_or_none(raw.get("change_pct")),
        "market_cap": _to_int_or_none(raw.get("market_cap")),
        "shares": _to_int_or_none(raw.get("shares")),
        "foreign_ratio": _to_float_or_none(raw.get("foreign_ratio")),
        "volume": _to_int_or_none(raw.get("volume")),
        "per": _to_float_or_none(raw.get("per")),
        "roe": _to_float_or_none(raw.get("roe")),
    }


def _stock_key(stock: Mapping[str, Any]) -> str:
    """종목 고유 키 반환 (종목코드 우선, 없으면 종목명)."""
    code = str(stock.get("code") or "").strip()
    if code:
        return code
    return str(stock.get("name") or "").strip()


def _is_undervalued(stock: Mapping[str, Any]) -> bool:
    """저평가 우량주 기준 (0 < PER <= 10 및 ROE >= 10) 충족 여부."""
    per = stock.get("per")
    roe = stock.get("roe")
    return (
        per is not None
        and roe is not None
        and 0 < per <= UNDERVALUED_MAX_PER
        and roe >= UNDERVALUED_MIN_ROE
    )


def _index_snapshot(stocks: Sequence[Mapping[str, Any] | Any]) -> dict[str, dict[str, Any]]:
    """스냅샷 시퀀스를 종목 키 기준 딕셔너리로 인덱싱한다."""
    indexed: dict[str, dict[str, Any]] = {}
    for item in stocks:
        normalized = _normalize_row(item)
        if normalized is None:
            continue
        key = _stock_key(normalized)
        if not key:
            continue
        indexed[key] = normalized
    return indexed


def _compute_market_cap_ranks(indexed: Mapping[str, dict[str, Any]]) -> dict[str, int]:
    """유효한 시가총액(> 0)을 가진 종목들의 1-based 시가총액 순위를 계산한다."""
    ranked_items = [
        (key, stock["market_cap"])
        for key, stock in indexed.items()
        if stock.get("market_cap") is not None and stock["market_cap"] > 0
    ]
    ranked_items.sort(key=lambda pair: (-pair[1], pair[0]))
    return {key: rank for rank, (key, _) in enumerate(ranked_items, start=1)}


def load_snapshot(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """
    JSON 또는 CSV 파일에서 종목 스냅샷을 로드한다.

    - JSON: `{"stocks": [...]}` 객체 형식 또는 최상위 `[...]` 리스트 형식 지원
    - CSV: UTF-8 / UTF-8-SIG 인코딩 지원, 수치 컬럼 자동 파싱
    """
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"스냅샷 파일을 찾을 수 없습니다: {file_path}")

    suffix = file_path.suffix.lower()
    if suffix == ".json":
        with file_path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            rows = raw.get("stocks")
            if not isinstance(rows, list):
                raise ValueError("JSON 스냅샷에 'stocks' 리스트가 없습니다.")
        elif isinstance(raw, list):
            rows = raw
        else:
            raise ValueError("지원하지 않는 JSON 스냅샷 구조입니다.")
        result: list[dict[str, Any]] = []
        for item in rows:
            normalized = _normalize_row(item)
            if normalized is not None:
                result.append(normalized)
        return result

    if suffix == ".csv":
        result = []
        with file_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                normalized = _normalize_row(row)
                if normalized is not None:
                    result.append(normalized)
        return result

    raise ValueError(f"지원하지 않는 스냅샷 파일 형식입니다: {suffix or '(확장자 없음)'}")


def diff_snapshots(
    prev_stocks: Sequence[Mapping[str, Any] | Any],
    curr_stocks: Sequence[Mapping[str, Any] | Any],
    top_n: int = 10,
) -> dict[str, Any]:
    """
    두 시점의 종목 스냅샷을 비교하여 핵심 변동을 계산한다.

    Args:
        prev_stocks: 이전 시점 종목 리스트.
        curr_stocks: 현재 시점 종목 리스트.
        top_n: 랭킹 항목(외국인 순유입, PER 하락, 시총 순위 상승)별 최대 반환 개수.

    Returns:
        변동 감지 결과를 담은 딕셔너리:
        - entered_undervalued: 저평가 우량주(0 < PER <= 10, ROE >= 10) 신규 진입 종목
        - exited_undervalued: 저평가 우량주 기준 이탈 종목
        - top_foreign_inflow: 외국인 보유비율 상승폭 TOP N
        - top_per_drop: PER 하락폭(압축) TOP N (현재 PER > 0 유지)
        - rank_movers: 시가총액 순위 상승 TOP N
        - summary: 비교/추가/제외/진입/이탈 요약 카운트
    """
    limit = max(0, int(top_n))
    prev_map = _index_snapshot(prev_stocks)
    curr_map = _index_snapshot(curr_stocks)

    prev_keys = set(prev_map.keys())
    curr_keys = set(curr_map.keys())
    common_keys = prev_keys & curr_keys
    added_keys = curr_keys - prev_keys
    removed_keys = prev_keys - curr_keys

    # 1. 저평가 우량주 신규 진입 / 이탈
    entered_undervalued: list[dict[str, Any]] = []
    for key in curr_keys:
        curr = curr_map[key]
        prev = prev_map.get(key)
        if _is_undervalued(curr) and (prev is None or not _is_undervalued(prev)):
            entered_undervalued.append(
                {
                    "code": curr["code"],
                    "name": curr["name"],
                    "market": curr["market"],
                    "per": curr["per"],
                    "roe": curr["roe"],
                    "prev_per": prev["per"] if prev is not None else None,
                    "prev_roe": prev["roe"] if prev is not None else None,
                    "price": curr["price"],
                    "market_cap": curr["market_cap"],
                    "foreign_ratio": curr["foreign_ratio"],
                    "is_new": prev is None,
                }
            )
    entered_undervalued.sort(
        key=lambda item: (item["per"], -(item["roe"] or 0.0), item["code"], item["name"])
    )

    exited_undervalued: list[dict[str, Any]] = []
    for key in prev_keys:
        prev = prev_map[key]
        curr = curr_map.get(key)
        if _is_undervalued(prev) and (curr is None or not _is_undervalued(curr)):
            exited_undervalued.append(
                {
                    "code": prev["code"],
                    "name": prev["name"],
                    "market": (curr["market"] if curr is not None else prev["market"]),
                    "per": curr["per"] if curr is not None else None,
                    "roe": curr["roe"] if curr is not None else None,
                    "prev_per": prev["per"],
                    "prev_roe": prev["roe"],
                    "price": curr["price"] if curr is not None else prev["price"],
                    "market_cap": curr["market_cap"] if curr is not None else prev["market_cap"],
                    "foreign_ratio": (
                        curr["foreign_ratio"] if curr is not None else prev["foreign_ratio"]
                    ),
                    "is_removed": curr is None,
                }
            )
    exited_undervalued.sort(
        key=lambda item: (item["prev_per"], -(item["prev_roe"] or 0.0), item["code"], item["name"])
    )

    # 2. 외국인 보유비율 순유입 TOP N
    foreign_inflows: list[dict[str, Any]] = []
    for key in common_keys:
        prev = prev_map[key]
        curr = curr_map[key]
        prev_fr = prev["foreign_ratio"]
        curr_fr = curr["foreign_ratio"]
        if prev_fr is None or curr_fr is None:
            continue
        diff = round(curr_fr - prev_fr, 2)
        if diff > 0:
            foreign_inflows.append(
                {
                    "code": curr["code"],
                    "name": curr["name"],
                    "market": curr["market"],
                    "prev_foreign_ratio": prev_fr,
                    "curr_foreign_ratio": curr_fr,
                    "foreign_diff": diff,
                }
            )
    foreign_inflows.sort(
        key=lambda item: (
            -item["foreign_diff"],
            -item["curr_foreign_ratio"],
            item["code"],
            item["name"],
        )
    )

    # 3. PER 하락(압축) TOP N (현재 PER > 0 유지)
    per_drops: list[dict[str, Any]] = []
    for key in common_keys:
        prev = prev_map[key]
        curr = curr_map[key]
        prev_per = prev["per"]
        curr_per = curr["per"]
        if prev_per is None or curr_per is None or prev_per <= 0 or curr_per <= 0:
            continue
        drop = round(prev_per - curr_per, 2)
        if drop > 0:
            per_drops.append(
                {
                    "code": curr["code"],
                    "name": curr["name"],
                    "market": curr["market"],
                    "prev_per": prev_per,
                    "curr_per": curr_per,
                    "per_diff": round(curr_per - prev_per, 2),
                    "per_drop": drop,
                    "roe": curr["roe"],
                }
            )
    per_drops.sort(
        key=lambda item: (-item["per_drop"], item["curr_per"], item["code"], item["name"])
    )

    # 4. 시가총액 순위 상승 TOP N
    prev_ranks = _compute_market_cap_ranks(prev_map)
    curr_ranks = _compute_market_cap_ranks(curr_map)
    rank_movers: list[dict[str, Any]] = []
    for key in common_keys:
        if key not in prev_ranks or key not in curr_ranks:
            continue
        prev_rank = prev_ranks[key]
        curr_rank = curr_ranks[key]
        rank_change = prev_rank - curr_rank
        if rank_change > 0:
            curr = curr_map[key]
            prev = prev_map[key]
            rank_movers.append(
                {
                    "code": curr["code"],
                    "name": curr["name"],
                    "market": curr["market"],
                    "prev_rank": prev_rank,
                    "curr_rank": curr_rank,
                    "rank_change": rank_change,
                    "prev_market_cap": prev["market_cap"],
                    "curr_market_cap": curr["market_cap"],
                }
            )
    rank_movers.sort(
        key=lambda item: (-item["rank_change"], item["curr_rank"], item["code"], item["name"])
    )

    return {
        "entered_undervalued": entered_undervalued,
        "exited_undervalued": exited_undervalued,
        "top_foreign_inflow": foreign_inflows[:limit],
        "top_per_drop": per_drops[:limit],
        "rank_movers": rank_movers[:limit],
        "summary": {
            "prev_count": len(prev_map),
            "curr_count": len(curr_map),
            "compared": len(common_keys),
            "added": len(added_keys),
            "removed": len(removed_keys),
            "entered": len(entered_undervalued),
            "exited": len(exited_undervalued),
        },
    }
