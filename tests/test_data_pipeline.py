"""data_pipeline: 마감 일봉 · 지표 · 유니버스 선정."""

import math
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from conftest import NOW, FakeUpbit, default_closes, frame_from_close
from config import StrategyParams
from data_pipeline import DataPipeline, annualized_volatility, atr, candles_to_frame, has_market_warning, true_range

PARAMS = StrategyParams(min_24h_value_krw=1_000_000_000)


def test_in_progress_daily_candle_is_excluded(fake_upbit):
    raw = fake_upbit.get_day_candles("KRW-BTC", 200)
    assert raw[0]["candle_date_time_utc"].startswith(NOW.date().isoformat())   # 업비트는 최신 봉이 먼저
    frame = candles_to_frame(raw, NOW)
    assert frame.index.is_monotonic_increasing
    assert frame.index[-1] == pd.Timestamp(NOW.date()) - pd.Timedelta(days=1)
    assert len(frame) == len(raw) - 1
    assert frame["close"].iloc[-1] == pytest.approx(fake_upbit.closes["KRW-BTC"][-2])


def test_true_range_and_wilder_atr():
    frame = pd.DataFrame({"high": [10.0, 12.0, 11.0], "low": [9.0, 10.0, 8.0], "close": [9.5, 11.0, 9.0]})
    np.testing.assert_allclose(true_range(frame).to_numpy(), [1.0, 2.5, 3.0])
    series = atr(frame, period=2)
    assert math.isnan(series.iloc[0])
    # Wilder: ATR_t = ATR_{t−1} + (TR_t − ATR_{t−1}) / n
    assert series.iloc[2] == pytest.approx(series.iloc[1] + (3.0 - series.iloc[1]) / 2)


def test_annualized_volatility():
    close = pd.Series(100 * np.exp(np.cumsum([0.01, -0.01] * 20)))
    expected = np.log(close / close.shift(1)).dropna().tail(30).std(ddof=1) * math.sqrt(365)
    assert annualized_volatility(close, 30) == pytest.approx(expected)


def test_market_warning_flags():
    assert has_market_warning({"market_warning": "CAUTION"})
    assert has_market_warning({"market_warning": "NONE", "market_event": {"warning": False,
                                                                         "caution": {"PRICE_FLUCTUATIONS": True}}})
    assert not has_market_warning({"market_warning": "NONE", "market_event": {"warning": False, "caution": {}}})


def test_universe_ranks_by_value_and_filters_risky_markets():
    closes = default_closes()
    closes["KRW-WARN"] = closes["KRW-ETH"].copy()
    closes["KRW-THIN"] = closes["KRW-ETH"].copy()
    values = {"KRW-BTC": 9e11, "KRW-ETH": 5e11, "KRW-SOL": 3e11, "KRW-XRP": 2e11,
              "KRW-USDT": 8e11, "KRW-WARN": 7e11, "KRW-THIN": 1e8}
    fake = FakeUpbit(closes, values_24h=values, warnings={"KRW-WARN"})
    pipeline = DataPipeline(fake, replace(PARAMS, universe_size=3), clock=lambda: NOW)
    universe = [m.market for m in pipeline.select_universe()]
    # 스테이블(USDT) · 유의종목(WARN) · 거래대금 미달(THIN) 제외, 거래대금 순 상위 3개
    assert universe == ["KRW-BTC", "KRW-ETH", "KRW-SOL"]


def test_held_market_outside_top_n_is_kept_if_still_liquid(fake_upbit):
    pipeline = DataPipeline(fake_upbit, replace(PARAMS, universe_size=1), clock=lambda: NOW)
    members = pipeline.select_universe(held_markets=["KRW-XRP"])
    assert [m.market for m in members][-1] == "KRW-XRP"
    assert members[-1].held


def test_market_under_warning_drops_out_even_if_held():
    fake = FakeUpbit(default_closes(), warnings={"KRW-SOL"})
    pipeline = DataPipeline(fake, PARAMS, clock=lambda: NOW)
    assert "KRW-SOL" not in [m.market for m in pipeline.select_universe(held_markets=["KRW-SOL"])]


def test_empty_volume_data_aborts_instead_of_liquidating():
    fake = FakeUpbit(default_closes(), values_24h={m: 0.0 for m in default_closes()})
    pipeline = DataPipeline(fake, PARAMS, clock=lambda: NOW)
    with pytest.raises(RuntimeError):
        pipeline.select_universe()


def test_daily_candles_are_cached_within_the_day(fake_upbit):
    pipeline = DataPipeline(fake_upbit, PARAMS, clock=lambda: NOW)
    pipeline.get_daily_candles("KRW-BTC")
    pipeline.get_daily_candles("KRW-BTC")
    assert fake_upbit.calls.count("candles:KRW-BTC") == 1


def test_current_prices_survive_a_delisted_market(fake_upbit):
    pipeline = DataPipeline(fake_upbit, PARAMS, clock=lambda: NOW)
    prices = pipeline.get_current_prices(["KRW-BTC", "KRW-GONE"])
    assert set(prices) == {"KRW-BTC"}


def test_frame_helper_roundtrip():
    frame = frame_from_close(pd.Series([1.0, 2.0, 3.0]))
    assert list(frame.columns) == ["open", "high", "low", "close", "volume", "value"]
