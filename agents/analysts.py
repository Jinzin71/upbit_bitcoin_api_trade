"""
agents/analysts.py
DEBATE 단계에서 의견을 내는 분석 에이전트 5명.

사진 속 역할과의 대응:
- Volume  : 거래 활동 감시 (+ 가짜 거래량 의심 감지)
- Whales  : 큰손 움직임 → 업비트 체결 틱 중 대형 체결의 매수/매도 우위
- Trend   : (Dev Watch 자리) 이동평균 정배열 + RSI 과열 여부
- VWAP    : '큰 하락 후 VWAP 회복 시 매수' 신호
- Regime  : (KOL 자리) 시장 분위기 = 비트코인 추세. 하락장에선 알트 매수 자제

각 함수는 DataFrame 을 받아 Opinion 을 돌려주는 순수 함수라 테스트하기 쉽다.
"""

import numpy as np
import pandas as pd

from agents.base import Opinion, clamp

WHALE_TRADE_KRW = 10_000_000  # 1천만원 이상 체결을 '큰손'으로 본다


def volume_opinion(df: pd.DataFrame) -> Opinion:
    """최근 3봉 거래량이 20봉 평균 대비 얼마나 늘었는지, 가격이 같이 움직였는지 본다."""
    if df is None or len(df) < 25:
        return Opinion("Volume", 0.0, "데이터 부족")
    base = df["volume"].iloc[-23:-3].mean()
    recent = df["volume"].iloc[-3:].mean()
    ratio = recent / base if base else 1.0
    ret = (df["close"].iloc[-1] / df["close"].iloc[-4] - 1) * 100
    if ratio >= 3 and abs(ret) < 0.3:
        return Opinion("Volume", -0.6, f"거래량 {ratio:.1f}배인데 가격 변화 {ret:+.2f}% → 가짜 거래량 의심",
                       data={"ratio": ratio, "ret": ret})
    if ratio >= 1.5:
        score = 0.6 if ret > 0 else -0.6
        return Opinion("Volume", score, f"거래량 {ratio:.1f}배, 3봉 수익률 {ret:+.2f}%",
                       data={"ratio": ratio, "ret": ret})
    return Opinion("Volume", 0.0, f"거래량 평이 ({ratio:.1f}배)", data={"ratio": ratio, "ret": ret})


def whale_opinion(trades: pd.DataFrame, threshold: float = WHALE_TRADE_KRW) -> Opinion:
    """대형 체결 중 매수 체결(BID)과 매도 체결(ASK)의 금액 우위를 본다."""
    if trades is None or trades.empty:
        return Opinion("Whales", 0.0, "체결 데이터 없음")
    big = trades[trades["krw"] >= threshold]
    if big.empty:
        return Opinion("Whales", 0.0, "대형 체결 없음")
    buy = big.loc[big["side"] == "BID", "krw"].sum()
    sell = big.loc[big["side"] == "ASK", "krw"].sum()
    score = (buy - sell) / (buy + sell) if (buy + sell) else 0.0
    return Opinion("Whales", clamp(score), f"대형 매수 {buy / 1e6:,.0f}백만 vs 매도 {sell / 1e6:,.0f}백만",
                   data={"buy": buy, "sell": sell, "count": len(big)})


def rsi(close: pd.Series, period: int = 14) -> float:
    """RSI(Wilder) 마지막 값."""
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    val = (100 - 100 / (1 + rs)).iloc[-1]
    return 100.0 if np.isnan(val) else float(val)


def trend_opinion(df: pd.DataFrame) -> Opinion:
    """MA5/20/60 정배열이면 가산, RSI 75 이상 과열이면 감점."""
    if df is None or len(df) < 60:
        return Opinion("Trend", 0.0, "데이터 부족")
    c = df["close"]
    ma5, ma20, ma60 = c.rolling(5).mean().iloc[-1], c.rolling(20).mean().iloc[-1], c.rolling(60).mean().iloc[-1]
    r = rsi(c)
    if ma5 > ma20 > ma60:
        score, why = 0.6, "정배열"
    elif ma5 < ma20 < ma60:
        score, why = -0.6, "역배열"
    else:
        score, why = 0.0, "혼조"
    if r >= 75:
        score -= 0.5
        why += f", RSI {r:.0f} 과열"
    elif r <= 30:
        score += 0.2
        why += f", RSI {r:.0f} 과매도"
    else:
        why += f", RSI {r:.0f}"
    return Opinion("Trend", clamp(score), why, data={"rsi": r})


def vwap_opinion(df: pd.DataFrame, window: int = 24, drop_pct: float = 5.0) -> Opinion:
    """
    최근 window 봉 VWAP 기준.
    - 그 사이 VWAP 대비 drop_pct% 이상 빠졌다가 최근 3봉 안에 VWAP 위로 회복 → 강한 매수
    - 단순히 VWAP 위 → 약한 매수, 아래 → 약한 매도
    """
    if df is None or len(df) < window + 3:
        return Opinion("VWAP", 0.0, "데이터 부족")
    w = df.iloc[-window:]
    typical = (w["high"] + w["low"] + w["close"]) / 3
    vwap = float((typical * w["volume"]).sum() / w["volume"].sum()) if w["volume"].sum() else float(w["close"].mean())
    low_gap = (w["low"].min() / vwap - 1) * 100
    closes = df["close"].iloc[-4:]
    crossed = any(closes.iloc[i] < vwap <= closes.iloc[i + 1] for i in range(len(closes) - 1))
    last = float(closes.iloc[-1])
    data = {"vwap": vwap, "low_gap_pct": low_gap}
    if low_gap <= -drop_pct and crossed:
        return Opinion("VWAP", 0.8, f"VWAP 대비 {low_gap:.1f}% 급락 후 VWAP 회복", data=data)
    if last > vwap:
        return Opinion("VWAP", 0.2, "VWAP 위", data=data)
    return Opinion("VWAP", -0.3, "VWAP 아래", data=data)


def regime_opinion(btc: pd.DataFrame, strict: int = 0) -> Opinion:
    """비트코인이 50봉 이평 위면 우호적. 24봉 5% 이상 급락하거나 하락 추세(이평 아래+이평 하락)면 전체 매수 거부."""
    if btc is None or len(btc) < 50:
        return Opinion("Regime", 0.0, "BTC 데이터 부족")
    c = btc["close"]
    ma50 = c.rolling(50).mean().iloc[-1]
    chg = (c.iloc[-1] / c.iloc[-25] - 1) * 100 if len(c) >= 25 else 0.0
    if chg <= -5:
        return Opinion("Regime", -1.0, f"BTC 24봉 {chg:+.1f}% 급락 → 시장 위험", veto=True, data={"btc_chg": chg})
    # 하락 추세 필터: 가격이 50봉 이평 아래이고 그 이평선 자체도 24봉 전보다 낮으면 신규 매수 거부
    if len(c) >= 75:
        ma50_prev = c.iloc[:-24].rolling(50).mean().iloc[-1]
        if c.iloc[-1] < ma50 and ma50 < ma50_prev:
            return Opinion("Regime", -1.0, f"BTC 하락 추세(이평 아래·이평 하락) → 신규 매수 중단 ({chg:+.1f}%)",
                           veto=True, data={"btc_chg": chg})
    if strict >= 1 and c.iloc[-1] < ma50:
        return Opinion("Regime", -1.0, f"BTC 50봉 이평 아래 → 신규 매수 중단(엄격) ({chg:+.1f}%)", veto=True, data={"btc_chg": chg})
    if strict >= 2 and len(c) >= 75 and ma50 < c.iloc[:-24].rolling(50).mean().iloc[-1]:
        return Opinion("Regime", -1.0, f"BTC 이평 하락 → 신규 매수 중단(엄격2) ({chg:+.1f}%)", veto=True, data={"btc_chg": chg})
    if c.iloc[-1] > ma50:
        return Opinion("Regime", 0.3, f"BTC 50봉 이평 위 ({chg:+.1f}%)", data={"btc_chg": chg})
    return Opinion("Regime", -0.4, f"BTC 50봉 이평 아래 ({chg:+.1f}%)", data={"btc_chg": chg})


def breakout_opinion(df: pd.DataFrame, lookback: int = 48) -> Opinion:
    """직전 lookback 봉 고점을 거래량 증가와 함께 돌파하면 매수, 고점 대비 크게 눌려 있으면 감점."""
    if df is None or len(df) < lookback + 5:
        return Opinion("Breakout", 0.0, "데이터 부족")
    prev_high = df["high"].iloc[-lookback - 1:-1].max()
    last = float(df["close"].iloc[-1])
    vol_ratio = float(df["volume"].iloc[-3:].mean() / max(df["volume"].iloc[-23:-3].mean(), 1e-9))
    gap = (last / prev_high - 1) * 100
    if last > prev_high and vol_ratio >= 1.3:
        return Opinion("Breakout", 0.8, f"{lookback}봉 고점 돌파, 거래량 {vol_ratio:.1f}배", data={"gap": gap})
    if gap > -2:
        return Opinion("Breakout", 0.2, f"고점 근접 ({gap:+.1f}%)", data={"gap": gap})
    if gap < -10:
        return Opinion("Breakout", -0.5, f"고점 대비 {gap:.1f}% 약세", data={"gap": gap})
    return Opinion("Breakout", 0.0, f"고점 대비 {gap:+.1f}%", data={"gap": gap})


def relstrength_opinion(df: pd.DataFrame, btc: pd.DataFrame, bars: int = 24) -> Opinion:
    """최근 bars 봉 수익률이 BTC 보다 얼마나 강한지(상대강도)."""
    if df is None or btc is None or len(df) <= bars or len(btc) <= bars:
        return Opinion("RelStrength", 0.0, "데이터 부족")
    own = (df["close"].iloc[-1] / df["close"].iloc[-bars - 1] - 1) * 100
    ref = (btc["close"].iloc[-1] / btc["close"].iloc[-bars - 1] - 1) * 100
    diff = own - ref
    if diff >= 3:
        return Opinion("RelStrength", 0.7, f"BTC 대비 {diff:+.1f}%p 강세", data={"diff": diff})
    if diff >= 1:
        return Opinion("RelStrength", 0.3, f"BTC 대비 {diff:+.1f}%p", data={"diff": diff})
    if diff <= -3:
        return Opinion("RelStrength", -0.6, f"BTC 대비 {diff:+.1f}%p 약세", data={"diff": diff})
    return Opinion("RelStrength", 0.0, f"BTC 대비 {diff:+.1f}%p", data={"diff": diff})


def signal_opinions(signal_set: str, df: pd.DataFrame, btc: pd.DataFrame, regime: Opinion) -> list:
    """신호 세트별 분석 의견 목록(백테스트용). base=기존, rs_break=기존+돌파+상대강도, mom=모멘텀 중심."""
    vol, trend, vwap = volume_opinion(df), trend_opinion(df), vwap_opinion(df)
    if signal_set == "rs_break":
        return [vol, trend, vwap, regime, breakout_opinion(df), relstrength_opinion(df, btc)]
    if signal_set == "mom":
        return [vol, trend, regime, breakout_opinion(df), relstrength_opinion(df, btc)]
    return [vol, trend, vwap, regime]
