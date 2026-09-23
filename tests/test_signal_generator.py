"""signal_generator: Dual EMA + TSMOM 추세 신호 (Rozario et al.)."""

import math

import numpy as np
import pandas as pd
import pytest

from conftest import close_series, frame_from_close, price_path
from config import StrategyParams
from data_pipeline import ema
from signal_generator import generate_signal, generate_signals, time_series_momentum, trend_signal_series

PARAMS = StrategyParams()


def test_ema_matches_recursive_definition():
    values = pd.Series([10, 11, 12, 11, 13, 15, 14, 16], dtype=float)
    alpha = 2 / (3 + 1)
    expected = [values.iloc[0]]
    for v in values.iloc[1:]:
        expected.append(alpha * v + (1 - alpha) * expected[-1])
    np.testing.assert_allclose(ema(values, 3).to_numpy(), expected)


def test_tsmom_formula():
    close = pd.Series(np.arange(100, 131, dtype=float))   # 100 … 130
    assert time_series_momentum(close, 20) == pytest.approx(130 / 110 - 1)


def test_tsmom_needs_lookback_plus_one_points():
    assert math.isnan(time_series_momentum(pd.Series(np.arange(1, 21, dtype=float)), 20))
    assert not math.isnan(time_series_momentum(pd.Series(np.arange(1, 22, dtype=float)), 20))


def test_steady_uptrend_is_long():
    close = close_series(100 * np.exp(np.linspace(0, 1.0, 150)))
    result = generate_signal("KRW-UP", frame_from_close(close), PARAMS)
    assert result.signal == 1
    assert result.ema_fast > result.ema_slow and result.tsmom > 0


def test_steady_downtrend_is_cash():
    close = close_series(100 * np.exp(np.linspace(0, -1.0, 150)))
    result = generate_signal("KRW-DOWN", frame_from_close(close), PARAMS)
    assert result.signal == 0
    assert result.ema_fast < result.ema_slow and result.tsmom < 0


def test_bullish_ema_alone_is_not_enough():
    # 100일 횡보 → 20일 급등(100→200) → 20일 완만한 하락(200→190): EMA12 > EMA26 이지만 TSMOM20 < 0
    values = np.concatenate([np.full(100, 100.0), np.linspace(100, 200, 21)[1:], np.linspace(200, 190, 21)[1:]])
    result = generate_signal("KRW-A", frame_from_close(close_series(values)), PARAMS)
    assert result.ema_fast > result.ema_slow
    assert result.tsmom == pytest.approx(190 / 200 - 1)
    assert result.signal == 0


def test_positive_momentum_alone_is_not_enough():
    # 100일 횡보 → 30일 하락(200→100) → 10일 반등(100→150): TSMOM20 > 0 이지만 EMA12 ≤ EMA26
    values = np.concatenate([np.full(100, 200.0), np.linspace(200, 100, 31)[1:], np.linspace(100, 150, 11)[1:]])
    result = generate_signal("KRW-B", frame_from_close(close_series(values)), PARAMS)
    assert result.ema_fast <= result.ema_slow
    assert result.tsmom > 0
    assert result.signal == 0


def test_insufficient_history_is_cash():
    close = close_series(100 * np.exp(np.linspace(0, 0.5, 40)))
    result = generate_signal("KRW-NEW", frame_from_close(close), PARAMS)
    assert result.signal == 0
    assert "데이터 부족" in result.reason
    assert result.history_days == 40


@pytest.mark.parametrize("seed", range(8))
def test_series_last_value_matches_point_signal(seed):
    close = close_series(price_path(150, 100.0, 0.0, 0.03, seed))
    series = trend_signal_series(close, PARAMS.ema_fast, PARAMS.ema_slow, PARAMS.tsmom_lookback)
    assert series.iloc[-1] == generate_signal("KRW-X", frame_from_close(close), PARAMS).signal


def test_generate_signals_batches_markets():
    up = frame_from_close(close_series(100 * np.exp(np.linspace(0, 1.0, 150))))
    down = frame_from_close(close_series(100 * np.exp(np.linspace(0, -1.0, 150))))
    results = generate_signals({"KRW-UP": up, "KRW-DOWN": down}, PARAMS)
    assert {m: r.signal for m, r in results.items()} == {"KRW-UP": 1, "KRW-DOWN": 0}
