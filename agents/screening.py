"""
agents/screening.py
SCAN → FILTER → VERIFY 단계를 맡는 에이전트 3명.

사진 속 역할과의 대응 (DEX 밈코인 → 업비트 원화마켓으로 변환):
- Scanner   : 신규 토큰 탐색      → 원화마켓 전체에서 거래대금 상위 코인 탐색
- Rug Gate  : 스캠 필터          → 업비트 '투자유의/주의' 종목 제외
- LP Lock   : 유동성 안전성       → 호가 스프레드·호가 잔량(깊이) 검사
"""

from agents.base import Candidate, agent_log
from agents.config import AgentConfig
from agents.market_data import MarketData

# 업비트 '주의' 사유 중 매수 금지로 보는 항목
HARD_CAUTIONS = {
    "PRICE_FLUCTUATIONS",               # 가격 급등락
    "TRADING_VOLUME_SOARING",           # 거래량 급등 (가짜 거래량 의심)
    "DEPOSIT_AMOUNT_SOARING",           # 입금량 급등 (덤핑 대기 의심)
    "CONCENTRATION_OF_SMALL_ACCOUNTS",  # 소수 계정 집중 (스나이퍼 집중과 유사)
}


class ScannerAgent:
    """원화마켓 전체를 훑어 거래대금 상위 코인을 후보로 뽑는다."""

    name = "Scanner"

    def run(self, md: MarketData, cfg: AgentConfig) -> list[Candidate]:
        """거래대금 하한·과열 상한을 통과한 상위 N개 후보 반환."""
        markets = md.markets()
        snap = md.tickers_snapshot(list(markets.keys()))
        if snap.empty:
            agent_log("스캔 실패: 시세 없음", "ERROR")
            return []
        total = len(snap)
        snap = snap[snap["trade_value_24h"] >= cfg.min_trade_value_24h]
        snap = snap[snap["change_24h_pct"].abs() <= cfg.max_change_24h_pct]
        snap = snap.sort_values("trade_value_24h", ascending=False).head(cfg.scan_top_n)
        agent_log(f"[SCAN] 원화마켓 {total}개 중 {len(snap)}개 후보")
        return [Candidate(r.ticker, r.price, r.change_24h_pct, r.trade_value_24h)
                for r in snap.itertuples()]


class MarketWarningGate:
    """업비트 유의종목·주의 지정 코인을 걸러낸다 (Rug Gate 역할)."""

    name = "RugGate"

    def check(self, c: Candidate, md: MarketData) -> tuple[bool, str]:
        """통과 여부와 사유 반환."""
        info = md.markets().get(c.ticker, {})
        if info.get("warning"):
            return False, "투자유의 종목"
        bad = HARD_CAUTIONS.intersection(info.get("cautions", []))
        if bad:
            return False, f"투자주의: {', '.join(sorted(bad))}"
        return True, "유의/주의 없음"


class LiquidityGate:
    """호가 스프레드와 깊이로 유동성을 검사한다 (LP Lock 역할)."""

    name = "Liquidity"

    def check(self, c: Candidate, md: MarketData, cfg: AgentConfig) -> tuple[bool, str]:
        """스프레드가 좁고 호가가 충분히 두꺼우면 통과."""
        ob = md.orderbook(c.ticker)
        if not ob["asks"] or not ob["bids"]:
            return False, "호가 없음"
        ask, bid = ob["asks"][0][0], ob["bids"][0][0]
        spread_pct = (ask - bid) / bid * 100 if bid else 99
        depth = sum(p * q for p, q in ob["asks"][:5]) + sum(p * q for p, q in ob["bids"][:5])
        if spread_pct > cfg.max_spread_pct:
            return False, f"스프레드 {spread_pct:.2f}% 과다"
        if depth < cfg.min_depth_krw:
            return False, f"호가 깊이 {depth / 1e6:,.0f}백만원 부족"
        return True, f"스프레드 {spread_pct:.2f}%, 깊이 {depth / 1e6:,.0f}백만원"


def screen(md: MarketData, cfg: AgentConfig) -> tuple[list[Candidate], list[dict]]:
    """
    스캔 → 필터 → 검증 실행.
    반환: (통과 후보 목록, 탈락 기록 목록)
    """
    scanner, rug, liq = ScannerAgent(), MarketWarningGate(), LiquidityGate()
    passed, rejected = [], []
    for c in scanner.run(md, cfg):
        ok, why = rug.check(c, md)
        if ok:
            ok, why = liq.check(c, md, cfg)
        if ok:
            passed.append(c)
        else:
            rejected.append({"ticker": c.ticker, "reason": why})
    agent_log(f"[FILTER/VERIFY] 통과 {len(passed)}개, 탈락 {len(rejected)}개")
    return passed, rejected
