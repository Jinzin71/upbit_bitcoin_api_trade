"""
agents/base.py
에이전트 공통 자료형과 로그 헬퍼.
"""

from dataclasses import dataclass, field


@dataclass
class Opinion:
    """
    분석 에이전트 한 명의 의견.

    score: -1.0(강한 매도/회피) ~ +1.0(강한 매수)
    veto:  True 면 점수와 상관없이 매수 금지 (예: 유의종목)
    """
    agent: str
    score: float
    reason: str
    veto: bool = False
    data: dict = field(default_factory=dict)


@dataclass
class Candidate:
    """스캐너가 넘기는 매수 후보 코인."""
    ticker: str
    price: float
    change_24h_pct: float
    trade_value_24h: float
    opinions: list = field(default_factory=list)
    final_score: float = 0.0
    decision: str = "HOLD"  # BUY / HOLD / REJECT
    decision_reason: str = ""


def agent_log(message: str, level: str = "INFO", feature: str = "에이전트 팀"):
    """
    utils.logger.log 로 기록한다. Streamlit 밖(CLI)에서 실패하면 print 로 대체.
    """
    try:
        from utils.logger import log
        log(message, level, feature)
    except Exception:
        print(f"[{level}] [{feature}] {message}")


def clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    """값을 [low, high] 범위로 자른다."""
    return max(low, min(high, value))
