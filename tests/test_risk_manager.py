"""risk_manager: ATR 손절 · 트레일링 · 쿨다운 · 24시간 서킷브레이커."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from config import StrategyParams
from risk_manager import RiskManager
from state_store import EngineState, Position

PARAMS = StrategyParams()
T0 = datetime(2026, 9, 23, 0, 0, tzinfo=timezone.utc)


def make_position(entry=100.0, atr=5.0) -> Position:
    return Position(market="KRW-TEST", qty=1.0, entry_price=entry, cost_krw=entry, entry_atr=atr,
                    stop_price=0.0, highest_close=entry, entry_time=T0.isoformat())


def test_hard_stop_is_entry_minus_two_atr():
    risk = RiskManager(PARAMS)
    pos = make_position(entry=100.0, atr=5.0)
    assert risk.refresh_stop(pos) == pytest.approx(90.0)


def test_trailing_stop_only_ratchets_up():
    risk = RiskManager(PARAMS)
    pos = make_position(entry=100.0, atr=5.0)
    risk.refresh_stop(pos)
    pos.highest_close = 130.0
    assert risk.refresh_stop(pos, atr_now=5.0) == pytest.approx(115.0)   # 130 − 3×5
    assert risk.refresh_stop(pos, atr_now=10.0) == pytest.approx(115.0)  # 100 < 115 → 유지


def test_trailing_can_be_disabled():
    risk = RiskManager(replace(PARAMS, trailing_atr_mult=0.0))
    pos = make_position()
    pos.highest_close = 200.0
    assert risk.refresh_stop(pos, atr_now=5.0) == pytest.approx(90.0)


def test_missing_atr_never_puts_stop_at_entry():
    risk = RiskManager(PARAMS)
    pos = make_position(atr=0.0)
    assert risk.refresh_stop(pos) == 0.0


def test_check_stops_reports_kind():
    risk = RiskManager(PARAMS)
    hard = make_position()
    risk.refresh_stop(hard)
    trailing = make_position()
    trailing.market = "KRW-TRAIL"
    trailing.highest_close = 130.0
    risk.refresh_stop(trailing, atr_now=5.0)
    triggers = risk.check_stops({"KRW-TEST": hard, "KRW-TRAIL": trailing},
                                {"KRW-TEST": 89.0, "KRW-TRAIL": 114.0})
    assert {(t.market, t.kind) for t in triggers} == {("KRW-TEST", "하드"), ("KRW-TRAIL", "트레일링")}
    assert risk.check_stops({"KRW-TEST": hard}, {"KRW-TEST": 91.0}) == []


def test_reentry_cooldown():
    risk = RiskManager(PARAMS)
    state = EngineState(mode="paper", cash_krw=0.0)
    risk.register_stop(state, "KRW-TEST", date(2026, 9, 1))
    assert risk.in_cooldown(state, "KRW-TEST", date(2026, 9, 3))
    assert not risk.in_cooldown(state, "KRW-TEST", date(2026, 9, 4))
    risk.prune_cooldowns(state, date(2026, 9, 4))
    assert state.cooldowns == {}


def test_breaker_triggers_only_above_five_percent():
    risk = RiskManager(PARAMS)
    state = EngineState(mode="paper", cash_krw=0.0)
    risk.record_equity(state, T0, 100.0)
    risk.record_equity(state, T0 + timedelta(hours=1), 104.0)
    now = T0 + timedelta(hours=2)
    assert not risk.check_breaker(state, now, 104.0 * 0.951).triggered   # −4.9%
    check = risk.check_breaker(state, now, 98.0)                         # (104 − 98) / 104 = 5.8%
    assert check.triggered and check.peak == 104.0
    assert check.drawdown == pytest.approx(6 / 104)


def test_breaker_ignores_peaks_older_than_24h():
    risk = RiskManager(PARAMS)
    state = EngineState(mode="paper", cash_krw=0.0)
    risk.record_equity(state, T0, 120.0)
    risk.record_equity(state, T0 + timedelta(hours=20), 100.0)
    assert not risk.check_breaker(state, T0 + timedelta(hours=25), 99.0).triggered


def test_external_withdrawal_is_not_a_loss():
    risk = RiskManager(PARAMS)
    state = EngineState(mode="live", cash_krw=0.0)
    risk.record_equity(state, T0, 1_000_000.0)
    risk.shift_equity_history(state, -300_000.0)            # 30만 원 출금
    assert not risk.check_breaker(state, T0 + timedelta(minutes=5), 700_000.0).triggered


def test_trip_pauses_for_24h_and_releases():
    risk = RiskManager(PARAMS)
    state = EngineState(mode="paper", cash_krw=0.0, equity_history=[[T0.isoformat(), 1.0]])
    until = risk.trip_breaker(state, T0)
    assert until == T0 + timedelta(hours=24)
    assert state.equity_history == []
    assert risk.is_paused(state, T0 + timedelta(hours=23, minutes=59))
    assert not risk.is_paused(state, T0 + timedelta(hours=24))
    assert risk.release_expired_pause(state, T0 + timedelta(hours=24))
    assert state.paused_until is None
