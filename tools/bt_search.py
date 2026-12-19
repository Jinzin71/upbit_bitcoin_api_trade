"""
tools/bt_search.py
전략 파라미터 탐색용 백테스트 (GitHub Actions 병렬 실행용).

 표본내: 마지막 holdout 봉을 제외한 구간으로 검증
 표본외: 마지막 holdout 봉 구간만 검증 (후보 확정 후 한 번만 사용)
 실거래 관문 기록(save_report)은 호출하지 않는다.
"""

import argparse
import copy
import json

from agents.backtest import load_history, top_krw_tickers
from agents.config import AgentConfig
from agents.validation import validate


def main():
    """인자로 받은 설정으로 검증을 1회 실행하고 한 줄 JSON 으로 출력."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="x")
    ap.add_argument("--score", type=float, default=0.35)
    ap.add_argument("--agree", type=int, default=3)
    ap.add_argument("--sl", type=float, default=8)
    ap.add_argument("--tr", type=float, default=5)
    ap.add_argument("--tp", type=float, default=10)
    ap.add_argument("--interval", default="minute60")
    ap.add_argument("--count", type=int, default=17000)
    ap.add_argument("--holdout", type=int, default=1440)
    ap.add_argument("--mode", choices=["insample", "holdout"], default="insample")
    ap.add_argument("--signal", default="base")
    ap.add_argument("--strict", type=int, default=0)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--folds", type=int, default=4)
    a = ap.parse_args()

    cfg = copy.copy(AgentConfig())
    cfg.candle_interval = a.interval
    cfg.signal_set = a.signal
    cfg.regime_strict = a.strict
    cfg.buy_score_threshold = a.score
    cfg.min_agree_agents = a.agree
    cfg.stop_loss_pct, cfg.trailing_stop_pct, cfg.take_profit_pct = a.sl, a.tr, a.tp

    tk = top_krw_tickers(a.top)
    if "KRW-BTC" not in tk:
        tk.insert(0, "KRW-BTC")
    hist = load_history(tk, a.interval, a.count)
    if a.mode == "insample":
        data = {t: d.iloc[:-a.holdout] for t, d in hist.items() if len(d) > a.holdout + 400}
    else:  # 표본외: 지표 계산에 필요한 앞부분 포함 (WINDOW 120) 후 마지막 구간만 평가
        data = {t: d.iloc[-(a.holdout + 130):] for t, d in hist.items() if len(d) > a.holdout + 400}
    rep = validate(data, cfg, a.folds, 0.1, a.mode == "insample")
    m = rep["full"]
    out = {"name": a.name, "mode": a.mode, "verdict": rep["verdict"], "start": m["start"][:10], "end": m["end"][:10],
           "ret": m["return_pct"], "btc": m["btc_hold_return_pct"], "mdd": m["max_drawdown_pct"],
           "n": m["trades"], "win": m["win_rate_pct"], "pf": m["profit_factor"],
           "folds": [f.get("return_pct") for f in rep["folds"]], "tickers": len(data),
           "checks": [("OK " if c["ok"] else "NG ") + c["name"] for c in rep["checks"]]}
    print("RESULT " + json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
