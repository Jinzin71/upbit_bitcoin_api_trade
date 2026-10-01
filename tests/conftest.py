"""
공용 테스트 도구: 네트워크 없이 엔진을 돌리기 위한 가짜 업비트 클라이언트 · 텔레그램.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from upbit_client import UpbitAmbiguousError, UpbitAPIError  # noqa: E402

NOW = datetime(2026, 9, 23, 0, 10, tzinfo=timezone.utc)   # 09:10 KST (일봉 마감 직후)


def price_path(n: int, start: float, drift: float, vol: float, seed: int) -> np.ndarray:
    """기하 브라운 운동 형태의 결정적(seed 고정) 가격 경로."""
    rng = np.random.default_rng(seed)
    shocks = rng.normal(drift, vol, n)
    return start * np.exp(np.cumsum(shocks))


def close_series(values: np.ndarray, end: datetime = NOW) -> pd.Series:
    """마감 일봉 종가 Series (마지막 값 = 어제 봉)."""
    last_day = pd.Timestamp(end.date()) - pd.Timedelta(days=1)
    index = pd.date_range(end=last_day, periods=len(values), freq="D")
    return pd.Series(values, index=index, dtype=float)


def frame_from_close(close: pd.Series, spread: float = 0.02) -> pd.DataFrame:
    """종가로 OHLC 를 만든다 (고가/저가 = 종가 ± spread)."""
    return pd.DataFrame({
        "open": close.shift(1).fillna(close.iloc[0]),
        "high": close * (1 + spread),
        "low": close * (1 - spread),
        "close": close,
        "volume": 1.0,
        "value": close,
    })


class FakeNotifier:
    """보낸 메시지를 기록만 하는 텔레그램 대역."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    @property
    def enabled(self) -> bool:
        return True

    def send(self, text: str) -> bool:
        self.messages.append(text)
        return True


class FakeUpbit:
    """
    업비트 API 대역. 종가 경로(closes)로 일봉 · 현재가 · 호가창을 만들고,
    실거래 주문(IOC 지정가)은 호가창 기준으로 즉시 체결한다.
    """

    def __init__(self, closes: dict[str, np.ndarray], now: datetime = NOW,
                 values_24h: dict[str, float] | None = None,
                 warnings: set[str] | None = None, krw_balance: float = 10_000_000.0) -> None:
        self.closes = closes
        self.now = now
        self.values_24h = values_24h or {}
        self.warnings = warnings or set()
        self.price_override: dict[str, float] = {}
        self.balances: dict[str, float] = {"KRW": krw_balance}
        self.orders: dict[str, dict[str, Any]] = {}
        self.placed: list[dict[str, str]] = []
        self.fail_next_post: Exception | None = None     # 주문 접수 전에 실패
        self.lose_next_response = False                  # 주문은 접수됐지만 응답 유실(타임아웃)
        self.calls: list[str] = []

    # ── 시세 ──
    def price(self, market: str) -> float:
        return self.price_override.get(market, float(self.closes[market][-1]))

    def get_markets(self) -> list[dict]:
        self.calls.append("markets")
        return [{"market": m, "korean_name": m.split("-")[1] + "코인",
                 "market_warning": "CAUTION" if m in self.warnings else "NONE"}
                for m in self.closes]

    def get_tickers(self, markets) -> list[dict]:
        self.calls.append("tickers")
        missing = [m for m in markets if m not in self.closes]
        if missing:
            raise UpbitAPIError("HTTP 404 Code not found", status=404, name="404")
        return [{"market": m, "trade_price": self.price(m),
                 "acc_trade_price_24h": self.values_24h.get(m, 50_000_000_000.0)} for m in markets]

    def get_day_candles(self, market: str, count: int = 200, to: str | None = None) -> list[dict]:
        self.calls.append(f"candles:{market}")
        closes = self.closes[market]
        today = self.now.date()
        rows = []
        # 마지막 원소 = 진행 중인 오늘 봉 (엔진이 제외해야 함)
        for i, close in enumerate(closes):
            day = today - timedelta(days=len(closes) - 1 - i)
            prev = closes[i - 1] if i else close
            rows.append({
                "candle_date_time_utc": f"{day.isoformat()}T00:00:00",
                "opening_price": float(prev), "high_price": float(max(prev, close) * 1.01),
                "low_price": float(min(prev, close) * 0.99), "trade_price": float(close),
                "candle_acc_trade_volume": 1.0, "candle_acc_trade_price": float(close),
            })
        rows = list(reversed(rows))                           # 최신순
        if to is not None:
            rows = [r for r in rows if r["candle_date_time_utc"] <= to]
        return rows[:count]

    def get_orderbooks(self, markets) -> list[dict]:
        self.calls.append("orderbook")
        books = []
        for m in markets:
            mid = self.price(m)
            units = [{"ask_price": mid * (1 + 0.0005 * (k + 1)), "ask_size": 1e9 / mid,
                      "bid_price": mid * (1 - 0.0005 * (k + 1)), "bid_size": 1e9 / mid} for k in range(15)]
            books.append({"market": m, "orderbook_units": units})
        return books

    def get_orderbook_instruments(self, markets) -> list[dict]:
        raise UpbitAPIError("HTTP 404", status=404)

    # ── 거래 ──
    def get_accounts(self) -> list[dict]:
        return [{"currency": c, "balance": str(v), "locked": "0", "avg_buy_price": "1"}
                for c, v in self.balances.items()]

    def place_order(self, body: dict[str, str]) -> dict:
        if self.fail_next_post is not None:
            exc, self.fail_next_post = self.fail_next_post, None
            raise exc
        self.placed.append(dict(body))
        market, side = body["market"], body["side"]
        price, volume = float(body["price"]), float(body["volume"])
        mid = self.price(market)
        fill_price = mid * (1.0005 if side == "bid" else 0.9995)
        executable = (side == "bid" and fill_price <= price) or (side == "ask" and fill_price >= price)
        filled = volume if executable else 0.0
        funds = filled * fill_price
        fee = funds * 0.0005
        coin = market.split("-")[1]
        if side == "bid":
            self.balances["KRW"] -= funds + fee
            self.balances[coin] = self.balances.get(coin, 0.0) + filled
        else:
            self.balances[coin] = self.balances.get(coin, 0.0) - filled
            self.balances["KRW"] += funds - fee
        uuid_ = f"uuid-{len(self.orders)}"
        order = {"uuid": uuid_, "identifier": body["identifier"], "market": market, "side": side,
                 "price": body["price"], "volume": body["volume"],
                 "state": "done" if filled == volume else "cancel",
                 "executed_volume": str(filled), "paid_fee": str(fee),
                 "trades": [{"volume": str(filled), "funds": str(funds), "price": str(fill_price)}] if filled else []}
        self.orders[uuid_] = order
        if self.lose_next_response:
            self.lose_next_response = False
            raise UpbitAmbiguousError("POST /orders 네트워크 오류: ReadTimeout")
        return {**order, "state": "wait", "trades": []}

    def get_order(self, *, uuid_: str | None = None, identifier: str | None = None) -> dict:
        for order in self.orders.values():
            if order["uuid"] == uuid_ or (identifier and order["identifier"] == identifier):
                return order
        raise UpbitAPIError("HTTP 404 order_not_found", status=404, name="order_not_found")

    def cancel_order(self, uuid_: str) -> dict:
        return self.orders[uuid_]


def default_closes(n: int = 200) -> dict[str, np.ndarray]:
    """테스트 유니버스: 상승 3종목, 하락 1종목, 스테이블 1종목 (+1: 오늘 진행 중인 봉)."""
    return {
        "KRW-BTC": price_path(n + 1, 100_000_000, 0.004, 0.02, seed=1),
        "KRW-ETH": price_path(n + 1, 4_000_000, 0.005, 0.03, seed=2),
        "KRW-SOL": price_path(n + 1, 200_000, 0.006, 0.04, seed=3),
        "KRW-XRP": price_path(n + 1, 3_000, -0.006, 0.03, seed=4),
        "KRW-USDT": np.full(n + 1, 1_400.0) * (1 + np.random.default_rng(5).normal(0, 0.001, n + 1)),
    }


@pytest.fixture
def fake_upbit() -> FakeUpbit:
    return FakeUpbit(default_closes())


@pytest.fixture
def notifier() -> FakeNotifier:
    return FakeNotifier()
