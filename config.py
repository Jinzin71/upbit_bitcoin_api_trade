"""
config.py — 추세추종 적응형 포트폴리오 엔진 설정

- 환경 변수(.env): 업비트 API 키, 텔레그램 봇 정보, 모의투자 토글, 운용 한도
- 전략 하이퍼파라미터: StrategyParams (유니버스 · 추세 신호 · 변동성 타깃 · 리스크)
- 주문 실행 파라미터: ExecutionParams (최소 주문금액 · 슬리피지 · 레이트 리밋 · 재시도)

전략 값을 바꾸려면 아래 dataclass 기본값을 수정한다.
비밀 값과 운용 모드는 .env 로 지정한다 (.env.example 참고).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _env_str(name: str, default: str = "") -> str:
    """환경 변수 문자열 (앞뒤 공백 제거)."""
    return os.getenv(name, default).strip()


def _env_bool(name: str, default: bool) -> bool:
    """환경 변수를 bool 로 해석한다 (true / 1 / yes / on → True)."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_float(name: str, default: float) -> float:
    """환경 변수를 float 로 해석한다 (천 단위 콤마 · 밑줄 허용)."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return float(raw.replace(",", "").replace("_", "").strip())


def _env_int(name: str, default: int) -> int:
    """환경 변수를 int 로 해석한다."""
    return int(_env_float(name, default))


# ════════════════════════════════════════════════════════════════
# 모의투자(Paper Trading) 토글
#   True  → 실제 주문 없이 실시간 업비트 시세·호가창으로 체결을 시뮬레이션
#   False → 실제 주문 실행 (업비트 API 키 필요)
#   .env 에 PAPER_TRADING=false 를 지정해야만 실거래로 전환된다.
# ════════════════════════════════════════════════════════════════
PAPER_TRADING: bool = _env_bool("PAPER_TRADING", True)

# 원화 마켓에서 제외할 스테이블코인.
# 추세가 없고 변동성이 매우 낮아 역변동성 비중이 한 종목에 쏠리는 왜곡을 만든다.
STABLECOINS: tuple[str, ...] = (
    "USDT", "USDC", "USDS", "USDE", "USD1", "DAI",
    "TUSD", "BUSD", "FDUSD", "PYUSD", "USDP",
)


@dataclass(frozen=True)
class StrategyParams:
    """전략 하이퍼파라미터."""

    # ── 1. 유니버스: 24h 거래대금 상위 N개 ──
    universe_size: int = 10
    min_24h_value_krw: float = 10_000_000_000   # 24h 거래대금 하한 (100억 원)
    max_spread_pct: float = 0.003               # 최우선 매도·매수호가 스프레드 상한 (0.3%)
    exclude_caution_markets: bool = True        # 유의종목 · 주의 경보 종목 제외
    excluded_currencies: tuple[str, ...] = STABLECOINS
    fixed_universe: tuple[str, ...] = ()        # 지정 시 순위 대신 이 목록 사용. 예: ("KRW-BTC", "KRW-ETH")

    # ── 2. 추세 신호 (Rozario et al., 2020) ──
    ema_fast: int = 12
    ema_slow: int = 26
    tsmom_lookback: int = 20
    min_history_days: int = 80                  # 마감 일봉이 이보다 적으면(신규 상장 등) 신호 0
    candle_count: int = 200                     # 일봉 조회 개수 (업비트 1회 최대 200)

    # ── 3. 적응형 포트폴리오 (2026) ──
    vol_window: int = 30                        # 변동성 · 공분산 추정 기간 (일)
    annualization_days: int = 365               # 코인은 365일 거래 → √365 로 연율화
    min_asset_vol: float = 0.10                 # 연 변동성 10% 미만(페깅 자산 등)은 편입 제외
    regime_market: str = "KRW-BTC"
    regime_sma: int = 50                        # BTC 종가 > SMA50 → 강세
    target_vol_bullish: float = 0.20            # 강세 국면 목표 변동성 (연 20%)
    target_vol_cautious: float = 0.10           # 경계 국면 목표 변동성 (연 10%)
    min_weight_delta: float = 0.01              # 비중 차이 1%p 미만이면 조정 매매 생략 (신규 진입·청산은 항상 실행)

    # ── 4. 리스크 관리 ──
    atr_period: int = 14
    atr_stop_mult: float = 2.0                  # 하드 손절: 진입가 − 2.0 × ATR
    trailing_atr_mult: float = 3.0              # 트레일링 손절: 진입 후 최고 종가 − 3.0 × ATR (0 이면 끔)
    stop_cooldown_days: int = 3                 # 손절 후 재진입 금지 기간 (일)
    circuit_breaker_drop: float = 0.05          # 24시간 고점 대비 5% 초과 하락 시 전량 청산
    circuit_breaker_window_hours: int = 24
    circuit_breaker_pause_hours: int = 24       # 서킷브레이커 발동 후 거래 중지 시간


@dataclass(frozen=True)
class ExecutionParams:
    """주문 실행 · API 호출 파라미터."""

    min_order_krw: float = 5_000.0              # 업비트 원화 마켓 최소 주문금액
    fee_rate: float = 0.0005                    # 거래 수수료 0.05%
    max_slippage_pct: float = 0.005             # 일반 주문: 최우선 호가 대비 ±0.5% 지정가까지만 체결
    urgent_slippage_pct: float = 0.03           # 손절·서킷브레이커 청산: ±3% 까지 허용
    use_ioc: bool = True                        # 지정가 IOC(즉시 체결 후 잔량 취소) 주문 사용
    order_timeout_sec: float = 10.0             # 체결 확인 대기 시간 (초과 시 잔량 취소)
    order_poll_interval_sec: float = 0.5
    quotation_rps: int = 10                     # 시세 API 초당 호출 한도
    order_rps: int = 8                          # 주문 API 초당 호출 한도
    exchange_rps: int = 30                      # 잔고·주문조회 API 초당 호출 한도
    request_timeout_sec: float = 10.0
    max_retries: int = 5                        # 타임아웃·429·5xx 재시도 횟수
    backoff_base_sec: float = 0.5               # 지수 백오프: 0.5 → 1 → 2 → 4 → 8 초 (+지터)
    backoff_max_sec: float = 16.0


@dataclass(frozen=True)
class Settings:
    """엔진 실행 설정 (환경 변수 + 파라미터 묶음)."""

    paper_trading: bool
    upbit_access_key: str = ""
    upbit_secret_key: str = ""
    telegram_token: str = ""
    telegram_chat_id: str = ""
    paper_initial_krw: float = 10_000_000.0     # 모의투자 시작 자금
    max_capital_krw: float = 0.0                # 실거래 운용 한도 (0 = 원화 잔고 전체)
    rebalance_hour_kst: int = 9                 # 일봉 마감(09:00 KST) 직후 리밸런싱
    rebalance_minute_kst: int = 5
    risk_check_interval_min: int = 5            # 손절 · 서킷브레이커 점검 주기 (분)
    runtime_dir: Path = BASE_DIR / "runtime"    # 상태 파일(state_*.json) 저장 위치
    log_file: Path = BASE_DIR / "logs" / "trade.log"
    strategy: StrategyParams = field(default_factory=StrategyParams)
    execution: ExecutionParams = field(default_factory=ExecutionParams)

    @property
    def mode(self) -> str:
        """'paper'(모의투자) 또는 'live'(실거래)."""
        return "paper" if self.paper_trading else "live"

    @property
    def mode_label(self) -> str:
        """알림·로그용 한글 모드 이름."""
        return "모의투자" if self.paper_trading else "실거래"

    @property
    def state_file(self) -> Path:
        """모드별 상태 파일 — 모의투자 장부가 실거래 장부와 섞이지 않도록 분리."""
        return self.runtime_dir / f"state_{self.mode}.json"

    @property
    def lock_file(self) -> Path:
        """중복 실행 방지용 잠금 파일."""
        return self.runtime_dir / f"engine_{self.mode}.lock"

    def validate(self) -> None:
        """설정 값 검증. 문제가 있으면 ValueError."""
        s = self.strategy
        if not self.paper_trading and not (self.upbit_access_key and self.upbit_secret_key):
            raise ValueError("실거래 모드에는 UPBIT_ACCESS_KEY / UPBIT_SECRET_KEY 가 필요합니다.")
        if not 0 <= self.rebalance_hour_kst <= 23 or not 0 <= self.rebalance_minute_kst <= 59:
            raise ValueError("리밸런싱 시각이 올바르지 않습니다.")
        if self.risk_check_interval_min < 1:
            raise ValueError("RISK_CHECK_INTERVAL_MIN 은 1 이상이어야 합니다.")
        if s.ema_fast >= s.ema_slow:
            raise ValueError("ema_fast 는 ema_slow 보다 작아야 합니다.")
        if s.target_vol_bullish <= 0 or s.target_vol_cautious <= 0:
            raise ValueError("목표 변동성은 0 보다 커야 합니다.")
        if s.universe_size < 1 or s.vol_window < 2:
            raise ValueError("universe_size ≥ 1, vol_window ≥ 2 여야 합니다.")
        if self.paper_trading and self.paper_initial_krw <= 0:
            raise ValueError("PAPER_INITIAL_KRW 는 0 보다 커야 합니다.")


def load_settings() -> Settings:
    """.env · 환경 변수를 읽어 Settings 생성."""
    return Settings(
        paper_trading=PAPER_TRADING,
        upbit_access_key=_env_str("UPBIT_ACCESS_KEY"),
        upbit_secret_key=_env_str("UPBIT_SECRET_KEY"),
        telegram_token=_env_str("TELEGRAM_BOT_TOKEN") or _env_str("TELEGRAM_TOKEN"),
        telegram_chat_id=_env_str("TELEGRAM_CHAT_ID"),
        paper_initial_krw=_env_float("PAPER_INITIAL_KRW", 10_000_000.0),
        max_capital_krw=_env_float("MAX_CAPITAL_KRW", 0.0),
        risk_check_interval_min=_env_int("RISK_CHECK_INTERVAL_MIN", 5),
    )
