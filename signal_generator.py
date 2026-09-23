"""
signal_generator.py — 추세 신호 생성 (Rozario et al., 2020 "A Decade of Evidence of
Trend Following Investing in Cryptocurrencies" 응용)

  EMA_fast = EMA_12(P),   EMA_slow = EMA_26(P)
  TSMOM_k  = (P_t − P_{t−k}) / P_{t−k},   k = 20 (일)

  Signal_i = 1   if  EMA_fast > EMA_slow  and  TSMOM_k > 0
             0   otherwise (현금 보유)

EMA 교차(추세 방향)와 시계열 모멘텀(절대 수익률)을 동시에 요구하는 이중 필터로,
한 조건만 쓸 때보다 횡보장의 휩쏘(잦은 진입·청산)를 줄인다.
P 는 마감된 일봉 종가만 사용한다 (data_pipeline.candles_to_frame).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping

import pandas as pd

from config import StrategyParams
from data_pipeline import ema


@dataclass(frozen=True)
class SignalResult:
    """종목별 추세 신호와 계산 근거."""

    market: str
    signal: int            # 1: 보유, 0: 현금
    close: float           # 마지막 마감 종가 P_t
    ema_fast: float
    ema_slow: float
    tsmom: float           # TSMOM_k
    history_days: int      # 사용한 마감 일봉 수
    reason: str

    @property
    def is_long(self) -> bool:
        """매수(보유) 신호인지."""
        return self.signal == 1


def time_series_momentum(close: pd.Series, lookback: int) -> float:
    """TSMOM_k = (P_t − P_{t−k}) / P_{t−k}. 데이터가 k+1 개 미만이면 NaN."""
    close = close.dropna()
    if lookback <= 0 or len(close) <= lookback:
        return float("nan")
    past = float(close.iloc[-1 - lookback])
    if past <= 0:
        return float("nan")
    return float(close.iloc[-1]) / past - 1.0


def trend_signal_series(close: pd.Series, fast: int, slow: int, lookback: int) -> pd.Series:
    """전 구간 신호 시계열 (검증 · 백테스트용). 모멘텀 계산이 불가능한 초기 구간은 0."""
    close = close.dropna()
    momentum = close / close.shift(lookback) - 1.0
    return ((ema(close, fast) > ema(close, slow)) & (momentum > 0)).astype(int)


def generate_signal(market: str, candles: pd.DataFrame, params: StrategyParams) -> SignalResult:
    """
    한 종목의 현재 추세 신호.
    마감 일봉이 min_history_days(기본 80일, EMA26 수렴에 필요한 약 3×26일) 미만이면 신호 0.
    """
    close = candles["close"].dropna() if "close" in candles else pd.Series(dtype=float)
    n = len(close)
    need = max(params.min_history_days, params.tsmom_lookback + 1, params.ema_slow)
    last = float(close.iloc[-1]) if n else float("nan")
    if n < need:
        nan = float("nan")
        return SignalResult(market, 0, last, nan, nan, nan, n, f"데이터 부족({n}/{need}일)")

    ema_fast = float(ema(close, params.ema_fast).iloc[-1])
    ema_slow = float(ema(close, params.ema_slow).iloc[-1])
    momentum = time_series_momentum(close, params.tsmom_lookback)
    trend_up = ema_fast > ema_slow
    momentum_up = math.isfinite(momentum) and momentum > 0
    signal = 1 if trend_up and momentum_up else 0
    reason = (f"EMA{params.ema_fast}{'>' if trend_up else '≤'}EMA{params.ema_slow}, "
              f"TSMOM{params.tsmom_lookback} {momentum:+.1%}")
    return SignalResult(market, signal, last, ema_fast, ema_slow, momentum, n, reason)


def generate_signals(candles: Mapping[str, pd.DataFrame], params: StrategyParams) -> dict[str, SignalResult]:
    """여러 종목의 추세 신호."""
    return {market: generate_signal(market, frame, params) for market, frame in candles.items()}
