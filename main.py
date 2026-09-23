"""
main.py — 추세추종 적응형 포트폴리오 엔진 진입점 (스케줄러 루프)

  · 매일 09:05 KST (일봉 마감 직후): 일일 리밸런싱 (trading_bot.TradingBot.run_rebalance_cycle)
  · 5분마다: 장부 동기화 → 총자산 기록 → 서킷브레이커 → ATR 손절 (run_risk_cycle)
  · 상태는 runtime/state_<paper|live>.json 에 원자적으로 저장, 로그는 logs/trade.log
  · 체결 · 리밸런싱 · 손절 · 서킷브레이커 · 오류는 텔레그램으로 알린다
  · 같은 모드의 엔진 중복 실행을 파일 잠금으로 막는다 (주문 중복 방지)

사용법
  python main.py                   # 상시 실행
  python main.py --once            # 리밸런싱 1회 즉시 실행 후 종료 (모의투자 점검용)
  python main.py --reset-breaker   # 서킷브레이커 수동 해제 + 자산 이력 초기화
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from datetime import timedelta
from typing import Any

from config import Settings, load_settings
from trading_bot import TradingBot

logger = logging.getLogger("engine.main")

LOOP_TICK_SEC = 20.0            # 스케줄 확인 주기 (초)


def setup_logging(settings: Settings) -> None:
    """logs/trade.log + 콘솔 로그."""
    settings.log_file.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] [%(name)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger("engine")
    root.setLevel(logging.INFO)
    root.handlers.clear()
    for handler in (logging.FileHandler(settings.log_file, encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(formatter)
        root.addHandler(handler)
    root.propagate = False


class SingleInstanceLock:
    """같은 모드의 엔진이 두 개 실행되어 주문이 중복되는 것을 막는 파일 잠금."""

    def __init__(self, path: os.PathLike[str]) -> None:
        self.path = path
        self._fh: Any = None

    def acquire(self) -> bool:
        """잠금 획득 (이미 실행 중이면 False)."""
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._fh = open(self.path, "a+", encoding="utf-8")
        self._fh.seek(0)   # Windows 는 현재 위치부터 잠그므로 항상 0 바이트를 잠근다
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._fh.close()
            self._fh = None
            return False
        self._fh.seek(0)
        self._fh.truncate()
        self._fh.write(str(os.getpid()))
        self._fh.flush()
        return True


def run_forever(bot: TradingBot, stop_event: threading.Event) -> None:
    """스케줄러 루프: 리밸런싱 시각 확인 + 주기적 리스크 점검."""
    interval = timedelta(minutes=bot.settings.risk_check_interval_min)
    next_risk = bot.clock()
    while not stop_event.is_set():
        now = bot.clock()
        if bot.rebalance_due(now):
            bot.guarded("리밸런싱", bot.run_rebalance_cycle, on_error=lambda: bot.defer_rebalance(now))
        if now >= next_risk:
            bot.guarded("리스크 점검", bot.run_risk_cycle)
            next_risk = now + interval
        stop_event.wait(LOOP_TICK_SEC)


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점."""
    parser = argparse.ArgumentParser(description="업비트 추세추종 적응형 포트폴리오 엔진")
    parser.add_argument("--once", action="store_true", help="리밸런싱 1회 즉시 실행 후 종료")
    parser.add_argument("--reset-breaker", action="store_true", help="서킷브레이커 해제 + 자산 이력 초기화")
    args = parser.parse_args(argv)

    settings = load_settings()
    setup_logging(settings)
    try:
        settings.validate()
    except ValueError as exc:
        logger.error("설정 오류: %s", exc)
        return 2

    lock = SingleInstanceLock(settings.lock_file)
    if not lock.acquire():
        logger.error("이미 실행 중인 %s 엔진이 있습니다 (%s).", settings.mode_label, settings.lock_file)
        return 1

    try:
        bot = TradingBot(settings)
    except Exception as exc:  # noqa: BLE001 — 장부 손상 · API 키 오류 등은 원인을 남기고 종료
        logger.exception("엔진 초기화 실패: %s", exc)
        return 1
    logger.info("엔진 시작: %s 모드, 상태 파일 %s", settings.mode_label, settings.state_file)

    if args.reset_breaker:
        bot.state.paused_until = None
        bot.state.equity_history = []
        bot.save_state()
        logger.info("서킷브레이커 해제 및 자산 이력 초기화 완료")
        return 0

    if args.once:
        bot.guarded("리밸런싱", lambda: bot.run_rebalance_cycle(force=True))
        bot.guarded("리스크 점검", bot.run_risk_cycle)
        return 0

    stop_event = threading.Event()

    def _stop(signum: int, _frame: Any) -> None:
        logger.info("종료 신호(%s) 수신 — 현재 작업을 마치고 종료합니다.", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    bot.guarded("시작 점검", bot.startup_check)
    bot.notifier.send(bot.startup_message())
    run_forever(bot, stop_event)
    bot.save_state()
    bot.notifier.send(f"⏹ [{settings.mode_label}] 추세추종 엔진 종료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
