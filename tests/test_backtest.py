"""backtest.py: 과거 일봉 페이지네이션 · 성과 지표 수식 · 전체 시뮬레이션 루프."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from conftest import FakeUpbit, close_series, frame_from_close, price_path
from config import ExecutionParams, StrategyParams
from signal_generator import generate_signal

from backtest import (
    BacktestConfig,
    BacktestRunner,
    annual_report,
    cagr,
    drawdown_series,
    fetch_full_history,
    overall_report,
    precompute_signals,
)

PARAMS = StrategyParams(min_24h_value_krw=1_000_000_000)
EXEC = ExecutionParams()


def long_history(n: int, start: float, drift: float, vol: float, seed: int, end_date: date) -> dict[str, np.ndarray]:
    """FakeUpbit 용 n+1개짜리 종가 배열 (마지막 하나는 '오늘'의 진행 중 봉)."""
    return price_path(n + 1, start, drift, vol, seed)


def make_long_fake(n_days: int, now, seeds: dict[str, tuple[float, float, float, int]]) -> FakeUpbit:
    closes = {m: long_history(n_days, *args, now.date()) for m, args in seeds.items()}
    return FakeUpbit(closes, now=now, values_24h={m: 50_000_000_000.0 for m in closes})


# ═══════════════════════════════════════════════════════
# 과거 일봉 페이지네이션
# ═══════════════════════════════════════════════════════

def test_fetch_full_history_paginates_past_200_days():
    now = pd.Timestamp("2026-01-01").to_pydatetime().replace(tzinfo=None)
    import datetime as _dt
    now = now.replace(tzinfo=_dt.timezone.utc)
    fake = make_long_fake(500, now, {"KRW-BTC": (100.0, 0.001, 0.02, 1)})
    start, end = date(2024, 9, 1), date(2025, 12, 31)   # 500일 전체를 요구 → 3페이지(200+200+100)

    frame = fetch_full_history(fake, "KRW-BTC", start, end, now=now)

    page_calls = fake.calls.count("candles:KRW-BTC")
    assert page_calls >= 3                                   # 200일씩 끊어 여러 번 호출됐는지
    assert frame.index.min() >= pd.Timestamp(start)
    assert frame.index.max() <= pd.Timestamp(end)
    assert frame.index.is_monotonic_increasing
    assert not frame.index.duplicated().any()                # 페이지 경계 중복 제거됐는지
    # 전체 500일 중 '오늘'(진행 중 봉) 제외하면 499일, [start,end] 범위는 그보다 적거나 같아야 함
    assert len(frame) <= 499


def test_fetch_full_history_excludes_in_progress_candle():
    import datetime as _dt
    now = _dt.datetime(2026, 1, 1, tzinfo=_dt.timezone.utc)
    fake = make_long_fake(10, now, {"KRW-BTC": (100.0, 0.0, 0.01, 2)})
    frame = fetch_full_history(fake, "KRW-BTC", date(2025, 12, 1), date(2026, 1, 1), now=now)
    assert frame.index.max() < pd.Timestamp(now.date())


# ═══════════════════════════════════════════════════════
# 벡터화 신호가 generate_signal 과 일치하는지
# ═══════════════════════════════════════════════════════

@pytest.mark.parametrize("seed", range(5))
def test_precompute_signals_matches_generate_signal_every_day(seed):
    close = close_series(price_path(400, 100.0, 0.0005, 0.03, seed))
    frame = frame_from_close(close)
    signals = precompute_signals({"KRW-X": frame}, PARAMS)["KRW-X"]

    # 여러 날짜를 뽑아 generate_signal(그 날짜까지의 이력)과 직접 비교
    for idx in [90, 150, 250, 399]:
        day = frame.index[idx]
        expected = generate_signal("KRW-X", frame.loc[:day], PARAMS).signal
        assert signals.loc[day] == expected, f"idx={idx} day={day}"


def test_precompute_signals_zero_before_min_history():
    close = close_series(price_path(100, 100.0, 0.001, 0.02, 7))
    frame = frame_from_close(close)
    signals = precompute_signals({"KRW-X": frame}, PARAMS)["KRW-X"]
    assert (signals.iloc[: PARAMS.min_history_days] == 0).all()


# ═══════════════════════════════════════════════════════
# 성과 지표 수식
# ═══════════════════════════════════════════════════════

def test_cagr_formula():
    assert cagr(100.0, 200.0, 1.0) == pytest.approx(1.0)
    assert cagr(100.0, 100.0 * 1.1 ** 2, 2.0) == pytest.approx(0.10)
    assert cagr(100.0, 50.0, 1.0) == pytest.approx(-0.5)
    assert np.isnan(cagr(0.0, 100.0, 1.0))
    assert np.isnan(cagr(100.0, 100.0, 0.0))


def test_drawdown_series_tracks_running_peak():
    equity = pd.Series([100.0, 120.0, 90.0, 95.0, 130.0, 65.0],
                       index=pd.date_range("2024-01-01", periods=6))
    dd = drawdown_series(equity)
    # 90은 고점 120 대비 -25%, 65는 고점 130 대비 -50%
    assert dd.iloc[2] == pytest.approx(-0.25)
    assert dd.iloc[5] == pytest.approx(-0.5)
    assert dd.min() == pytest.approx(-0.5)


def test_annual_report_attributes_drawdown_to_the_year_it_bottoms_in():
    # 2024년 말 고점(120) → 2025년 초 바닥(60): MDD는 '고점이 생긴 해'가 아니라 '바닥을 찍은 해'에 잡혀야 한다
    idx = pd.date_range("2024-12-01", "2025-02-28", freq="D")
    n = len(idx)
    values = np.concatenate([
        np.linspace(100, 120, 31),                      # 2024-12: 100→120 (고점)
        np.linspace(120, 60, n - 31 - 28),               # 2025-01: 120→60 (폭락)
        np.linspace(60, 80, 28),                         # 2025-02: 60→80 (일부 회복)
    ])
    equity = pd.Series(values, index=idx)

    report = annual_report(equity).set_index("연도")
    assert report.loc[2024, "연중MDD"] == pytest.approx(0.0, abs=1e-9)   # 2024년 안에서는 신고점만 찍음
    assert report.loc[2025, "연중MDD"] == pytest.approx(60.0 / 120.0 - 1.0)
    assert report.loc[2025, "시작자산"] == pytest.approx(values[30])     # 전년도 마지막 종가 기준
    assert report.loc[2024, "연간수익률"] == pytest.approx(120.0 / 100.0 - 1.0)


def test_overall_report_matches_full_period():
    idx = pd.date_range("2020-01-01", "2021-12-31", freq="D")
    equity = pd.Series(100.0 * np.exp(np.linspace(0, 0.5, len(idx))), index=idx)
    overall = overall_report(equity)
    years = (idx[-1] - idx[0]).days / 365.25
    assert overall["CAGR"] == pytest.approx(cagr(equity.iloc[0], equity.iloc[-1], years))
    assert overall["MDD"] == pytest.approx(0.0, abs=1e-9)                # 단조 증가 → 낙폭 없음
    assert overall["총수익률"] == pytest.approx(equity.iloc[-1] / equity.iloc[0] - 1.0)


# ═══════════════════════════════════════════════════════
# 전체 시뮬레이션 루프
# ═══════════════════════════════════════════════════════

def with_liquid_value(frame: pd.DataFrame, value: float = 50_000_000_000.0) -> pd.DataFrame:
    """테스트용 합성 가격엔 'value'(거래대금) 컬럼이 종가와 같은 작은 값이라, 거래대금
    하한(min_24h_value_krw) 필터에 전부 걸러진다. 시뮬레이션 루프 테스트에서는 유동성
    필터가 아니라 신호/체결/손절 로직을 보는 게 목적이므로 충분히 큰 값으로 덮어쓴다."""
    frame = frame.copy()
    frame["value"] = value
    return frame


def multi_year_candles(n_days: int = 1100) -> dict[str, pd.DataFrame]:
    """3년치 합성 데이터: 상승 2종목 + 하락 1종목 + 변동성 큰 1종목(손절 유발 목적)."""
    specs = {
        "KRW-BTC": (100_000.0, 0.0006, 0.02, 11),
        "KRW-ETH": (50_000.0, 0.0004, 0.03, 12),
        "KRW-XRP": (1_000.0, -0.0003, 0.025, 13),
        "KRW-VOL": (10_000.0, 0.0002, 0.06, 14),
    }
    return {m: with_liquid_value(frame_from_close(close_series(price_path(n_days, *args))))
            for m, args in specs.items()}


def test_backtest_runner_produces_consistent_equity_curve():
    candles = multi_year_candles()
    runner = BacktestRunner(PARAMS, EXEC, BacktestConfig(initial_krw=10_000_000.0, slippage_bps=10.0))
    equity = runner.run(candles, regime_market="KRW-BTC")

    all_days = sorted(set().union(*(df.index for df in candles.values())))
    assert list(equity.index) == all_days
    assert (equity > 0).all()                                 # 한 번도 자산이 0 이하로 떨어지지 않음
    assert len(runner.trade_log) > 0                           # 3년 동안 아무 거래도 없으면 뭔가 잘못된 것

    # 마지막 날 장부(현금 + 보유자산 평가액)가 equity curve 의 마지막 값과 일치해야 한다
    last_day = equity.index[-1]
    last_prices = {m: float(df.loc[last_day, "close"]) for m, df in candles.items() if last_day in df.index}
    assert runner.state.equity(last_prices) == pytest.approx(equity.iloc[-1])


def test_backtest_runner_buys_only_uptrends_long_run():
    candles = multi_year_candles()
    runner = BacktestRunner(PARAMS, EXEC, BacktestConfig(initial_krw=10_000_000.0))
    runner.run(candles, regime_market="KRW-BTC")
    # 꾸준한 하락 종목(XRP)은 추세 신호가 거의 나지 않아야 한다 — 매수 비중이 BTC/ETH 대비 훨씬 적거나 없어야 함
    xrp_buys = sum(1 for t in runner.trade_log if t["market"] == "KRW-XRP" and t["side"] == "매수")
    btc_buys = sum(1 for t in runner.trade_log if t["market"] == "KRW-BTC" and t["side"] == "매수")
    assert btc_buys > 0
    assert xrp_buys <= btc_buys


def test_backtest_runner_applies_atr_stop_on_a_crash():
    # 한 종목이 충분히 올라 매수된 뒤 급락하면, 손절 매도 로그가 남아야 한다
    up_then_crash = price_path(300, 100_000.0, 0.003, 0.02, 21)
    crash_tail = up_then_crash[-1] * np.exp(np.linspace(-0.05, -0.9, 30))
    closes = np.concatenate([up_then_crash, crash_tail])
    candles = {
        "KRW-BTC": with_liquid_value(frame_from_close(close_series(closes))),
        "KRW-ETH": with_liquid_value(frame_from_close(close_series(
            price_path(len(closes), 50_000.0, 0.0002, 0.02, 22)))),
    }
    runner = BacktestRunner(PARAMS, EXEC, BacktestConfig(initial_krw=10_000_000.0))
    runner.run(candles, regime_market="KRW-BTC")
    stop_sells = [t for t in runner.trade_log if t["market"] == "KRW-BTC" and "손절" in t["reason"]]
    assert stop_sells, "급락 구간에서 ATR 손절 매도가 한 번도 발생하지 않았습니다"


def test_backtest_runner_circuit_breaker_pauses_one_full_day():
    # 보유 중인 자산이 하루 만에 반토막 나는 극단적 상황 → 서킷브레이커가 작동해야 한다.
    # 주의: 변동성이 전혀 없는 매끈한 지수 상승을 쓰면 실현 변동성이 0에 가까워져
    # min_asset_vol(페깅 자산 제외 필터)에 걸려 애초에 편입이 안 된다. 그렇다고 노이즈가
    # 너무 크면 폭락 전에 추세 반전으로 이미 청산돼버린다 — seed=1 은 두 조건을 만족한다
    # (충분한 변동성 + 폭락 직전까지 보유 유지) 것을 사전에 직접 확인했다.
    n = 150
    calm = price_path(n, 100_000.0, 0.004, 0.02, seed=1)
    crash_day = calm[-1] * 0.4                                     # 하루 만에 −60%
    recovery = crash_day * np.exp(np.linspace(0, 0.01, 10))
    closes = np.concatenate([calm, [crash_day], recovery])
    eth_calm = price_path(len(closes), 50_000.0, 0.0005, 0.02, seed=101)
    candles = {"KRW-BTC": with_liquid_value(frame_from_close(close_series(closes))),
              "KRW-ETH": with_liquid_value(frame_from_close(close_series(eth_calm)))}
    runner = BacktestRunner(PARAMS, EXEC, BacktestConfig(initial_krw=10_000_000.0))
    equity = runner.run(candles, regime_market="KRW-BTC")

    breaker_sells = [t for t in runner.trade_log if "서킷브레이커" in t["reason"]]
    assert breaker_sells, "폭락에도 서킷브레이커가 발동하지 않았습니다"

    # 일봉 간격(정확히 24시간)과 중지 기간(24시간)이 겹치는 경계값 버그 회귀 테스트:
    # 발동 바로 다음 거래일에는 어떤 거래도 없어야 한다 (전량 현금으로 하루 쉬어야 함).
    trip_day = pd.Timestamp(breaker_sells[0]["date"])
    trip_idx = equity.index.get_loc(trip_day)
    assert trip_idx + 1 < len(equity.index), "테스트 데이터가 중지 다음 날까지 포함하도록 더 길어야 합니다"
    next_day = equity.index[trip_idx + 1]
    trades_next_day = [t for t in runner.trade_log if t["date"] == next_day.isoformat()]
    assert trades_next_day == [], f"중지 중이어야 할 다음 날에 거래가 발생했습니다: {trades_next_day}"


def test_annual_and_overall_report_on_full_run_are_consistent():
    candles = multi_year_candles()
    runner = BacktestRunner(PARAMS, EXEC, BacktestConfig(initial_krw=10_000_000.0))
    equity = runner.run(candles, regime_market="KRW-BTC")

    annual = annual_report(equity)
    overall = overall_report(equity)
    assert overall["시작자산"] == pytest.approx(float(equity.iloc[0]), rel=1e-6)
    assert overall["종료자산"] == pytest.approx(float(equity.iloc[-1]), rel=1e-6)
    assert overall["MDD"] <= 0.0
    # 각 연도 복리 수익률을 전부 곱하면 전체 기간 총수익률과 같아야 한다 (연도 구간이 끊김 없이 이어지므로)
    compounded = np.prod(1.0 + annual["연간수익률"].to_numpy()) - 1.0
    assert compounded == pytest.approx(overall["총수익률"], rel=1e-6)
