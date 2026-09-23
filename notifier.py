"""
notifier.py — 텔레그램 알림 (체결 · 리밸런싱 요약 · 손절 · 서킷브레이커 · 오류)

.env 의 TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID 가 모두 있으면 활성화된다.
전송 실패는 매매를 멈추지 않는다 (재시도 후 로그만 남김).
봇 토큰이 로그에 남지 않도록 예외 메시지 대신 예외 종류만 기록한다.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Callable, Iterable, Mapping

import requests

from execution_engine import Fill

logger = logging.getLogger("engine.notify")

TELEGRAM_URL = "https://api.telegram.org/bot{token}/sendMessage"
MAX_MESSAGE_LEN = 4000   # 텔레그램 한도 4096자


class TelegramNotifier:
    """텔레그램 봇 메시지 전송기."""

    def __init__(self, token: str, chat_id: str, *, timeout: float = 10.0, max_retries: int = 3,
                 session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._token = token
        self._chat_id = chat_id
        self._timeout = timeout
        self._max_retries = max_retries
        self._session = session or requests.Session()
        self._sleep = sleep

    @property
    def enabled(self) -> bool:
        """토큰과 채팅 ID 가 모두 설정되어 있는지."""
        return bool(self._token and self._chat_id)

    def send(self, text: str) -> bool:
        """메시지 전송 (4000자 초과 시 분할). 절대 예외를 올리지 않는다."""
        if not self.enabled:
            logger.debug("텔레그램 미설정 — 알림 생략")
            return False
        ok = True
        for chunk in _split(text, MAX_MESSAGE_LEN):
            ok = self._send_one(chunk) and ok
        return ok

    def _send_one(self, text: str) -> bool:
        url = TELEGRAM_URL.format(token=self._token)
        payload = {"chat_id": self._chat_id, "text": text, "disable_web_page_preview": True}
        for attempt in range(self._max_retries):
            try:
                resp = self._session.post(url, json=payload, timeout=self._timeout)
            except requests.RequestException as exc:
                logger.warning("텔레그램 전송 오류(%s) — 재시도 %d/%d", type(exc).__name__, attempt + 1, self._max_retries)
                self._sleep(2 ** attempt)
                continue
            if resp.status_code == 200:
                return True
            if resp.status_code == 429:
                self._sleep(min(_retry_after(resp), 30.0))
                continue
            if resp.status_code >= 500:
                self._sleep(2 ** attempt)
                continue
            logger.error("텔레그램 전송 거부 HTTP %s: %s", resp.status_code, resp.text[:200])
            return False
        logger.error("텔레그램 전송 실패 (재시도 한도 초과)")
        return False


def _retry_after(resp: requests.Response) -> float:
    try:
        return float(resp.json().get("parameters", {}).get("retry_after", 1))
    except (ValueError, AttributeError, TypeError):
        return 1.0


def _split(text: str, limit: int) -> list[str]:
    """줄 단위로 limit 자 이하 조각으로 나눈다."""
    chunks: list[str] = []
    current = ""
    for line in text.splitlines():
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks or [""]


# ═══════════════════════════════════════════════════════
# 메시지 포맷
# ═══════════════════════════════════════════════════════

def fmt_krw(value: float) -> str:
    """원화 금액 (천 단위 콤마)."""
    return f"{value:,.0f}원"


def fmt_price(value: float) -> str:
    """코인 가격 — 저가 코인은 소수점 자리를 늘린다."""
    if value >= 100:
        return f"{value:,.0f}"
    if value >= 1:
        return f"{value:,.2f}"
    if value >= 0.01:
        return f"{value:.4f}"
    return f"{value:.8f}"


def fmt_qty(value: float) -> str:
    """코인 수량 (소수점 8자리, 끝 0 제거)."""
    text = f"{value:,.8f}".rstrip("0").rstrip(".")
    return text or "0"


def format_fill(fill: Fill, *, mode_label: str, name: str, now_kst: datetime,
                realized_pnl: float | None = None, pnl_pct: float | None = None) -> str:
    """체결 알림."""
    side = "매수" if fill.is_buy else "매도"
    icon = "🟢" if fill.is_buy else "🔴"
    lines = [
        f"{icon} [{mode_label}] {side} 체결",
        f"종목: {name} ({fill.market})",
        f"체결가: {fmt_price(fill.avg_price)}원",
        f"수량: {fmt_qty(fill.volume)}",
        f"체결금액: {fmt_krw(fill.funds)} (수수료 {fmt_krw(fill.fee)})",
    ]
    if realized_pnl is not None:
        pct = f" ({pnl_pct:+.2%})" if pnl_pct is not None else ""
        lines.append(f"실현손익: {realized_pnl:+,.0f}원{pct}")
    lines.append(f"사유: {fill.reason}")
    lines.append(f"시각: {now_kst:%Y-%m-%d %H:%M:%S} KST")
    return "\n".join(lines)


def format_rebalance(*, mode_label: str, now_kst: datetime, regime_label: str, btc_close: float,
                     btc_sma: float, target_vol: float, portfolio_vol: float, scale: float,
                     universe_size: int, long_count: int, weights: Mapping[str, float],
                     names: Mapping[str, str], cash_weight: float, equity: float,
                     realized_pnl: float, trades: int, failures: int,
                     notes: Iterable[str] = ()) -> str:
    """일일 리밸런싱 요약."""
    lines = [
        f"📊 [{mode_label}] 일일 리밸런싱 ({now_kst:%Y-%m-%d %H:%M} KST)",
        f"시장 국면: {regime_label} (BTC {fmt_price(btc_close)} / SMA {fmt_price(btc_sma)})",
        f"목표 변동성: {target_vol:.0%} · 추정 포트폴리오 변동성: {portfolio_vol:.1%} · 스케일: {scale:.2f}",
        f"유니버스 {universe_size}종목 중 매수 신호 {long_count}종목",
    ]
    if weights:
        lines.append("목표 비중:")
        for market, weight in sorted(weights.items(), key=lambda kv: -kv[1]):
            lines.append(f" • {names.get(market, market)} ({market}) {weight:.1%}")
    else:
        lines.append("목표 비중: 없음 (전액 현금)")
    lines.append(f"현금 비중: {cash_weight:.1%}")
    lines.append(f"총자산: {fmt_krw(equity)} · 누적 실현손익: {realized_pnl:+,.0f}원")
    lines.append(f"체결 {trades}건" + (f" · 주문 실패/미체결 {failures}건" if failures else ""))
    lines.extend(notes)
    return "\n".join(lines)
