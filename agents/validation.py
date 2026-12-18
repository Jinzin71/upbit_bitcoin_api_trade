"""
agents/validation.py
검증 부서. 백테스트가 '운'이나 '과최적화'가 아닌지 확인하고 합격/불합격을 낸다.
"AI 는 제안하고, 코드가 검증하고, 리스크가 최종 거부권을 갖는다. 사용자가 승인하기 전엔 실거래 없음."

검증 항목
  1) 전체 기간 성과: 거래 수, 손익비, 최대낙폭
  2) 구간별(시간순 N등분) 표본외 검증: 각 구간을 새 자금으로 따로 돌려 대부분 구간에서 수익인지
     - 마지막(가장 최근) 구간은 반드시 수익이어야 함
  3) 파라미터 민감도: 매수 기준 점수를 ±0.1 바꿔도 무너지지 않는지 (선택)

합격 결과는 logs/agent_validation.json 에 저장되고, 실거래 관문(live_gate)이 이를 확인한다.
"""

import copy
import hashlib
import json
import os
from datetime import datetime, timedelta

from agents.backtest import simulate, WINDOW
from agents.base import agent_log
from agents.config import AgentConfig

VALIDATION_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs", "agent_validation.json")
VALID_DAYS = 30  # 검증 결과 유효 기간

# 합격 기준
MIN_TRADES = 30
MIN_PROFIT_FACTOR = 1.2
MAX_DRAWDOWN_PCT = 25.0
MIN_POSITIVE_FOLD_RATIO = 0.6


def strategy_fingerprint(cfg: AgentConfig) -> str:
    """매매 결과에 영향을 주는 설정값 해시. 설정이 바뀌면 재검증 필요."""
    keys = ["candle_interval", "buy_score_threshold", "min_agree_agents", "risk_per_trade_pct",
            "max_position_pct", "max_open_positions", "stop_loss_pct", "trailing_stop_pct",
            "take_profit_pct", "take_profit_ratio"]
    raw = json.dumps({k: getattr(cfg, k) for k in keys}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def validate(histories: dict, cfg: AgentConfig, folds: int = 4, slippage_pct: float = 0.1,
             sensitivity: bool = True) -> dict:
    """
    전체 검증 실행 후 보고서 dict 반환 (저장은 save_report).
    """
    n = len(histories["KRW-BTC"])
    full = simulate(histories, cfg, slippage_pct=slippage_pct)
    m = full.metrics

    # 구간별 표본외 검증
    edges = [WINDOW + (n - WINDOW) * k // folds for k in range(folds + 1)]
    fold_metrics = [simulate(histories, cfg, edges[k], edges[k + 1], slippage_pct).metrics for k in range(folds)]
    positive = sum(1 for f in fold_metrics if f.get("return_pct", 0) > 0)

    # 파라미터 민감도
    sens = {}
    if sensitivity:
        for delta in (-0.1, 0.1):
            c2 = copy.copy(cfg)
            c2.buy_score_threshold = round(cfg.buy_score_threshold + delta, 3)
            sens[str(c2.buy_score_threshold)] = simulate(histories, c2, slippage_pct=slippage_pct).metrics

    checks = [
        ("거래 수", m["trades"] >= MIN_TRADES, f"{m['trades']}회 (기준 {MIN_TRADES}회 이상)"),
        ("손익비", m["profit_factor"] >= MIN_PROFIT_FACTOR,
         f"{m['profit_factor']} (기준 {MIN_PROFIT_FACTOR} 이상)"),
        ("최대낙폭", m["max_drawdown_pct"] >= -MAX_DRAWDOWN_PCT,
         f"{m['max_drawdown_pct']}% (기준 -{MAX_DRAWDOWN_PCT}% 이내)"),
        ("구간별 수익", positive / folds >= MIN_POSITIVE_FOLD_RATIO,
         f"{positive}/{folds} 구간 수익 (기준 {MIN_POSITIVE_FOLD_RATIO:.0%} 이상)"),
        ("최근 구간", fold_metrics[-1].get("return_pct", 0) > 0,
         f"{fold_metrics[-1].get('return_pct', 0)}% (기준 0% 초과)"),
    ]
    if sens:
        ok = all(s.get("profit_factor", 0) >= 1.0 for s in sens.values())
        checks.append(("민감도", ok, "매수 기준 ±0.1 에서 손익비 " +
                       ", ".join(f"{k}: {v.get('profit_factor')}" for k, v in sens.items()) + " (기준 1.0 이상)"))

    verdict = "PASS" if all(c[1] for c in checks) else "FAIL"
    report = {
        "verdict": verdict,
        "validated_at": datetime.now().isoformat(timespec="seconds"),
        "fingerprint": strategy_fingerprint(cfg),
        "tickers": sorted(histories.keys()),
        "interval": cfg.candle_interval,
        "slippage_pct": slippage_pct,
        "full": m,
        "folds": fold_metrics,
        "sensitivity": sens,
        "checks": [{"name": c[0], "ok": c[1], "detail": c[2]} for c in checks],
        "equity": {str(k): round(v) for k, v in full.equity.iloc[:: max(1, len(full.equity) // 300)].items()},
        "recent_trades": [{**t, "time": str(t["time"])} for t in full.trades[-50:]],
    }
    agent_log(f"[검증] {verdict} - 수익 {m['return_pct']}%, 손익비 {m['profit_factor']}, "
              f"낙폭 {m['max_drawdown_pct']}%, 구간 {positive}/{folds}", "INFO", "백테스트")
    return report


def save_report(report: dict, path: str = None):
    """검증 보고서 저장."""
    path = path or VALIDATION_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, default=str)


def load_report(path: str = None) -> dict:
    """저장된 검증 보고서 (없으면 빈 dict)."""
    try:
        with open(path or VALIDATION_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def live_gate(cfg: AgentConfig, path: str = None) -> tuple[bool, str]:
    """
    실거래 허용 여부. 현재 설정으로 최근 30일 안에 검증 합격(PASS)했어야 한다.
    AGENT_REQUIRE_VALIDATION=false 면 건너뜀 (권장하지 않음).
    """
    if not cfg.require_validation:
        return True, "검증 관문 꺼짐 (AGENT_REQUIRE_VALIDATION=false)"
    rep = load_report(path)
    if not rep:
        return False, "검증 기록 없음 → python run_backtest.py 로 먼저 검증하세요"
    if rep.get("verdict") != "PASS":
        return False, "마지막 검증 불합격"
    if rep.get("fingerprint") != strategy_fingerprint(cfg):
        return False, "검증 후 매매 설정이 바뀜 → 재검증 필요"
    try:
        if datetime.fromisoformat(rep["validated_at"]) < datetime.now() - timedelta(days=VALID_DAYS):
            return False, f"검증이 {VALID_DAYS}일 지남 → 재검증 필요"
    except Exception:
        return False, "검증 시각 확인 불가"
    return True, f"검증 합격 ({rep['validated_at']})"
