"""
스냅샷 변동 기반 알림 엔진 (Slack / Telegram Webhook Notifier).

스냅샷 비교 결과(`diff_snapshots`)에서 다음 핵심 시그널을 탐지하고
Slack Block Kit 및 Telegram Bot API 페이로드를 생성/전송한다:
1. 저평가 우량주 신규 진입 종목 (`entered_undervalued`)
2. 외국인 보유비율 급증 종목 (`top_foreign_inflow`, 임계값 이상)

기본값 `dry_run=True`로 동작하여 오프라인/테스트 환경에서 외부 네트워크 호출 없이
페이로드 구조와 메시지를 검증할 수 있다.
"""

from __future__ import annotations

import html
import json
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any

from snapshot_diff import diff_snapshots


def _is_diff_dict(obj: Any) -> bool:
    return (
        isinstance(obj, Mapping)
        and "entered_undervalued" in obj
        and "top_foreign_inflow" in obj
    )


def detect_alerts(
    prev_or_diff: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    curr_stocks: Sequence[Mapping[str, Any]] | None = None,
    *,
    min_foreign_surge_pct: float = 1.0,
    min_market_cap: int | None = None,
    max_items: int = 5,
) -> dict[str, Any]:
    """스냅샷 변동에서 저평가 신규 진입 및 외국인 급증 알림 이벤트를 탐지한다.

    Args:
        prev_or_diff: `diff_snapshots()` 결과 딕셔너리 또는 이전 스냅샷 종목 리스트.
        curr_stocks: `prev_or_diff`가 이전 스냅샷 리스트일 때 현재 스냅샷 종목 리스트.
        min_foreign_surge_pct: 외국인 순유입 급증 임계값(%p, 기본값 1.0).
        min_market_cap: 저평가 신규 진입 알림 최소 시가총액(억원, 선택).
        max_items: 카테고리별 최대 포함 종목 수.

    Returns:
        알림 번들 딕셔너리 (`has_alerts`, `total_alerts`, `undervalued_entries`,
        `foreign_surges`, `summary`).
    """
    if _is_diff_dict(prev_or_diff):
        diff_data = prev_or_diff
    else:
        if curr_stocks is None:
            raise ValueError("이전 스냅샷 시퀀스를 전달할 때는 curr_stocks도 함께 전달해야 합니다.")
        diff_data = diff_snapshots(
            prev_or_diff,  # type: ignore[arg-type]
            curr_stocks,
            top_n=max(10, max_items * 3),
        )

    limit = max(1, int(max_items))

    raw_entered = diff_data.get("entered_undervalued") or []
    undervalued_entries: list[dict[str, Any]] = []
    for item in raw_entered:
        if min_market_cap is not None:
            cap = item.get("market_cap")
            if cap is None or cap < min_market_cap:
                continue
        undervalued_entries.append(dict(item))
        if len(undervalued_entries) >= limit:
            break

    raw_inflows = diff_data.get("top_foreign_inflow") or []
    foreign_surges: list[dict[str, Any]] = []
    for item in raw_inflows:
        diff_val = item.get("foreign_diff")
        if diff_val is not None and float(diff_val) >= min_foreign_surge_pct:
            foreign_surges.append(dict(item))
        if len(foreign_surges) >= limit:
            break

    total_alerts = len(undervalued_entries) + len(foreign_surges)
    return {
        "has_alerts": total_alerts > 0,
        "total_alerts": total_alerts,
        "undervalued_entries": undervalued_entries,
        "foreign_surges": foreign_surges,
        "summary": {
            "undervalued_entry_count": len(undervalued_entries),
            "foreign_surge_count": len(foreign_surges),
            "min_foreign_surge_pct": min_foreign_surge_pct,
        },
    }


def _fmt_num(value: Any, suffix: str = "", signed: bool = False) -> str:
    if value is None:
        return "-"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "-"
    sign = "+" if signed and num > 0 else ""
    return f"{sign}{num:.2f}{suffix}"


def format_slack_payload(
    alerts: Mapping[str, Any],
    *,
    title: str = "KRX 퀀트 스크리너 시그널 알림",
    snapshot_date: str | None = None,
) -> dict[str, Any]:
    """탐지된 알림을 Slack Incoming Webhook Block Kit 페이로드로 포맷한다."""
    undervalued = alerts.get("undervalued_entries") or []
    surges = alerts.get("foreign_surges") or []
    date_label = f" ({snapshot_date})" if snapshot_date else ""
    header_text = f"{title}{date_label}"

    fallback_text = (
        f"{header_text} — 저평가 신규 진입 {len(undervalued)}건, "
        f"외국인 급증 {len(surges)}건"
    )

    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": header_text[:150]},
        },
        {
            "type": "section",
            "fields": [
                {
                    "type": "mrkdwn",
                    "text": f"*저평가 우량주 신규 진입*\n{len(undervalued)}종목",
                },
                {
                    "type": "mrkdwn",
                    "text": f"*외국인 순유입 급증*\n{len(surges)}종목",
                },
            ],
        },
    ]

    if undervalued:
        lines = [
            f"• *{s.get('name', '-')}* (`{s.get('code', '')}`) — "
            f"PER {_fmt_num(s.get('per'), 'x')} · ROE {_fmt_num(s.get('roe'), '%')}"
            for s in undervalued
        ]
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*[저평가 우량주 신규 진입]*\n" + "\n".join(lines),
                },
            }
        )

    if surges:
        lines = [
            f"• *{s.get('name', '-')}* (`{s.get('code', '')}`) — "
            f"외국인 {_fmt_num(s.get('prev_foreign_ratio'), '%')} → "
            f"{_fmt_num(s.get('curr_foreign_ratio'), '%')} "
            f"({_fmt_num(s.get('foreign_diff'), '%p', signed=True)})"
            for s in surges
        ]
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*[외국인 보유비율 급증]*\n" + "\n".join(lines),
                },
            }
        )

    if not undervalued and not surges:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "감지된 신규 알림 시그널이 없습니다.",
                },
            }
        )

    return {
        "text": fallback_text,
        "blocks": blocks,
    }


def format_telegram_payload(
    alerts: Mapping[str, Any],
    *,
    chat_id: str = "",
    title: str = "KRX 퀀트 스크리너 시그널 알림",
    snapshot_date: str | None = None,
) -> dict[str, Any]:
    """탐지된 알림을 Telegram Bot API `sendMessage` 페이로드(HTML 모드)로 포맷한다."""
    undervalued = alerts.get("undervalued_entries") or []
    surges = alerts.get("foreign_surges") or []
    date_label = f" ({snapshot_date})" if snapshot_date else ""

    lines: list[str] = [
        f"<b>{html.escape(title + date_label)}</b>",
        f"저평가 신규 진입: <b>{len(undervalued)}</b>건 | 외국인 급증: <b>{len(surges)}</b>건",
    ]

    if undervalued:
        lines.append("")
        lines.append("<b>[저평가 우량주 신규 진입]</b>")
        for s in undervalued:
            name = html.escape(str(s.get("name") or "-"))
            code = html.escape(str(s.get("code") or ""))
            lines.append(
                f"• {name} (<code>{code}</code>) — "
                f"PER {_fmt_num(s.get('per'), 'x')} · ROE {_fmt_num(s.get('roe'), '%')}"
            )

    if surges:
        lines.append("")
        lines.append("<b>[외국인 보유비율 급증]</b>")
        for s in surges:
            name = html.escape(str(s.get("name") or "-"))
            code = html.escape(str(s.get("code") or ""))
            lines.append(
                f"• {name} (<code>{code}</code>) — "
                f"{_fmt_num(s.get('prev_foreign_ratio'), '%')} → "
                f"{_fmt_num(s.get('curr_foreign_ratio'), '%')} "
                f"({_fmt_num(s.get('foreign_diff'), '%p', signed=True)})"
            )

    if not undervalued and not surges:
        lines.append("")
        lines.append("감지된 신규 알림 시그널이 없습니다.")

    return {
        "chat_id": str(chat_id),
        "text": "\n".join(lines),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }


def _post_json(url: str, payload: Mapping[str, Any], timeout: float = 10.0) -> int:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(getattr(resp, "status", 200))


def send_alerts(
    alerts: Mapping[str, Any],
    *,
    slack_webhook_url: str | None = None,
    telegram_bot_token: str | None = None,
    telegram_chat_id: str | None = None,
    title: str = "KRX 퀀트 스크리너 시그널 알림",
    snapshot_date: str | None = None,
    dry_run: bool = True,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Slack 및 Telegram 웹훅으로 알림을 전송하거나 dry_run 페이로드를 반환한다.

    기본값 `dry_run=True`일 때는 네트워크 요청을 전혀 수행하지 않고
    포맷된 페이로드만 반환한다.
    """
    slack_payload = format_slack_payload(
        alerts, title=title, snapshot_date=snapshot_date
    )
    telegram_payload = format_telegram_payload(
        alerts,
        chat_id=telegram_chat_id or "",
        title=title,
        snapshot_date=snapshot_date,
    )

    if dry_run:
        return {
            "dry_run": True,
            "sent": False,
            "has_alerts": bool(alerts.get("has_alerts")),
            "slack": {"sent": False, "payload": slack_payload},
            "telegram": {"sent": False, "payload": telegram_payload},
        }

    slack_status: int | None = None
    slack_sent = False
    if slack_webhook_url:
        slack_status = _post_json(slack_webhook_url, slack_payload, timeout=timeout)
        slack_sent = 200 <= slack_status < 300

    telegram_status: int | None = None
    telegram_sent = False
    if telegram_bot_token and telegram_chat_id:
        tg_url = f"https://api.telegram.org/bot{telegram_bot_token}/sendMessage"
        telegram_status = _post_json(tg_url, telegram_payload, timeout=timeout)
        telegram_sent = 200 <= telegram_status < 300

    return {
        "dry_run": False,
        "sent": slack_sent or telegram_sent,
        "has_alerts": bool(alerts.get("has_alerts")),
        "slack": {
            "sent": slack_sent,
            "status_code": slack_status,
            "payload": slack_payload,
        },
        "telegram": {
            "sent": telegram_sent,
            "status_code": telegram_status,
            "payload": telegram_payload,
        },
    }
