"""trading_bot: 리밸런싱 · 리스크 사이클 통합 테스트 (가짜 업비트 · 텔레그램, 네트워크 없음)."""

import logging
from datetime import timedelta

import numpy as np
import pytest

from conftest import NOW, FakeUpbit, default_closes
from config import ExecutionParams, Settings, StrategyParams
from data_pipeline import build_returns
from portfolio_allocator import allocate, detect_regime
from state_store import StateStore
from trading_bot import TradingBot

STRATEGY = StrategyParams(min_24h_value_krw=1_000_000_000)
EXECUTION = ExecutionParams(order_poll_interval_sec=0.0, order_timeout_sec=0.0)
UPTRENDS = {"KRW-BTC", "KRW-ETH", "KRW-SOL"}


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


def make_bot(tmp_path, fake, notifier, *, paper=True, clock=None, **settings_kw):
    settings = Settings(paper_trading=paper, upbit_access_key="" if paper else "access",
                        upbit_secret_key="" if paper else "test-secret-key-that-is-at-least-32-bytes", runtime_dir=tmp_path,
                        log_file=tmp_path / "trade.log", strategy=STRATEGY, execution=EXECUTION, **settings_kw)
    return TradingBot(settings, client=fake, notifier=notifier, clock=clock or Clock(NOW), sleep=lambda s: None)


def crash(series: np.ndarray, days: int = 25) -> np.ndarray:
    """추세 반전: 마지막 가격에서 days 일 동안 급락한 구간을 덧붙인다."""
    return np.concatenate([series, series[-1] * np.exp(np.linspace(-0.05, -0.8, days))])


def test_paper_rebalance_buys_only_uptrends_at_target_weights(tmp_path, fake_upbit, notifier):
    bot = make_bot(tmp_path, fake_upbit, notifier)
    bot.run_rebalance_cycle()

    assert set(bot.state.positions) == UPTRENDS            # 하락(XRP) · 스테이블(USDT) 제외
    candles = {m: bot.data.get_daily_candles(m) for m in UPTRENDS | {"KRW-XRP"}}
    signals = {m: int(m in UPTRENDS) for m in candles}
    regime = detect_regime(candles["KRW-BTC"]["close"], STRATEGY)
    expected = allocate(signals, build_returns(candles, signals), regime.target_vol, STRATEGY)
    for market, weight in expected.weights.items():
        value = bot.state.positions[market].qty * fake_upbit.price(market)
        assert value / 10_000_000 == pytest.approx(weight, rel=0.01)
    assert bot.state.equity({m: fake_upbit.price(m) for m in UPTRENDS}) == pytest.approx(10_000_000, rel=0.005)
    for pos in bot.state.positions.values():
        assert 0 < pos.stop_price < pos.entry_price

    fills = [m for m in notifier.messages if "[모의투자] 매수 체결" in m]
    assert len(fills) == 3
    assert "일일 리밸런싱" in notifier.messages[-1]
    reloaded = StateStore(bot.settings.state_file).load()
    assert set(reloaded.positions) == UPTRENDS
    assert reloaded.last_rebalance_date == "2026-09-23"


def test_rebalance_runs_once_per_day_after_0905_kst(tmp_path, fake_upbit, notifier):
    clock = Clock(NOW.replace(hour=0, minute=0))            # 09:00 KST
    bot = make_bot(tmp_path, fake_upbit, notifier, clock=clock)
    assert not bot.rebalance_due(clock.now)
    clock.advance(minutes=5)
    assert bot.rebalance_due(clock.now)
    bot.run_rebalance_cycle()
    sent = len(notifier.messages)
    assert not bot.rebalance_due(clock.now)
    bot.run_rebalance_cycle()
    assert len(notifier.messages) == sent


def test_signal_reversal_exits_on_next_rebalance(tmp_path, fake_upbit, notifier):
    clock = Clock(NOW)
    bot = make_bot(tmp_path, fake_upbit, notifier, clock=clock)
    bot.run_rebalance_cycle()
    assert "KRW-SOL" in bot.state.positions

    fake_upbit.closes["KRW-SOL"] = crash(fake_upbit.closes["KRW-SOL"])
    clock.advance(days=1)
    bot.run_rebalance_cycle()
    assert "KRW-SOL" not in bot.state.positions
    assert any("매도 체결" in m and "KRW-SOL" in m and "청산" in m and "실현손익" in m
               for m in notifier.messages)


def test_atr_stop_exits_and_blocks_reentry(tmp_path, fake_upbit, notifier):
    clock = Clock(NOW)
    bot = make_bot(tmp_path, fake_upbit, notifier, clock=clock)
    bot.run_rebalance_cycle()
    stop = bot.state.positions["KRW-BTC"].stop_price

    fake_upbit.price_override["KRW-BTC"] = stop * 0.99
    clock.advance(minutes=5)
    bot.run_risk_cycle()
    assert "KRW-BTC" not in bot.state.positions
    assert "KRW-BTC" in bot.state.cooldowns
    assert any("ATR 하드 손절" in m for m in notifier.messages)

    del fake_upbit.price_override["KRW-BTC"]
    clock.advance(days=1)
    bot.run_rebalance_cycle()                                 # 추세 신호는 여전히 1
    assert "KRW-BTC" not in bot.state.positions               # 쿨다운으로 재진입 안 함
    assert "재진입 대기" in notifier.messages[-1]


def test_circuit_breaker_liquidates_and_pauses_24h(tmp_path, fake_upbit, notifier):
    clock = Clock(NOW)
    bot = make_bot(tmp_path, fake_upbit, notifier, clock=clock)
    bot.run_rebalance_cycle()
    bot.run_risk_cycle()                                      # 기준 총자산 기록

    for market in list(bot.state.positions):
        fake_upbit.price_override[market] = fake_upbit.price(market) * 0.5
    clock.advance(minutes=5)
    bot.run_risk_cycle()
    assert bot.state.positions == {}
    assert bot.state.paused_until is not None
    assert any("서킷브레이커 발동" in m for m in notifier.messages)

    clock.advance(hours=23)
    assert not bot.rebalance_due(clock.now)                   # 다음 날 09:05 이지만 거래 중지 중
    clock.advance(hours=1, minutes=1)
    bot.run_risk_cycle()
    assert bot.state.paused_until is None
    assert any("서킷브레이커 해제" in m for m in notifier.messages)
    assert bot.rebalance_due(clock.now)


def test_crash_to_dust_still_trips_breaker(tmp_path, fake_upbit, notifier):
    clock = Clock(NOW)
    bot = make_bot(tmp_path, fake_upbit, notifier, clock=clock)
    bot.run_rebalance_cycle()
    bot.run_risk_cycle()                                      # 기준 총자산 기록
    fake_upbit.price_override["KRW-SOL"] = 1.0                # 폭락: 평가금액이 최소 주문금액 미만
    clock.advance(minutes=5)
    bot.run_risk_cycle()
    assert "KRW-SOL" not in bot.state.positions               # 팔 수 없는 잔량 → 관리 제외
    assert bot.state.paused_until is not None                 # 손실은 서킷브레이커가 그대로 감지
    assert not any("매도 체결" in m and "KRW-SOL" in m for m in notifier.messages)


def test_live_rebalance_uses_ioc_orders_and_matches_exchange(tmp_path, notifier):
    fake = FakeUpbit(default_closes(), krw_balance=10_000_000)
    bot = make_bot(tmp_path, fake, notifier, paper=False)
    assert bot.state.cash_krw == 10_000_000
    bot.run_rebalance_cycle()

    assert fake.placed and all(b["ord_type"] == "limit" and b["time_in_force"] == "ioc" for b in fake.placed)
    assert set(bot.state.positions) == UPTRENDS
    assert bot.state.cash_krw == pytest.approx(fake.balances["KRW"], abs=1.0)
    for market, pos in bot.state.positions.items():
        assert pos.qty == pytest.approx(fake.balances[market.split("-")[1]])
    assert bot.state.pending_orders == {}
    assert sum("[실거래] 매수 체결" in m for m in notifier.messages) == 3


def test_live_engine_sells_only_what_it_bought(tmp_path, notifier):
    fake = FakeUpbit(default_closes(), krw_balance=10_000_000)
    fake.balances["BTC"] = 0.5                                # 사용자가 원래 보유하던 BTC
    clock = Clock(NOW)
    bot = make_bot(tmp_path, fake, notifier, paper=False, clock=clock)
    bot.run_rebalance_cycle()
    bought = bot.state.positions["KRW-BTC"].qty
    assert fake.balances["BTC"] == pytest.approx(0.5 + bought)

    fake.price_override["KRW-BTC"] = bot.state.positions["KRW-BTC"].stop_price * 0.99
    clock.advance(minutes=5)
    bot.run_risk_cycle()
    assert "KRW-BTC" not in bot.state.positions
    assert fake.balances["BTC"] == pytest.approx(0.5, abs=1e-7)   # 기존 보유분은 그대로


def test_live_withdrawal_does_not_trip_circuit_breaker(tmp_path, notifier):
    fake = FakeUpbit(default_closes(), krw_balance=10_000_000)
    clock = Clock(NOW)
    bot = make_bot(tmp_path, fake, notifier, paper=False, clock=clock)
    bot.run_risk_cycle()
    fake.balances["KRW"] -= 3_000_000                         # 사용자 출금 (총자산 −30%)
    clock.advance(minutes=5)
    bot.run_risk_cycle()
    assert bot.state.paused_until is None
    assert bot.state.cash_krw == pytest.approx(7_000_000)


def test_withdrawal_log_message_formats_without_error(tmp_path, notifier, caplog):
    # 회귀 테스트: "%+,.0f" 처럼 %-포맷에 ',' 플래그를 쓰면 로깅 모듈이 내부적으로
    # ValueError 를 삼키고 조용히 오류만 남긴다 — 실제로는 record.getMessage()가 실패한다.
    fake = FakeUpbit(default_closes(), krw_balance=10_000_000)
    clock = Clock(NOW)
    bot = make_bot(tmp_path, fake, notifier, paper=False, clock=clock)
    bot.run_risk_cycle()
    fake.balances["KRW"] -= 3_000_000                         # 사용자 출금 (총자산 −30%)
    clock.advance(minutes=5)
    with caplog.at_level(logging.INFO, logger="engine.bot"):
        bot.run_risk_cycle()
    records = [r for r in caplog.records if "외부 입출금" in r.getMessage()]
    assert records, "출금 감지 로그가 기록되지 않았습니다"
    assert "-3,000,000원" in records[0].getMessage()


def test_live_capital_cap_limits_engine_cash(tmp_path, notifier):
    fake = FakeUpbit(default_closes(), krw_balance=50_000_000)
    bot = make_bot(tmp_path, fake, notifier, paper=False, max_capital_krw=1_000_000)
    assert bot.state.cash_krw == 1_000_000
    bot.run_rebalance_cycle()
    spent = 50_000_000 - fake.balances["KRW"]
    assert 0 < spent <= 1_000_000


def test_lost_order_response_is_recovered_next_cycle(tmp_path, notifier):
    fake = FakeUpbit(default_closes(), krw_balance=10_000_000)
    fake.lose_next_response = True                           # 첫 주문: 접수됐지만 응답 유실
    clock = Clock(NOW)
    bot = make_bot(tmp_path, fake, notifier, paper=False, clock=clock)
    bot.run_rebalance_cycle()

    assert len(bot.state.pending_orders) == 1
    identifier, info = next(iter(bot.state.pending_orders.items()))
    market = info["market"]
    assert market not in bot.state.positions
    assert identifier in StateStore(bot.settings.state_file).load().pending_orders   # 디스크에도 기록됨

    clock.advance(minutes=5)
    bot.run_risk_cycle()
    assert bot.state.pending_orders == {}
    assert bot.state.positions[market].qty == pytest.approx(fake.balances[market.split("-")[1]])
    assert bot.state.positions[market].stop_price > 0
    assert any("지연 확인" in m for m in notifier.messages)
