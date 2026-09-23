"""portfolio_allocator: 국면 판정 · 역변동성 비중 · 변동성 타깃 스케일."""

import math

import numpy as np
import pandas as pd
import pytest

from conftest import close_series
from config import StrategyParams
from portfolio_allocator import (
    Regime,
    allocate,
    asset_volatilities,
    detect_regime,
    inverse_volatility_weights,
    portfolio_volatility,
    volatility_scale,
)

PARAMS = StrategyParams()


def random_returns(daily_vols, n=60, seed=0, corr=0.0):
    """열마다 일간 변동성이 다른 (선택적으로 상관된) 정규 로그수익률."""
    rng = np.random.default_rng(seed)
    k = len(daily_vols)
    cov = np.full((k, k), corr) + np.eye(k) * (1 - corr)
    z = rng.multivariate_normal(np.zeros(k), cov, size=n)
    return pd.DataFrame(z * np.asarray(daily_vols), columns=[f"KRW-{i}" for i in range(k)])


def test_inverse_volatility_weights_formula():
    vols = pd.Series({"A": 0.5, "B": 1.0, "C": 0.25})
    weights = inverse_volatility_weights(vols, {"A": 1, "B": 1, "C": 0})
    # (1/0.5) / (1/0.5 + 1/1.0) = 2/3, (1/1.0) / 3 = 1/3, 신호 0 → 0
    assert weights["A"] == pytest.approx(2 / 3)
    assert weights["B"] == pytest.approx(1 / 3)
    assert weights["C"] == 0.0
    assert weights.sum() == pytest.approx(1.0)


def test_no_active_signal_means_all_cash():
    returns = random_returns([0.03, 0.04])
    result = allocate({"KRW-0": 0, "KRW-1": 0}, returns, 0.20, PARAMS)
    assert result.weights == {}
    assert result.scale == 0.0
    assert result.cash_weight == 1.0


def test_asset_volatility_is_annualized_std():
    returns = random_returns([0.02, 0.05], n=40, seed=3)
    vols = asset_volatilities(returns, window=30, periods_per_year=365)
    expected = returns.tail(30).std(ddof=1) * math.sqrt(365)
    pd.testing.assert_series_equal(vols, expected.astype(float))


def test_portfolio_volatility_matches_closed_form():
    returns = random_returns([0.02, 0.04], n=30, seed=1, corr=0.5)
    weights = pd.Series({"KRW-0": 0.6, "KRW-1": 0.4})
    cov = np.cov(returns.to_numpy().T, ddof=1) * 365
    expected = math.sqrt(weights.to_numpy() @ cov @ weights.to_numpy())
    assert portfolio_volatility(weights, returns, window=30) == pytest.approx(expected)


def test_volatility_scale_rule():
    assert volatility_scale(0.20, 0.80) == pytest.approx(0.25)
    assert volatility_scale(0.20, 0.10) == 1.0          # 상한 1
    assert volatility_scale(0.20, 0.0) == 0.0
    assert volatility_scale(0.20, float("nan")) == 0.0


def test_high_vol_portfolio_is_scaled_to_target():
    returns = random_returns([0.03, 0.045, 0.06], n=60, seed=2, corr=0.6)
    signals = {c: 1 for c in returns.columns}
    result = allocate(signals, returns, 0.20, PARAMS)
    assert 0 < result.scale < 1
    assert sum(result.raw_weights.values()) == pytest.approx(1.0)
    final = pd.Series(result.weights)
    # 최종 비중의 포트폴리오 변동성 = 목표 변동성
    assert portfolio_volatility(final, returns, PARAMS.vol_window) == pytest.approx(0.20)
    assert result.cash_weight == pytest.approx(1 - final.sum())
    # 저변동 자산일수록 비중이 크다
    assert result.weights["KRW-0"] > result.weights["KRW-1"] > result.weights["KRW-2"]


def test_low_vol_portfolio_is_not_levered():
    # 연 변동성 ≈ 11~13% 인 무상관 자산 3개 → σ_p < 20% → 스케일 1 (레버리지 없음)
    returns = random_returns([0.006, 0.0065, 0.007], n=60, seed=4)
    result = allocate({c: 1 for c in returns.columns}, returns, 0.20, PARAMS)
    assert result.portfolio_vol < 0.20
    assert result.scale == 1.0
    assert sum(result.weights.values()) == pytest.approx(1.0)


def test_pegged_asset_is_excluded():
    returns = random_returns([0.03, 0.0005], n=60, seed=5)   # KRW-1: 연 변동성 ≈ 1% (스테이블 성격)
    result = allocate({"KRW-0": 1, "KRW-1": 1}, returns, 0.20, PARAMS)
    assert "KRW-1" not in result.weights
    assert set(result.weights) == {"KRW-0"}


def test_regime_detection():
    bull = detect_regime(close_series(np.linspace(100, 200, 120)), PARAMS)
    bear = detect_regime(close_series(np.linspace(200, 100, 120)), PARAMS)
    assert bull.regime is Regime.BULLISH and bull.target_vol == PARAMS.target_vol_bullish
    assert bull.close > bull.sma
    assert bear.regime is Regime.CAUTIOUS and bear.target_vol == PARAMS.target_vol_cautious


def test_regime_defaults_to_cautious_without_enough_data():
    state = detect_regime(close_series(np.linspace(100, 200, 20)), PARAMS)
    assert state.regime is Regime.CAUTIOUS
    assert state.target_vol == PARAMS.target_vol_cautious


def test_cautious_regime_halves_exposure():
    returns = random_returns([0.03, 0.04, 0.05], n=60, seed=6, corr=0.5)
    signals = {c: 1 for c in returns.columns}
    bull = allocate(signals, returns, PARAMS.target_vol_bullish, PARAMS)
    cautious = allocate(signals, returns, PARAMS.target_vol_cautious, PARAMS)
    assert cautious.invested_weight == pytest.approx(bull.invested_weight / 2)
