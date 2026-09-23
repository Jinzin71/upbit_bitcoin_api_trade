"""
execution_engine.py — 주문 실행 엔진

  · 호가 단위(tick size): 업비트 원화 마켓 호가 단위 표와 /orderbook/instruments 정책 중 큰 값
    (표의 호가 단위는 서로 배수 관계라 큰 값에 맞추면 두 기준 모두 만족한다)
  · 수량: 소수점 8자리 절사, 최소 주문금액 5,000원 검증
  · 슬리피지 보호: 매수는 최우선 매도호가 × (1 + s) 이하, 매도는 최우선 매수호가 × (1 − s) 이상의
    지정가 IOC 주문 → 보호 가격을 넘는 체결은 발생하지 않고, 미체결 잔량은 즉시 취소된다.
  · 모의투자: 같은 보호 가격으로 실시간 호가창을 따라 체결을 시뮬레이션 (수수료 반영)
  · 실거래: 주문 직전 journal 에 기록(write-ahead) → 주문 → 체결 조회 → journal 정리
레이트 리밋 · 재시도 · 중복 주문 방지는 upbit_client 가 담당한다.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Callable, Mapping, Protocol, Sequence

from config import ExecutionParams
from data_pipeline import Orderbook, parse_orderbook
from upbit_client import UpbitAmbiguousError, UpbitAPIError, UpbitClient

logger = logging.getLogger("engine.execution")

BID = "bid"   # 매수
ASK = "ask"   # 매도
_TERMINAL_STATES = frozenset({"done", "cancel"})
_VOLUME_QUANT = Decimal("0.00000001")
_TICK_CACHE_SEC = 60.0

# 업비트 원화(KRW) 마켓 호가 단위: (가격 하한, 호가 단위)
KRW_TICK_TABLE: tuple[tuple[Decimal, Decimal], ...] = (
    (Decimal("2000000"), Decimal("1000")),
    (Decimal("1000000"), Decimal("500")),
    (Decimal("500000"), Decimal("100")),
    (Decimal("100000"), Decimal("50")),
    (Decimal("10000"), Decimal("10")),
    (Decimal("1000"), Decimal("1")),
    (Decimal("100"), Decimal("0.1")),
    (Decimal("10"), Decimal("0.01")),
    (Decimal("1"), Decimal("0.001")),
    (Decimal("0.1"), Decimal("0.0001")),
    (Decimal("0.01"), Decimal("0.00001")),
    (Decimal("0.001"), Decimal("0.000001")),
    (Decimal("0.0001"), Decimal("0.0000001")),
    (Decimal("0"), Decimal("0.00000001")),
)


def krw_tick_size(price: float | Decimal) -> Decimal:
    """원화 마켓 호가 단위."""
    value = Decimal(str(price))
    for floor, tick in KRW_TICK_TABLE:
        if value >= floor:
            return tick
    return KRW_TICK_TABLE[-1][1]


def round_to_tick(price: float | Decimal, tick: Decimal, *, up: bool) -> Decimal:
    """호가 단위 배수로 올림(up=True) / 내림."""
    steps = (Decimal(str(price)) / tick).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)
    return (steps * tick).quantize(tick)


def floor_volume(volume: float | Decimal) -> Decimal:
    """주문 수량 소수점 8자리 절사."""
    return Decimal(str(volume)).quantize(_VOLUME_QUANT, rounding=ROUND_FLOOR)


def decimal_to_str(value: Decimal) -> str:
    """지수 표기 없는 주문용 문자열 (불필요한 소수점 0 제거)."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Fill:
    """체결 결과 (부분 체결 포함)."""

    market: str
    side: str            # "bid" 매수 / "ask" 매도
    volume: float        # 체결 수량
    avg_price: float     # 평균 체결가
    funds: float         # 체결금액 (수수료 제외)
    fee: float           # 수수료
    paper: bool          # 모의 체결 여부
    order_uuid: str
    identifier: str
    reason: str
    timestamp: str

    @property
    def is_buy(self) -> bool:
        """매수 체결인지."""
        return self.side == BID


def simulate_fill(levels: Sequence[tuple[float, float]], *, side: str, limit_price: float,
                  volume: float | None = None, krw_amount: float | None = None) -> tuple[float, float]:
    """
    호가창을 최우선 호가부터 소진하며 체결을 계산한다.
    매수는 가격 ≤ limit 인 매도호가만, 매도는 가격 ≥ limit 인 매수호가만 사용.
    volume(수량) 또는 krw_amount(금액, 매수 전용) 중 하나를 채울 때까지 진행.
    반환: (체결수량, 체결금액)
    """
    if (volume is None) == (krw_amount is None):
        raise ValueError("volume 과 krw_amount 중 정확히 하나를 지정해야 합니다.")
    filled = funds = 0.0
    for price, size in levels:
        if (side == BID and price > limit_price) or (side == ASK and price < limit_price):
            break
        remaining = (volume - filled) if volume is not None else (krw_amount - funds) / price
        take = min(size, remaining)
        if take <= 0:
            break
        filled += take
        funds += take * price
    return filled, funds


def fill_from_order(order: Mapping[str, Any], *, reason: str, identifier: str = "") -> Fill | None:
    """업비트 주문 조회 결과 → Fill. 체결 수량이 없으면 None."""
    trades = order.get("trades") or []
    volume = sum(float(t.get("volume") or 0) for t in trades)
    funds = sum(float(t.get("funds") or 0) for t in trades)
    if volume <= 0:
        volume = float(order.get("executed_volume") or 0)
        funds = float(order.get("executed_funds") or 0) or volume * float(order.get("price") or 0)
    if volume <= 0 or funds <= 0:
        return None
    return Fill(
        market=str(order.get("market", "")), side=str(order.get("side", "")),
        volume=volume, avg_price=funds / volume, funds=funds,
        fee=float(order.get("paid_fee") or 0), paper=False,
        order_uuid=str(order.get("uuid", "")),
        identifier=identifier or str(order.get("identifier") or ""),
        reason=reason, timestamp=_utc_iso(),
    )


class OrderJournal(Protocol):
    """미확정 주문 기록부. record 는 즉시 저장, settle 은 메모리에서만 제거(장부 반영과 함께 저장)."""

    def record(self, identifier: str, info: dict[str, Any]) -> None: ...

    def settle(self, identifier: str) -> None: ...


class _NullJournal:
    """기록하지 않는 journal (테스트 · 모의투자용)."""

    def record(self, identifier: str, info: dict[str, Any]) -> None:
        return None

    def settle(self, identifier: str) -> None:
        return None


class ExecutionEngine:
    """슬리피지 보호 지정가 주문 실행기 (실거래 / 모의투자 공용)."""

    def __init__(self, client: UpbitClient, params: ExecutionParams, *, paper: bool,
                 journal: OrderJournal | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self.client = client
        self.params = params
        self.paper = paper
        self.journal: OrderJournal = journal or _NullJournal()
        self._sleep = sleep
        self._monotonic = monotonic
        self._tick_cache: dict[str, tuple[float, Decimal | None]] = {}

    # ─── 공개 API ───

    def buy(self, market: str, krw_amount: float, *, available_krw: float, reason: str,
            urgent: bool = False, context: Mapping[str, Any] | None = None) -> Fill | None:
        """
        krw_amount 원어치 매수 (수수료 별도). available_krw: 주문에 잠글 수 있는 최대 원화.
        보호 가격 이내 물량만큼만 체결되며, 체결이 없으면 None.
        """
        p = self.params
        if krw_amount < p.min_order_krw:
            return None
        book = self._orderbook(market)
        if book is None or not book.asks:
            return None
        slip = p.urgent_slippage_pct if urgent else p.max_slippage_pct
        if not urgent and not book.spread_pct <= slip:
            logger.warning("매수 보류 %s: 스프레드 %.3f%% > 허용 %.3f%%", market, book.spread_pct * 100, slip * 100)
            return None
        limit = self._protected_price(market, book.best_ask, slip, BID)
        est_volume, _ = simulate_fill(book.asks, side=BID, limit_price=float(limit), krw_amount=krw_amount)
        lockable = available_krw / (float(limit) * (1 + p.fee_rate))   # 지정가 × 수량 × (1+수수료) ≤ 가용 원화
        volume = floor_volume(min(est_volume, lockable))
        if volume <= 0 or float(volume * limit) < p.min_order_krw:
            logger.info("매수 생략 %s: 보호 가격 이내 주문 가능 금액이 최소 주문금액 미만", market)
            return None
        return self._execute(market, BID, limit, volume, book, reason, context)

    def sell(self, market: str, volume: float, *, reason: str, urgent: bool = False,
             context: Mapping[str, Any] | None = None) -> Fill | None:
        """volume 수량 매도. urgent=True(손절·서킷브레이커)면 더 넓은 보호 범위를 쓰고 스프레드 검사를 생략."""
        p = self.params
        book = self._orderbook(market)
        if book is None or not book.bids:
            return None
        slip = p.urgent_slippage_pct if urgent else p.max_slippage_pct
        if not urgent and not book.spread_pct <= slip:
            logger.warning("매도 보류 %s: 스프레드 %.3f%% > 허용 %.3f%%", market, book.spread_pct * 100, slip * 100)
            return None
        limit = self._protected_price(market, book.best_bid, slip, ASK)
        qty = floor_volume(volume)
        if qty > 0 and float(qty * limit) < p.min_order_krw:
            # 보호 가격 기준으로는 최소 주문금액에 살짝 못 미치는 소액 포지션: 보호 범위를 좁혀서라도 매도
            floor_price = round_to_tick(p.min_order_krw / float(qty), self._tick_size(market, book.best_bid), up=True)
            if floor_price <= Decimal(str(book.best_bid)):
                limit = max(limit, floor_price)
        if qty <= 0 or float(qty * limit) < p.min_order_krw:
            logger.warning("매도 불가 %s: 주문금액 %.0f원 < 최소 주문금액", market, float(qty * limit))
            return None
        return self._execute(market, ASK, limit, qty, book, reason, context)

    def resolve_pending(self, pending: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, Mapping[str, Any], Fill | None]]:
        """
        응답을 받지 못한 주문을 identifier 로 조회해 결과를 확정한다 (journal 에서 정리).
        반환: [(identifier, 주문 정보, 체결 or None)] — 확정된 주문만 포함.
        """
        resolved: list[tuple[str, Mapping[str, Any], Fill | None]] = []
        for identifier, info in list(pending.items()):
            reason = f"{info.get('reason', '')} (지연 확인)".strip()
            try:
                order = self.client.get_order(identifier=identifier)
            except UpbitAPIError as exc:
                if exc.not_found:
                    logger.info("미접수로 확인된 주문 정리: %s", identifier)
                    self.journal.settle(identifier)
                    resolved.append((identifier, info, None))
                else:
                    logger.warning("미확정 주문 조회 실패 %s: %s", identifier, exc)
                continue
            if order.get("state") not in _TERMINAL_STATES:
                try:
                    self.client.cancel_order(str(order.get("uuid", "")))
                except UpbitAPIError as exc:
                    logger.warning("미확정 주문 취소 실패 %s: %s", identifier, exc)
                final = self._await_final(order)
                if final is None:
                    continue
                order = final
            self.journal.settle(identifier)
            resolved.append((identifier, info, fill_from_order(order, reason=reason, identifier=identifier)))
        return resolved

    # ─── 가격 · 호가 단위 ───

    def _protected_price(self, market: str, best: float, slip: float, side: str) -> Decimal:
        """
        슬리피지 보호 지정가.
          매수: round_down(매도1호가 × (1+s)) — 단, 매도1호가 이상 (즉시 체결 가능하도록)
          매도: round_up(매수1호가 × (1−s))   — 단, 매수1호가 이하
        호가 단위는 두 가격 중 높은 쪽 기준(더 큰 단위)으로 맞춘다.
        """
        raw = best * (1 + slip) if side == BID else best * (1 - slip)
        tick = self._tick_size(market, max(raw, best))
        if side == BID:
            return max(round_to_tick(raw, tick, up=False), round_to_tick(best, tick, up=True))
        return min(round_to_tick(raw, tick, up=True), round_to_tick(best, tick, up=False))

    def _tick_size(self, market: str, price: float) -> Decimal:
        """호가 단위 = max(표 기준, 마켓 정책)."""
        tick = krw_tick_size(price)
        policy = self._instrument_tick(market)
        return max(tick, policy) if policy is not None else tick

    def _instrument_tick(self, market: str) -> Decimal | None:
        """/orderbook/instruments 의 tick_size (60초 캐시, 실패 시 None → 표 기준 사용)."""
        now = self._monotonic()
        cached = self._tick_cache.get(market)
        if cached is not None and now - cached[0] < _TICK_CACHE_SEC:
            return cached[1]
        tick: Decimal | None = None
        try:
            for item in self.client.get_orderbook_instruments([market]):
                if item.get("market") == market and item.get("tick_size") is not None:
                    value = Decimal(str(item["tick_size"]))
                    tick = value if value > 0 else None
        except (UpbitAPIError, ArithmeticError, ValueError, TypeError) as exc:
            logger.debug("호가 단위 정책 조회 실패 %s: %s (표 기준 사용)", market, exc)
        self._tick_cache[market] = (now, tick)
        return tick

    def _orderbook(self, market: str) -> Orderbook | None:
        """호가창 조회. 실패 시 None."""
        try:
            raw = self.client.get_orderbooks([market])
        except UpbitAPIError as exc:
            logger.error("호가 조회 실패 %s: %s", market, exc)
            return None
        for item in raw:
            if item.get("market") == market:
                return parse_orderbook(item)
        logger.error("호가 응답에 %s 없음", market)
        return None

    # ─── 실행 ───

    def _execute(self, market: str, side: str, limit: Decimal, volume: Decimal, book: Orderbook,
                 reason: str, context: Mapping[str, Any] | None) -> Fill | None:
        if self.paper:
            return self._paper_fill(market, side, limit, volume, book, reason)
        return self._live_order(market, side, limit, volume, reason, context)

    def _paper_fill(self, market: str, side: str, limit: Decimal, volume: Decimal,
                    book: Orderbook, reason: str) -> Fill | None:
        """모의 체결: 보호 가격 이내 호가만 소진, 수수료 fee_rate 적용."""
        levels = book.asks if side == BID else book.bids
        filled, funds = simulate_fill(levels, side=side, limit_price=float(limit), volume=float(volume))
        if filled <= 0:
            logger.info("[모의] 미체결 %s %s (보호 가격 이내 물량 없음)", market, side)
            return None
        fill = Fill(market=market, side=side, volume=filled, avg_price=funds / filled, funds=funds,
                    fee=funds * self.params.fee_rate, paper=True, order_uuid=f"paper-{uuid.uuid4().hex[:12]}",
                    identifier="", reason=reason, timestamp=_utc_iso())
        logger.info("[모의] %s 체결 %s %.8f @ %.8g (금액 %.0f원, 수수료 %.0f원) — %s",
                    "매수" if side == BID else "매도", market, fill.volume, fill.avg_price,
                    fill.funds, fill.fee, reason)
        return fill

    def _live_order(self, market: str, side: str, limit: Decimal, volume: Decimal,
                    reason: str, context: Mapping[str, Any] | None) -> Fill | None:
        """실주문: journal 기록 → 주문 → 체결 확인."""
        identifier = f"te-{uuid.uuid4().hex}"
        body = {"market": market, "side": side, "ord_type": "limit",
                "price": decimal_to_str(limit), "volume": decimal_to_str(volume),
                "identifier": identifier}
        if self.params.use_ioc:
            body["time_in_force"] = "ioc"
        info: dict[str, Any] = {"market": market, "side": side, "price": body["price"],
                                "volume": body["volume"], "reason": reason, "created_at": _utc_iso()}
        info.update(context or {})
        self.journal.record(identifier, info)
        try:
            order = self.client.place_order(body)
        except UpbitAmbiguousError as exc:
            logger.error("주문 접수 여부 불명 %s (identifier=%s): %s — 다음 사이클에 재확인", market, identifier, exc)
            return None
        except UpbitAPIError as exc:
            self.journal.settle(identifier)
            logger.error("주문 거절 %s %s %s × %s: %s", market, side, body["price"], body["volume"], exc)
            return None
        logger.info("주문 접수 %s %s %s × %s (uuid=%s)", market, side, body["price"], body["volume"], order.get("uuid"))
        final = self._await_final(order)
        if final is None:
            logger.error("체결 확인 실패 %s (identifier=%s) — 다음 사이클에 재확인", market, identifier)
            return None
        self.journal.settle(identifier)
        fill = fill_from_order(final, reason=reason, identifier=identifier)
        if fill is None:
            logger.info("미체결 종료 %s %s (보호 가격 이내 물량 없음)", market, side)
        else:
            logger.info("%s 체결 %s %.8f @ %.8g (금액 %.0f원, 수수료 %.0f원) — %s",
                        "매수" if fill.is_buy else "매도", market, fill.volume, fill.avg_price,
                        fill.funds, fill.fee, reason)
        return fill

    def _await_final(self, order: Mapping[str, Any]) -> dict[str, Any] | None:
        """
        주문이 종료(done/cancel)될 때까지 조회한다. 시간 초과 시 잔량 취소 후 재조회.
        주문 생성 응답에는 체결 내역(trades)이 없으므로 최소 1회는 반드시 조회한다.
        """
        uuid_ = str(order.get("uuid") or "")
        if not uuid_:
            return None
        p = self.params
        deadline = self._monotonic() + p.order_timeout_sec
        try:
            while True:
                self._sleep(p.order_poll_interval_sec)
                current = self.client.get_order(uuid_=uuid_)
                if current.get("state") in _TERMINAL_STATES:
                    return dict(current)
                if self._monotonic() >= deadline:
                    break
            logger.warning("체결 대기 시간 초과 → 잔량 취소 (uuid=%s)", uuid_)
            try:
                self.client.cancel_order(uuid_)
            except UpbitAPIError as exc:
                logger.warning("잔량 취소 실패(이미 종료됐을 수 있음) uuid=%s: %s", uuid_, exc)
            for _ in range(5):
                self._sleep(p.order_poll_interval_sec)
                current = self.client.get_order(uuid_=uuid_)
                if current.get("state") in _TERMINAL_STATES:
                    return dict(current)
        except UpbitAPIError as exc:
            logger.error("주문 조회 실패 uuid=%s: %s", uuid_, exc)
        return None
