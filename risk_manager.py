"""
risk_manager.py — 리스크 관리

1) ATR 손절 (포지션별)
     하드 손절가     = 진입가 − k × ATR_진입             (k = atr_stop_mult = 2.0)
     트레일링 손절가 = 진입 후 최고 종가 − m × ATR_t      (m = trailing_atr_mult = 3.0, 0 이면 끔)
     손절가 = max(기존 손절가, 하드, 트레일링)  → 올라가기만 한다
     현재가 < 손절가 → 즉시 청산, 이후 stop_cooldown_days 동안 재진입 금지

2) 신호 반전 청산: 리밸런싱 시 Signal = 0 이 된 종목은 청산한다 (main.py)

3) 서킷브레이커 (포트폴리오 일일 손실 한도)
     DD_24h = (최근 24시간 총자산 최고치 − 현재 총자산) / 최고치
     DD_24h > 5% → 보유 포지션 전량 청산 + 24시간 거래 중지
   입출금 · 수동 매매로 생긴 자산 변화는 이력 전체를 같은 금액만큼 평행 이동시켜
   손실로 오인하지 않게 한다 (shift_equity_history).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Mapping

from config import StrategyParams
from state_store import EngineState, Position

logger = logging.getLogger("engine.risk")


def parse_ts(value: str) -> datetime:
    """ISO 시각 문자열 → UTC aware datetime."""
    ts = datetime.fromisoformat(value)
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class StopTrigger:
    """손절 발동 정보."""

    market: str
    price: float
    stop_price: float
    kind: str   # "하드" 또는 "트레일링"


@dataclass(frozen=True)
class BreakerCheck:
    """서킷브레이커 점검 결과."""

    triggered: bool
    drawdown: float     # DD_24h
    peak: float         # 24시간 최고 총자산
    equity: float       # 현재 총자산


class RiskManager:
    """ATR 손절 · 재진입 쿨다운 · 서킷브레이커."""

    def __init__(self, params: StrategyParams) -> None:
        self.params = params

    # ─── ATR 손절 ───

    def hard_stop(self, entry_price: float, entry_atr: float) -> float:
        """하드 손절가 = 진입가 − k × ATR_진입."""
        return entry_price - self.params.atr_stop_mult * entry_atr

    def trailing_stop(self, highest_close: float, atr_now: float) -> float:
        """트레일링 손절가 = 최고 종가 − m × ATR_t (m ≤ 0 이면 비활성 → 0)."""
        if self.params.trailing_atr_mult <= 0:
            return 0.0
        return highest_close - self.params.trailing_atr_mult * atr_now

    def refresh_stop(self, pos: Position, atr_now: float | None = None) -> float:
        """손절가 갱신: max(기존, 하드, 트레일링). 손절가는 내려가지 않는다. ATR 이 없으면 해당 항목 생략."""
        candidates = [pos.stop_price]
        if math.isfinite(pos.entry_atr) and pos.entry_atr > 0:
            candidates.append(self.hard_stop(pos.entry_price, pos.entry_atr))
        if atr_now is not None and math.isfinite(atr_now) and atr_now > 0:
            candidates.append(self.trailing_stop(pos.highest_close, atr_now))
        pos.stop_price = max(c for c in candidates if math.isfinite(c))
        return pos.stop_price

    def check_stops(self, positions: Mapping[str, Position],
                    prices: Mapping[str, float]) -> list[StopTrigger]:
        """현재가 < 손절가 인 포지션 목록."""
        triggers: list[StopTrigger] = []
        for market, pos in positions.items():
            price = prices.get(market)
            if not price or price <= 0 or pos.stop_price <= 0:
                continue
            if price < pos.stop_price:
                hard = self.hard_stop(pos.entry_price, pos.entry_atr)
                kind = "트레일링" if pos.stop_price > hard + 1e-12 else "하드"
                triggers.append(StopTrigger(market, price, pos.stop_price, kind))
        return triggers

    # ─── 재진입 쿨다운 ───

    def register_stop(self, state: EngineState, market: str, today: date) -> None:
        """손절 날짜 기록 → stop_cooldown_days 동안 재진입 금지."""
        state.cooldowns[market] = today.isoformat()

    def in_cooldown(self, state: EngineState, market: str, today: date) -> bool:
        """재진입 금지 기간인지."""
        stamp = state.cooldowns.get(market)
        if not stamp:
            return False
        return (today - date.fromisoformat(stamp)).days < self.params.stop_cooldown_days

    def prune_cooldowns(self, state: EngineState, today: date) -> None:
        """만료된 쿨다운 제거."""
        state.cooldowns = {m: d for m, d in state.cooldowns.items() if self.in_cooldown(state, m, today)}

    # ─── 서킷브레이커 ───

    def record_equity(self, state: EngineState, now: datetime, equity: float) -> None:
        """총자산 기록 (판정 창 + 1시간보다 오래된 기록은 삭제)."""
        state.equity_history.append([now.isoformat(timespec="seconds"), round(float(equity), 2)])
        cutoff = now - timedelta(hours=self.params.circuit_breaker_window_hours + 1)
        state.equity_history = [e for e in state.equity_history if parse_ts(e[0]) >= cutoff]

    def shift_equity_history(self, state: EngineState, flow: float) -> None:
        """입출금 등 외부 요인 금액만큼 이력을 평행 이동 (손실 오인 방지)."""
        for entry in state.equity_history:
            entry[1] = round(float(entry[1]) + flow, 2)

    def check_breaker(self, state: EngineState, now: datetime, equity: float) -> BreakerCheck:
        """DD_24h = (24시간 최고 총자산 − 현재) / 최고. DD_24h > 한도면 발동."""
        cutoff = now - timedelta(hours=self.params.circuit_breaker_window_hours)
        window = [float(v) for ts, v in state.equity_history if parse_ts(ts) >= cutoff]
        peak = max(window + [equity])
        drawdown = (peak - equity) / peak if peak > 0 else 0.0
        return BreakerCheck(drawdown > self.params.circuit_breaker_drop, drawdown, peak, equity)

    def trip_breaker(self, state: EngineState, now: datetime) -> datetime:
        """서킷브레이커 발동: 거래 중지 시각 설정 + 자산 이력 초기화."""
        until = now + timedelta(hours=self.params.circuit_breaker_pause_hours)
        state.paused_until = until.isoformat(timespec="seconds")
        state.equity_history = []
        logger.warning("서킷브레이커 발동 → %s 까지 거래 중지", state.paused_until)
        return until

    def is_paused(self, state: EngineState, now: datetime) -> bool:
        """거래 중지 기간인지."""
        return bool(state.paused_until) and now < parse_ts(state.paused_until)

    def release_expired_pause(self, state: EngineState, now: datetime) -> bool:
        """중지 기간이 끝났으면 해제하고 True."""
        if state.paused_until and now >= parse_ts(state.paused_until):
            state.paused_until = None
            return True
        return False
