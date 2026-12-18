"""
run_agents.py
에이전트 팀 CLI 실행기.

  python run_agents.py              # 모의거래 1회 실행
  python run_agents.py --loop       # 모의거래 반복 실행 (AGENT_LOOP_SECONDS 간격)
  python run_agents.py --live       # 실거래 (.env 에 AGENT_LIVE_TRADING=true 도 필요)
"""

import argparse
import json
import time

from agents.config import AgentConfig
from agents.executor import Executor
from agents.team import run_cycle


def main():
    """인자를 읽어 사이클을 1회 또는 반복 실행."""
    ap = argparse.ArgumentParser(description="업비트 멀티 에이전트 트레이딩 팀")
    ap.add_argument("--loop", action="store_true", help="반복 실행")
    ap.add_argument("--live", action="store_true", help="실거래 (AGENT_LIVE_TRADING=true 필요)")
    args = ap.parse_args()

    cfg = AgentConfig()
    upbit = None
    if args.live:
        from utils.upbit_api import get_upbit
        upbit = get_upbit()
    ex = Executor(cfg, live=args.live, upbit=upbit)
    print(f"모드: {'실거래' if ex.live else '모의거래'} / 상태 파일: {ex.path}")

    while True:
        try:
            rep = run_cycle(cfg, ex)
            print(json.dumps({k: rep[k] for k in ("exits", "buys", "cash", "equity")},
                             ensure_ascii=False, indent=2, default=str))
            for c in rep["candidates"][:10]:
                print(f"  {c['decision']:6} {c['ticker']:12} 점수 {c['score']:+.2f}  {c['reason']}")
        except Exception as e:
            print(f"사이클 오류: {e}")
        if not args.loop:
            break
        time.sleep(cfg.loop_seconds)


if __name__ == "__main__":
    main()
