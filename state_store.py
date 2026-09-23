"""
state_store.py — 엔진 상태(장부) 저장 · 복원

엔진은 자신이 연 포지션과 운용 현금을 장부(state_<mode>.json)로 관리한다.
  · 계정에 원래 있던 코인(수동 매수 등)은 건드리지 않는다 — 엔진이 산 수량만 매도한다.
  · 모의투자와 실거래 장부는 파일이 분리되어 섞이지 않는다.
  · 저장은 임시 파일에 쓴 뒤 os.replace 로 교체(원자적 저장)해 전원 차단에도 파일이 깨지지 않는다.
  · 주문 직전에 pending_orders 에 기록(write-ahead)해 두고, 응답을 못 받은 주문은
    재시작 · 다음 사이클에 identifier 로 조회해 장부에 반영한다.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping

from execution_engine import Fill

STATE_VERSION = 1
QTY_DECIMALS = 8   # 업비트 수량 정밀도 — 부동소수점 오차가 '먼지' 잔량으로 남지 않도록 장부 수량을 맞춘다


class StateCorruptedError(RuntimeError):
    """상태 파일을 읽을 수 없음 — 장부 유실을 막기 위해 엔진을 시작하지 않는다."""


@dataclass
class Position:
    """엔진이 보유한 포지션."""

    market: str
    qty: float
    entry_price: float        # 평균 체결가 (수수료 제외)
    cost_krw: float           # 매수 원가 = 체결금액 + 수수료 (실현손익 계산용)
    entry_atr: float          # 진입 시점 ATR (하드 손절 기준)
    stop_price: float         # 현재 손절가 (올라가기만 함)
    highest_close: float      # 진입 후 최고 종가 (트레일링 기준)
    entry_time: str
    last_price: float = 0.0   # 마지막으로 확인한 현재가 (시세 조회 실패 시 평가용)

    def value(self, price: float | None = None) -> float:
        """평가금액."""
        return self.qty * (price or self.last_price or self.entry_price)


@dataclass
class EngineState:
    """엔진 장부 + 리스크 상태."""

    mode: str
    cash_krw: float
    positions: dict[str, Position] = field(default_factory=dict)
    equity_history: list[list[Any]] = field(default_factory=list)   # [ISO 시각, 총자산]
    paused_until: str | None = None                                  # 서킷브레이커 해제 시각 (UTC ISO)
    last_rebalance_date: str | None = None                           # 마지막 리밸런싱 날짜 (KST)
    cooldowns: dict[str, str] = field(default_factory=dict)          # 마켓 → 손절 날짜 (KST)
    pending_orders: dict[str, dict[str, Any]] = field(default_factory=dict)  # identifier → 주문 정보
    realized_pnl_krw: float = 0.0
    last_regime: str | None = None
    created_at: str = ""
    updated_at: str = ""
    version: int = STATE_VERSION

    def equity(self, prices: Mapping[str, float] | None = None) -> float:
        """총자산 = 운용 현금 + Σ 보유수량 × 현재가 (현재가가 없으면 마지막 확인 가격)."""
        prices = prices or {}
        return self.cash_krw + sum(pos.value(prices.get(m)) for m, pos in self.positions.items())

    def to_dict(self) -> dict[str, Any]:
        """JSON 직렬화용 dict."""
        data = asdict(self)
        data["positions"] = {m: asdict(p) for m, p in self.positions.items()}
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EngineState":
        """dict → EngineState."""
        values = dict(data)
        values["positions"] = {m: Position(**p) for m, p in (data.get("positions") or {}).items()}
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in values.items() if k in known})


class StateStore:
    """상태 파일 입출력."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> EngineState | None:
        """상태 파일을 읽는다. 파일이 없으면 None, 손상됐으면 StateCorruptedError."""
        if not self.path.exists():
            return None
        try:
            with self.path.open(encoding="utf-8") as fh:
                return EngineState.from_dict(json.load(fh))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise StateCorruptedError(
                f"상태 파일을 읽을 수 없습니다: {self.path} ({exc}). "
                "파일을 확인·복구한 뒤 다시 실행하세요 (삭제하면 장부가 초기화됩니다)."
            ) from exc

    def save(self, state: EngineState) -> None:
        """원자적 저장: 임시 파일 기록 → fsync → os.replace."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state.to_dict(), fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


# ═══════════════════════════════════════════════════════
# 장부 반영
# ═══════════════════════════════════════════════════════

def apply_buy_fill(state: EngineState, fill: Fill, atr_value: float, now_iso: str) -> Position:
    """
    매수 체결 반영: 현금 −(체결금액+수수료), 수량·원가 증가, 평균 진입가 갱신.
    손절가는 호출자가 risk_manager 로 계산해 설정한다 (신규 포지션은 0 으로 시작).
    """
    cost = fill.funds + fill.fee
    state.cash_krw -= cost
    pos = state.positions.get(fill.market)
    if pos is None:
        pos = Position(market=fill.market, qty=round(fill.volume, QTY_DECIMALS), entry_price=fill.avg_price,
                       cost_krw=cost, entry_atr=atr_value, stop_price=0.0,
                       highest_close=fill.avg_price, entry_time=now_iso, last_price=fill.avg_price)
        state.positions[fill.market] = pos
        return pos
    new_qty = round(pos.qty + fill.volume, QTY_DECIMALS)
    pos.entry_price = (pos.entry_price * pos.qty + fill.avg_price * fill.volume) / new_qty
    pos.qty = new_qty
    pos.cost_krw += cost
    pos.entry_atr = atr_value
    pos.last_price = fill.avg_price
    return pos


def apply_sell_fill(state: EngineState, fill: Fill, dust_krw: float = 1.0) -> tuple[float, float]:
    """
    매도 체결 반영: 현금 +(체결금액−수수료), 원가를 수량 비율만큼 차감.
    반환: (실현손익, 수익률).
    남은 평가금액이 dust_krw(보통 최소 주문금액) 미만이면 더 팔 수 없는 잔량이므로 포지션을 닫는다.
    """
    pos = state.positions.get(fill.market)
    proceeds = fill.funds - fill.fee
    state.cash_krw += proceeds
    if pos is None or pos.qty <= 0:
        return 0.0, 0.0
    sold = min(fill.volume, pos.qty)
    cost_part = pos.cost_krw * (sold / pos.qty)
    pnl = proceeds - cost_part
    pos.qty = round(pos.qty - sold, QTY_DECIMALS)
    pos.cost_krw -= cost_part
    pos.last_price = fill.avg_price
    state.realized_pnl_krw += pnl
    if pos.qty * fill.avg_price < dust_krw:
        del state.positions[fill.market]
    return pnl, (pnl / cost_part if cost_part > 0 else 0.0)
