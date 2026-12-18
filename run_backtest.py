"""
run_backtest.py
에이전트 팀 백테스트 + 검증 CLI (업비트 원화마켓 과거 캔들).

  python run_backtest.py                      # 거래대금 상위 15개, 1시간봉 2000개(약 83일)
  python run_backtest.py --top 20 --count 3000
  python run_backtest.py --tickers KRW-BTC,KRW-ETH,KRW-XRP --interval minute240
  python run_backtest.py --no-sensitivity      # 민감도 검사 생략 (빠름)

합격(PASS)하면 logs/agent_validation.json 에 기록되고, 그때부터 실거래 관문이 열린다.
"""

import argparse

from agents.backtest import load_history, top_krw_tickers
from agents.config import AgentConfig
from agents.validation import validate, save_report


def main():
    """인자를 읽어 과거 캔들을 받고 검증 실행."""
    ap = argparse.ArgumentParser(description="에이전트 팀 백테스트·검증")
    ap.add_argument("--top", type=int, default=15, help="거래대금 상위 N개 코인")
    ap.add_argument("--tickers", default="", help="직접 지정 (쉼표 구분, KRW-BTC 자동 포함)")
    ap.add_argument("--interval", default="", help="캔들 단위 (기본: AGENT_CANDLE_INTERVAL)")
    ap.add_argument("--count", type=int, default=2000, help="코인별 캔들 수")
    ap.add_argument("--folds", type=int, default=4, help="구간 수")
    ap.add_argument("--slippage", type=float, default=0.1, help="슬리피지 %")
    ap.add_argument("--no-sensitivity", action="store_true", help="민감도 검사 생략")
    args = ap.parse_args()

    cfg = AgentConfig()
    if args.interval:
        cfg.candle_interval = args.interval
    tickers = [t.strip() for t in args.tickers.split(",") if t.strip()] or top_krw_tickers(args.top)
    if "KRW-BTC" not in tickers:
        tickers.insert(0, "KRW-BTC")
    print(f"캔들 수집: {len(tickers)}개 × {args.count}봉 ({cfg.candle_interval})")
    hist = load_history(tickers, cfg.candle_interval, args.count)
    if "KRW-BTC" not in hist:
        print("KRW-BTC 캔들을 받지 못해 중단합니다.")
        return
    print("백테스트·검증 실행 중...")
    rep = validate(hist, cfg, args.folds, args.slippage, not args.no_sensitivity)
    save_report(rep)

    m = rep["full"]
    print(f"\n=== 판정: {rep['verdict']} ===")
    print(f"기간 {m['start']} ~ {m['end']}")
    print(f"수익률 {m['return_pct']}% (BTC 보유 {m['btc_hold_return_pct']}%), 최대낙폭 {m['max_drawdown_pct']}%")
    print(f"거래 {m['trades']}회, 승률 {m['win_rate_pct']}%, 손익비 {m['profit_factor']}")
    for i, f in enumerate(rep["folds"], 1):
        print(f"  구간{i}: {f.get('start', '')[:10]}~{f.get('end', '')[:10]} 수익 {f.get('return_pct')}% "
              f"거래 {f.get('trades')}회")
    for c in rep["checks"]:
        print(f"  [{'통과' if c['ok'] else '실패'}] {c['name']}: {c['detail']}")
    print("\n보고서: logs/agent_validation.json")


if __name__ == "__main__":
    main()
