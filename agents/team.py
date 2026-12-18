"""
agents/team.py
에이전트 팀 전체 파이프라인을 한 사이클 실행한다.

  1. EXIT   : 보유 포지션 먼저 점검 (손절/분할 익절/트레일링)
  2. SCAN   : Scanner
  3. FILTER : RugGate(유의종목) → Liquidity(호가)
  4. DEBATE : Volume · Whales · Trend · VWAP · Regime 의견 → Coordinator 합의
  5. TRADE  : Sizer 가 금액 결정 → Executor 실행
"""

from agents import analysts
from agents.base import agent_log
from agents.config import AgentConfig
from agents.coordinator import decide_all
from agents.executor import Executor
from agents.market_data import MarketData
from agents.risk import SizerAgent, ExitAgent
from agents.screening import screen

TEAM_ROSTER = [
    ("Scanner", "SCAN", "원화마켓 거래대금 상위 코인 탐색"),
    ("RugGate", "FILTER", "업비트 투자유의·주의 종목 제외"),
    ("Liquidity", "VERIFY", "호가 스프레드·깊이 검사"),
    ("Volume", "DEBATE", "거래량 급증 + 가짜 거래량 감지"),
    ("Whales", "DEBATE", "1천만원 이상 대형 체결 매수/매도 우위"),
    ("Trend", "DEBATE", "이동평균 정배열 + RSI 과열"),
    ("VWAP", "DEBATE", "급락 후 VWAP 회복 신호"),
    ("Regime", "DEBATE", "비트코인 추세로 시장 분위기 판단"),
    ("Sizer", "TRADE", "손절폭 기준 포지션 크기 계산"),
    ("Exit", "TRADE", "8% 손절 · 분할 익절 · 트레일링 스탑"),
]


def run_cycle(cfg: AgentConfig, executor: Executor, md: MarketData | None = None) -> dict:
    """
    한 사이클 실행 후 결과 요약 dict 반환.
    반환: {exits, candidates, rejected, buys, equity, cash, positions}
    """
    md = md or MarketData()
    report = {"exits": [], "candidates": [], "rejected": [], "buys": []}

    # 1. EXIT — 보유 코인부터 관리
    exit_agent = ExitAgent()
    held = list(executor.positions.keys())
    prices = {}
    if held:
        snap = md.tickers_snapshot(held)
        prices = dict(zip(snap["ticker"], snap["price"])) if not snap.empty else {}
    for t in held:
        price = prices.get(t)
        pos = executor.positions.get(t)
        if not price or not pos:
            continue
        qty, why = exit_agent.decide(pos, price, cfg)
        if qty > 0 and executor.sell(t, qty, price, why):
            report["exits"].append({"ticker": t, "reason": why})
    executor.save()

    # 2~3. SCAN / FILTER / VERIFY
    cands, rejected = screen(md, cfg)
    report["rejected"] = rejected

    # 4. DEBATE
    btc = md.ohlcv("KRW-BTC", cfg.candle_interval, 120)
    regime = analysts.regime_opinion(btc)
    for c in cands:
        df = md.ohlcv(c.ticker, cfg.candle_interval, 120)
        c.opinions = [
            analysts.volume_opinion(df),
            analysts.whale_opinion(md.trades(c.ticker)),
            analysts.trend_opinion(df),
            analysts.vwap_opinion(df),
            regime,
        ]
    cands = decide_all(cands, cfg)
    report["candidates"] = [{
        "ticker": c.ticker, "price": c.price, "score": round(c.final_score, 3),
        "decision": c.decision, "reason": c.decision_reason,
        "opinions": {o.agent: f"{o.score:+.2f} {o.reason}" for o in c.opinions},
    } for c in cands]

    # 5. TRADE
    sizer = SizerAgent()
    for c in cands:
        if c.decision != "BUY":
            continue
        if len(executor.positions) >= cfg.max_open_positions:
            agent_log(f"최대 보유 종목 수({cfg.max_open_positions}) 도달 → 추가 매수 중단")
            break
        if c.ticker in executor.positions:
            continue
        prices[c.ticker] = c.price
        krw = sizer.size(executor.equity(prices), executor.available_cash(), c.final_score, cfg)
        if krw and executor.buy(c.ticker, krw, c.price, c.decision_reason):
            report["buys"].append({"ticker": c.ticker, "krw": krw})

    report["cash"] = executor.available_cash()
    report["equity"] = executor.equity(prices)
    report["positions"] = {t: p.to_dict() for t, p in executor.positions.items()}
    agent_log(f"[사이클 종료] 청산 {len(report['exits'])}건, 매수 {len(report['buys'])}건, "
              f"평가자산 {report['equity']:,.0f}원 ({'실거래' if executor.live else '모의'})")
    return report
