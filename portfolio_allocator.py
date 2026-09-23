"""
portfolio_allocator.py — 적응형 포트폴리오 구성
("Systematic Trend-Following with Adaptive Portfolio Construction", 2026 응용)

1) 시장 국면(Regime)
     BTC 종가 > SMA_50(BTC)  → 강세(BULLISH):  σ_target = 20%
     그 외                   → 경계(CAUTIOUS): σ_target = 10%

2) 개별 자산 변동성 (최근 w 일 로그수익률)
     σ_i = std(r_i) × √365

3) 역변동성(Inverse Volatility) 원시 비중 — S: Signal = 1 인 종목 집합
     w_i^raw = (1/σ_i) / Σ_{j∈S} (1/σ_j) × Signal_i          (Σ w^raw = 1)

4) 포트폴리오 변동성 (연율화 공분산 Σ)
     σ_portfolio = √(w_rawᵀ · Σ · w_raw)

5) 변동성 타깃 스케일
     Scale = min(1, σ_target / σ_portfolio)
     w_i   = w_i^raw × Scale,   현금(KRW) 비중 = 1 − Σ w_i
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Mapping

import numpy as np
import pandas as pd

from config import StrategyParams
from data_pipeline import sma


class Regime(str, Enum):
    """시장 국면."""

    BULLISH = "BULLISH"
    CAUTIOUS = "CAUTIOUS"

    @property
    def label(self) -> str:
        """한글 이름."""
        return "강세" if self is Regime.BULLISH else "경계"


@dataclass(frozen=True)
class RegimeState:
    """국면 판정 결과."""

    regime: Regime
    close: float
    sma: float
    target_vol: float


@dataclass(frozen=True)
class AllocationResult:
    """비중 계산 결과."""

    weights: dict[str, float]         # 최종 비중 w_i
    raw_weights: dict[str, float]     # 역변동성 원시 비중 w_i^raw
    volatilities: dict[str, float]    # 연율화 변동성 σ_i
    portfolio_vol: float              # σ_portfolio (원시 비중 기준)
    target_vol: float                 # σ_target
    scale: float                      # Scale

    @property
    def invested_weight(self) -> float:
        """코인 투자 비중 합계 Σ w_i."""
        return float(sum(self.weights.values()))

    @property
    def cash_weight(self) -> float:
        """현금(KRW) 비중 = 1 − Σ w_i."""
        return max(0.0, 1.0 - self.invested_weight)


def detect_regime(btc_close: pd.Series, params: StrategyParams) -> RegimeState:
    """BTC 종가 > SMA_n 이면 강세, 아니면 경계. 데이터가 부족하면 보수적으로 경계."""
    close = btc_close.dropna()
    if len(close) < params.regime_sma:
        last = float(close.iloc[-1]) if len(close) else float("nan")
        return RegimeState(Regime.CAUTIOUS, last, float("nan"), params.target_vol_cautious)
    last = float(close.iloc[-1])
    average = float(sma(close, params.regime_sma).iloc[-1])
    if last > average:
        return RegimeState(Regime.BULLISH, last, average, params.target_vol_bullish)
    return RegimeState(Regime.CAUTIOUS, last, average, params.target_vol_cautious)


def asset_volatilities(returns: pd.DataFrame, window: int, periods_per_year: int = 365) -> pd.Series:
    """σ_i = 최근 window 일 로그수익률 표준편차 × √periods_per_year. 표본이 window/2 미만이면 NaN."""
    if returns.empty:
        return pd.Series(dtype=float)
    tail = returns.tail(window)
    vols = tail.std(ddof=1) * math.sqrt(periods_per_year)
    vols[tail.count() < max(2, window // 2)] = np.nan
    return vols.astype(float)


def inverse_volatility_weights(vols: pd.Series, signals: Mapping[str, int]) -> pd.Series:
    """w_i^raw = (1/σ_i) / Σ_{j∈S}(1/σ_j) × Signal_i. S 가 비면 모두 0."""
    weights = pd.Series(0.0, index=vols.index, dtype=float)
    active = [m for m in vols.index
              if signals.get(m, 0) == 1 and math.isfinite(vols[m]) and vols[m] > 0]
    if not active:
        return weights
    inverse = 1.0 / vols[active]
    weights[active] = inverse / inverse.sum()
    return weights


def portfolio_volatility(weights: pd.Series, returns: pd.DataFrame, window: int,
                         periods_per_year: int = 365) -> float:
    """
    σ_p = √(wᵀ Σ w). Σ 는 최근 window 일 로그수익률의 연율화 표본 공분산.
    공분산이 PSD 가 되도록 날짜가 모두 겹치는 행만 사용한다. 계산 불가 시 NaN.
    """
    active = weights[weights > 0]
    if active.empty:
        return 0.0
    aligned = returns[list(active.index)].tail(window).dropna()
    if len(aligned) < 2:
        return float("nan")
    cov = aligned.cov(ddof=1).to_numpy() * periods_per_year
    w = active.to_numpy(dtype=float)
    variance = float(w @ cov @ w)
    if not math.isfinite(variance) or variance < 0:
        return float("nan")
    return math.sqrt(variance)


def volatility_scale(target_vol: float, port_vol: float) -> float:
    """Scale = min(1, σ_target / σ_portfolio). σ_portfolio 가 0 이하 · NaN 이면 0 (투자 안 함)."""
    if not math.isfinite(port_vol) or port_vol <= 0:
        return 0.0
    return min(1.0, target_vol / port_vol)


def allocate(signals: Mapping[str, int], returns: pd.DataFrame, target_vol: float,
             params: StrategyParams) -> AllocationResult:
    """
    최종 목표 비중 계산.
    연 변동성이 min_asset_vol 미만인 종목(페깅 · 스테이블 성격)은 역변동성 비중이 과도하게
    쏠리므로 S 에서 제외한다.
    """
    vols = asset_volatilities(returns, params.vol_window, params.annualization_days)
    eligible = {m: s for m, s in signals.items()
                if m in vols.index and math.isfinite(vols[m]) and vols[m] >= params.min_asset_vol}
    raw = inverse_volatility_weights(vols, eligible)

    if raw.sum() <= 0:
        port_vol, scale = 0.0, 0.0
    else:
        port_vol = portfolio_volatility(raw, returns, params.vol_window, params.annualization_days)
        if not math.isfinite(port_vol):
            # 공분산 추정 불가 → 완전상관 가정(σ_p = Σ w_i σ_i, 보수적 상한)
            port_vol = float((raw * vols.fillna(0.0)).sum())
        scale = volatility_scale(target_vol, port_vol)

    final = raw * scale
    return AllocationResult(
        weights={m: float(w) for m, w in final.items() if w > 0},
        raw_weights={m: float(w) for m, w in raw.items() if w > 0},
        volatilities={m: float(v) for m, v in vols.items() if math.isfinite(v)},
        portfolio_vol=float(port_vol),
        target_vol=float(target_vol),
        scale=float(scale),
    )
