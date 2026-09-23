"""execution_engine: 호가 단위 · 수량 반올림 · 슬리피지 보호 · 모의/실주문 체결."""

from decimal import Decimal

import pytest

from config import ExecutionParams
from execution_engine import (
    ExecutionEngine,
    decimal_to_str,
    floor_volume,
    krw_tick_size,
    round_to_tick,
    simulate_fill,
)
from upbit_client import UpbitAmbiguousError, UpbitAPIError

FAST = ExecutionParams(order_poll_interval_sec=0.0, order_timeout_sec=0.0)


class RecordingJournal:
    def __init__(self):
        self.entries = {}

    def record(self, identifier, info):
        self.entries[identifier] = info

    def settle(self, identifier):
        self.entries.pop(identifier, None)


def no_sleep(_seconds):
    return None


@pytest.mark.parametrize("price, tick", [
    (150_000_000, "1000"), (2_000_000, "1000"), (1_500_000, "500"), (700_000, "100"),
    (250_000, "50"), (50_000, "10"), (5_000, "1"), (500, "0.1"), (50, "0.01"), (5, "0.001"),
    (0.5, "0.0001"), (0.05, "0.00001"), (0.005, "0.000001"), (0.0005, "0.0000001"), (0.00005, "0.00000001"),
])
def test_krw_tick_table(price, tick):
    assert krw_tick_size(price) == Decimal(tick)


def test_round_to_tick_directions():
    assert round_to_tick(152_345_678, Decimal("1000"), up=False) == Decimal("152345000")
    assert round_to_tick(152_345_678, Decimal("1000"), up=True) == Decimal("152346000")
    assert decimal_to_str(round_to_tick(0.123456, Decimal("0.0001"), up=False)) == "0.1234"
    assert decimal_to_str(round_to_tick(0.123456, Decimal("0.0001"), up=True)) == "0.1235"


def test_order_strings_have_no_exponent():
    assert decimal_to_str(Decimal("1E-8")) == "0.00000001"
    assert decimal_to_str(Decimal("152300000")) == "152300000"
    assert decimal_to_str(floor_volume(0.123456789)) == "0.12345678"


def test_simulate_fill_stops_at_protection_price():
    asks = [(100.0, 1.0), (101.0, 1.0), (103.0, 5.0)]
    volume, funds = simulate_fill(asks, side="bid", limit_price=101.5, krw_amount=1_000.0)
    assert volume == pytest.approx(2.0)          # 103원 호가는 보호 가격(101.5) 초과 → 미사용
    assert funds == pytest.approx(201.0)
    volume, funds = simulate_fill(asks, side="bid", limit_price=110.0, krw_amount=150.0)
    assert funds == pytest.approx(150.0)
    assert volume == pytest.approx(1 + 50 / 101)
    bids = [(99.0, 1.0), (98.0, 1.0), (90.0, 5.0)]
    volume, funds = simulate_fill(bids, side="ask", limit_price=97.0, volume=10.0)
    assert (volume, funds) == (pytest.approx(2.0), pytest.approx(197.0))


def test_protected_prices_are_marketable_bounded_and_on_tick(fake_upbit):
    engine = ExecutionEngine(fake_upbit, FAST, paper=True)
    buy = engine._protected_price("KRW-BTC", 150_000_000, 0.005, "bid")
    assert Decimal("150000000") <= buy <= Decimal("150750000")
    assert buy % Decimal("1000") == 0
    sell = engine._protected_price("KRW-BTC", 150_000_000, 0.005, "ask")
    assert Decimal("149250000") <= sell <= Decimal("150000000")
    assert sell % Decimal("1000") == 0
    # 보호 가격이 호가 단위 경계를 넘는 경우(9,990 → 10,040): 큰 호가 단위(10원)에 맞춤
    cross = engine._protected_price("KRW-BTC", 9_990, 0.005, "bid")
    assert cross % Decimal("10") == 0 and cross >= Decimal("9990")


def test_instrument_tick_policy_takes_precedence(fake_upbit):
    fake_upbit.get_orderbook_instruments = lambda markets: [{"market": "KRW-XRP", "tick_size": "1"}]
    engine = ExecutionEngine(fake_upbit, FAST, paper=True)
    assert engine._tick_size("KRW-XRP", 500.0) == Decimal("1")      # 표 기준 0.1 → 정책 1원


def test_paper_buy_then_sell_round_trip(fake_upbit):
    engine = ExecutionEngine(fake_upbit, FAST, paper=True)
    buy = engine.buy("KRW-ETH", 1_000_000, available_krw=2_000_000, reason="테스트")
    assert buy is not None and buy.paper and buy.is_buy
    assert buy.funds == pytest.approx(1_000_000, rel=1e-3)
    assert buy.fee == pytest.approx(buy.funds * 0.0005)
    sell = engine.sell("KRW-ETH", buy.volume, reason="테스트")
    assert sell is not None and not sell.is_buy
    assert sell.volume == pytest.approx(float(floor_volume(buy.volume)))
    assert sell.avg_price < buy.avg_price                               # 스프레드 비용


def test_buy_respects_available_cash(fake_upbit):
    engine = ExecutionEngine(fake_upbit, FAST, paper=True)
    fill = engine.buy("KRW-ETH", 1_000_000, available_krw=300_000, reason="테스트")
    assert fill is not None
    assert fill.funds + fill.fee <= 300_000


def test_minimum_order_value_is_enforced(fake_upbit):
    engine = ExecutionEngine(fake_upbit, FAST, paper=True)
    assert engine.buy("KRW-ETH", 4_000, available_krw=1_000_000, reason="테스트") is None
    tiny = 4_000 / fake_upbit.price("KRW-ETH")
    assert engine.sell("KRW-ETH", tiny, reason="테스트") is None


def test_small_position_near_minimum_can_still_exit(fake_upbit):
    # 평가금액 5,100원: 손절 보호가(−3%)로는 5,000원 미만이지만 매수1호가로는 가능 → 보호 범위를 좁혀 매도
    engine = ExecutionEngine(fake_upbit, FAST, paper=True)
    qty = 5_100 / fake_upbit.price("KRW-ETH")
    fill = engine.sell("KRW-ETH", qty, reason="손절", urgent=True)
    assert fill is not None
    assert fill.funds >= 5_000


def test_wide_spread_blocks_normal_orders_but_not_urgent_exit(fake_upbit):
    original = fake_upbit.get_orderbooks

    def wide(markets):
        books = original(markets)
        for book in books:
            for unit in book["orderbook_units"]:
                unit["ask_price"] *= 1.01
                unit["bid_price"] *= 0.99
        return books

    fake_upbit.get_orderbooks = wide
    engine = ExecutionEngine(fake_upbit, FAST, paper=True)
    assert engine.buy("KRW-ETH", 100_000, available_krw=1_000_000, reason="테스트") is None
    assert engine.sell("KRW-ETH", 0.1, reason="테스트") is None
    assert engine.sell("KRW-ETH", 0.1, reason="손절", urgent=True) is not None


def test_live_order_is_ioc_limit_with_identifier(fake_upbit):
    journal = RecordingJournal()
    engine = ExecutionEngine(fake_upbit, FAST, paper=False, journal=journal, sleep=no_sleep)
    fill = engine.buy("KRW-BTC", 500_000, available_krw=1_000_000, reason="테스트", context={"atr": 1.0})
    body = fake_upbit.placed[-1]
    assert body["ord_type"] == "limit" and body["time_in_force"] == "ioc"
    assert body["identifier"].startswith("te-")
    assert fill is not None and not fill.paper
    assert fill.avg_price == pytest.approx(fake_upbit.price("KRW-BTC") * 1.0005)
    assert journal.entries == {}                                         # 체결 확인 후 정리


def test_ambiguous_order_stays_in_journal(fake_upbit):
    journal = RecordingJournal()
    fake_upbit.fail_next_post = UpbitAmbiguousError("timeout")
    engine = ExecutionEngine(fake_upbit, FAST, paper=False, journal=journal, sleep=no_sleep)
    assert engine.buy("KRW-BTC", 500_000, available_krw=1_000_000, reason="테스트") is None
    assert len(journal.entries) == 1                                     # 다음 사이클에 identifier 로 확인
    resolved = engine.resolve_pending(journal.entries)
    assert len(resolved) == 1 and resolved[0][2] is None                 # 미접수 확인 → 정리
    assert journal.entries == {}


def test_rejected_order_is_removed_from_journal(fake_upbit):
    journal = RecordingJournal()
    fake_upbit.fail_next_post = UpbitAPIError("HTTP 400 insufficient_funds_bid", status=400)
    engine = ExecutionEngine(fake_upbit, FAST, paper=False, journal=journal, sleep=no_sleep)
    assert engine.buy("KRW-BTC", 500_000, available_krw=1_000_000, reason="테스트") is None
    assert journal.entries == {}
