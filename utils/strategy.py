"""
utils/strategy.py
이동평균선(MA) 기반 매매 전략 계산 모듈.
변동성 돌파 전략 미사용 — MA 전략만 구현.
"""

import pandas as pd
import numpy as np


# ─── 기본 파라미터 ───
DEFAULT_SHORT = 5    # 단기 이동평균
DEFAULT_MID   = 20   # 중기 이동평균
DEFAULT_LONG  = 60   # 장기 이동평균


def calc_moving_averages(df: pd.DataFrame,
                          short: int = DEFAULT_SHORT,
                          mid: int = DEFAULT_MID,
                          long: int = DEFAULT_LONG) -> pd.DataFrame:
    """
    종가(close) 기준 이동평균선을 계산하여 컬럼 추가.

    Args:
        df: OHLCV DataFrame (index=datetime, columns=['open','high','low','close','volume'])
        short: 단기 MA 기간
        mid:   중기 MA 기간
        long:  장기 MA 기간
    Returns:
        MA 컬럼이 추가된 DataFrame
    """
    df = df.copy()
    df[f"MA{short}"] = df["close"].rolling(short).mean()
    df[f"MA{mid}"]   = df["close"].rolling(mid).mean()
    df[f"MA{long}"]  = df["close"].rolling(long).mean()
    return df


def calc_signals(df: pd.DataFrame,
                  short: int = DEFAULT_SHORT,
                  mid: int = DEFAULT_MID,
                  long: int = DEFAULT_LONG) -> pd.DataFrame:
    """
    이동평균선 골든크로스/데드크로스 기반 매매 신호 계산.

    신호 규칙:
    - BUY  (1): 단기 MA > 중기 MA  AND  단기 MA 직전보다 상향 돌파 (골든크로스)
    - SELL (-1): 단기 MA < 중기 MA  AND  단기 MA 직전보다 하향 돌파 (데드크로스)
    - HOLD (0): 그 외

    Args:
        df: calc_moving_averages()가 적용된 DataFrame
    Returns:
        'signal', 'position' 컬럼이 추가된 DataFrame
    """
    df = df.copy()
    ma_s = f"MA{short}"
    ma_m = f"MA{mid}"

    if ma_s not in df.columns or ma_m not in df.columns:
        df = calc_moving_averages(df, short, mid, long)

    # 골든크로스: 단기가 중기를 하향에서 상향으로 돌파
    cross_up = (df[ma_s] > df[ma_m]) & (df[ma_s].shift(1) <= df[ma_m].shift(1))
    # 데드크로스: 단기가 중기를 상향에서 하향으로 돌파
    cross_dn = (df[ma_s] < df[ma_m]) & (df[ma_s].shift(1) >= df[ma_m].shift(1))

    df["signal"] = 0
    df.loc[cross_up, "signal"] = 1    # 매수 신호
    df.loc[cross_dn, "signal"] = -1   # 매도 신호

    # 포지션: 신호를 앞으로 전파 (보유 중 = 1, 미보유 = 0)
    df["position"] = df["signal"].replace(0, np.nan).ffill().fillna(0)
    df["position"] = df["position"].clip(0, 1).astype(int)

    return df


def calc_strategy_summary(df: pd.DataFrame,
                            short: int = DEFAULT_SHORT,
                            mid: int = DEFAULT_MID,
                            long: int = DEFAULT_LONG) -> dict:
    """
    전략 요약 정보 계산.

    Returns:
        {
            current_signal: str ("매수" / "매도" / "홀드"),
            current_position: str ("보유중" / "미보유"),
            ma_short: float,
            ma_mid: float,
            ma_long: float,
            last_signal_time: str,
            total_trades: int,
            buy_signals: int,
            sell_signals: int,
        }
    """
    if df is None or df.empty:
        return {}

    df = calc_signals(df, short, mid, long)
    ma_s, ma_m, ma_l = f"MA{short}", f"MA{mid}", f"MA{long}"

    last = df.iloc[-1]
    signal_map = {1: "🟢 매수", -1: "🔴 매도", 0: "⚪ 홀드"}
    pos_map = {1: "📦 보유중", 0: "💤 미보유"}

    # 마지막 신호 발생 시각
    sig_rows = df[df["signal"] != 0]
    last_sig_time = sig_rows.index[-1].strftime("%Y-%m-%d %H:%M") if not sig_rows.empty else "없음"

    return {
        "current_signal":   signal_map.get(int(last["signal"]), "⚪ 홀드"),
        "current_position": pos_map.get(int(last.get("position", 0)), "💤 미보유"),
        "ma_short":         round(float(last.get(ma_s, 0)), 0),
        "ma_mid":           round(float(last.get(ma_m, 0)), 0),
        "ma_long":          round(float(last.get(ma_l, 0)), 0),
        "close":            round(float(last["close"]), 0),
        "last_signal_time": last_sig_time,
        "total_trades":     int(len(sig_rows)),
        "buy_signals":      int((df["signal"] == 1).sum()),
        "sell_signals":     int((df["signal"] == -1).sum()),
        "df":               df,
    }
