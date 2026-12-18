"""
agents/backtest.py
백테스트 부서. 업비트 원화마켓 과거 캔들로 '실제 에이전트 팀 로직'을 그대로 돌려 본다.

라이브와 같은 코드를 쓴다:
  분석 에이전트(Volume·Trend·VWAP·Regime) → Coordinator 규칙 합의 → Sizer → Exit

과거 데이터가 없어 백테스트에서 빠지는 것 (결과 해석 시 주의):
  - Whales(체결 틱), Liquidity(과거 호가), RugGate(과거 유의종목 이력)
  - LLM 2차 검토 (비용·재현성 문제로 규칙만 사용)
  - 종목 목록은 '현재' 거래대금 상위 → 상장폐지 코인이 빠지는 생존 편향이 있음

체결 가정 (보수적으로):
  - 신호는 마감된 봉 기준, 매수는 그 봉 종가 + 슬리피지
  - 손절은 봉 저가가 손절가에 닿으면 손절가 - 슬리피지 (같은 봉에서 익절·손절 둘 다면 손절 우선)
  - 수수료 0.05% (업비트 원화마켓) 매수·매도 모두
"""

import math
import time
from dataclasses import dataclass, field

import pandas as pd
import pyupbit

from agents import analysts
from agents.base import Candidate, agent_log
from agents.config import AgentConfig
from agents.coordinator import rule_decide
from agents.risk import ExitAgent, Position, SizerAgent, FEE_RATE

WINDOW = 120  # 분석 에이전트가 보는 과거 봉 수 (라이브와 동일)


@dataclass
class BacktestResult:
    """백테스트 결과."""
    equity: pd.Series
    trades: list = field(default_factory=list)  # 청산 기록 (부분 청산 포함)
    metrics: dict = field(default_factory=dict)


def load_history(tickers: list[str], interval: str, count: int) -> dict:
    """
    업비트 캔들을 받아 {ticker: DataFrame} 반환 (pyupbit, 진행 중 봉 제외).
    count 가 200 을 넘으면 pyupbit 가 알아서 나눠 받는다.
    """
    out = {}
    for t in tickers:
        try:
            df = pyupbit.get_ohlcv(t, interval=interval, count=count + 1, period=0.15)
            if df is not None and len(df) > WINDOW + 10:
                out[t] = df.iloc[:-1]
        except Exception as e:
            agent_log(f"백테스트 캔들 조회 실패({t}): {e}", "ERROR", "백테스트")
        time.sleep(0.1)
    return out


def top_krw_tickers(n: int) -> list[str]:
    """현재 24시간 거래대금 상위 n개 원화마켓 코인 (KRW-BTC 포함)."""
    from agents.market_data import MarketData
    md = MarketData()
    snap = md.tickers_snapshot(list(md.markets().keys()))
    if snap.empty:
        return ["KRW-BTC"]
    tickers = snap.sort_values("trade_value_24h", ascending=False)["ticker"].head(n).tolist()
    return tickers if "KRW-BTC" in tickers else ["KRW-BTC"] + tickers[: n - 1]


def simulate(histories: dict, cfg: AgentConfig, start: int = 0, end: int | None = None,
             slippage_pct: float = 0.1) -> BacktestResult:
    """
    BTC 캔들 시간축을 기준으로 [start, end) 구간을 새 자금(cfg.paper_krw)으로 시뮬레이션.
    histories 에는 반드시 "KRW-BTC" 가 있어야 한다 (Regime 에이전트와 시간축).
    """
    btc = histories["KRW-BTC"]
    times = btc.index
    end = len(times) if end is None else min(end, len(times))
    start = max(start, WINDOW)
    pos_of = {t: pd.Series(range(len(df)), index=df.index) for t, df in histories.items()}
    slip = slippage_pct / 100

    cash, positions, closed = cfg.paper_krw, {}, []
    sizer, exiter = SizerAgent(), ExitAgent()
    eq_times, eq_vals = [], []

    for i in range(start, end):
        ts = times[i]
        bars = {}
        for t, df in histories.items():
            p = pos_of[t].get(ts)
            if p is not None and p >= WINDOW:
                bars[t] = (df, int(p))

        # 1) EXIT — 보유 포지션 (손절은 저가 기준, 나머지는 종가 기준)
        for t in list(positions):
            if t not in bars:
                continue
            df, p = bars[t]
            row, pos = df.iloc[p], positions[t]
            stop_px = pos.entry * (1 - cfg.stop_loss_pct / 100)
            if row["low"] <= stop_px:
                px = min(row["open"], stop_px) * (1 - slip)
                qty, why = pos.qty, f"손절 {(px / pos.entry - 1) * 100:.1f}%"
            else:
                px = row["close"] * (1 - slip)
                qty, why = exiter.decide(pos, row["close"], cfg)
            if qty > 0:
                qty = min(qty, pos.qty)
                cash += qty * px * (1 - FEE_RATE)
                closed.append({"time": ts, "ticker": t, "qty": qty, "entry": pos.entry, "exit": px,
                               "pnl": (px * (1 - FEE_RATE) - pos.entry * (1 + FEE_RATE)) * qty, "reason": why})
                pos.qty -= qty
                if "분할" in why:
                    pos.partial_taken = True
                if pos.qty * px < cfg.min_order_krw:
                    positions.pop(t)

        # 2) DEBATE — 미보유 코인 평가 (Whales 는 과거 데이터 없어 제외)
        regime = analysts.regime_opinion(btc.iloc[i - WINDOW + 1: i + 1])
        cands = []
        if not regime.veto and len(positions) < cfg.max_open_positions:
            for t, (df, p) in bars.items():
                if t in positions:
                    continue
                w = df.iloc[p - WINDOW + 1: p + 1]
                c = Candidate(t, float(w["close"].iloc[-1]), 0.0, 0.0)
                c.opinions = [analysts.volume_opinion(w), analysts.trend_opinion(w),
                              analysts.vwap_opinion(w), regime]
                if rule_decide(c, cfg).decision == "BUY":
                    cands.append(c)

        # 3) TRADE — 점수 높은 순 매수
        held_val = sum(pp.qty * bars[t][0]["close"].iloc[bars[t][1]] if t in bars else pp.qty * pp.entry
                       for t, pp in positions.items())
        for c in sorted(cands, key=lambda x: x.final_score, reverse=True):
            if len(positions) >= cfg.max_open_positions:
                break
            krw = sizer.size(cash + held_val, cash, c.final_score, cfg)
            if not krw:
                continue
            px = c.price * (1 + slip)
            qty = krw * (1 - FEE_RATE) / px
            cash -= krw
            positions[c.ticker] = Position(c.ticker, qty, px, px, False, str(ts))
            held_val += krw

        # 평가자산 기록 (종가)
        val = cash + sum(pp.qty * (bars[t][0]["close"].iloc[bars[t][1]] if t in bars else pp.entry)
                         for t, pp in positions.items())
        eq_times.append(ts)
        eq_vals.append(val)

    equity = pd.Series(eq_vals, index=eq_times, dtype=float)
    res = BacktestResult(equity, closed)
    bench = btc["close"].iloc[start:end]
    res.metrics = compute_metrics(equity, closed, bench, cfg.paper_krw)
    return res


def compute_metrics(equity: pd.Series, trades: list, bench: pd.Series, initial: float) -> dict:
    """수익률·최대낙폭·승률·손익비·BTC 보유 대비 성과."""
    if equity.empty:
        return {"bars": 0, "trades": 0}
    ret = (equity.iloc[-1] / initial - 1) * 100
    dd = ((equity / equity.cummax()) - 1).min() * 100
    pnls = [t["pnl"] for t in trades]
    wins, losses = [p for p in pnls if p > 0], [p for p in pnls if p <= 0]
    gross_loss = -sum(losses)
    pf = (sum(wins) / gross_loss) if gross_loss > 0 else (math.inf if wins else 0.0)
    bench_ret = (bench.iloc[-1] / bench.iloc[0] - 1) * 100 if len(bench) > 1 else 0.0
    return {
        "bars": len(equity),
        "start": str(equity.index[0]), "end": str(equity.index[-1]),
        "return_pct": round(ret, 2),
        "max_drawdown_pct": round(dd, 2),
        "trades": len(pnls),
        "win_rate_pct": round(len(wins) / len(pnls) * 100, 1) if pnls else 0.0,
        "profit_factor": round(pf, 2) if pf != math.inf else 999.0,
        "avg_win_krw": round(sum(wins) / len(wins)) if wins else 0,
        "avg_loss_krw": round(sum(losses) / len(losses)) if losses else 0,
        "btc_hold_return_pct": round(bench_ret, 2),
    }
