"""
SQLite 시계열 스냅샷 저장소 및 섹터 상대 밸류에이션 엔진.

주요 기능:
1. 일별 KRX 시장 스냅샷을 SQLite(`snapshots`, `stock_metrics`)에 정규화 저장하여
   다중 날짜 팩터 이력 조회 및 시계열 분석을 지원한다(`:memory:` 및 파일 DB 모두 지원).
2. 종목코드·업종명 키워드 기반 섹터 분류를 통해 기존 JSON/CSV 스냅샷에서도
   섹터 중앙값 PER(`sector_median_per`), 섹터 대비 PER 할인율(`sector_per_discount_pct`),
   섹터 중앙값 ROE(`sector_median_roe`), 섹터 퀄리티 점수(`sector_quality_score`)를 계산한다.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

from snapshot_diff import load_snapshot

# ---------------------------------------------------------------------------
# 섹터 분류 규칙 (대표 종목코드 우선 + 종목명 키워드 폴백)
# ---------------------------------------------------------------------------
_CODE_SECTOR_MAP: dict[str, str] = {
    # 반도체/IT
    "005930": "반도체/IT",  # 삼성전자
    "005935": "반도체/IT",  # 삼성전자우
    "000660": "반도체/IT",  # SK하이닉스
    "009150": "반도체/IT",  # 삼성전기
    "066570": "반도체/IT",  # LG전자
    "011070": "반도체/IT",  # LG이노텍
    "042700": "반도체/IT",  # 한미반도체
    "058470": "반도체/IT",  # 리노공업
    "403870": "반도체/IT",  # HPSP
    # 2차전지/소재
    "373220": "2차전지/소재",  # LG에너지솔루션
    "006400": "2차전지/소재",  # 삼성SDI
    "051910": "2차전지/소재",  # LG화학
    "003670": "2차전지/소재",  # 포스코퓨처엠
    "247540": "2차전지/소재",  # 에코프로비엠
    "086520": "2차전지/소재",  # 에코프로
    "066970": "2차전지/소재",  # 엘앤에프
    # 바이오/헬스케어
    "207940": "바이오/헬스케어",  # 삼성바이오로직스
    "068270": "바이오/헬스케어",  # 셀트리온
    "196170": "바이오/헬스케어",  # 알테오젠
    "000100": "바이오/헬스케어",  # 유한양행
    "128940": "바이오/헬스케어",  # 한미약품
    "028300": "바이오/헬스케어",  # HLB
    "145020": "바이오/헬스케어",  # 휴젤
    # 자동차/모빌리티
    "005380": "자동차/모빌리티",  # 현대차
    "000270": "자동차/모빌리티",  # 기아
    "012330": "자동차/모빌리티",  # 현대모비스
    "086280": "자동차/모빌리티",  # 현대글로비스
    "161390": "자동차/모빌리티",  # 한국타이어앤테크놀로지
    # 금융/지주
    "105560": "금융/지주",  # KB금융
    "055550": "금융/지주",  # 신한지주
    "086790": "금융/지주",  # 하나금융지주
    "316140": "금융/지주",  # 우리금융지주
    "138040": "금융/지주",  # 메리츠금융지주
    "032830": "금융/지주",  # 삼성생명
    "000810": "금융/지주",  # 삼성화재
    "024110": "금융/지주",  # 기업은행
    "003550": "금융/지주",  # LG
    "034730": "금융/지주",  # SK
    "028260": "금융/지주",  # 삼성물산
    # 플랫폼/소프트웨어
    "035420": "플랫폼/소프트웨어",  # NAVER
    "035720": "플랫폼/소프트웨어",  # 카카오
    "259960": "플랫폼/소프트웨어",  # 크래프톤
    "036570": "플랫폼/소프트웨어",  # 엔씨소프트
    "251270": "플랫폼/소프트웨어",  # 넷마블
    "018260": "플랫폼/소프트웨어",  # 삼성에스디에스
    "352820": "플랫폼/소프트웨어",  # 하이브
    # 방산/조선/중공업
    "012450": "방산/조선/중공업",  # 한화에어로스페이스
    "329180": "방산/조선/중공업",  # HD현대중공업
    "009540": "방산/조선/중공업",  # HD한국조선해양
    "042660": "방산/조선/중공업",  # 한화오션
    "010140": "방산/조선/중공업",  # 삼성중공업
    "064350": "방산/조선/중공업",  # 현대로템
    "079550": "방산/조선/중공업",  # LIG넥스원
    "034020": "방산/조선/중공업",  # 두산에너빌리티
    "267260": "방산/조선/중공업",  # HD현대일렉트릭
    "298040": "방산/조선/중공업",  # 효성중공업
    # 철강/화학/에너지
    "005490": "철강/화학/에너지",  # POSCO홀딩스
    "010130": "철강/화학/에너지",  # 고려아연
    "096770": "철강/화학/에너지",  # SK이노베이션
    "010950": "철강/화학/에너지",  # S-Oil
    "004020": "철강/화학/에너지",  # 현대제철
    # 통신/유틸리티
    "017670": "통신/유틸리티",  # SK텔레콤
    "030200": "통신/유틸리티",  # KT
    "032640": "통신/유틸리티",  # LG유플러스
    "015760": "통신/유틸리티",  # 한국전력
    "036460": "통신/유틸리티",  # 한국가스공사
    # 소비재/유통/식품
    "097950": "소비재/유통/식품",  # CJ제일제당
    "003230": "소비재/유통/식품",  # 삼양식품
    "004370": "소비재/유통/식품",  # 농심
    "090430": "소비재/유통/식품",  # 아모레퍼시픽
    "051900": "소비재/유통/식품",  # LG생활건강
    "033780": "소비재/유통/식품",  # KT&G
    "003490": "소비재/유통/식품",  # 대한항공
    "011200": "소비재/유통/식품",  # HMM
}

_KEYWORD_SECTOR_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "ETF/ETN",
        (
            "KODEX",
            "TIGER",
            "KBSTAR",
            "RISE",
            "ACE ",
            "SOL ",
            "ARIRANG",
            "PLUS ",
            "HANARO",
            "KOSEF",
            "TIMEFOLIO",
            "KINDEX",
            "WOORI ",
            "ETN",
            "스팩",
            "SPAC",
            "리츠",
            "REIT",
        ),
    ),
    (
        "2차전지/소재",
        (
            "에코프로",
            "배터리",
            "전지",
            "양극",
            "음극",
            "리튬",
            "에너지솔루션",
            "퓨처엠",
            "머티리얼",
            "엘앤에프",
            "신소재",
        ),
    ),
    (
        "반도체/IT",
        (
            "반도체",
            "하이닉스",
            "전자",
            "디스플레이",
            "이노텍",
            "전기",
            "테크",
            "마이크로",
            "옵틱",
            "레이저",
            "센서",
            "PCB",
            "웨이퍼",
            "칩",
            "실리콘",
            "비전",
            "아이티",
        ),
    ),
    (
        "바이오/헬스케어",
        (
            "바이오",
            "제약",
            "약품",
            "헬스",
            "메디",
            "셀트리온",
            "알테오젠",
            "파마",
            "진단",
            "백신",
            "의료",
            "덴티",
            "임플란트",
            "펩트론",
            "리가켐",
            "테라퓨틱",
            "사이언스",
            "생명과학",
        ),
    ),
    (
        "금융/지주",
        (
            "금융",
            "은행",
            "증권",
            "보험",
            "생명",
            "화재",
            "카드",
            "캐피탈",
            "저축",
            "투자",
            "지주",
            "홀딩스",
            "신한",
            "우리금융",
            "메리츠",
            "자산운용",
        ),
    ),
    (
        "자동차/모빌리티",
        (
            "현대차",
            "기아",
            "모비스",
            "자동차",
            "오토",
            "타이어",
            "모빌리티",
            "만도",
            "위아",
            "전장",
            "모터스",
        ),
    ),
    (
        "플랫폼/소프트웨어",
        (
            "NAVER",
            "네이버",
            "카카오",
            "게임",
            "엔씨",
            "넷마블",
            "크래프톤",
            "펄어비스",
            "소프트",
            "클라우드",
            "보안",
            "데이터",
            "솔루션",
            "시스템",
            "네트웍",
            "핀테크",
            "페이",
            "엔터",
            "하이브",
            "스튜디오",
            "미디어",
            "콘텐츠",
            "웹툰",
        ),
    ),
    (
        "방산/조선/중공업",
        (
            "에어로스페이스",
            "방산",
            "조선",
            "중공업",
            "해양",
            "미포",
            "오션",
            "로템",
            "넥스원",
            "로봇",
            "로보틱스",
            "에너빌리티",
            "일렉트릭",
            "기계",
            "건설",
            "엔지니어링",
            "플랜트",
            "산전",
        ),
    ),
    (
        "철강/화학/에너지",
        (
            "철강",
            "제철",
            "스틸",
            "POSCO",
            "포스코",
            "화학",
            "케미칼",
            "석유",
            "정유",
            "에너지",
            "태양광",
            "풍력",
            "이노베이션",
            "S-OIL",
            "아연",
            "비철",
            "시멘트",
            "제지",
            "금속",
        ),
    ),
    (
        "통신/유틸리티",
        (
            "텔레콤",
            "통신",
            "유플러스",
            "전력",
            "지역난방",
            "가스",
            "수도",
        ),
    ),
    (
        "소비재/유통/식품",
        (
            "식품",
            "푸드",
            "제과",
            "음료",
            "주류",
            "라면",
            "농심",
            "삼양",
            "오뚜기",
            "제일제당",
            "유통",
            "백화점",
            "마트",
            "쇼핑",
            "면세",
            "화장품",
            "코스메",
            "뷰티",
            "아모레",
            "패션",
            "의류",
            "섬유",
            "호텔",
            "여행",
            "항공",
            "해운",
            "물류",
            "글로비스",
        ),
    ),
)

DEFAULT_SECTOR = "기타/제조"


def _to_float_or_none(value: Any) -> float | None:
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
    num = _to_float_or_none(value)
    if num is None:
        return None
    return int(round(num))


def classify_sector(
    name: str,
    code: str = "",
    explicit_sector: str | None = None,
) -> str:
    """종목명·종목코드·명시적 업종 정보로부터 표준 섹터명을 반환한다."""
    if explicit_sector:
        cleaned_sector = str(explicit_sector).strip()
        if cleaned_sector:
            return cleaned_sector

    cleaned_code = str(code or "").strip()
    if cleaned_code in _CODE_SECTOR_MAP:
        return _CODE_SECTOR_MAP[cleaned_code]

    cleaned_name = str(name or "").strip()
    if not cleaned_name:
        return DEFAULT_SECTOR

    upper_name = cleaned_name.upper()
    for sector, keywords in _KEYWORD_SECTOR_RULES:
        for kw in keywords:
            if kw.upper() in upper_name:
                return sector

    return DEFAULT_SECTOR


def _normalize_stock_dict(item: Mapping[str, Any] | Any) -> dict[str, Any]:
    """종목 dict/dataclass를 정규화한다."""
    if is_dataclass(item) and not isinstance(item, type):
        raw: Mapping[str, Any] = asdict(item)
    elif isinstance(item, Mapping):
        raw = item
    else:
        raise TypeError(f"지원하지 않는 종목 데이터 형식입니다: {type(item).__name__}")

    code = str(raw.get("code") or "").strip()
    name = str(raw.get("name") or "").strip() or code
    market = str(raw.get("market") or "").strip()
    explicit_sector = raw.get("sector") or raw.get("industry")
    sector = classify_sector(name=name, code=code, explicit_sector=explicit_sector)

    return {
        "code": code,
        "name": name,
        "market": market,
        "sector": sector,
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


def compute_sector_stats(
    stocks: Sequence[Mapping[str, Any] | Any],
) -> dict[str, dict[str, Any]]:
    """섹터별 중앙값 PER, 중앙값 ROE, 종목수, 총 시가총액 등 요약 통계를 계산한다."""
    grouped: dict[str, dict[str, Any]] = {}
    for item in stocks:
        s = _normalize_stock_dict(item)
        sec = s["sector"]
        bucket = grouped.setdefault(
            sec,
            {
                "sector": sec,
                "count": 0,
                "pers": [],
                "roes": [],
                "total_market_cap": 0,
            },
        )
        bucket["count"] += 1
        if s["market_cap"] is not None and s["market_cap"] > 0:
            bucket["total_market_cap"] += s["market_cap"]
        if s["per"] is not None and s["per"] > 0:
            bucket["pers"].append(s["per"])
        if s["roe"] is not None:
            bucket["roes"].append(s["roe"])

    stats: dict[str, dict[str, Any]] = {}
    for sec, bucket in grouped.items():
        pers = bucket["pers"]
        roes = bucket["roes"]
        stats[sec] = {
            "sector": sec,
            "count": bucket["count"],
            "valid_per_count": len(pers),
            "valid_roe_count": len(roes),
            "sector_median_per": round(float(median(pers)), 2) if pers else None,
            "sector_median_roe": round(float(median(roes)), 2) if roes else None,
            "total_market_cap": bucket["total_market_cap"],
        }
    return stats


def _compute_sector_quality_score(
    sector_per_discount_pct: float | None,
    roe: float | None,
    sector_median_roe: float | None,
) -> float | None:
    """섹터 대비 PER 할인율과 ROE 초과수익성을 결합한 0~100 퀄리티 점수를 계산한다.

    - 밸류에이션 축(0~50): 섹터 중앙값 PER과 동일(할인율 0%)이면 25점,
      +50% 할인 시 50점, -50% 프리미엄 시 0점.
    - 수익성 축(0~50): 섹터 중앙값 ROE와 동일(초과 0%p)이면 25점,
      +20%p 초과 시 50점, -20%p 미달 시 0점.
    - 두 지표가 모두 결측이면 None 반환.
    """
    has_val = sector_per_discount_pct is not None
    has_roe = roe is not None and sector_median_roe is not None
    if not has_val and not has_roe:
        return None

    val_score = (
        max(0.0, min(50.0, 25.0 + sector_per_discount_pct * 0.5))
        if has_val and sector_per_discount_pct is not None
        else 25.0
    )
    roe_score = (
        max(0.0, min(50.0, 25.0 + (roe - sector_median_roe) * 1.25))
        if has_roe and roe is not None and sector_median_roe is not None
        else 25.0
    )
    return round(val_score + roe_score, 2)


def enrich_sector_relative_valuation(
    stocks: Sequence[Mapping[str, Any] | Any],
) -> list[dict[str, Any]]:
    """각 종목에 섹터 상대 밸류에이션 지표를 계산해 부여한다.

    추가되는 필드:
    - sector: 분류된 섹터명
    - sector_median_per: 동일 섹터 양수 PER 중앙값
    - sector_per_discount_pct: round((1 - per / sector_median_per) * 100, 2)
    - sector_median_roe: 동일 섹터 ROE 중앙값
    - sector_quality_score: 0~100 섹터 상대 퀄리티 점수
    """
    normalized = [_normalize_stock_dict(s) for s in stocks]
    sector_stats = compute_sector_stats(normalized)

    enriched: list[dict[str, Any]] = []
    for raw_item, norm in zip(stocks, normalized):
        base = dict(raw_item) if isinstance(raw_item, Mapping) else dict(norm)
        base.update(norm)
        st = sector_stats.get(norm["sector"], {})
        sec_med_per = st.get("sector_median_per")
        sec_med_roe = st.get("sector_median_roe")
        per = norm["per"]
        roe = norm["roe"]

        if per is not None and per > 0 and sec_med_per is not None and sec_med_per > 0:
            sec_discount: float | None = round((1.0 - (per / sec_med_per)) * 100.0, 2)
        else:
            sec_discount = None

        quality = _compute_sector_quality_score(sec_discount, roe, sec_med_roe)

        base["sector"] = norm["sector"]
        base["sector_median_per"] = sec_med_per
        base["sector_per_discount_pct"] = sec_discount
        base["sector_median_roe"] = sec_med_roe
        base["sector_quality_score"] = quality
        enriched.append(base)
    return enriched


def summarize_sectors(
    stocks: Sequence[Mapping[str, Any] | Any],
    *,
    exclude_etf: bool = True,
) -> list[dict[str, Any]]:
    """종목 시퀀스에서 리포트/대시보드용 섹터별 상대 밸류에이션 요약 리스트를 생성한다."""
    enriched = enrich_sector_relative_valuation(stocks)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in enriched:
        sec = item["sector"]
        if exclude_etf and sec == "ETF/ETN":
            continue
        grouped.setdefault(sec, []).append(item)

    summaries: list[dict[str, Any]] = []
    for sec, items in grouped.items():
        pers = [s["per"] for s in items if s["per"] is not None and s["per"] > 0]
        roes = [s["roe"] for s in items if s["roe"] is not None]
        scores = [
            s["sector_quality_score"]
            for s in items
            if s["sector_quality_score"] is not None
        ]
        undervalued = [
            s
            for s in items
            if s["sector_per_discount_pct"] is not None
            and s["sector_per_discount_pct"] > 0
            and s["roe"] is not None
            and s["roe"] >= 10.0
        ]
        undervalued.sort(
            key=lambda s: (
                -(s["sector_quality_score"] or 0.0),
                -(s["market_cap"] or 0),
                s["code"],
            )
        )
        top_pick = undervalued[0] if undervalued else None
        total_cap = sum((s["market_cap"] or 0) for s in items if (s["market_cap"] or 0) > 0)
        summaries.append(
            {
                "sector": sec,
                "stock_count": len(items),
                "sector_median_per": round(float(median(pers)), 2) if pers else None,
                "sector_median_roe": round(float(median(roes)), 2) if roes else None,
                "avg_quality_score": round(sum(scores) / len(scores), 2) if scores else None,
                "undervalued_count": len(undervalued),
                "total_market_cap": total_cap,
                "top_pick": (
                    {
                        "code": top_pick["code"],
                        "name": top_pick["name"],
                        "per": top_pick["per"],
                        "roe": top_pick["roe"],
                        "sector_per_discount_pct": top_pick["sector_per_discount_pct"],
                        "sector_quality_score": top_pick["sector_quality_score"],
                    }
                    if top_pick is not None
                    else None
                ),
            }
        )

    summaries.sort(
        key=lambda row: (-(row["total_market_cap"] or 0), -row["stock_count"], row["sector"])
    )
    return summaries


def extract_snapshot_date(
    path: str | os.PathLike[str],
    collected_at: str | None = None,
) -> str:
    """파일명(YYYYMMDD) 또는 collected_at ISO 문자열에서 YYYY-MM-DD 스냅샷 날짜를 추출한다."""
    name = Path(path).name
    match = re.search(r"(\d{4})(\d{2})(\d{2})", name)
    if match:
        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    if collected_at:
        iso_match = re.search(r"(\d{4}-\d{2}-\d{2})", str(collected_at))
        if iso_match:
            return iso_match.group(1)
    return datetime.fromtimestamp(Path(path).stat().st_mtime).strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# SQLite 시계열 저장소
# ---------------------------------------------------------------------------
class TimeSeriesStore:
    """SQLite 기반 다중 일자 KRX 종목 시계열 저장소."""

    def __init__(self, db_path: str | os.PathLike[str] = ":memory:") -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    snapshot_date TEXT PRIMARY KEY,
                    source TEXT NOT NULL DEFAULT '',
                    collected_at TEXT,
                    stock_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS stock_metrics (
                    snapshot_date TEXT NOT NULL,
                    code TEXT NOT NULL,
                    name TEXT NOT NULL,
                    market TEXT NOT NULL DEFAULT '',
                    sector TEXT NOT NULL DEFAULT '',
                    price INTEGER,
                    change_pct REAL,
                    market_cap INTEGER,
                    foreign_ratio REAL,
                    volume INTEGER,
                    per REAL,
                    roe REAL,
                    sector_median_per REAL,
                    sector_per_discount_pct REAL,
                    sector_median_roe REAL,
                    sector_quality_score REAL,
                    PRIMARY KEY (snapshot_date, code),
                    FOREIGN KEY (snapshot_date) REFERENCES snapshots(snapshot_date)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_stock_metrics_code_date
                    ON stock_metrics (code, snapshot_date);

                CREATE INDEX IF NOT EXISTS idx_stock_metrics_date_sector
                    ON stock_metrics (snapshot_date, sector);
                """
            )

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> TimeSeriesStore:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def ingest_snapshot(
        self,
        snapshot_date: str,
        stocks: Sequence[Mapping[str, Any] | Any],
        *,
        source: str = "",
        collected_at: str | None = None,
    ) -> int:
        """스냅샷 종목 리스트의 섹터 상대 밸류에이션을 계산해 SQLite에 upsert한다."""
        date_str = str(snapshot_date).strip()
        if not date_str:
            raise ValueError("snapshot_date는 비어 있을 수 없습니다.")

        enriched = enrich_sector_relative_valuation(stocks)
        deduped: dict[str, dict[str, Any]] = {}
        for s in enriched:
            key = s["code"] or s["name"]
            if not key:
                continue
            deduped[key] = s

        now_iso = datetime.now().astimezone().isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO snapshots (snapshot_date, source, collected_at, stock_count, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_date) DO UPDATE SET
                    source = excluded.source,
                    collected_at = excluded.collected_at,
                    stock_count = excluded.stock_count,
                    created_at = excluded.created_at
                """,
                (date_str, source, collected_at, len(deduped), now_iso),
            )
            self._conn.execute(
                "DELETE FROM stock_metrics WHERE snapshot_date = ?",
                (date_str,),
            )
            rows = [
                (
                    date_str,
                    key,
                    s["name"],
                    s["market"],
                    s["sector"],
                    s["price"],
                    s["change_pct"],
                    s["market_cap"],
                    s["foreign_ratio"],
                    s["volume"],
                    s["per"],
                    s["roe"],
                    s["sector_median_per"],
                    s["sector_per_discount_pct"],
                    s["sector_median_roe"],
                    s["sector_quality_score"],
                )
                for key, s in deduped.items()
            ]
            self._conn.executemany(
                """
                INSERT INTO stock_metrics (
                    snapshot_date, code, name, market, sector,
                    price, change_pct, market_cap, foreign_ratio, volume,
                    per, roe,
                    sector_median_per, sector_per_discount_pct,
                    sector_median_roe, sector_quality_score
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    def ingest_snapshot_file(
        self,
        path: str | os.PathLike[str],
        *,
        snapshot_date: str | None = None,
    ) -> tuple[str, int]:
        """JSON 또는 CSV 스냅샷 파일을 읽어 SQLite에 적재한다."""
        file_path = Path(path)
        collected_at: str | None = None
        if file_path.suffix.lower() == ".json":
            with file_path.open("r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                collected_at = raw.get("collected_at") or raw.get("updated_at")
        stocks = load_snapshot(file_path)
        date_str = snapshot_date or extract_snapshot_date(file_path, collected_at=collected_at)
        count = self.ingest_snapshot(
            date_str,
            stocks,
            source=file_path.name,
            collected_at=collected_at,
        )
        return date_str, count

    def ingest_directory(self, output_dir: str | os.PathLike[str]) -> list[tuple[str, int]]:
        """디렉토리 내 스냅샷 JSON 파일을 날짜별로 중복 제거(종목 수 최다 우선)해 적재한다."""
        directory = Path(output_dir)
        if not directory.exists():
            return []

        prefixes = ("live_market_data_", "full_market_data_", "market_data_", "practice_sample_")
        candidates = [
            p
            for p in directory.iterdir()
            if p.is_file() and p.suffix.lower() == ".json" and p.name.startswith(prefixes)
        ]

        # 동일 날짜에 여러 파일(예: practice_sample vs full_market_data)이 있으면 종목 수가 큰 파일 선택
        by_date: dict[str, tuple[int, Path, str | None, list[dict[str, Any]]]] = {}
        for path in sorted(candidates, key=lambda p: p.name):
            try:
                collected_at: str | None = None
                with path.open("r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    collected_at = raw.get("collected_at") or raw.get("updated_at")
                stocks = load_snapshot(path)
                date_str = extract_snapshot_date(path, collected_at=collected_at)
            except (OSError, ValueError, json.JSONDecodeError):
                continue

            existing = by_date.get(date_str)
            if existing is None or len(stocks) > existing[0]:
                by_date[date_str] = (len(stocks), path, collected_at, stocks)

        results: list[tuple[str, int]] = []
        for date_str in sorted(by_date.keys()):
            _, path, collected_at, stocks = by_date[date_str]
            count = self.ingest_snapshot(
                date_str,
                stocks,
                source=path.name,
                collected_at=collected_at,
            )
            results.append((date_str, count))
        return results

    def list_snapshots(self) -> list[dict[str, Any]]:
        """저장된 스냅샷 메타데이터를 날짜 오름차순으로 반환한다."""
        cur = self._conn.execute(
            """
            SELECT snapshot_date, source, collected_at, stock_count, created_at
            FROM snapshots
            ORDER BY snapshot_date ASC
            """
        )
        return [dict(row) for row in cur.fetchall()]

    def get_snapshot_stocks(self, snapshot_date: str) -> list[dict[str, Any]]:
        """특정 일자의 전체 종목 팩터 및 섹터 상대 밸류에이션을 반환한다."""
        cur = self._conn.execute(
            """
            SELECT *
            FROM stock_metrics
            WHERE snapshot_date = ?
            ORDER BY COALESCE(market_cap, 0) DESC, code ASC
            """,
            (snapshot_date,),
        )
        return [dict(row) for row in cur.fetchall()]

    def get_stock_history(self, code: str) -> list[dict[str, Any]]:
        """특정 종목의 다중 일자 시계열 팩터 이력을 날짜 오름차순으로 반환한다."""
        cur = self._conn.execute(
            """
            SELECT *
            FROM stock_metrics
            WHERE code = ?
            ORDER BY snapshot_date ASC
            """,
            (str(code).strip(),),
        )
        return [dict(row) for row in cur.fetchall()]

    def get_sector_summary(
        self,
        snapshot_date: str | None = None,
        *,
        exclude_etf: bool = True,
    ) -> list[dict[str, Any]]:
        """특정 일자(미지정 시 최신 일자)의 섹터 상대 밸류에이션 요약을 반환한다."""
        target_date = snapshot_date
        if target_date is None:
            snaps = self.list_snapshots()
            if not snaps:
                return []
            target_date = snaps[-1]["snapshot_date"]

        stocks = self.get_snapshot_stocks(target_date)
        return summarize_sectors(stocks, exclude_etf=exclude_etf)
