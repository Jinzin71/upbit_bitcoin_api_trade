"""
tabs/tab_monitor.py
전략 모니터링 탭: 에이전트 팀이 코인 하나를 평가한 결과를 보여준다 (주문 없음).
기존 이동평균 골든/데드크로스 전략은 성과 부진으로 폐기하고 에이전트 팀 전략으로 교체.
"""

import pandas as pd
import streamlit as st
import plotly.graph_objects as go

from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from agents.config import AgentConfig
from agents.team import analyze_ticker

DECISION_LABEL = {"BUY": "🟢 매수", "HOLD": "⚪ 관망", "REJECT": "🔴 거부"}


def render(tickers: list[str], upbit=None):
    """
    전략 모니터링 탭 렌더링.
    upbit: pyupbit.Upbit 객체 (있으면 실보유 기준 손절·익절 가격도 표시)
    """
    st.subheader("🔭 전략 모니터링 — 에이전트 팀")
    st.caption("필터 2명 + 분석 5명이 코인 하나를 평가합니다. 이 탭은 주문을 내지 않습니다. "
               "실제 매매는 🤖 에이전트 팀 탭에서 실행하세요.")

    cfg = AgentConfig()
    c1, c2 = st.columns([2, 1])
    with c1:
        q = st.text_input("🔍 종목 검색", key="mon_search", placeholder="예: BTC, ETH, XRP")
        flt = [t for t in tickers if q.strip().upper() in t.upper()] if q else tickers
        if not flt:
            st.info("검색 결과가 없습니다.")
            return
        idx = flt.index("KRW-BTC") if "KRW-BTC" in flt else 0
        ticker = st.selectbox("종목", flt, index=idx, key="mon_ticker")
    with c2:
        st.metric("캔들 단위", cfg.candle_interval)
        run = st.button("🔄 팀 평가 실행", key="mon_refresh", use_container_width=True)

    if run:
        with st.spinner(f"{ticker} 평가 중..."):
            try:
                st.session_state["mon_result"] = analyze_ticker(ticker, cfg)
                log(f"에이전트 팀 단일 평가: {ticker}", LEVEL_INFO, "전략 모니터링")
            except Exception as e:
                log(f"에이전트 팀 평가 실패({ticker}): {e}", LEVEL_ERROR, "전략 모니터링")
                st.error(f"평가 실패: {e}")
                return

    res = st.session_state.get("mon_result")
    if not res or res["candidate"].ticker != ticker:
        st.info("'팀 평가 실행'을 눌러 주세요.")
        return
    _render_result(res, cfg, upbit)


def _render_result(res: dict, cfg: AgentConfig, upbit):
    """평가 결과(결정, 의견, 차트) 표시."""
    c = res["candidate"]
    m = st.columns(4)
    m[0].metric("현재가", f"{c.price:,.2f}")
    m[1].metric("24h 등락", f"{c.change_24h_pct:+.2f}%")
    m[2].metric("합의 점수", f"{c.final_score:+.2f}", help=f"매수 기준 {cfg.buy_score_threshold}")
    m[3].metric("팀 결정", DECISION_LABEL.get(c.decision, c.decision))
    st.caption(c.decision_reason)

    rows = [{"에이전트": n, "단계": "필터", "점수": "통과" if ok else "탈락", "근거": why}
            for n, ok, why in res["gates"]]
    rows += [{"에이전트": o.agent, "단계": "토론", "점수": f"{o.score:+.2f}" + (" (거부권)" if o.veto else ""),
              "근거": o.reason} for o in c.opinions]
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    df = res.get("df")
    if df is None or df.empty:
        return
    fig = go.Figure(go.Candlestick(x=df.index, open=df["open"], high=df["high"],
                                   low=df["low"], close=df["close"], name="캔들"))
    for n, color in ((5, "#ffb74d"), (20, "#64b5f6"), (60, "#ba68c8")):
        fig.add_trace(go.Scatter(x=df.index, y=df["close"].rolling(n).mean(), name=f"MA{n}",
                                 line=dict(width=1, color=color)))
    vwap = next((o.data.get("vwap") for o in c.opinions if o.agent == "VWAP" and o.data), None)
    if vwap:
        fig.add_hline(y=vwap, line_dash="dot", line_color="#4caf50", annotation_text="VWAP(24봉)")
    entry = _held_avg_price(upbit, c.ticker)
    if entry:
        fig.add_hline(y=entry, line_color="#ffffff", annotation_text="평균 매수가")
        fig.add_hline(y=entry * (1 - cfg.stop_loss_pct / 100), line_dash="dash", line_color="#f44336",
                      annotation_text=f"손절 -{cfg.stop_loss_pct:g}%")
        fig.add_hline(y=entry * (1 + cfg.take_profit_pct / 100), line_dash="dash", line_color="#8bc34a",
                      annotation_text=f"분할 익절 +{cfg.take_profit_pct:g}%")
    fig.update_layout(height=520, xaxis_rangeslider_visible=False, template="plotly_dark",
                      margin=dict(l=10, r=10, t=30, b=10))
    st.plotly_chart(fig, use_container_width=True, key="mon_chart")


def _held_avg_price(upbit, ticker: str) -> float:
    """실계좌 보유 시 평균 매수가, 없으면 0."""
    if not upbit:
        return 0.0
    try:
        if float(upbit.get_balance(ticker) or 0) > 0:
            return float(upbit.get_avg_buy_price(ticker) or 0)
    except Exception as e:
        log(f"보유 정보 조회 실패({ticker}): {e}", LEVEL_ERROR, "전략 모니터링")
    return 0.0
