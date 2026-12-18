"""
agents/risk.py
Sizer(포지션 크기)와 Exit(청산) 에이전트.

사진 속 규칙을 그대로 옮김:
- 레버리지 없는 현물만
- 개별 손절 8% (물타기 금지: 이미 보유한 코인은 추가 매수하지 않음)
- 급등 시 일부 익절하고 나머지는 트레일링 스탑으로 보유
"""

from dataclasses import dataclass, asdict

from agents.config import AgentConfig

FEE_RATE = 0.0005  # 업비트 원화마켓 수수료 0.05%


@dataclass
class Position:
    """보유 포지션."""
    ticker: str
    qty: float
    entry: float
    peak: float
    partial_taken: bool = False
    opened_at: str = ""

    def to_dict(self) -> dict:
        """JSON 저장용 dict."""
        return asdict(self)


class SizerAgent:
    """1회 손실이 자산의 risk_per_trade_pct% 를 넘지 않도록 매수 금액을 정한다."""

    name = "Sizer"

    def size(self, equity: float, cash: float, score: float, cfg: AgentConfig) -> float:
        """
        매수할 원화 금액 반환 (최소 주문금액 미만이면 0).
        손절폭 기준 위험금액 → 최대 비중·가용 현금 한도로 자르고, 합의 점수로 0.5~1배 조절.
        """
        if equity <= 0 or cfg.stop_loss_pct <= 0:
            return 0.0
        risk_krw = equity * cfg.risk_per_trade_pct / 100
        krw = risk_krw / (cfg.stop_loss_pct / 100)
        krw = min(krw, equity * cfg.max_position_pct / 100)
        krw *= 0.5 + 0.5 * max(0.0, min(1.0, score))
        krw = min(krw, cash / (1 + FEE_RATE))
        return float(int(krw)) if krw >= cfg.min_order_krw else 0.0


class ExitAgent:
    """보유 포지션마다 손절 / 분할 익절 / 트레일링 스탑을 판단한다."""

    name = "Exit"

    def decide(self, pos: Position, price: float, cfg: AgentConfig) -> tuple[float, str]:
        """
        (매도할 수량, 사유) 반환. 매도하지 않으면 (0, "").
        호출 전에 pos.peak 를 최신 가격으로 갱신해 둔다.
        """
        pos.peak = max(pos.peak, price)
        pnl = (price / pos.entry - 1) * 100
        if pnl <= -cfg.stop_loss_pct:
            return pos.qty, f"손절 {pnl:.1f}%"
        if not pos.partial_taken and pnl >= cfg.take_profit_pct:
            return pos.qty * cfg.take_profit_ratio, f"분할 익절 {pnl:.1f}%"
        trailing_armed = pos.partial_taken or (pos.peak / pos.entry - 1) * 100 >= cfg.trailing_stop_pct
        drawdown = (price / pos.peak - 1) * 100
        if trailing_armed and drawdown <= -cfg.trailing_stop_pct and pnl > 0:
            return pos.qty, f"트레일링 스탑 (고점 대비 {drawdown:.1f}%, 수익 {pnl:+.1f}%)"
        return 0.0, ""
