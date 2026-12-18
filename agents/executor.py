"""
agents/executor.py
TRADE 단계. 결정된 매수/매도를 실행하고 포지션을 파일에 저장한다.

- 모의거래(기본): 가상 원화 잔고로 체결을 흉내낸다 (수수료 0.05% 반영).
- 실거래: utils/upbit_api.py 의 pyupbit 시장가 주문 함수 사용.
상태 파일: logs/agent_state_paper.json 또는 logs/agent_state_live.json
"""

import json
import os
import time
from datetime import datetime

from agents.base import agent_log
from agents.config import AgentConfig
from agents.risk import Position, FEE_RATE

STATE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")


class Executor:
    """주문 실행 + 포지션 장부."""

    def __init__(self, cfg: AgentConfig, live: bool = False, upbit=None):
        """
        live=True 는 cfg.live_trading_enabled 도 True 이고 upbit 객체가 있고,
        현재 설정으로 백테스트 검증에 합격했을 때만 허용 (agents/validation.live_gate).
        """
        from agents.validation import live_gate
        self.cfg = cfg
        self.live = bool(live and cfg.live_trading_enabled and upbit is not None)
        if live and not self.live:
            agent_log("실거래 요청됐지만 AGENT_LIVE_TRADING=true 또는 API 키가 없어 모의거래로 실행", "WARNING")
        self.gate_reason = ""
        if self.live:
            ok, self.gate_reason = live_gate(cfg)
            if not ok:
                self.live = False
                agent_log(f"실거래 관문 차단 → 모의거래로 실행: {self.gate_reason}", "WARNING")
        self.upbit = upbit
        self.path = os.path.join(STATE_DIR, f"agent_state_{'live' if self.live else 'paper'}.json")
        self.cash = cfg.paper_krw
        self.positions: dict[str, Position] = {}
        self.trades: list[dict] = []
        self._load()

    # ── 상태 저장/복원 ──
    def _load(self):
        """상태 파일이 있으면 불러온다."""
        try:
            with open(self.path, encoding="utf-8") as f:
                s = json.load(f)
            self.cash = float(s.get("cash", self.cash))
            self.positions = {k: Position(**v) for k, v in s.get("positions", {}).items()}
            self.trades = s.get("trades", [])
        except FileNotFoundError:
            pass
        except Exception as e:
            agent_log(f"상태 파일 읽기 실패: {e}", "ERROR")

    def save(self):
        """현재 상태를 파일에 저장."""
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({"cash": self.cash,
                           "positions": {k: p.to_dict() for k, p in self.positions.items()},
                           "trades": self.trades[-500:]}, f, ensure_ascii=False, indent=2)
        except Exception as e:
            agent_log(f"상태 파일 저장 실패: {e}", "ERROR")

    # ── 조회 ──
    def available_cash(self) -> float:
        """매수에 쓸 수 있는 원화."""
        if self.live:
            from utils.upbit_api import get_balance_krw
            return get_balance_krw(self.upbit)
        return self.cash

    def equity(self, prices: dict) -> float:
        """현금 + 보유 코인 평가액."""
        held = sum(p.qty * prices.get(t, p.entry) for t, p in self.positions.items())
        return self.available_cash() + held

    # ── 주문 ──
    def buy(self, ticker: str, krw: float, price: float, reason: str) -> bool:
        """시장가 매수. 이미 보유 중이면 물타기 금지로 건너뜀."""
        if ticker in self.positions or krw < self.cfg.min_order_krw:
            return False
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if self.live:
            from utils.upbit_api import buy_market_order
            res = buy_market_order(self.upbit, ticker, krw)
            if not res or "error" in res:
                return False
            time.sleep(1.0)
            qty = float(self.upbit.get_balance(ticker) or 0)
            entry = float(self.upbit.get_avg_buy_price(ticker) or price)
            if qty <= 0:
                agent_log(f"매수 후 잔고 확인 실패: {ticker}", "ERROR")
                return False
        else:
            qty = krw * (1 - FEE_RATE) / price
            entry = price
            self.cash -= krw
        self.positions[ticker] = Position(ticker, qty, entry, entry, False, now)
        self._record("BUY", ticker, qty, entry, krw, reason)
        return True

    def sell(self, ticker: str, qty: float, price: float, reason: str) -> bool:
        """시장가 매도 (전량 또는 일부)."""
        pos = self.positions.get(ticker)
        if not pos or qty <= 0:
            return False
        qty = min(qty, pos.qty)
        if qty * price < self.cfg.min_order_krw:  # 남은 양이 최소 주문 미만이면 전량
            qty = pos.qty
        if self.live:
            from utils.upbit_api import sell_market_order
            res = sell_market_order(self.upbit, ticker, qty)
            if not res or "error" in res:
                return False
        else:
            self.cash += qty * price * (1 - FEE_RATE)
        pnl_krw = (price - pos.entry) * qty
        pos.qty -= qty
        if "분할" in reason:
            pos.partial_taken = True
        if pos.qty * price < self.cfg.min_order_krw:
            self.positions.pop(ticker, None)
        self._record("SELL", ticker, qty, price, qty * price, f"{reason} (손익 {pnl_krw:+,.0f}원)")
        return True

    def _record(self, side: str, ticker: str, qty: float, price: float, krw: float, reason: str):
        """체결 기록 + 로그."""
        mode = "실거래" if self.live else "모의"
        self.trades.append({"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "mode": mode,
                            "side": side, "ticker": ticker, "qty": qty, "price": price,
                            "krw": round(krw), "reason": reason})
        agent_log(f"[{mode} {side}] {ticker} {qty:.8f}개 @ {price:,.2f} ({krw:,.0f}원) - {reason}",
                  "ORDER", "에이전트 매매")
        self.save()
