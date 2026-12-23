"""
독립 실행형(Standalone) 인터랙티브 HTML 종목 스크리너 리포트 생성기.

외부 CDN/라이브러리 의존성 없이 단일 HTML 파일로 다음 기능을 제공한다:
- 요약 KPI 카드 (전체 종목 수, KOSPI/KOSDAQ, 유효 PER 중앙값, 저PER 후보 수)
- 인터랙티브 Canvas PER × ROE 4사분면 산점도 (저PER·고ROE 가치주 영역 강조 + 호버 툴팁)
- 검색, 컬럼 정렬, 원클릭 프리셋 필터 필(`전체`, `저PER (0<PER≤10)`, `고ROE (≥15%)`,
  `적자 제외`, `외국인 20%+`)을 지원하는 종목 테이블
"""

from __future__ import annotations

import argparse
import html
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

from snapshot_diff import diff_snapshots, load_snapshot


def _to_float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN guard
        return None
    return num


def _to_int(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalize_stock(item: Mapping[str, Any] | Any) -> dict[str, Any]:
    """dict 또는 StockData dataclass를 표준 딕셔너리로 정규화."""
    if is_dataclass(item) and not isinstance(item, type):
        raw: Mapping[str, Any] = asdict(item)
    elif isinstance(item, Mapping):
        raw = item
    else:
        raise TypeError(f"지원하지 않는 종목 데이터 형식입니다: {type(item).__name__}")

    return {
        "code": str(raw.get("code", "")),
        "name": str(raw.get("name", "")),
        "market": str(raw.get("market", "")),
        "price": _to_int(raw.get("price"), 0),
        "change": _to_int(raw.get("change"), 0),
        "change_pct": _to_float_or_none(raw.get("change_pct")) or 0.0,
        "market_cap": _to_int(raw.get("market_cap"), 0),
        "shares": _to_int(raw.get("shares"), 0),
        "foreign_ratio": _to_float_or_none(raw.get("foreign_ratio")),
        "volume": _to_int(raw.get("volume"), 0),
        "per": _to_float_or_none(raw.get("per")),
        "roe": _to_float_or_none(raw.get("roe")),
    }


def compute_market_median_per(
    stocks: Sequence[Mapping[str, Any] | Any],
) -> dict[str, float | None]:
    """시장별(KOSPI, KOSDAQ 등) 양수 PER 종목의 중앙값을 계산한다."""
    normalized = [_normalize_stock(s) for s in stocks]
    market_pers: dict[str, list[float]] = {}
    for s in normalized:
        market = s["market"]
        if not market:
            continue
        if market not in market_pers:
            market_pers[market] = []
        per = s["per"]
        if per is not None and per > 0:
            market_pers[market].append(per)

    return {
        market: round(float(median(pers)), 2) if pers else None
        for market, pers in market_pers.items()
    }


def enrich_relative_valuation(
    stocks: Sequence[Mapping[str, Any] | Any],
) -> list[dict[str, Any]]:
    """각 종목에 시장 중앙값 PER 및 시장 대비 PER 할인율(per_discount_pct)을 계산해 부여한다.

    per_discount_pct = round((1 - per / market_median_per) * 100, 2)
    - 양수(+): 시장 중앙값 PER 대비 저평가(할인)
    - 음수(-): 시장 중앙값 PER 대비 고평가(프리미엄)
    - None: PER이 결측/0 이하이거나 해당 시장 중앙값 PER이 없는 경우
    """
    normalized = [_normalize_stock(s) for s in stocks]
    medians = compute_market_median_per(normalized)
    enriched: list[dict[str, Any]] = []
    for s in normalized:
        item = dict(s)
        market_med = medians.get(s["market"])
        per = s["per"]
        if per is not None and per > 0 and market_med is not None and market_med > 0:
            discount_pct: float | None = round((1.0 - (per / market_med)) * 100.0, 2)
        else:
            discount_pct = None
        item["market_median_per"] = market_med
        item["per_discount_pct"] = discount_pct
        enriched.append(item)
    return enriched


def compute_summary_kpis(stocks: Sequence[Mapping[str, Any] | Any]) -> dict[str, Any]:
    """요약 KPI 통계 계산."""
    normalized = [_normalize_stock(s) for s in stocks]
    total_count = len(normalized)
    kospi_count = sum(1 for s in normalized if s["market"] == "KOSPI")
    kosdaq_count = sum(1 for s in normalized if s["market"] == "KOSDAQ")
    valid_pers = [s["per"] for s in normalized if s["per"] is not None and s["per"] > 0]
    median_per = round(float(median(valid_pers)), 2) if valid_pers else None
    market_median_per = compute_market_median_per(normalized)
    low_per_count = sum(
        1 for s in normalized if s["per"] is not None and 0 < s["per"] <= 10.0
    )
    high_roe_count = sum(
        1 for s in normalized if s["roe"] is not None and s["roe"] >= 15.0
    )
    value_quadrant_count = sum(
        1
        for s in normalized
        if s["per"] is not None
        and 0 < s["per"] <= 10.0
        and s["roe"] is not None
        and s["roe"] >= 15.0
    )

    return {
        "total_count": total_count,
        "kospi_count": kospi_count,
        "kosdaq_count": kosdaq_count,
        "valid_per_count": len(valid_pers),
        "median_per": median_per,
        "market_median_per": market_median_per,
        "kospi_median_per": market_median_per.get("KOSPI"),
        "kosdaq_median_per": market_median_per.get("KOSDAQ"),
        "low_per_count": low_per_count,
        "high_roe_count": high_roe_count,
        "value_quadrant_count": value_quadrant_count,
    }


def _safe_json_for_html(data: Any) -> str:
    """HTML <script> 태그 내부에 안전하게 삽입할 수 있도록 JSON 직렬화 및 이스케이프."""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _esc(value: Any) -> str:
    """임의 값을 HTML 안전 문자열로 이스케이프한다."""
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def _fmt_optional_float(value: Any, suffix: str = "", signed: bool = False) -> str:
    num = _to_float_or_none(value)
    if num is None:
        return "-"
    sign = "+" if signed and num > 0 else ""
    return f"{sign}{num:.2f}{suffix}"


def _render_diff_section(diff_data: Mapping[str, Any] | None) -> str:
    """diff_snapshots 결과를 XSS-safe 다크 테마 HTML 섹션으로 렌더링한다."""
    if not diff_data:
        return ""

    summary = diff_data.get("summary") or {}
    entered = diff_data.get("entered_undervalued") or []
    exited = diff_data.get("exited_undervalued") or []
    foreign_inflow = diff_data.get("top_foreign_inflow") or []
    rank_movers = diff_data.get("rank_movers") or []
    per_drops = diff_data.get("top_per_drop") or []

    compared = _to_int(summary.get("compared"), 0)
    added = _to_int(summary.get("added"), 0)
    removed = _to_int(summary.get("removed"), 0)
    entered_cnt = _to_int(summary.get("entered"), len(entered))
    exited_cnt = _to_int(summary.get("exited"), len(exited))

    def _render_value_badges(
        items: Sequence[Mapping[str, Any]], kind: str, limit: int = 8
    ) -> str:
        if not items:
            empty_label = (
                "신규 진입 종목이 없습니다." if kind == "entered" else "이탈 종목이 없습니다."
            )
            return f'<span class="diff-empty">{empty_label}</span>'
        badge_cls = "diff-badge-entered" if kind == "entered" else "diff-badge-exited"
        prefix = "진입" if kind == "entered" else "이탈"

        def _make_chip(item: Mapping[str, Any]) -> str:
            name = _esc(item.get("name") or item.get("code") or "-")
            code = _esc(item.get("code") or "")
            code_part = f" ({code})" if code else ""
            if kind == "entered":
                per_txt = _fmt_optional_float(item.get("per"), "x")
                roe_txt = _fmt_optional_float(item.get("roe"), "%")
                detail = f"PER {per_txt} · ROE {roe_txt}"
            else:
                prev_per_txt = _fmt_optional_float(item.get("prev_per"), "x")
                curr_per_txt = _fmt_optional_float(item.get("per"), "x")
                detail = f"PER {prev_per_txt} → {curr_per_txt}"
            return (
                f'<span class="diff-stock-badge {badge_cls}">'
                f'<span class="diff-badge-tag">{prefix}</span>'
                f'<span class="diff-badge-name">{name}{code_part}</span>'
                f'<span class="diff-badge-meta">{_esc(detail)}</span>'
                f"</span>"
            )

        visible_chips = "".join(_make_chip(item) for item in items[:limit])
        remaining = items[limit:]
        if not remaining:
            return visible_chips
        extra_chips = "".join(_make_chip(item) for item in remaining)
        return (
            f"{visible_chips}"
            f'<details class="diff-more-toggle" style="width:100%;margin-top:8px;">'
            f'<summary style="cursor:pointer;font-size:12px;color:#93c5fd;font-weight:600;user-select:none;">'
            f"+ {len(remaining):,}개 더 보기 (전체 {len(items):,}개)"
            f"</summary>"
            f'<div class="diff-badge-list" style="margin-top:8px;max-height:240px;overflow-y:auto;">'
            f"{extra_chips}"
            f"</div></details>"
        )

    def _render_foreign_rows() -> str:
        if not foreign_inflow:
            return '<tr><td colspan="4" class="empty-state">외국인 순유입 종목이 없습니다.</td></tr>'
        rows: list[str] = []
        for item in foreign_inflow:
            name = _esc(item.get("name") or "-")
            code = _esc(item.get("code") or "")
            prev_fr = _fmt_optional_float(item.get("prev_foreign_ratio"), "%")
            curr_fr = _fmt_optional_float(item.get("curr_foreign_ratio"), "%")
            diff_fr = _fmt_optional_float(item.get("foreign_diff"), "%p", signed=True)
            rows.append(
                "<tr>"
                f'<td><span class="stock-name">{name}</span>'
                f'<span class="stock-code">{code}</span></td>'
                f"<td>{_esc(prev_fr)}</td>"
                f"<td>{_esc(curr_fr)}</td>"
                f'<td class="num-rise">{_esc(diff_fr)}</td>'
                "</tr>"
            )
        return "".join(rows)

    def _render_rank_rows() -> str:
        if not rank_movers:
            return '<tr><td colspan="4" class="empty-state">순위 상승 종목이 없습니다.</td></tr>'
        rows: list[str] = []
        for item in rank_movers:
            name = _esc(item.get("name") or "-")
            code = _esc(item.get("code") or "")
            prev_rank = _to_int(item.get("prev_rank"), 0)
            curr_rank = _to_int(item.get("curr_rank"), 0)
            change = _to_int(item.get("rank_change"), 0)
            rows.append(
                "<tr>"
                f'<td><span class="stock-name">{name}</span>'
                f'<span class="stock-code">{code}</span></td>'
                f"<td>{prev_rank:,}위</td>"
                f"<td>{curr_rank:,}위</td>"
                f'<td class="diff-pos">▲ +{change:,}</td>'
                "</tr>"
            )
        return "".join(rows)

    def _render_per_drop_panel() -> str:
        if not per_drops:
            return ""
        rows: list[str] = []
        for item in per_drops:
            name = _esc(item.get("name") or "-")
            code = _esc(item.get("code") or "")
            prev_per = _fmt_optional_float(item.get("prev_per"), "x")
            curr_per = _fmt_optional_float(item.get("curr_per"), "x")
            drop = _fmt_optional_float(item.get("per_drop"), "x")
            rows.append(
                "<tr>"
                f'<td><span class="stock-name">{name}</span>'
                f'<span class="stock-code">{code}</span></td>'
                f"<td>{_esc(prev_per)}</td>"
                f"<td>{_esc(curr_per)}</td>"
                f'<td class="diff-pos">-{_esc(drop)}</td>'
                "</tr>"
            )
        return (
            '<div class="diff-subpanel" style="margin-top: 14px;">'
            '<h3 class="diff-subtitle">PER 압축(하락) TOP</h3>'
            '<div class="table-wrap">'
            '<table class="diff-table">'
            "<thead><tr><th>종목명</th><th>이전 PER</th><th>현재 PER</th><th>하락폭</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody>"
            "</table>"
            "</div>"
            "</div>"
        )

    return f"""
    <section class="panel diff-panel" id="snapshot-diff-section" aria-label="스냅샷 변동 추적">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">📈 스냅샷 변동 추적</h2>
          <p class="panel-desc">이전 스냅샷 대비 저평가 우량주(0 &lt; PER ≤ 10 · ROE ≥ 10%) 진입/이탈 및 외국인·시총 순위 변동 요약입니다.</p>
        </div>
        <div class="diff-summary-row">
          <span class="diff-chip">비교 <strong>{compared:,}</strong></span>
          <span class="diff-chip">신규 <strong>+{added:,}</strong></span>
          <span class="diff-chip">제외 <strong>-{removed:,}</strong></span>
          <span class="diff-chip chip-entered">저평가 진입 <strong>{entered_cnt:,}</strong></span>
          <span class="diff-chip chip-exited">저평가 이탈 <strong>{exited_cnt:,}</strong></span>
        </div>
      </div>

      <div class="diff-badges-grid">
        <div class="diff-subpanel">
          <h3 class="diff-subtitle">저평가 우량주 신규 진입 ({entered_cnt:,})</h3>
          <div class="diff-badge-list" id="diff-entered-list">{_render_value_badges(entered, "entered")}</div>
        </div>
        <div class="diff-subpanel">
          <h3 class="diff-subtitle">저평가 우량주 이탈 ({exited_cnt:,})</h3>
          <div class="diff-badge-list" id="diff-exited-list">{_render_value_badges(exited, "exited")}</div>
        </div>
      </div>

      <div class="diff-tables-grid">
        <div class="diff-subpanel">
          <h3 class="diff-subtitle">외국인 순유입 TOP</h3>
          <div class="table-wrap">
            <table class="diff-table" id="diff-foreign-table">
              <thead>
                <tr>
                  <th>종목명</th>
                  <th>이전(%)</th>
                  <th>현재(%)</th>
                  <th>증감</th>
                </tr>
              </thead>
              <tbody>{_render_foreign_rows()}</tbody>
            </table>
          </div>
        </div>
        <div class="diff-subpanel">
          <h3 class="diff-subtitle">시가총액 순위 상승 TOP</h3>
          <div class="table-wrap">
            <table class="diff-table" id="diff-rank-table">
              <thead>
                <tr>
                  <th>종목명</th>
                  <th>이전 순위</th>
                  <th>현재 순위</th>
                  <th>변동</th>
                </tr>
              </thead>
              <tbody>{_render_rank_rows()}</tbody>
            </table>
          </div>
        </div>
      </div>
      {_render_per_drop_panel()}
    </section>"""


def generate_screener_html(
    stocks: Sequence[Mapping[str, Any] | Any],
    output_path: str | os.PathLike[str] | None = None,
    *,
    title: str = "KRX 종목 스크리너 리포트",
    collected_at: str | None = None,
    diff_data: Mapping[str, Any] | None = None,
    live_mode: bool = False,
) -> str:
    """
    종목 리스트로부터 외부 의존성 없는 다크 테마 인터랙티브 HTML 리포트를 생성한다.

    Args:
        stocks: 종목 딕셔너리 또는 StockData 시퀀스.
        output_path: 지정 시 해당 경로에 UTF-8 HTML 파일로 저장.
        title: 리포트 제목.
        collected_at: 데이터 수집 시각 문자열 (미지정 시 현재 시각).
        diff_data: 이전 스냅샷 비교 결과(diff_snapshots 반환값, 선택).
        live_mode: True이면 헤더에 실시간 네이버 금융 갱신 컨트롤(/api/refresh)을 포함한다.

    Returns:
        생성된 전체 HTML 문자열.
    """
    enriched = enrich_relative_valuation(stocks)
    kpis = compute_summary_kpis(enriched)

    timestamp = collected_at or datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z").strip()
    escaped_title = html.escape(title, quote=True)
    escaped_timestamp = html.escape(timestamp, quote=True)

    median_per_display = f"{kpis['median_per']:.2f}x" if kpis["median_per"] is not None else "-"
    kospi_med_display = (
        f"{kpis['kospi_median_per']:.2f}x" if kpis["kospi_median_per"] is not None else "-"
    )
    kosdaq_med_display = (
        f"{kpis['kosdaq_median_per']:.2f}x" if kpis["kosdaq_median_per"] is not None else "-"
    )
    stocks_json = _safe_json_for_html(enriched)
    diff_json = _safe_json_for_html(diff_data) if diff_data is not None else "null"
    diff_section_html = _render_diff_section(diff_data)
    mode_label = "Live Refresh" if live_mode else "Standalone"

    live_css = (
        """
    /* Live Refresh Controls */
    .header-right {
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      gap: 8px;
    }
    .live-controls {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: flex-end;
      gap: 8px;
    }
    .live-btn {
      appearance: none;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 7px 13px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--card);
      color: var(--text);
      font-size: 0.82rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.14s ease;
    }
    .live-btn:hover:not(:disabled) {
      border-color: var(--accent);
      background: var(--card-hover);
    }
    .live-btn-primary {
      background: rgba(16, 185, 129, 0.16);
      border-color: rgba(16, 185, 129, 0.55);
      color: #6ee7b7;
    }
    .live-btn-primary:hover:not(:disabled) {
      background: rgba(16, 185, 129, 0.26);
      border-color: var(--emerald);
      color: #a7f3d0;
    }
    .live-btn:disabled {
      opacity: 0.55;
      cursor: wait;
    }
    .live-status {
      font-size: 0.78rem;
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
      min-height: 1.2em;
    }
    .live-status.ok { color: var(--emerald); }
    .live-status.err { color: var(--rise); }"""
        if live_mode
        else ""
    )

    if live_mode:
        header_right_html = f"""      <div class="header-right">
        <div class="meta-badge">
          <span class="meta-dot"></span>
          <span>기준 시각: {escaped_timestamp}</span>
        </div>
        <div class="live-controls" id="live-refresh-controls" role="group" aria-label="실시간 데이터 갱신">
          <button type="button" id="live-refresh-btn" class="live-btn live-btn-primary" data-live-pages="3">🔄 실시간 네이버 금융 갱신</button>
          <button type="button" id="live-refresh-quick-btn" class="live-btn" data-live-pages="3">⚡ 상위 600종목 빠른 갱신</button>
          <button type="button" id="live-refresh-full-btn" class="live-btn" data-live-pages="all">🌐 전종목 갱신</button>
        </div>
        <span id="live-refresh-status" class="live-status" aria-live="polite"></span>
      </div>"""
    else:
        header_right_html = f"""      <div class="meta-badge">
        <span class="meta-dot"></span>
        <span>기준 시각: {escaped_timestamp}</span>
      </div>"""

    live_js = (
        """
      // Live Refresh API integration
      const liveControls = document.getElementById("live-refresh-controls");
      const liveStatusEl = document.getElementById("live-refresh-status");
      if (liveControls) {
        const liveButtons = Array.from(liveControls.querySelectorAll("button[data-live-pages]"));
        let refreshInFlight = false;

        async function triggerLiveRefresh(pagesAttr) {
          if (refreshInFlight) return;
          refreshInFlight = true;
          liveButtons.forEach((btn) => { btn.disabled = true; });
          if (liveStatusEl) {
            liveStatusEl.className = "live-status";
            liveStatusEl.textContent = pagesAttr === "all"
              ? "네이버 금융 전종목 실시간 수집 중..."
              : "네이버 금융 상위 종목 빠른 수집 중...";
          }
          try {
            const payload = pagesAttr === "all" ? { pages: null } : { pages: Number(pagesAttr) };
            const resp = await fetch("/api/refresh", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            });
            const data = await resp.json().catch(() => ({}));
            if (resp.status === 409) {
              if (liveStatusEl) {
                liveStatusEl.className = "live-status err";
                liveStatusEl.textContent = data.error || "이미 실시간 갱신이 진행 중입니다.";
              }
              return;
            }
            if (!resp.ok || !data.ok) {
              throw new Error(data.error || `HTTP ${resp.status}`);
            }
            if (liveStatusEl) {
              liveStatusEl.className = "live-status ok";
              liveStatusEl.textContent = `갱신 완료 (${Number(data.count || 0).toLocaleString("ko-KR")}종목 · ${data.elapsed_sec ?? "-"}초) — 새로고침 중...`;
            }
            window.location.reload();
          } catch (err) {
            if (liveStatusEl) {
              liveStatusEl.className = "live-status err";
              liveStatusEl.textContent = `갱신 실패: ${err && err.message ? err.message : "네트워크 오류"}`;
            }
          } finally {
            refreshInFlight = false;
            liveButtons.forEach((btn) => { btn.disabled = false; });
          }
        }

        liveButtons.forEach((btn) => {
          btn.addEventListener("click", () => triggerLiveRefresh(btn.dataset.livePages));
        });
      }"""
        if live_mode
        else ""
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{escaped_title}</title>
  <style>
    :root {{
      --bg: #0b0f17;
      --bg-elevated: #111827;
      --card: #151e2e;
      --card-hover: #1b263b;
      --border: #243247;
      --text: #e2e8f0;
      --text-muted: #94a3b8;
      --accent: #38bdf8;
      --emerald: #10b981;
      --emerald-soft: rgba(16, 185, 129, 0.14);
      --rise: #f43f5e;
      --fall: #3b82f6;
      --amber: #f59e0b;
      --kospi: #38bdf8;
      --kosdaq: #a78bfa;
      --radius: 12px;
      --font-sans: -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Pretendard", "Noto Sans KR", "Segoe UI", Roboto, sans-serif;
      --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      background: var(--bg);
      color: var(--text);
      font-family: var(--font-sans);
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }}
    .container {{
      max-width: 1360px;
      margin: 0 auto;
      padding: 28px 20px 64px;
    }}
    header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-end;
      gap: 12px;
      margin-bottom: 24px;
      padding-bottom: 18px;
      border-bottom: 1px solid var(--border);
    }}
    header h1 {{
      margin: 0;
      font-size: 1.65rem;
      font-weight: 700;
      letter-spacing: -0.02em;
    }}
    .subtitle {{
      margin: 4px 0 0;
      font-size: 0.9rem;
      color: var(--text-muted);
    }}
    .meta-badge {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 6px 12px;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 999px;
      font-size: 0.82rem;
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
    }}
    .meta-dot {{
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--emerald);
      display: inline-block;
    }}

    /* KPI Grid */
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }}
    @media (max-width: 960px) {{
      .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    }}
    @media (max-width: 560px) {{
      .kpi-grid {{ grid-template-columns: 1fr; }}
    }}
    .kpi-card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 18px 20px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}
    .kpi-card.highlight {{
      border-color: rgba(16, 185, 129, 0.45);
      background: linear-gradient(180deg, rgba(16, 185, 129, 0.08), var(--card));
    }}
    .kpi-label {{
      font-size: 0.82rem;
      color: var(--text-muted);
      font-weight: 500;
    }}
    .kpi-value {{
      font-size: 1.7rem;
      font-weight: 700;
      letter-spacing: -0.02em;
      font-variant-numeric: tabular-nums;
    }}
    .kpi-sub {{
      font-size: 0.8rem;
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
    }}

    /* Panel */
    .panel {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 20px;
      margin-bottom: 22px;
    }}
    .panel-header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-bottom: 14px;
    }}
    .panel-title {{
      margin: 0;
      font-size: 1.05rem;
      font-weight: 600;
    }}
    .panel-desc {{
      font-size: 0.82rem;
      color: var(--text-muted);
      margin: 2px 0 0;
    }}

    /* Scatter Plot */
    .legend {{
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
      font-size: 0.8rem;
      color: var(--text-muted);
      align-items: center;
    }}
    .legend-item {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }}
    .legend-swatch {{
      width: 10px;
      height: 10px;
      border-radius: 50%;
      display: inline-block;
    }}
    .legend-swatch.quad {{
      border-radius: 3px;
      background: rgba(16, 185, 129, 0.35);
      border: 1px solid var(--emerald);
    }}
    .chart-wrap {{
      position: relative;
      width: 100%;
      height: 410px;
      background: var(--bg-elevated);
      border: 1px solid var(--border);
      border-radius: 10px;
      overflow: hidden;
    }}
    #scatter-canvas {{
      width: 100%;
      height: 100%;
      display: block;
      cursor: crosshair;
    }}
    .tooltip {{
      position: absolute;
      pointer-events: none;
      z-index: 20;
      min-width: 210px;
      background: rgba(11, 15, 23, 0.96);
      border: 1px solid var(--accent);
      border-radius: 10px;
      padding: 10px 12px;
      font-size: 0.8rem;
      color: var(--text);
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
      opacity: 0;
      transform: translateY(4px);
      transition: opacity 0.1s ease;
    }}
    .tooltip.visible {{
      opacity: 1;
      transform: translateY(0);
    }}
    .tooltip-title {{
      font-weight: 700;
      font-size: 0.88rem;
      margin-bottom: 6px;
      display: flex;
      justify-content: space-between;
      gap: 8px;
    }}
    .tooltip-row {{
      display: flex;
      justify-content: space-between;
      gap: 12px;
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
    }}
    .tooltip-row strong {{
      color: var(--text);
      font-weight: 600;
    }}
    .chart-footnote {{
      margin-top: 8px;
      font-size: 0.78rem;
      color: var(--text-muted);
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px;
    }}

    /* Controls */
    .controls {{
      display: flex;
      flex-direction: column;
      gap: 12px;
      margin-bottom: 14px;
    }}
    .controls-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      align-items: center;
      justify-content: space-between;
    }}
    .search-group {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      flex: 1 1 320px;
    }}
    .search-input {{
      flex: 1 1 240px;
      max-width: 380px;
      background: var(--bg-elevated);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 9px 12px;
      color: var(--text);
      font-size: 0.9rem;
      outline: none;
    }}
    .search-input:focus {{
      border-color: var(--accent);
    }}
    .select-input {{
      background: var(--bg-elevated);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 9px 10px;
      color: var(--text);
      font-size: 0.85rem;
      outline: none;
    }}
    .pills {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }}
    .pill {{
      appearance: none;
      background: var(--bg-elevated);
      color: var(--text-muted);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 6px 13px;
      font-size: 0.82rem;
      font-weight: 500;
      cursor: pointer;
      transition: all 0.14s ease;
    }}
    .pill:hover {{
      border-color: var(--accent);
      color: var(--text);
    }}
    .pill.active {{
      background: rgba(56, 189, 248, 0.16);
      border-color: var(--accent);
      color: var(--accent);
      font-weight: 600;
    }}
    .pill .pill-count {{
      margin-left: 5px;
      font-size: 0.75rem;
      opacity: 0.8;
      font-variant-numeric: tabular-nums;
    }}

    /* Table */
    .table-wrap {{
      width: 100%;
      overflow-x: auto;
      border: 1px solid var(--border);
      border-radius: 10px;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.86rem;
      font-variant-numeric: tabular-nums;
    }}
    thead th {{
      background: var(--bg-elevated);
      color: var(--text-muted);
      font-weight: 600;
      text-align: right;
      padding: 11px 12px;
      border-bottom: 1px solid var(--border);
      white-space: nowrap;
      cursor: pointer;
      user-select: none;
    }}
    #screener-table thead th:first-child {{
      text-align: center;
      width: 44px;
      cursor: default;
    }}
    #screener-table thead th:nth-child(2),
    #screener-table thead th:nth-child(3) {{
      text-align: left;
    }}
    thead th:hover {{
      color: var(--text);
    }}
    thead th.sorted {{
      color: var(--accent);
    }}
    tbody tr {{
      border-bottom: 1px solid rgba(36, 50, 71, 0.65);
    }}
    #screener-table tbody tr {{
      cursor: pointer;
    }}
    tbody tr:hover {{
      background: var(--card-hover);
    }}
    tbody td {{
      padding: 10px 12px;
      text-align: right;
      white-space: nowrap;
    }}
    #screener-table tbody td:first-child {{
      text-align: center;
      padding: 8px 6px;
    }}
    #screener-table tbody td:nth-child(2),
    #screener-table tbody td:nth-child(3) {{
      text-align: left;
    }}
    .star-btn {{
      appearance: none;
      background: transparent;
      border: 1px solid transparent;
      border-radius: 6px;
      color: var(--text-muted);
      font-size: 1.05rem;
      line-height: 1;
      padding: 4px 6px;
      cursor: pointer;
      transition: transform 0.12s ease, color 0.12s ease, background 0.12s ease;
    }}
    .star-btn:hover {{
      color: var(--amber);
      background: rgba(245, 158, 11, 0.12);
      transform: scale(1.1);
    }}
    .star-btn.active {{
      color: var(--amber);
    }}
    .pill-watchlist {{
      border-color: rgba(245, 158, 11, 0.35);
      color: #fcd34d;
    }}
    .pill-watchlist:hover {{
      border-color: var(--amber);
      color: #fde68a;
    }}
    .pill-watchlist.active {{
      background: rgba(245, 158, 11, 0.18);
      border-color: var(--amber);
      color: #fde68a;
      font-weight: 600;
    }}
    .num-discount {{ color: var(--emerald); font-weight: 600; }}
    .num-premium {{ color: var(--rise); }}
    .stock-name {{
      font-weight: 600;
      color: var(--text);
    }}
    .stock-code {{
      display: block;
      font-family: var(--font-mono);
      font-size: 0.75rem;
      color: var(--text-muted);
    }}
    .badge {{
      display: inline-block;
      padding: 2px 7px;
      border-radius: 6px;
      font-size: 0.72rem;
      font-weight: 600;
    }}
    .badge-kospi {{
      background: rgba(56, 189, 248, 0.14);
      color: var(--kospi);
    }}
    .badge-kosdaq {{
      background: rgba(167, 139, 250, 0.15);
      color: var(--kosdaq);
    }}
    .badge-value {{
      background: var(--emerald-soft);
      color: var(--emerald);
      margin-left: 6px;
    }}
    .num-rise {{ color: var(--rise); }}
    .num-fall {{ color: var(--fall); }}
    .num-muted {{ color: var(--text-muted); }}
    .empty-state {{
      text-align: center;
      padding: 36px 16px;
      color: var(--text-muted);
    }}

    /* Pagination */
    .pagination {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-top: 14px;
      font-size: 0.82rem;
      color: var(--text-muted);
    }}
    .page-btns {{
      display: flex;
      align-items: center;
      gap: 6px;
    }}
    .page-btn {{
      background: var(--bg-elevated);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 5px 10px;
      font-size: 0.8rem;
      cursor: pointer;
    }}
    .page-btn:disabled {{
      opacity: 0.4;
      cursor: not-allowed;
    }}

    /* Snapshot Diff Section */
    .diff-summary-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }}
    .diff-chip {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 10px;
      border-radius: 999px;
      background: var(--bg-elevated);
      border: 1px solid var(--border);
      font-size: 0.78rem;
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
    }}
    .diff-chip strong {{
      color: var(--text);
    }}
    .diff-chip.chip-entered {{
      border-color: rgba(16, 185, 129, 0.45);
      background: rgba(16, 185, 129, 0.1);
      color: #6ee7b7;
    }}
    .diff-chip.chip-entered strong {{
      color: var(--emerald);
    }}
    .diff-chip.chip-exited {{
      border-color: rgba(244, 63, 94, 0.45);
      background: rgba(244, 63, 94, 0.1);
      color: #fda4af;
    }}
    .diff-chip.chip-exited strong {{
      color: var(--rise);
    }}
    .diff-badges-grid,
    .diff-tables-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 14px;
    }}
    .diff-badges-grid {{
      margin-bottom: 14px;
    }}
    @media (max-width: 860px) {{
      .diff-badges-grid,
      .diff-tables-grid {{
        grid-template-columns: 1fr;
      }}
    }}
    .diff-subpanel {{
      background: var(--bg-elevated);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px;
    }}
    .diff-subtitle {{
      margin: 0 0 10px;
      font-size: 0.88rem;
      font-weight: 600;
      color: var(--text);
    }}
    .diff-badge-list {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }}
    .diff-stock-badge {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 10px;
      border-radius: 8px;
      font-size: 0.78rem;
      border: 1px solid transparent;
    }}
    .diff-badge-entered {{
      background: rgba(16, 185, 129, 0.12);
      border-color: rgba(16, 185, 129, 0.35);
      color: var(--text);
    }}
    .diff-badge-exited {{
      background: rgba(244, 63, 94, 0.12);
      border-color: rgba(244, 63, 94, 0.35);
      color: var(--text);
    }}
    .diff-badge-tag {{
      font-weight: 700;
      font-size: 0.7rem;
      padding: 1px 6px;
      border-radius: 999px;
    }}
    .diff-badge-entered .diff-badge-tag {{
      background: rgba(16, 185, 129, 0.25);
      color: #6ee7b7;
    }}
    .diff-badge-exited .diff-badge-tag {{
      background: rgba(244, 63, 94, 0.25);
      color: #fda4af;
    }}
    .diff-badge-name {{
      font-weight: 600;
    }}
    .diff-badge-meta {{
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
    }}
    .diff-empty {{
      font-size: 0.82rem;
      color: var(--text-muted);
    }}
    .diff-table thead th {{
      cursor: default;
    }}
    .diff-table thead th:first-child,
    .diff-table tbody td:first-child {{
      text-align: left;
    }}
    .diff-table thead th:nth-child(2),
    .diff-table tbody td:nth-child(2) {{
      text-align: right;
    }}
    .diff-pos {{
      color: var(--emerald);
      font-weight: 600;
    }}

    /* Stock Detail Drawer */
    .drawer-backdrop {{
      position: fixed;
      inset: 0;
      background: rgba(2, 6, 23, 0.68);
      z-index: 90;
      opacity: 0;
      transition: opacity 0.2s ease;
    }}
    .drawer-backdrop.open {{
      opacity: 1;
    }}
    .drawer {{
      position: fixed;
      top: 0;
      right: 0;
      height: 100vh;
      width: min(460px, 94vw);
      background: var(--bg-elevated);
      border-left: 1px solid var(--border);
      box-shadow: -14px 0 36px rgba(0, 0, 0, 0.55);
      z-index: 100;
      display: flex;
      flex-direction: column;
      transform: translateX(100%);
      transition: transform 0.22s ease;
      visibility: hidden;
    }}
    .drawer.open {{
      transform: translateX(0);
      visibility: visible;
    }}
    .drawer-header {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 12px;
      padding: 20px 20px 16px;
      border-bottom: 1px solid var(--border);
      background: var(--card);
    }}
    .drawer-title-group {{
      display: flex;
      flex-direction: column;
      gap: 6px;
      min-width: 0;
    }}
    .drawer-title {{
      margin: 0;
      font-size: 1.2rem;
      font-weight: 700;
      word-break: break-word;
    }}
    .drawer-meta {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      font-size: 0.8rem;
      color: var(--text-muted);
      font-family: var(--font-mono);
    }}
    .drawer-actions {{
      display: flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }}
    .drawer-close {{
      appearance: none;
      background: var(--bg-elevated);
      border: 1px solid var(--border);
      color: var(--text-muted);
      border-radius: 8px;
      width: 34px;
      height: 34px;
      font-size: 1.1rem;
      line-height: 1;
      cursor: pointer;
    }}
    .drawer-close:hover {{
      color: var(--text);
      border-color: var(--accent);
    }}
    .drawer-body {{
      flex: 1;
      overflow-y: auto;
      padding: 18px 20px 28px;
      display: flex;
      flex-direction: column;
      gap: 18px;
    }}
    .drawer-section-title {{
      margin: 0 0 10px;
      font-size: 0.86rem;
      font-weight: 600;
      color: var(--text-muted);
      letter-spacing: 0.01em;
    }}
    .drawer-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
    }}
    .drawer-metric {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}
    .drawer-metric-label {{
      font-size: 0.74rem;
      color: var(--text-muted);
    }}
    .drawer-metric-value {{
      font-size: 0.98rem;
      font-weight: 600;
      font-variant-numeric: tabular-nums;
    }}
    .discount-card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .discount-header {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 8px;
      font-size: 0.84rem;
    }}
    .discount-bar-track {{
      position: relative;
      height: 12px;
      border-radius: 999px;
      background: var(--bg);
      border: 1px solid var(--border);
      overflow: hidden;
    }}
    .discount-bar-zero {{
      position: absolute;
      left: 50%;
      top: 0;
      bottom: 0;
      width: 2px;
      background: rgba(148, 163, 184, 0.55);
      transform: translateX(-1px);
      z-index: 2;
    }}
    .discount-bar-fill {{
      position: absolute;
      top: 0;
      bottom: 0;
      border-radius: 999px;
    }}
    .discount-bar-fill.discount {{
      background: linear-gradient(90deg, rgba(16, 185, 129, 0.55), var(--emerald));
    }}
    .discount-bar-fill.premium {{
      background: linear-gradient(90deg, var(--rise), rgba(244, 63, 94, 0.55));
    }}
    .discount-scale {{
      display: flex;
      justify-content: space-between;
      font-size: 0.72rem;
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
    }}
    .drawer-diff-list {{
      display: flex;
      flex-direction: column;
      gap: 8px;
    }}
    .drawer-diff-item {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 12px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      font-size: 0.82rem;
    }}
    .drawer-diff-label {{
      color: var(--text-muted);
    }}
    .drawer-diff-val {{
      font-weight: 600;
      font-variant-numeric: tabular-nums;
    }}{live_css}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>{escaped_title}</h1>
        <p class="subtitle">KOSPI · KOSDAQ 투자지표 인터랙티브 스크리닝 대시보드 ({mode_label})</p>
      </div>
{header_right_html}
    </header>

    <section class="kpi-grid" aria-label="요약 KPI">
      <article class="kpi-card" data-kpi="total">
        <span class="kpi-label">전체 종목 수</span>
        <span class="kpi-value" id="kpi-total">{kpis["total_count"]:,}</span>
        <span class="kpi-sub">스크리닝 대상 전체 상장 종목</span>
      </article>
      <article class="kpi-card" data-kpi="markets">
        <span class="kpi-label">KOSPI / KOSDAQ</span>
        <span class="kpi-value" id="kpi-markets">{kpis["kospi_count"]:,} / {kpis["kosdaq_count"]:,}</span>
        <span class="kpi-sub">KOSPI {kpis["kospi_count"]:,} · KOSDAQ {kpis["kosdaq_count"]:,}</span>
      </article>
      <article class="kpi-card" data-kpi="median-per">
        <span class="kpi-label">유효 PER 중앙값</span>
        <span class="kpi-value" id="kpi-median-per">{median_per_display}</span>
        <span class="kpi-sub">KOSPI {kospi_med_display} · KOSDAQ {kosdaq_med_display} (양수 PER {kpis["valid_per_count"]:,}종목)</span>
      </article>
      <article class="kpi-card highlight" data-kpi="low-per">
        <span class="kpi-label">저PER 후보 수</span>
        <span class="kpi-value" id="kpi-low-per">{kpis["low_per_count"]:,}</span>
        <span class="kpi-sub">0 &lt; PER ≤ 10 (가치주 4사분면 {kpis["value_quadrant_count"]:,}종목)</span>
      </article>
    </section>
{diff_section_html}
    <section class="panel" aria-label="PER ROE 4사분면 산점도">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">PER × ROE 4사분면 산점도</h2>
          <p class="panel-desc">좌상단 녹색 영역(0 &lt; PER ≤ 10 &amp; ROE ≥ 15%)이 저평가·고수익 가치주 후보 구간입니다. 점에 마우스를 올리면 상세 지표를 확인할 수 있습니다.</p>
        </div>
        <div class="legend">
          <span class="legend-item"><span class="legend-swatch quad"></span>가치주 영역 (저PER·고ROE)</span>
          <span class="legend-item"><span class="legend-swatch" style="background: var(--emerald);"></span>가치주 후보</span>
          <span class="legend-item"><span class="legend-swatch" style="background: var(--kospi);"></span>KOSPI</span>
          <span class="legend-item"><span class="legend-swatch" style="background: var(--kosdaq);"></span>KOSDAQ</span>
        </div>
      </div>
      <div class="chart-wrap">
        <canvas id="scatter-canvas" aria-label="PER ROE 산점도"></canvas>
        <div id="scatter-tooltip" class="tooltip" role="status" aria-live="polite"></div>
      </div>
      <div class="chart-footnote">
        <span id="chart-stats">표시 범위: PER 0~40 / ROE -20%~45%</span>
        <span>팁: 산점도의 종목을 클릭하면 아래 테이블에서 해당 종목을 바로 조회합니다.</span>
      </div>
    </section>

    <section class="panel" aria-label="종목 스크리너 테이블">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">종목 스크리너 테이블</h2>
          <p class="panel-desc" id="result-summary">총 {kpis["total_count"]:,}종목</p>
        </div>
      </div>

      <div class="controls">
        <div class="controls-row">
          <div class="search-group">
            <input
              id="search-input"
              class="search-input"
              type="search"
              placeholder="종목명 또는 종목코드 검색 (예: 삼성전자, 005930)"
              aria-label="종목 검색"
            />
            <select id="market-filter" class="select-input" aria-label="시장 필터">
              <option value="ALL">전체 시장</option>
              <option value="KOSPI">KOSPI</option>
              <option value="KOSDAQ">KOSDAQ</option>
            </select>
            <select id="page-size" class="select-input" aria-label="페이지 크기">
              <option value="50" selected>50행씩</option>
              <option value="100">100행씩</option>
              <option value="200">200행씩</option>
              <option value="0">전체 표시</option>
            </select>
          </div>
        </div>
        <div class="pills" role="group" aria-label="프리셋 필터">
          <button type="button" class="pill active" data-preset="all">전체<span class="pill-count" data-count="all"></span></button>
          <button type="button" class="pill" data-preset="low_per">저PER (0&lt;PER≤10)<span class="pill-count" data-count="low_per"></span></button>
          <button type="button" class="pill" data-preset="high_roe">고ROE (≥15%)<span class="pill-count" data-count="high_roe"></span></button>
          <button type="button" class="pill" data-preset="no_deficit">적자 제외<span class="pill-count" data-count="no_deficit"></span></button>
          <button type="button" class="pill" data-preset="foreign_20">외국인 20%+<span class="pill-count" data-count="foreign_20"></span></button>
          <button type="button" id="watchlist-toggle" class="pill pill-watchlist" aria-pressed="false">⭐ 관심종목만 보기<span class="pill-count" id="watchlist-count">0</span></button>
        </div>
      </div>

      <div class="table-wrap">
        <table id="screener-table">
          <thead>
            <tr>
              <th aria-label="관심종목">⭐</th>
              <th data-sort="name">종목명</th>
              <th data-sort="market">시장</th>
              <th data-sort="price">현재가</th>
              <th data-sort="change_pct">등락률</th>
              <th data-sort="market_cap" class="sorted">시가총액(억) ▼</th>
              <th data-sort="per">PER</th>
              <th data-sort="per_discount_pct">시장대비 PER</th>
              <th data-sort="roe">ROE(%)</th>
              <th data-sort="foreign_ratio">외국인(%)</th>
              <th data-sort="volume">거래량</th>
            </tr>
          </thead>
          <tbody id="stock-tbody"></tbody>
        </table>
      </div>

      <div class="pagination">
        <span id="page-info"></span>
        <div class="page-btns">
          <button type="button" class="page-btn" id="prev-page">이전</button>
          <button type="button" class="page-btn" id="next-page">다음</button>
        </div>
      </div>
    </section>
  </div>

  <div id="drawer-backdrop" class="drawer-backdrop" hidden></div>
  <aside
    id="stock-drawer"
    class="drawer"
    role="dialog"
    aria-modal="true"
    aria-labelledby="drawer-title"
    aria-hidden="true"
  >
    <div class="drawer-header">
      <div class="drawer-title-group">
        <h2 id="drawer-title" class="drawer-title">종목 상세</h2>
        <div id="drawer-meta" class="drawer-meta"></div>
      </div>
      <div class="drawer-actions">
        <button
          type="button"
          id="drawer-star-btn"
          class="star-btn"
          aria-pressed="false"
          aria-label="관심종목 토글"
          title="관심종목 추가/해제"
        >☆</button>
        <button
          type="button"
          id="drawer-close"
          class="drawer-close"
          aria-label="상세 드로어 닫기"
        >×</button>
      </div>
    </div>
    <div id="drawer-body" class="drawer-body"></div>
  </aside>

  <script id="screener-data" type="application/json">{stocks_json}</script>
  <script id="screener-diff-data" type="application/json">{diff_json}</script>
  <script>
    (function () {{
      "use strict";

      const rawNode = document.getElementById("screener-data");
      const ALL_STOCKS = JSON.parse(rawNode ? rawNode.textContent : "[]");
      const diffNode = document.getElementById("screener-diff-data");
      const DIFF_DATA = JSON.parse(diffNode ? diffNode.textContent : "null");

      const WATCHLIST_STORAGE_KEY = "krx_screener_watchlist_v1";

      function stockKey(s) {{
        return String(s.code || s.name || "");
      }}

      function loadWatchlist() {{
        try {{
          const saved = window.localStorage.getItem(WATCHLIST_STORAGE_KEY);
          if (!saved) return new Set();
          const parsed = JSON.parse(saved);
          if (Array.isArray(parsed)) {{
            return new Set(parsed.map((v) => String(v)));
          }}
        }} catch (_err) {{
          // localStorage unavailable (private mode / sandbox)
        }}
        return new Set();
      }}

      function saveWatchlist(set) {{
        try {{
          window.localStorage.setItem(
            WATCHLIST_STORAGE_KEY,
            JSON.stringify(Array.from(set))
          );
        }} catch (_err) {{
          // ignore storage quota or privacy errors
        }}
      }}

      const watchlist = loadWatchlist();

      const PRESETS = {{
        all: () => true,
        low_per: (s) => s.per !== null && s.per > 0 && s.per <= 10,
        high_roe: (s) => s.roe !== null && s.roe >= 15,
        no_deficit: (s) => s.per !== null && s.per > 0 && s.roe !== null && s.roe > 0,
        foreign_20: (s) => s.foreign_ratio !== null && s.foreign_ratio >= 20,
      }};

      const state = {{
        query: "",
        market: "ALL",
        preset: "all",
        watchlistOnly: false,
        sortKey: "market_cap",
        sortDir: "desc",
        page: 1,
        pageSize: 50,
      }};

      const COLUMN_LABELS = {{
        name: "종목명",
        market: "시장",
        price: "현재가",
        change_pct: "등락률",
        market_cap: "시가총액(억)",
        per: "PER",
        per_discount_pct: "시장대비 PER",
        roe: "ROE(%)",
        foreign_ratio: "외국인(%)",
        volume: "거래량",
      }};

      const searchInput = document.getElementById("search-input");
      const marketFilter = document.getElementById("market-filter");
      const pageSizeSelect = document.getElementById("page-size");
      const watchlistToggleBtn = document.getElementById("watchlist-toggle");
      const watchlistCountEl = document.getElementById("watchlist-count");
      const tbody = document.getElementById("stock-tbody");
      const resultSummary = document.getElementById("result-summary");
      const pageInfo = document.getElementById("page-info");
      const prevBtn = document.getElementById("prev-page");
      const nextBtn = document.getElementById("next-page");
      const canvas = document.getElementById("scatter-canvas");
      const tooltip = document.getElementById("scatter-tooltip");
      const chartStats = document.getElementById("chart-stats");
      const drawerEl = document.getElementById("stock-drawer");
      const drawerBackdrop = document.getElementById("drawer-backdrop");
      const drawerTitle = document.getElementById("drawer-title");
      const drawerMeta = document.getElementById("drawer-meta");
      const drawerBody = document.getElementById("drawer-body");
      const drawerCloseBtn = document.getElementById("drawer-close");
      const drawerStarBtn = document.getElementById("drawer-star-btn");

      let filteredStocks = [];
      let plottedPoints = [];
      let activeDrawerStock = null;

      function fmtInt(v) {{
        if (v === null || v === undefined) return "-";
        return Number(v).toLocaleString("ko-KR");
      }}

      function fmtFloat(v, digits = 2) {{
        if (v === null || v === undefined || Number.isNaN(v)) return "-";
        return Number(v).toFixed(digits);
      }}

      function fmtCap(cap) {{
        if (cap === null || cap === undefined) return "-";
        if (cap >= 10000) return (cap / 10000).toFixed(1) + "조";
        return fmtInt(cap) + "억";
      }}

      function fmtDiscount(v) {{
        if (v === null || v === undefined || Number.isNaN(v)) return "-";
        const num = Number(v);
        const sign = num > 0 ? "+" : "";
        return `${{sign}}${{num.toFixed(1)}}%`;
      }}

      function isValueQuadrant(s) {{
        return s.per !== null && s.per > 0 && s.per <= 10 && s.roe !== null && s.roe >= 15;
      }}

      function updateWatchlistCount() {{
        if (!watchlistCountEl) return;
        const marketScoped = ALL_STOCKS.filter(
          (s) => state.market === "ALL" || s.market === state.market
        );
        const count = marketScoped.filter((s) => watchlist.has(stockKey(s))).length;
        watchlistCountEl.textContent = count.toLocaleString("ko-KR");
      }}

      function syncDrawerStar(stock) {{
        if (!drawerStarBtn || !stock) return;
        const watched = watchlist.has(stockKey(stock));
        drawerStarBtn.textContent = watched ? "★" : "☆";
        drawerStarBtn.classList.toggle("active", watched);
        drawerStarBtn.setAttribute("aria-pressed", watched ? "true" : "false");
      }}

      function toggleWatchlist(stock) {{
        const key = stockKey(stock);
        if (!key) return;
        if (watchlist.has(key)) {{
          watchlist.delete(key);
        }} else {{
          watchlist.add(key);
        }}
        saveWatchlist(watchlist);
        updateWatchlistCount();
        if (activeDrawerStock && stockKey(activeDrawerStock) === key) {{
          syncDrawerStar(activeDrawerStock);
        }}
        applyFiltersAndSort();
      }}

      function updatePresetCounts() {{
        const marketScoped = ALL_STOCKS.filter(
          (s) => state.market === "ALL" || s.market === state.market
        );
        Object.keys(PRESETS).forEach((key) => {{
          const el = document.querySelector(`[data-count="${{key}}"]`);
          if (el) {{
            const count = marketScoped.filter(PRESETS[key]).length;
            el.textContent = count.toLocaleString("ko-KR");
          }}
        }});
        updateWatchlistCount();
      }}

      function applyFiltersAndSort() {{
        const q = state.query.trim().toLowerCase();
        const presetFn = PRESETS[state.preset] || PRESETS.all;

        filteredStocks = ALL_STOCKS.filter((s) => {{
          if (state.market !== "ALL" && s.market !== state.market) return false;
          if (state.watchlistOnly && !watchlist.has(stockKey(s))) return false;
          if (!presetFn(s)) return false;
          if (q) {{
            const nameMatch = (s.name || "").toLowerCase().includes(q);
            const codeMatch = (s.code || "").toLowerCase().includes(q);
            if (!nameMatch && !codeMatch) return false;
          }}
          return true;
        }});

        const key = state.sortKey;
        const dir = state.sortDir === "asc" ? 1 : -1;

        filteredStocks.sort((a, b) => {{
          const va = a[key];
          const vb = b[key];
          const aNull = va === null || va === undefined || va === "";
          const bNull = vb === null || vb === undefined || vb === "";
          if (aNull && bNull) return 0;
          if (aNull) return 1;
          if (bNull) return -1;
          if (typeof va === "string" || typeof vb === "string") {{
            return String(va).localeCompare(String(vb), "ko") * dir;
          }}
          return (Number(va) - Number(vb)) * dir;
        }});

        const totalPages = state.pageSize > 0
          ? Math.max(1, Math.ceil(filteredStocks.length / state.pageSize))
          : 1;
        if (state.page > totalPages) state.page = totalPages;

        renderTable();
        drawScatter();
      }}

      function createCell(text, className) {{
        const td = document.createElement("td");
        if (className) td.className = className;
        td.textContent = text;
        return td;
      }}

      function findStockDiffEvents(stock) {{
        if (!DIFF_DATA) return null;
        const code = String(stock.code || "");
        const name = String(stock.name || "");
        const matches = (item) => {{
          if (!item) return false;
          if (code && item.code) return String(item.code) === code;
          return name && item.name && String(item.name) === name;
        }};
        const events = [];
        const entered = (DIFF_DATA.entered_undervalued || []).find(matches);
        if (entered) {{
          events.push({{
            label: "저평가 우량주 상태",
            value: entered.is_new ? "신규 상장·진입" : "신규 진입",
            cls: "num-discount",
          }});
        }}
        const exited = (DIFF_DATA.exited_undervalued || []).find(matches);
        if (exited) {{
          events.push({{
            label: "저평가 우량주 상태",
            value: "기준 이탈",
            cls: "num-rise",
          }});
        }}
        const foreign = (DIFF_DATA.top_foreign_inflow || []).find(matches);
        if (foreign) {{
          events.push({{
            label: "외국인 순유입",
            value: `${{fmtFloat(foreign.prev_foreign_ratio, 2)}}% → ${{fmtFloat(foreign.curr_foreign_ratio, 2)}}% (+${{fmtFloat(foreign.foreign_diff, 2)}}%p)`,
            cls: "num-rise",
          }});
        }}
        const perDrop = (DIFF_DATA.top_per_drop || []).find(matches);
        if (perDrop) {{
          events.push({{
            label: "PER 압축(하락)",
            value: `${{fmtFloat(perDrop.prev_per, 2)}}x → ${{fmtFloat(perDrop.curr_per, 2)}}x (-${{fmtFloat(perDrop.per_drop, 2)}}x)`,
            cls: "num-discount",
          }});
        }}
        const rankMove = (DIFF_DATA.rank_movers || []).find(matches);
        if (rankMove) {{
          events.push({{
            label: "시가총액 순위 변동",
            value: `${{fmtInt(rankMove.prev_rank)}}위 → ${{fmtInt(rankMove.curr_rank)}}위 (▲ +${{fmtInt(rankMove.rank_change)}})`,
            cls: "num-discount",
          }});
        }}
        return events;
      }}

      function openDrawer(stock) {{
        if (!drawerEl || !drawerBody) return;
        activeDrawerStock = stock;
        drawerTitle.textContent = stock.name || stock.code || "-";
        drawerMeta.textContent = "";

        const mktBadge = document.createElement("span");
        mktBadge.className = "badge " + (stock.market === "KOSPI" ? "badge-kospi" : "badge-kosdaq");
        mktBadge.textContent = stock.market || "-";
        drawerMeta.appendChild(mktBadge);

        const codeEl = document.createElement("span");
        codeEl.textContent = stock.code || "-";
        drawerMeta.appendChild(codeEl);

        if (isValueQuadrant(stock)) {{
          const valBadge = document.createElement("span");
          valBadge.className = "badge badge-value";
          valBadge.textContent = "가치주";
          drawerMeta.appendChild(valBadge);
        }}

        syncDrawerStar(stock);
        drawerBody.textContent = "";

        // 1. Key Metrics Grid
        const metricsSec = document.createElement("section");
        const metricsTitle = document.createElement("h3");
        metricsTitle.className = "drawer-section-title";
        metricsTitle.textContent = "핵심 투자지표";
        metricsSec.appendChild(metricsTitle);

        const grid = document.createElement("div");
        grid.className = "drawer-grid";

        const pct = stock.change_pct || 0;
        const pctSign = pct > 0 ? "+" : "";
        const pctCls = pct > 0 ? "num-rise" : pct < 0 ? "num-fall" : "num-muted";
        const changeSign = stock.change > 0 ? "+" : "";

        const metricRows = [
          ["현재가", `${{fmtInt(stock.price)}}원`, ""],
          ["전일대비 / 등락률", `${{changeSign}}${{fmtInt(stock.change)}} (${{pctSign}}${{fmtFloat(pct, 2)}}%)`, pctCls],
          ["시가총액", `${{fmtCap(stock.market_cap)}} (${{fmtInt(stock.market_cap)}}억)`, ""],
          ["PER", stock.per === null ? "-" : `${{fmtFloat(stock.per, 2)}}x`, stock.per === null ? "num-muted" : ""],
          ["ROE", stock.roe === null ? "-" : `${{fmtFloat(stock.roe, 2)}}%`, stock.roe === null ? "num-muted" : ""],
          ["외국인 보유비율", stock.foreign_ratio === null ? "-" : `${{fmtFloat(stock.foreign_ratio, 2)}}%`, stock.foreign_ratio === null ? "num-muted" : ""],
          ["거래량", `${{fmtInt(stock.volume)}}주`, ""],
          ["상장주식수", stock.shares ? `${{fmtInt(stock.shares)}}천주` : "-", ""],
        ];

        for (const [label, val, cls] of metricRows) {{
          const card = document.createElement("div");
          card.className = "drawer-metric";
          const lEl = document.createElement("span");
          lEl.className = "drawer-metric-label";
          lEl.textContent = label;
          const vEl = document.createElement("span");
          vEl.className = "drawer-metric-value" + (cls ? " " + cls : "");
          vEl.textContent = val;
          card.appendChild(lEl);
          card.appendChild(vEl);
          grid.appendChild(card);
        }}
        metricsSec.appendChild(grid);
        drawerBody.appendChild(metricsSec);

        // 2. Market-Relative PER Discount Bar
        const relSec = document.createElement("section");
        const relTitle = document.createElement("h3");
        relTitle.className = "drawer-section-title";
        relTitle.textContent = "시장 대비 상대 밸류에이션 (PER 할인율)";
        relSec.appendChild(relTitle);

        const discountCard = document.createElement("div");
        discountCard.className = "discount-card";
        discountCard.id = "drawer-discount-card";

        const disc = stock.per_discount_pct;
        const medPer = stock.market_median_per;
        if (disc !== null && disc !== undefined && medPer !== null && medPer !== undefined) {{
          const header = document.createElement("div");
          header.className = "discount-header";
          const leftTxt = document.createElement("span");
          leftTxt.textContent = `${{stock.market || "시장"}} 중앙값 PER ${{fmtFloat(medPer, 2)}}x 대비`;
          const rightTxt = document.createElement("strong");
          rightTxt.className = disc > 0 ? "num-discount" : disc < 0 ? "num-premium" : "num-muted";
          const verdict = disc > 0 ? "할인 (저평가)" : disc < 0 ? "프리미엄" : "중앙값 동일";
          rightTxt.textContent = `${{fmtDiscount(disc)}} · ${{verdict}}`;
          header.appendChild(leftTxt);
          header.appendChild(rightTxt);
          discountCard.appendChild(header);

          const track = document.createElement("div");
          track.className = "discount-bar-track";
          const zero = document.createElement("div");
          zero.className = "discount-bar-zero";
          track.appendChild(zero);

          const clamped = Math.max(-100, Math.min(100, Number(disc)));
          const widthPct = Math.abs(clamped) / 2;
          const fill = document.createElement("div");
          fill.className = "discount-bar-fill " + (clamped >= 0 ? "discount" : "premium");
          if (clamped >= 0) {{
            fill.style.left = "50%";
            fill.style.width = `${{widthPct}}%`;
          }} else {{
            fill.style.left = `${{50 - widthPct}}%`;
            fill.style.width = `${{widthPct}}%`;
          }}
          track.appendChild(fill);
          discountCard.appendChild(track);

          const scale = document.createElement("div");
          scale.className = "discount-scale";
          const sLeft = document.createElement("span");
          sLeft.textContent = "-100% (고평가)";
          const sMid = document.createElement("span");
          sMid.textContent = "0% (시장 중앙값)";
          const sRight = document.createElement("span");
          sRight.textContent = "+100% (저평가)";
          scale.appendChild(sLeft);
          scale.appendChild(sMid);
          scale.appendChild(sRight);
          discountCard.appendChild(scale);
        }} else {{
          const emptyMsg = document.createElement("span");
          emptyMsg.className = "diff-empty";
          emptyMsg.textContent = "유효한 양수 PER 또는 시장 중앙값 데이터가 없어 상대 할인율을 산출할 수 없습니다.";
          discountCard.appendChild(emptyMsg);
        }}
        relSec.appendChild(discountCard);
        drawerBody.appendChild(relSec);

        // 3. Snapshot Diff Info (when available)
        const diffEvents = findStockDiffEvents(stock);
        if (diffEvents !== null) {{
          const diffSec = document.createElement("section");
          const diffTitle = document.createElement("h3");
          diffTitle.className = "drawer-section-title";
          diffTitle.textContent = "스냅샷 변동 내역";
          diffSec.appendChild(diffTitle);

          const diffList = document.createElement("div");
          diffList.className = "drawer-diff-list";
          if (diffEvents.length === 0) {{
            const noDiff = document.createElement("span");
            noDiff.className = "diff-empty";
            noDiff.textContent = "이전 스냅샷 대비 주요 변동 이벤트가 없습니다.";
            diffList.appendChild(noDiff);
          }} else {{
            for (const ev of diffEvents) {{
              const row = document.createElement("div");
              row.className = "drawer-diff-item";
              const l = document.createElement("span");
              l.className = "drawer-diff-label";
              l.textContent = ev.label;
              const v = document.createElement("span");
              v.className = "drawer-diff-val " + (ev.cls || "");
              v.textContent = ev.value;
              row.appendChild(l);
              row.appendChild(v);
              diffList.appendChild(row);
            }}
          }}
          diffSec.appendChild(diffList);
          drawerBody.appendChild(diffSec);
        }}

        drawerBackdrop.hidden = false;
        drawerBackdrop.classList.add("open");
        drawerEl.classList.add("open");
        drawerEl.setAttribute("aria-hidden", "false");
      }}

      function closeDrawer() {{
        if (!drawerEl || !drawerBackdrop) return;
        activeDrawerStock = null;
        drawerEl.classList.remove("open");
        drawerEl.setAttribute("aria-hidden", "true");
        drawerBackdrop.classList.remove("open");
        drawerBackdrop.hidden = true;
      }}

      function renderTable() {{
        tbody.textContent = "";
        const total = filteredStocks.length;
        resultSummary.textContent = `검색 결과 ${{total.toLocaleString("ko-KR")}}종목 / 전체 ${{ALL_STOCKS.length.toLocaleString("ko-KR")}}종목`;

        if (total === 0) {{
          const tr = document.createElement("tr");
          const td = document.createElement("td");
          td.colSpan = 11;
          td.className = "empty-state";
          td.textContent = state.watchlistOnly
            ? "관심종목으로 등록된 일치 종목이 없습니다. ☆ 아이콘을 눌러 관심종목을 추가하세요."
            : "조건에 일치하는 종목이 없습니다.";
          tr.appendChild(td);
          tbody.appendChild(tr);
          pageInfo.textContent = "0 / 0";
          prevBtn.disabled = true;
          nextBtn.disabled = true;
          return;
        }}

        const start = state.pageSize > 0 ? (state.page - 1) * state.pageSize : 0;
        const end = state.pageSize > 0 ? Math.min(total, start + state.pageSize) : total;
        const slice = filteredStocks.slice(start, end);
        const frag = document.createDocumentFragment();

        for (const s of slice) {{
          const tr = document.createElement("tr");
          tr.addEventListener("click", () => openDrawer(s));

          const watchTd = document.createElement("td");
          const starBtn = document.createElement("button");
          const watched = watchlist.has(stockKey(s));
          starBtn.type = "button";
          starBtn.className = "star-btn" + (watched ? " active" : "");
          starBtn.textContent = watched ? "★" : "☆";
          starBtn.setAttribute("aria-pressed", watched ? "true" : "false");
          starBtn.setAttribute("aria-label", `${{s.name || s.code}} 관심종목 토글`);
          starBtn.addEventListener("click", (ev) => {{
            ev.stopPropagation();
            toggleWatchlist(s);
          }});
          watchTd.appendChild(starBtn);
          tr.appendChild(watchTd);

          const nameTd = document.createElement("td");
          const nameSpan = document.createElement("span");
          nameSpan.className = "stock-name";
          nameSpan.textContent = s.name;
          nameTd.appendChild(nameSpan);
          if (isValueQuadrant(s)) {{
            const valBadge = document.createElement("span");
            valBadge.className = "badge badge-value";
            valBadge.textContent = "가치주";
            nameTd.appendChild(valBadge);
          }}
          const codeSpan = document.createElement("span");
          codeSpan.className = "stock-code";
          codeSpan.textContent = s.code;
          nameTd.appendChild(codeSpan);
          tr.appendChild(nameTd);

          const mktTd = document.createElement("td");
          const mktBadge = document.createElement("span");
          mktBadge.className = "badge " + (s.market === "KOSPI" ? "badge-kospi" : "badge-kosdaq");
          mktBadge.textContent = s.market || "-";
          mktTd.appendChild(mktBadge);
          tr.appendChild(mktTd);

          tr.appendChild(createCell(fmtInt(s.price)));

          const pct = s.change_pct || 0;
          const pctCls = pct > 0 ? "num-rise" : pct < 0 ? "num-fall" : "num-muted";
          const pctSign = pct > 0 ? "+" : "";
          tr.appendChild(createCell(`${{pctSign}}${{fmtFloat(pct, 2)}}%`, pctCls));

          tr.appendChild(createCell(fmtInt(s.market_cap)));
          tr.appendChild(createCell(fmtFloat(s.per, 2), s.per === null ? "num-muted" : ""));

          const disc = s.per_discount_pct;
          const discCls =
            disc === null || disc === undefined
              ? "num-muted"
              : disc > 0
                ? "num-discount"
                : disc < 0
                  ? "num-premium"
                  : "num-muted";
          tr.appendChild(createCell(fmtDiscount(disc), discCls));

          tr.appendChild(createCell(fmtFloat(s.roe, 2), s.roe === null ? "num-muted" : ""));
          tr.appendChild(createCell(fmtFloat(s.foreign_ratio, 2), s.foreign_ratio === null ? "num-muted" : ""));
          tr.appendChild(createCell(fmtInt(s.volume)));

          frag.appendChild(tr);
        }}

        tbody.appendChild(frag);

        const totalPages = state.pageSize > 0 ? Math.max(1, Math.ceil(total / state.pageSize)) : 1;
        pageInfo.textContent = `${{(start + 1).toLocaleString("ko-KR")}}–${{end.toLocaleString("ko-KR")}} / ${{total.toLocaleString("ko-KR")}} (페이지 ${{state.page}}/${{totalPages}})`;
        prevBtn.disabled = state.page <= 1;
        nextBtn.disabled = state.page >= totalPages;
      }}

      function updateSortHeaders() {{
        document.querySelectorAll("thead th[data-sort]").forEach((th) => {{
          const key = th.dataset.sort;
          const base = COLUMN_LABELS[key] || key;
          if (key === state.sortKey) {{
            th.classList.add("sorted");
            th.textContent = `${{base}} ${{state.sortDir === "asc" ? "▲" : "▼"}}`;
          }} else {{
            th.classList.remove("sorted");
            th.textContent = base;
          }}
        }});
      }}

      /* Scatter Plot (PER × ROE 4-Quadrant) */
      const X_MIN = 0;
      const X_MAX = 40;
      const Y_MIN = -20;
      const Y_MAX = 45;
      const PER_SPLIT = 10;
      const ROE_SPLIT = 15;

      function drawScatter(hoveredStock = null) {{
        const rect = canvas.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;

        const dpr = window.devicePixelRatio || 1;
        canvas.width = Math.round(rect.width * dpr);
        canvas.height = Math.round(rect.height * dpr);

        const ctx = canvas.getContext("2d");
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

        const W = rect.width;
        const H = rect.height;
        const pad = {{ top: 28, right: 24, bottom: 42, left: 56 }};
        const plotW = W - pad.left - pad.right;
        const plotH = H - pad.top - pad.bottom;

        const xScale = (per) => pad.left + ((per - X_MIN) / (X_MAX - X_MIN)) * plotW;
        const yScale = (roe) => pad.top + plotH - ((roe - Y_MIN) / (Y_MAX - Y_MIN)) * plotH;

        ctx.clearRect(0, 0, W, H);

        // Highlight Value Quadrant (0 < PER <= 10, ROE >= 15%)
        const qx0 = xScale(X_MIN);
        const qx1 = xScale(PER_SPLIT);
        const qy0 = yScale(Y_MAX);
        const qy1 = yScale(ROE_SPLIT);
        ctx.fillStyle = "rgba(16, 185, 129, 0.12)";
        ctx.fillRect(qx0, qy0, qx1 - qx0, qy1 - qy0);

        // Grid lines
        ctx.strokeStyle = "rgba(148, 163, 184, 0.12)";
        ctx.lineWidth = 1;
        ctx.font = "11px -apple-system, BlinkMacSystemFont, sans-serif";
        ctx.fillStyle = "#94a3b8";

        for (let x = 0; x <= X_MAX; x += 5) {{
          const px = xScale(x);
          ctx.beginPath();
          ctx.moveTo(px, pad.top);
          ctx.lineTo(px, pad.top + plotH);
          ctx.stroke();
          ctx.textAlign = "center";
          ctx.fillText(String(x), px, pad.top + plotH + 16);
        }}

        for (let y = Y_MIN; y <= Y_MAX; y += 10) {{
          const py = yScale(y);
          ctx.beginPath();
          ctx.moveTo(pad.left, py);
          ctx.lineTo(pad.left + plotW, py);
          ctx.stroke();
          ctx.textAlign = "right";
          ctx.fillText(y + "%", pad.left - 8, py + 4);
        }}

        // Zero ROE line
        const zeroY = yScale(0);
        ctx.strokeStyle = "rgba(148, 163, 184, 0.35)";
        ctx.beginPath();
        ctx.moveTo(pad.left, zeroY);
        ctx.lineTo(pad.left + plotW, zeroY);
        ctx.stroke();

        // Quadrant split lines (PER=10, ROE=15)
        ctx.save();
        ctx.setLineDash([5, 4]);
        ctx.strokeStyle = "rgba(16, 185, 129, 0.7)";
        ctx.lineWidth = 1.3;
        ctx.beginPath();
        ctx.moveTo(qx1, pad.top);
        ctx.lineTo(qx1, pad.top + plotH);
        ctx.moveTo(pad.left, qy1);
        ctx.lineTo(pad.left + plotW, qy1);
        ctx.stroke();
        ctx.restore();

        // Quadrant labels
        ctx.font = "600 11px -apple-system, BlinkMacSystemFont, sans-serif";
        ctx.fillStyle = "#34d399";
        ctx.textAlign = "left";
        ctx.fillText("가치주 영역 (PER≤10 · ROE≥15%)", qx0 + 8, qy0 + 18);

        ctx.fillStyle = "rgba(148, 163, 184, 0.65)";
        ctx.textAlign = "right";
        ctx.fillText("고평가 · 고수익", pad.left + plotW - 8, qy0 + 18);
        ctx.fillText("고평가 · 저수익", pad.left + plotW - 8, pad.top + plotH - 8);
        ctx.textAlign = "left";
        ctx.fillText("저PER · 저수익", qx0 + 8, pad.top + plotH - 8);

        // Axis titles
        ctx.fillStyle = "#cbd5e1";
        ctx.font = "600 12px -apple-system, BlinkMacSystemFont, sans-serif";
        ctx.textAlign = "center";
        ctx.fillText("PER (배)", pad.left + plotW / 2, H - 8);
        ctx.save();
        ctx.translate(15, pad.top + plotH / 2);
        ctx.rotate(-Math.PI / 2);
        ctx.fillText("ROE (%)", 0, 0);
        ctx.restore();

        // Filter plottable points
        plottedPoints = [];
        let omittedCount = 0;
        for (const s of filteredStocks) {{
          if (s.per === null || s.roe === null) {{
            omittedCount += 1;
            continue;
          }}
          if (s.per <= X_MIN || s.per > X_MAX || s.roe < Y_MIN || s.roe > Y_MAX) {{
            omittedCount += 1;
            continue;
          }}
          const cx = xScale(s.per);
          const cy = yScale(s.roe);
          const r = Math.max(3.2, Math.min(9.5, Math.log10(Math.max(10, s.market_cap)) * 1.45));
          plottedPoints.push({{ stock: s, x: cx, y: cy, r }});
        }}

        chartStats.textContent = `산점도 표시: ${{plottedPoints.length.toLocaleString("ko-KR")}}종목 (범위 외/결측 제외: ${{omittedCount.toLocaleString("ko-KR")}}종목 · 범위 PER 0~40, ROE -20%~45%)`;

        if (plottedPoints.length === 0) {{
          ctx.fillStyle = "#94a3b8";
          ctx.font = "13px -apple-system, BlinkMacSystemFont, sans-serif";
          ctx.textAlign = "center";
          ctx.fillText("현재 조건에서 산점도에 표시할 유효 PER·ROE 데이터가 없습니다.", pad.left + plotW / 2, pad.top + plotH / 2);
          return;
        }}

        for (const pt of plottedPoints) {{
          const s = pt.stock;
          const isVal = isValueQuadrant(s);
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, pt.r, 0, Math.PI * 2);
          if (isVal) {{
            ctx.fillStyle = "rgba(16, 185, 129, 0.85)";
            ctx.strokeStyle = "rgba(167, 243, 208, 0.9)";
          }} else if (s.market === "KOSPI") {{
            ctx.fillStyle = "rgba(56, 189, 248, 0.58)";
            ctx.strokeStyle = "rgba(56, 189, 248, 0.85)";
          }} else {{
            ctx.fillStyle = "rgba(167, 139, 250, 0.58)";
            ctx.strokeStyle = "rgba(167, 139, 250, 0.85)";
          }}
          ctx.lineWidth = 1;
          ctx.fill();
          ctx.stroke();
        }}

        if (hoveredStock) {{
          const pt = plottedPoints.find((p) => p.stock === hoveredStock);
          if (pt) {{
            ctx.beginPath();
            ctx.arc(pt.x, pt.y, pt.r + 3.5, 0, Math.PI * 2);
            ctx.strokeStyle = "#f8fafc";
            ctx.lineWidth = 2;
            ctx.stroke();
          }}
        }}
      }}

      function findNearestPoint(mx, my) {{
        let best = null;
        let bestDist = Infinity;
        for (const pt of plottedPoints) {{
          const dx = pt.x - mx;
          const dy = pt.y - my;
          const d = Math.hypot(dx, dy);
          if (d <= Math.max(10, pt.r + 4) && d < bestDist) {{
            bestDist = d;
            best = pt;
          }}
        }}
        return best;
      }}

      function renderTooltip(pt, rect) {{
        const s = pt.stock;
        tooltip.textContent = "";

        const titleDiv = document.createElement("div");
        titleDiv.className = "tooltip-title";
        const nameEl = document.createElement("span");
        nameEl.textContent = s.name;
        const mktEl = document.createElement("span");
        mktEl.style.color = s.market === "KOSPI" ? "var(--kospi)" : "var(--kosdaq)";
        mktEl.textContent = `${{s.market}} · ${{s.code}}`;
        titleDiv.appendChild(nameEl);
        titleDiv.appendChild(mktEl);
        tooltip.appendChild(titleDiv);

        const rows = [
          ["PER", `${{fmtFloat(s.per, 2)}}x`],
          ["ROE", `${{fmtFloat(s.roe, 2)}}%`],
          ["시가총액", `${{fmtCap(s.market_cap)}} (${{fmtInt(s.market_cap)}}억)`],
          ["현재가", `${{fmtInt(s.price)}}원`],
          ["외국인비율", s.foreign_ratio === null ? "-" : `${{fmtFloat(s.foreign_ratio, 2)}}%`],
        ];
        for (const [label, value] of rows) {{
          const row = document.createElement("div");
          row.className = "tooltip-row";
          const l = document.createElement("span");
          l.textContent = label;
          const v = document.createElement("strong");
          v.textContent = value;
          row.appendChild(l);
          row.appendChild(v);
          tooltip.appendChild(row);
        }}

        const left = pt.x + 14 + 220 > rect.width ? Math.max(8, pt.x - 228) : pt.x + 14;
        const top = pt.y + 14 + 130 > rect.height ? Math.max(8, pt.y - 135) : pt.y + 14;
        tooltip.style.left = `${{left}}px`;
        tooltip.style.top = `${{top}}px`;
        tooltip.classList.add("visible");
      }}

      let currentHover = null;
      canvas.addEventListener("mousemove", (e) => {{
        const rect = canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        const hit = findNearestPoint(mx, my);
        if (hit) {{
          if (currentHover !== hit.stock) {{
            currentHover = hit.stock;
            drawScatter(currentHover);
          }}
          renderTooltip(hit, rect);
        }} else if (currentHover !== null) {{
          currentHover = null;
          tooltip.classList.remove("visible");
          drawScatter(null);
        }}
      }});

      canvas.addEventListener("mouseleave", () => {{
        if (currentHover !== null) {{
          currentHover = null;
          tooltip.classList.remove("visible");
          drawScatter(null);
        }}
      }});

      canvas.addEventListener("click", (e) => {{
        const rect = canvas.getBoundingClientRect();
        const hit = findNearestPoint(e.clientX - rect.left, e.clientY - rect.top);
        if (hit) {{
          searchInput.value = hit.stock.code || hit.stock.name;
          state.query = searchInput.value;
          state.page = 1;
          applyFiltersAndSort();
        }}
      }});

      // Event bindings
      searchInput.addEventListener("input", () => {{
        state.query = searchInput.value;
        state.page = 1;
        applyFiltersAndSort();
      }});

      marketFilter.addEventListener("change", () => {{
        state.market = marketFilter.value;
        state.page = 1;
        updatePresetCounts();
        applyFiltersAndSort();
      }});

      pageSizeSelect.addEventListener("change", () => {{
        state.pageSize = Number(pageSizeSelect.value);
        state.page = 1;
        renderTable();
      }});

      document.querySelectorAll(".pill[data-preset]").forEach((btn) => {{
        btn.addEventListener("click", () => {{
          document.querySelectorAll(".pill[data-preset]").forEach((b) => b.classList.remove("active"));
          btn.classList.add("active");
          state.preset = btn.dataset.preset;
          state.page = 1;
          applyFiltersAndSort();
        }});
      }});

      if (watchlistToggleBtn) {{
        watchlistToggleBtn.addEventListener("click", () => {{
          state.watchlistOnly = !state.watchlistOnly;
          watchlistToggleBtn.classList.toggle("active", state.watchlistOnly);
          watchlistToggleBtn.setAttribute("aria-pressed", state.watchlistOnly ? "true" : "false");
          state.page = 1;
          applyFiltersAndSort();
        }});
      }}

      if (drawerCloseBtn) {{
        drawerCloseBtn.addEventListener("click", closeDrawer);
      }}
      if (drawerBackdrop) {{
        drawerBackdrop.addEventListener("click", closeDrawer);
      }}
      if (drawerStarBtn) {{
        drawerStarBtn.addEventListener("click", () => {{
          if (activeDrawerStock) {{
            toggleWatchlist(activeDrawerStock);
          }}
        }});
      }}
      document.addEventListener("keydown", (e) => {{
        if (e.key === "Escape" && activeDrawerStock !== null) {{
          closeDrawer();
        }}
      }});

      document.querySelectorAll("thead th[data-sort]").forEach((th) => {{
        th.addEventListener("click", () => {{
          const key = th.dataset.sort;
          if (state.sortKey === key) {{
            state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
          }} else {{
            state.sortKey = key;
            state.sortDir = key === "name" || key === "market" || key === "per" ? "asc" : "desc";
          }}
          state.page = 1;
          updateSortHeaders();
          applyFiltersAndSort();
        }});
      }});

      prevBtn.addEventListener("click", () => {{
        if (state.page > 1) {{
          state.page -= 1;
          renderTable();
        }}
      }});

      nextBtn.addEventListener("click", () => {{
        const totalPages = state.pageSize > 0 ? Math.ceil(filteredStocks.length / state.pageSize) : 1;
        if (state.page < totalPages) {{
          state.page += 1;
          renderTable();
        }}
      }});

      window.addEventListener("resize", () => drawScatter(currentHover));

      updatePresetCounts();
      updateSortHeaders();
      applyFiltersAndSort();{live_js}
    }})();
  </script>
</body>
</html>
"""

    if output_path is not None:
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html_doc, encoding="utf-8")

    return html_doc


def main(argv: list[str] | None = None) -> None:
    """CLI 진입점: 스냅샷 파일로부터 HTML 리포트를 생성하고 --prev 지정 시 변동 추적 섹션을 포함한다."""
    parser = argparse.ArgumentParser(description="KRX 종목 스크리너 독립형 HTML 리포트 생성기")
    parser.add_argument("--input", required=True, help="현재 스냅샷 파일 경로 (JSON 또는 CSV)")
    parser.add_argument(
        "--prev",
        default=None,
        help="이전 스냅샷 파일 경로 (JSON 또는 CSV, 지정 시 스냅샷 변동 추적 섹션 추가)",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="출력 HTML 파일 경로 (미지정 시 output/screener_report.html)",
    )
    parser.add_argument(
        "--title",
        default="KRX 종목 스크리너 리포트",
        help="HTML 리포트 제목",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=10,
        help="변동 추적 랭킹별 최대 표시 종목 수 (기본값: 10)",
    )
    parser.add_argument(
        "--live-mode",
        action="store_true",
        help="헤더에 실시간 갱신 버튼(/api/refresh)을 포함하는 라이브 모드로 생성",
    )
    args = parser.parse_args(argv)

    curr_stocks = load_snapshot(args.input)
    diff_data = None
    if args.prev:
        prev_stocks = load_snapshot(args.prev)
        diff_data = diff_snapshots(prev_stocks, curr_stocks, top_n=args.top_n)

    output_path = args.output or os.path.join(
        os.path.dirname(__file__), "output", "screener_report.html"
    )
    generate_screener_html(
        curr_stocks,
        output_path=output_path,
        title=args.title,
        diff_data=diff_data,
        live_mode=args.live_mode,
    )
    print(f"HTML 리포트 생성 완료: {output_path} ({len(curr_stocks)}건)")


if __name__ == "__main__":
    main()
