"""state_store: 원자적 저장 · 복원 · 장부 반영."""

import pytest

from execution_engine import Fill, floor_volume
from state_store import EngineState, Position, StateCorruptedError, StateStore, apply_buy_fill, apply_sell_fill


def fill(side, volume, price, fee_rate=0.0005, market="KRW-BTC"):
    funds = volume * price
    return Fill(market=market, side=side, volume=volume, avg_price=price, funds=funds, fee=funds * fee_rate,
                paper=True, order_uuid="x", identifier="", reason="test", timestamp="2026-09-23T00:00:00+00:00")


def test_roundtrip(tmp_path):
    store = StateStore(tmp_path / "state.json")
    state = EngineState(mode="paper", cash_krw=1_000.0, cooldowns={"KRW-ETH": "2026-09-20"})
    state.positions["KRW-BTC"] = Position("KRW-BTC", 0.1, 100.0, 10.0, 2.0, 96.0, 100.0, "t")
    store.save(state)
    loaded = store.load()
    assert loaded == state
    assert not list(tmp_path.glob(".state-*.tmp"))            # 임시 파일이 남지 않음


def test_missing_file_returns_none(tmp_path):
    assert StateStore(tmp_path / "none.json").load() is None


def test_corrupted_file_refuses_to_start(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(StateCorruptedError):
        StateStore(path).load()


def test_buy_then_partial_and_full_sell_accounting():
    state = EngineState(mode="paper", cash_krw=1_000_000.0)
    apply_buy_fill(state, fill("bid", 1.0, 100_000.0), atr_value=5_000.0, now_iso="t")
    apply_buy_fill(state, fill("bid", 1.0, 120_000.0), atr_value=6_000.0, now_iso="t")
    pos = state.positions["KRW-BTC"]
    assert pos.qty == 2.0 and pos.entry_price == pytest.approx(110_000.0)
    assert state.cash_krw == pytest.approx(1_000_000 - 220_000 * 1.0005)

    pnl, pct = apply_sell_fill(state, fill("ask", 1.0, 130_000.0))
    assert pnl == pytest.approx(130_000 * 0.9995 - 110_000 * 1.0005)
    assert pct == pytest.approx(pnl / (110_000 * 1.0005))
    assert state.positions["KRW-BTC"].qty == pytest.approx(1.0)

    apply_sell_fill(state, fill("ask", 1.0, 90_000.0))
    assert "KRW-BTC" not in state.positions
    assert state.realized_pnl_krw == pytest.approx(state.cash_krw - 1_000_000)


def test_float_artifacts_do_not_leave_ghost_positions():
    # 반올림 없이 계산하면 잔량이 0.0021900799999999996 → 8자리 절사 매도 후 1e-8 BTC(≈1.7원)가 남는 순서
    state = EngineState(mode="paper", cash_krw=10_000_000.0)
    apply_buy_fill(state, fill("bid", 0.00123457, 170_000_000.0), atr_value=1.0, now_iso="t")
    apply_buy_fill(state, fill("bid", 0.00205055, 170_000_000.0), atr_value=1.0, now_iso="t")
    apply_sell_fill(state, fill("ask", 0.00109504, 170_000_000.0), dust_krw=5_000)
    remaining = state.positions["KRW-BTC"].qty
    assert remaining == 0.00219008
    apply_sell_fill(state, fill("ask", float(floor_volume(remaining)), 170_000_000.0), dust_krw=5_000)
    assert "KRW-BTC" not in state.positions


def test_unsellable_remainder_is_closed():
    state = EngineState(mode="paper", cash_krw=0.0)
    apply_buy_fill(state, fill("bid", 1.0, 10_000.0), atr_value=1.0, now_iso="t")
    apply_sell_fill(state, fill("ask", 0.7, 10_000.0), dust_krw=5_000)   # 남은 3,000원어치는 매도 불가
    assert "KRW-BTC" not in state.positions
