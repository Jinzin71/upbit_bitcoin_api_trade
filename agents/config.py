"""
agents/config.py
에이전트 팀 공통 설정. 모든 값은 .env 로 덮어쓸 수 있다.

안전 기본값:
- DRY_RUN(모의거래)이 기본이다. 실주문은 AGENT_LIVE_TRADING=true 와
  실행 시 --live 옵션이 둘 다 있어야만 나간다.
"""

import os
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv()


def _env_float(key: str, default: float) -> float:
    """환경 변수를 float 로 읽는다. 값이 없거나 잘못되면 기본값."""
    try:
        return float(os.getenv(key, default))
    except (TypeError, ValueError):
        return default


def _env_int(key: str, default: int) -> int:
    """환경 변수를 int 로 읽는다. 값이 없거나 잘못되면 기본값."""
    try:
        return int(os.getenv(key, default))
    except (TypeError, ValueError):
        return default


def _env_bool(key: str, default: bool) -> bool:
    """환경 변수를 bool 로 읽는다 (true/1/yes)."""
    val = os.getenv(key)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "y")


@dataclass
class AgentConfig:
    """에이전트 팀 파라미터 묶음."""

    # ── 스캔 / 필터 ──
    scan_top_n: int = field(default_factory=lambda: _env_int("AGENT_SCAN_TOP_N", 40))
    min_trade_value_24h: float = field(
        default_factory=lambda: _env_float("AGENT_MIN_TRADE_VALUE_24H", 5_000_000_000))  # 24h 거래대금 50억
    max_spread_pct: float = field(default_factory=lambda: _env_float("AGENT_MAX_SPREAD_PCT", 0.3))
    min_depth_krw: float = field(
        default_factory=lambda: _env_float("AGENT_MIN_DEPTH_KRW", 30_000_000))  # 호가 상위 5단 합계
    max_change_24h_pct: float = field(
        default_factory=lambda: _env_float("AGENT_MAX_CHANGE_24H_PCT", 25.0))  # 이미 폭등한 코인 추격 금지
    candle_interval: str = field(default_factory=lambda: os.getenv("AGENT_CANDLE_INTERVAL", "minute60"))

    # ── 토론(합의) ──
    regime_strict: int = field(default_factory=lambda: int(os.getenv("AGENT_REGIME_STRICT", "0")))  # 0 기본 / 1 BTC 이평 아래 매수 금지 / 2 이평 하락도 금지
    signal_set: str = field(default_factory=lambda: os.getenv("AGENT_SIGNAL_SET", "base"))  # base / rs_break / mom (백테스트 탐색용)
    buy_score_threshold: float = field(default_factory=lambda: _env_float("AGENT_BUY_SCORE", 0.35))
    min_agree_agents: int = field(default_factory=lambda: _env_int("AGENT_MIN_AGREE", 3))

    # ── 자금 / 리스크 ──
    risk_per_trade_pct: float = field(default_factory=lambda: _env_float("AGENT_RISK_PER_TRADE_PCT", 1.0))
    max_position_pct: float = field(default_factory=lambda: _env_float("AGENT_MAX_POSITION_PCT", 20.0))
    max_open_positions: int = field(default_factory=lambda: _env_int("AGENT_MAX_POSITIONS", 3))
    min_order_krw: float = 5_000  # 업비트 최소 주문 금액

    # ── 청산 (사진 속 규칙: 8% 손절, 트레일링, 분할 익절) ──
    stop_loss_pct: float = field(default_factory=lambda: _env_float("AGENT_STOP_LOSS_PCT", 8.0))
    trailing_stop_pct: float = field(default_factory=lambda: _env_float("AGENT_TRAILING_PCT", 5.0))
    take_profit_pct: float = field(default_factory=lambda: _env_float("AGENT_TAKE_PROFIT_PCT", 10.0))
    take_profit_ratio: float = field(default_factory=lambda: _env_float("AGENT_TAKE_PROFIT_RATIO", 0.5))

    # ── 실행 ──
    live_trading_enabled: bool = field(default_factory=lambda: _env_bool("AGENT_LIVE_TRADING", False))
    paper_krw: float = field(default_factory=lambda: _env_float("AGENT_PAPER_KRW", 1_000_000))
    loop_seconds: int = field(default_factory=lambda: _env_int("AGENT_LOOP_SECONDS", 300))
    # 실거래 전 백테스트 검증 합격 필수 (agents/validation.py 의 live_gate)
    require_validation: bool = field(default_factory=lambda: _env_bool("AGENT_REQUIRE_VALIDATION", True))

    # ── 선택: 중앙 검토 LLM (키가 없으면 규칙 기반으로만 판단) ──
    # AGENT_LLM_PROVIDER: auto(기본: Claude 먼저, 한도·예산 소진 시 Gemini) / claude / gemini / none
    llm_provider_pref: str = field(default_factory=lambda: os.getenv("AGENT_LLM_PROVIDER", "auto").lower())
    llm_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("AGENT_LLM_MODEL", "claude-haiku-5-5"))
    claude_max_calls_per_day: int = field(
        default_factory=lambda: _env_int("AGENT_CLAUDE_MAX_CALLS_PER_DAY", 0))  # 0 = 무제한
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    gemini_model: str = field(default_factory=lambda: os.getenv("AGENT_GEMINI_MODEL", "gemini-3.5-flash-lite"))

    @property
    def llm_providers(self) -> list[str]:
        """검토 LLM 시도 순서. 예: ['claude', 'gemini']"""
        pref = self.llm_provider_pref
        order = {"auto": ["claude", "gemini"], "claude": ["claude"], "gemini": ["gemini"]}.get(pref, [])
        keys = {"claude": self.llm_api_key, "gemini": self.gemini_api_key}
        return [p for p in order if keys[p]]

    @property
    def llm_provider(self) -> str:
        """첫 번째로 시도할 검토 LLM: 'claude' / 'gemini' / '' (사용 안 함)."""
        providers = self.llm_providers
        return providers[0] if providers else ""
