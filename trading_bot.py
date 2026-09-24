"""
trading_bot.py — 리밸런싱 · 리스크 사이클 실행 (main.py 스케줄러가 호출)

  · 일일 리밸런싱: 유니버스 → 추세 신호 → 시장 국면 → 목표 비중 → 주문 (매도 먼저, 매수 나중)
                   → 손절가 갱신 → 텔레그램 요약
  · 리스크 점검: 장부 동기화 → 총자산 기록 → 서킷브레이커 → ATR 손절
  · 모든 체결은 즉시 장부(state_<mode>.json)에 저장하고 텔레그램으로 체결 알림을 보낸다.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from config import Settings
from data_pipeline import DataPipeline, atr, build_returns
from execution_engine import ExecutionEngine, Fill
from notifier import TelegramNotifier, fmt_krw, fmt_price, format_fill, format_rebalance
from portfolio_allocator import allocate, detect_regime
from risk_manager import RiskManager
from signal_generator import generate_signal
from state_store import EngineState, StateStore, apply_buy_fill, apply_sell_fill
from upbit_client import UpbitClient

logger = logging.getLogger("engine.bot")

KST = timezone(timedelta(hours=9))
REBALANCE_RETRY_MIN = 5         # 리밸런싱 실패 시 재시도 간격 (분)
ERROR_ALERT_INTERVAL_MIN = 30   # 같은 오류 알림 최소 간격 (분)


class _StateJournal:
    """ExecutionEngine 용 미확정 주문 기록부 (state.pending_orders)."""

    def __init__(self, bot: "TradingBot") -> None:
        self._bot = bot

    def record(self, identifier: str, info: dict[str, Any]) -> None:
        self._bot.state.pending_orders[identifier] = dict(info)
        self._bot.save_state()          # 주문 전에 디스크에 기록 (write-ahead)

    def settle(self, identifier: str) -> None:
        self._bot.state.pending_orders.pop(identifier, None)   # 장부 반영과 함께 저장된다


class TradingBot:
    """리밸런싱 · 리스크 사이클 오케스트레이터."""

    def __init__(self, settings: Settings, *, client: UpbitClient | None = None,
                 notifier: TelegramNotifier | None = None,
                 clock: Callable[[], datetime] | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.settings = settings
        self.params = settings.strategy
        self.exec_params = settings.execution
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.client = client or UpbitClient(settings.upbit_access_key, settings.upbit_secret_key,
                                            settings.execution)
        self.notifier = notifier or TelegramNotifier(settings.telegram_token, settings.telegram_chat_id)
        self.data = DataPipeline(self.client, self.params, clock=self.clock)
        self.risk = RiskManager(self.params)
        self.store = StateStore(settings.state_file)
        self.executor = ExecutionEngine(self.client, settings.execution, paper=settings.paper_trading,
                                        journal=_StateJournal(self), sleep=sleep)
        self.state: EngineState = self.store.load() or self._new_state()
        self._retry_rebalance_at: datetime | None = None
        self._last_alert: dict[str, datetime] = {}
        self._external_holdings: list[str] = []

    # ─── 상태 ───

    def _new_state(self) -> EngineState:
        """첫 실행: 모의투자는 설정 자금, 실거래는 원화 잔고(운용 한도 적용)로 장부 시작."""
        now = self.clock().isoformat(timespec="seconds")
        if self.settings.paper_trading:
            cash = self.settings.paper_initial_krw
        else:
            cash = self._free_krw(self.client.get_accounts())
            if self.settings.max_capital_krw > 0:
                cash = min(cash, self.settings.max_capital_krw)
        state = EngineState(mode=self.settings.mode, cash_krw=cash, created_at=now, updated_at=now)
        self.store.save(state)
        logger.info("새 장부 생성 (%s): 운용 현금 %s", self.settings.mode_label, fmt_krw(cash))
        return state

    def save_state(self) -> None:
        """상태 저장."""
        self.state.updated_at = self.clock().isoformat(timespec="seconds")
        self.store.save(self.state)

    @staticmethod
    def _free_krw(accounts: list[dict]) -> float:
        for acc in accounts:
            if acc.get("currency") == "KRW":
                return float(acc.get("balance") or 0)
        return 0.0

    # ─── 스케줄 ───

    def rebalance_due(self, now: datetime) -> bool:
        """오늘 리밸런싱 시각이 지났고 아직 실행하지 않았으면 True (재시작 시 당일 분 보충 실행)."""
        if self._retry_rebalance_at and now < self._retry_rebalance_at:
            return False
        if self.risk.is_paused(self.state, now):
            return False
        kst = now.astimezone(KST)
        scheduled = kst.replace(hour=self.settings.rebalance_hour_kst,
                                minute=self.settings.rebalance_minute_kst, second=0, microsecond=0)
        return kst >= scheduled and self.state.last_rebalance_date != kst.date().isoformat()

    def defer_rebalance(self, now: datetime) -> None:
        """리밸런싱 실패 → 일정 시간 후 재시도."""
        self._retry_rebalance_at = now + timedelta(minutes=REBALANCE_RETRY_MIN)

    def guarded(self, name: str, func: Callable[[], None], on_error: Callable[[], None] | None = None) -> None:
        """사이클 실행 — 예외가 나도 루프는 계속 돈다 (로그 + 텔레그램, 같은 오류는 30분에 1회)."""
        try:
            func()
        except Exception as exc:  # noqa: BLE001 — 봇이 죽지 않도록 모든 예외를 받는다
            logger.exception("%s 실패: %s", name, exc)
            if on_error:
                on_error()
            self._alert_throttled(name, f"⚠️ [{self.settings.mode_label}] {name} 실패: {type(exc).__name__}: {exc}")

    def _notify(self, text: str) -> None:
        self.notifier.send(text)

    def _alert_throttled(self, key: str, text: str) -> None:
        """같은 key 의 알림은 ERROR_ALERT_INTERVAL_MIN 분에 한 번만 보낸다."""
        now = self.clock()
        last = self._last_alert.get(key)
        if last is None or now - last >= timedelta(minutes=ERROR_ALERT_INTERVAL_MIN):
            self._last_alert[key] = now
            self._notify(text)

    def _notify_fill(self, fill: Fill, realized: float | None = None, pct: float | None = None) -> None:
        self._notify(format_fill(fill, mode_label=self.settings.mode_label,
                                 name=self.data.display_name(fill.market),
                                 now_kst=self.clock().astimezone(KST),
                                 realized_pnl=realized, pnl_pct=pct))

    # ─── 장부 동기화 (실거래) ───

    def sync_with_exchange(self, prices: Mapping[str, float] | None = None) -> float:
        """
        (실거래) 미확정 주문 확정 → 거래소 잔고와 장부 대조. 반환: 외부 요인 자산 변화(원).
          · 엔진 코인 수량이 실제 잔고보다 많으면(수동 매도 등) 실제 잔고로 줄인다
          · 운용 한도가 없으면 현금 = 실제 주문 가능 원화, 있으면 min(장부, 실제)
        (공통) 평가금액이 최소 주문금액 미만이라 팔 수 없는 포지션은 관리 대상에서 뺀다.
        이로 인한 총자산 변화는 서킷브레이커 이력에서 보정한다.
        """
        live = not self.settings.paper_trading
        if live:
            self._resolve_pending_orders()
        if prices is None:
            prices = self.data.get_current_prices(self.state.positions)
        before = self.state.equity(prices)
        if live:
            accounts = self.client.get_accounts()
            holdings = {str(a.get("currency")): float(a.get("balance") or 0) + float(a.get("locked") or 0)
                        for a in accounts}
            self._external_holdings = sorted(
                str(a.get("currency")) for a in accounts
                if a.get("currency") != "KRW" and f"KRW-{a.get('currency')}" not in self.state.positions
                and holdings[str(a.get("currency"))] * float(a.get("avg_buy_price") or 0)
                >= self.exec_params.min_order_krw)
            for market, pos in self.state.positions.items():
                actual = holdings.get(market.split("-", 1)[1], 0.0)
                if actual < pos.qty - 1e-9:
                    logger.warning("장부 보정 %s: 엔진 수량 %.8f → 실제 잔고 %.8f", market, pos.qty, actual)
                    pos.cost_krw *= actual / pos.qty if pos.qty > 0 else 0.0
                    pos.qty = actual
            free_krw = self._free_krw(accounts)
            if self.settings.max_capital_krw > 0:
                self.state.cash_krw = min(self.state.cash_krw, free_krw)
            else:
                self.state.cash_krw = free_krw
        for market, pos in list(self.state.positions.items()):
            if pos.value(prices.get(market)) < self.exec_params.min_order_krw:
                logger.warning("관리 제외 %s: 평가금액이 최소 주문금액 미만 (매도 불가 잔량)", market)
                del self.state.positions[market]
        flow = self.state.equity(prices) - before
        if abs(flow) > max(1_000.0, before * 0.001):
            self.risk.shift_equity_history(self.state, flow)
            # %-포맷은 ',' 플래그를 지원하지 않아 f-string으로 먼저 문자열을 만든다.
            logger.info("외부 입출금 · 수동 거래 감지 %s → 서킷브레이커 기준 보정", f"{flow:+,.0f}원")
        self.save_state()
        return flow

    def _resolve_pending_orders(self) -> None:
        """응답을 못 받았던 주문을 확정해 장부에 반영."""
        if not self.state.pending_orders:
            return
        for _identifier, info, fill in self.executor.resolve_pending(self.state.pending_orders):
            if fill is None:
                continue
            if fill.is_buy:
                pos = apply_buy_fill(self.state, fill, float(info.get("atr") or 0.0),
                                     self.clock().isoformat(timespec="seconds"))
                self.risk.refresh_stop(pos)
                self._notify_fill(fill)
            else:
                pnl, pct = apply_sell_fill(self.state, fill, self.exec_params.min_order_krw)
                self._notify_fill(fill, pnl, pct)
        self.save_state()

    # ─── 일일 리밸런싱 ───

    def run_rebalance_cycle(self, force: bool = False) -> None:
        """유니버스 → 신호 → 국면 → 비중 → 주문 (매도 → 매수) → 손절가 갱신 → 요약 알림."""
        now = self.clock()
        today = now.astimezone(KST).date()
        st = self.state
        if self.risk.is_paused(st, now):
            logger.info("서킷브레이커 거래 중지 중 (%s 까지) — 리밸런싱 생략", st.paused_until)
            return
        if not force and st.last_rebalance_date == today.isoformat():
            return
        self.sync_with_exchange()
        p = self.params

        # 1) 유니버스 · 일봉
        held = list(st.positions)
        universe = self.data.select_universe(held)
        universe_markets = [u.market for u in universe]
        candles = self.data.get_daily_candles_bulk(dict.fromkeys(universe_markets + held + [p.regime_market]))
        if p.regime_market not in candles:
            raise RuntimeError(f"{p.regime_market} 일봉 조회 실패 — 리밸런싱 연기")

        # 2) 국면 · 신호
        regime = detect_regime(candles[p.regime_market]["close"], p)
        self.risk.prune_cooldowns(st, today)
        signals: dict[str, int] = {}
        reasons: dict[str, str] = {}
        for market in dict.fromkeys(universe_markets + held):
            if market not in candles:
                logger.warning("일봉 없음 %s — 이번 리밸런싱에서 제외 (보유 중이면 유지)", market)
                continue
            result = generate_signal(market, candles[market], p)
            signal, reasons[market] = result.signal, result.reason
            if market not in universe_markets:
                signal, reasons[market] = 0, "유니버스 제외(유의종목·유동성 부족)"
            elif signal == 1 and self.risk.in_cooldown(st, market, today):
                signal, reasons[market] = 0, "손절 후 재진입 대기"
            signals[market] = signal
            logger.info("신호 %s = %d (%s)", market, signal, reasons[market])

        # 3) 목표 비중
        alloc = allocate(signals, build_returns(candles, signals), regime.target_vol, p)
        prices = self.data.get_current_prices(signals)
        for market, price in prices.items():
            if market in st.positions:
                st.positions[market].last_price = price
        equity = st.equity(prices)
        targets = {m: alloc.weights.get(m, 0.0) * equity for m in signals}
        threshold = max(self.exec_params.min_order_krw, p.min_weight_delta * equity)
        trades = failures = 0

        # 4) 매도: 신호 반전 · 유니버스 제외 청산, 비중 초과분 축소
        for market, pos in list(st.positions.items()):
            if market not in signals or market not in prices:
                continue
            current, target = pos.qty * prices[market], targets.get(market, 0.0)
            if signals[market] == 0 or target < self.exec_params.min_order_krw:
                volume = pos.qty
                reason = (f"청산: {reasons[market]}" if signals[market] == 0
                          else "청산: 목표 금액이 최소 주문금액 미만 (변동성 편입 기준 미달 등)")
            elif current - target >= threshold:
                volume = (current - target) / prices[market]
                reason = f"비중 축소 {current / equity:.1%} → {target / equity:.1%}"
            else:
                continue
            fill = self.executor.sell(market, volume, reason=reason)
            if fill is None:
                failures += 1
                continue
            pnl, pct = apply_sell_fill(st, fill, self.exec_params.min_order_krw)
            self.save_state()
            self._notify_fill(fill, pnl, pct)
            trades += 1

        # 5) 매수: 신규 진입(최소 주문금액 이상이면 항상) · 비중 확대(1%p 이상) — 현금 부족 시 비례 축소
        wanted: list[tuple[str, float]] = []
        for market, target in sorted(targets.items(), key=lambda kv: -kv[1]):
            if target <= 0 or market not in prices:
                continue
            pos = st.positions.get(market)
            need = target - (pos.qty * prices[market] if pos else 0.0)
            if need >= (self.exec_params.min_order_krw if pos is None else threshold):
                wanted.append((market, need))
        budget = max(0.0, st.cash_krw / (1 + self.exec_params.fee_rate) * 0.999)
        total_need = sum(need for _, need in wanted)
        factor = min(1.0, budget / total_need) if total_need > 0 else 0.0
        entered: set[str] = set()
        for market, need in wanted:
            amount = need * factor
            atr_now = float(atr(candles[market], p.atr_period).iloc[-1])
            if amount < self.exec_params.min_order_krw or not math.isfinite(atr_now) or atr_now <= 0:
                continue
            is_new = market not in st.positions
            reason = (f"추세 진입 ({reasons[market]})" if is_new
                      else f"비중 확대 → {targets[market] / equity:.1%}")
            fill = self.executor.buy(market, amount, available_krw=st.cash_krw, reason=reason,
                                     context={"atr": atr_now})
            if fill is None:
                failures += 1
                continue
            pos = apply_buy_fill(st, fill, atr_now, now.isoformat(timespec="seconds"))
            self.risk.refresh_stop(pos)
            if is_new:
                entered.add(market)
            self.save_state()
            self._notify_fill(fill)
            trades += 1

        # 6) 손절가 갱신 (최고 종가 · 최신 ATR 반영, 이번에 진입한 종목은 진입가 기준 유지)
        for market, pos in st.positions.items():
            if market in entered or market not in candles:
                continue
            frame = candles[market]
            pos.highest_close = max(pos.highest_close, float(frame["close"].iloc[-1]))
            self.risk.refresh_stop(pos, float(atr(frame, p.atr_period).iloc[-1]))

        st.last_rebalance_date = today.isoformat()
        st.last_regime = regime.regime.value
        self._retry_rebalance_at = None
        self.save_state()

        equity_after = st.equity(prices)
        notes = [f"⏸ 재진입 대기: {', '.join(sorted(st.cooldowns))}"] if st.cooldowns else []
        self._notify(format_rebalance(
            mode_label=self.settings.mode_label, now_kst=now.astimezone(KST),
            regime_label=regime.regime.label, btc_close=regime.close, btc_sma=regime.sma,
            target_vol=regime.target_vol, portfolio_vol=alloc.portfolio_vol, scale=alloc.scale,
            universe_size=len(universe_markets), long_count=sum(1 for s in signals.values() if s == 1),
            weights=alloc.weights, names=self.data.market_names, cash_weight=alloc.cash_weight,
            equity=equity_after, realized_pnl=st.realized_pnl_krw, trades=trades, failures=failures,
            notes=notes))
        logger.info("리밸런싱 완료: 국면=%s σ_p=%.1f%% scale=%.2f 투자비중=%.1f%% 체결 %d건 실패 %d건",
                    regime.regime.value, alloc.portfolio_vol * 100, alloc.scale,
                    alloc.invested_weight * 100, trades, failures)

    # ─── 리스크 점검 ───

    def run_risk_cycle(self) -> None:
        """장부 동기화 → 총자산 기록 → 서킷브레이커 → ATR 손절."""
        now = self.clock()
        st = self.state
        if self.risk.release_expired_pause(st, now):
            self._notify(f"▶️ [{self.settings.mode_label}] 서킷브레이커 해제 — 거래를 재개합니다.")
        prices = self.data.get_current_prices(st.positions)
        self.sync_with_exchange(prices)
        for market, price in prices.items():
            if market in st.positions:
                st.positions[market].last_price = price
        equity = st.equity(prices)

        if self.risk.is_paused(st, now):
            if st.positions:   # 청산이 덜 된 포지션이 있으면 계속 정리
                self._liquidate_all("서킷브레이커 청산(재시도)")
            self.save_state()
            return

        self.risk.record_equity(st, now, equity)
        check = self.risk.check_breaker(st, now, equity)
        if check.triggered:
            until = self.risk.trip_breaker(st, now)
            self.save_state()
            self._notify(
                f"🚨 [{self.settings.mode_label}] 서킷브레이커 발동\n"
                f"24시간 최고 총자산 {fmt_krw(check.peak)} → 현재 {fmt_krw(equity)} ({-check.drawdown:.2%})\n"
                f"보유 포지션 전량 청산, {until.astimezone(KST):%Y-%m-%d %H:%M} KST 까지 거래 중지")
            self._liquidate_all("서킷브레이커 청산")
            self.save_state()
            return

        today = now.astimezone(KST).date()
        for trig in self.risk.check_stops(st.positions, prices):
            self.risk.register_stop(st, trig.market, today)
            pos = st.positions[trig.market]
            reason = (f"ATR {trig.kind} 손절 (현재가 {fmt_price(trig.price)} < 손절가 "
                      f"{fmt_price(trig.stop_price)})")
            fill = self.executor.sell(trig.market, pos.qty, reason=reason, urgent=True)
            if fill is None:
                self._alert_throttled(f"stop:{trig.market}", f"⚠️ [{self.settings.mode_label}] 손절 주문 미체결 "
                                                             f"{trig.market} — 다음 점검에서 재시도")
                continue
            pnl, pct = apply_sell_fill(st, fill, self.exec_params.min_order_krw)
            self.save_state()
            self._notify_fill(fill, pnl, pct)
        self.save_state()

    def _liquidate_all(self, reason: str) -> None:
        """보유 포지션 전량 긴급 매도."""
        for market, pos in list(self.state.positions.items()):
            fill = self.executor.sell(market, pos.qty, reason=reason, urgent=True)
            if fill is None:
                logger.error("청산 실패 %s — 다음 점검에서 재시도", market)
                continue
            pnl, pct = apply_sell_fill(self.state, fill, self.exec_params.min_order_krw)
            self.save_state()
            self._notify_fill(fill, pnl, pct)

    # ─── 시작 · 종료 ───

    def startup_check(self) -> None:
        """시작 시: 종목명 로드 + (실거래) 미확정 주문 확정 · 잔고 대조."""
        self.data.refresh_market_names()
        self.sync_with_exchange()

    def startup_message(self) -> str:
        """시작 알림."""
        s, p = self.settings, self.params
        st = self.state
        text = (f"🚀 [{s.mode_label}] 추세추종 엔진 시작\n"
                f"유니버스: 거래대금 상위 {p.universe_size} · 신호: EMA{p.ema_fast}/{p.ema_slow} + TSMOM{p.tsmom_lookback}\n"
                f"목표 변동성: 강세 {p.target_vol_bullish:.0%} / 경계 {p.target_vol_cautious:.0%}\n"
                f"리밸런싱: 매일 {s.rebalance_hour_kst:02d}:{s.rebalance_minute_kst:02d} KST · "
                f"리스크 점검: {s.risk_check_interval_min}분마다\n"
                f"운용 현금: {fmt_krw(st.cash_krw)} · 보유 {len(st.positions)}종목")
        if self._external_holdings:
            text += (f"\n엔진 관리 밖 보유 코인: {', '.join(self._external_holdings)} "
                     f"(엔진은 이 코인을 매도하지 않습니다)")
        return text
