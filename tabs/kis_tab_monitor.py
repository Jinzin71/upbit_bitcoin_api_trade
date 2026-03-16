"""
tabs/kis_tab_monitor.py
한국투자증권 전략 모니터링 탭: MA 전략 신호, 캔들스틱 차트.
"""

import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.kis_api as kis


def render():
    """전략 모니터링 탭 렌더링."""
    st.subheader("🔭 전략 모니터링 — 이동평균선(MA) 전략")
    st.caption("골든크로스/데드크로스 기반 매매 신호 | 일봉 기준")

    if not kis._has_keys():
        st.warning("⚠️ API 키를 설정해주세요.")
        return

    stocks = kis.get_stock_list()
    stock_labels = [f"{c} {n}" for c, n in stocks]

    # 파라미터 설정
    with st.expander("⚙️ 전략 파라미터 설정", expanded=True):
        c1, c2 = st.columns(2)
        with c1:
            search_q = st.text_input("🔍 종목 검색", key="kis_mon_search",
                                      placeholder="예: 삼성전자, SK")
            if search_q:
                q = search_q.strip().upper()
                filtered = [(c, n) for c, n in stocks if q in c or q in n.upper()]
                stock_labels = [f"{c} {n}" for c, n in filtered] if filtered else stock_labels

            selected = st.selectbox("종목", stock_labels, key="kis_mon_ticker")
            stock_code = selected.split()[0] if selected else "005930"

            tf_options = ["일봉", "주봉"]
            tf_label = st.selectbox("타임프레임", tf_options, key="kis_mon_tf")
            period_map = {"일봉": "D", "주봉": "W"}
            period = period_map[tf_label]
            count = st.slider("표시 캔들 수", 50, 200, 100, 10, key="kis_mon_count")

        with c2:
            ma_short = st.number_input("단기 MA", 3, 50, 5, key="kis_mon_ma_short")
            ma_mid   = st.number_input("중기 MA", 5, 200, 20, key="kis_mon_ma_mid")
            ma_long  = st.number_input("장기 MA", 10, 300, 60, key="kis_mon_ma_long")

            st.markdown("**차트 MA 라인 표시**")
            tc1, tc2, tc3 = st.columns(3)
            show_ma_s = tc1.checkbox(f"MA{int(ma_short)}", value=True, key="kis_mon_show_s")
            show_ma_m = tc2.checkbox(f"MA{int(ma_mid)}",  value=True, key="kis_mon_show_m")
            show_ma_l = tc3.checkbox(f"MA{int(ma_long)}", value=True, key="kis_mon_show_l")

    if st.button("🔄 전략 갱신", key="kis_mon_refresh"):
        pass

    # 데이터 로드
    from datetime import datetime, timedelta
    max_ma = int(max(ma_short, ma_mid, ma_long))
    days_back = (int(count) + max_ma + 10) * (7 if period == "W" else 1)
    start_date = (datetime.now() - timedelta(days=days_back)).strftime("%Y%m%d")
    end_date = datetime.now().strftime("%Y%m%d")

    df = kis.get_daily_price(stock_code, start_date=start_date, end_date=end_date, period=period)
    if df is None or df.empty:
        st.warning("데이터를 가져오지 못했습니다.")
        return

    # MA 계산
    ma_s_col = f"MA{int(ma_short)}"
    ma_m_col = f"MA{int(ma_mid)}"
    ma_l_col = f"MA{int(ma_long)}"

    df[ma_s_col] = df["close"].rolling(int(ma_short)).mean()
    df[ma_m_col] = df["close"].rolling(int(ma_mid)).mean()
    df[ma_l_col] = df["close"].rolling(int(ma_long)).mean()

    # 신호 계산 (단기 MA 가 중기 MA 상향돌파 = 매수, 하향돌파 = 매도)
    df["signal"] = 0
    df["prev_short"] = df[ma_s_col].shift(1)
    df["prev_mid"] = df[ma_m_col].shift(1)
    mask_buy = (df[ma_s_col] > df[ma_m_col]) & (df["prev_short"] <= df["prev_mid"])
    mask_sell = (df[ma_s_col] < df[ma_m_col]) & (df["prev_short"] >= df["prev_mid"])
    df.loc[mask_buy, "signal"] = 1
    df.loc[mask_sell, "signal"] = -1
    df.drop(columns=["prev_short", "prev_mid"], inplace=True)

    # 포지션 추적
    df["position"] = 0
    pos = 0
    for idx in df.index:
        if df.loc[idx, "signal"] == 1:
            pos = 1
        elif df.loc[idx, "signal"] == -1:
            pos = 0
        df.loc[idx, "position"] = pos

    # 표시용
    df_view = df.iloc[-int(count):]

    if df_view.empty:
        st.warning("표시할 데이터가 없습니다.")
        return

    # 현재 상태 요약
    st.divider()
    st.markdown("#### 📊 현재 전략 상태")

    last_row = df_view.iloc[-1]
    prev_row = df_view.iloc[-2] if len(df_view) > 1 else last_row
    chg = last_row["close"] - prev_row["close"]
    chg_pct = chg / prev_row["close"] * 100 if prev_row["close"] else 0

    p1, p2, p3, p4, p5 = st.columns(5)
    p1.metric("종가", f"{last_row['close']:,.0f} ₩", f"{chg:+,.0f} ({chg_pct:+.2f}%)")
    p2.metric("시가", f"{last_row['open']:,.0f}")
    p3.metric("고가", f"{last_row['high']:,.0f}")
    p4.metric("저가", f"{last_row['low']:,.0f}")
    p5.metric("거래량", f"{last_row['volume']:,.0f}")

    # MA + 신호 요약
    c1, c2, c3, c4 = st.columns(4)
    ma_s_val = last_row.get(ma_s_col, 0)
    ma_m_val = last_row.get(ma_m_col, 0)
    ma_l_val = last_row.get(ma_l_col, 0)
    c1.metric(ma_s_col, f"{ma_s_val:,.0f}" if pd.notna(ma_s_val) else "-")
    c2.metric(ma_m_col, f"{ma_m_val:,.0f}" if pd.notna(ma_m_val) else "-")
    c3.metric(ma_l_col, f"{ma_l_val:,.0f}" if pd.notna(ma_l_val) else "-")

    sig_text = "⚪ 홀드"
    if last_row.get("signal") == 1:
        sig_text = "🟢 매수 (골든크로스)"
    elif last_row.get("signal") == -1:
        sig_text = "🔴 매도 (데드크로스)"
    c4.metric("현재 신호", sig_text)

    i1, i2, i3 = st.columns(3)
    pos_text = "📦 보유중" if last_row.get("position") == 1 else "💤 미보유"
    i1.metric("MA 포지션", pos_text)
    total_signals = len(df[df["signal"] != 0])
    buy_signals = len(df[df["signal"] == 1])
    i2.metric("총 신호 횟수", total_signals)
    i3.metric("매수 신호", buy_signals)

    st.divider()

    # 캔들스틱 + MA 차트
    st.markdown("#### 📈 캔들스틱 차트 & 이동평균선")

    fig = go.Figure()

    fig.add_trace(go.Candlestick(
        x=df_view.index,
        open=df_view["open"], high=df_view["high"],
        low=df_view["low"],   close=df_view["close"],
        name="캔들",
        increasing_line_color="#ef5350", decreasing_line_color="#42a5f5",
        increasing_fillcolor="#ef5350",  decreasing_fillcolor="#42a5f5",
    ))

    if show_ma_s and ma_s_col in df_view.columns:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view[ma_s_col],
            name=ma_s_col, line=dict(color="#ffeb3b", width=1.3), mode="lines"))
    if show_ma_m and ma_m_col in df_view.columns:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view[ma_m_col],
            name=ma_m_col, line=dict(color="#ff9800", width=1.5), mode="lines"))
    if show_ma_l and ma_l_col in df_view.columns:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view[ma_l_col],
            name=ma_l_col, line=dict(color="#ab47bc", width=1.8), mode="lines"))

    # 매매 신호 마커
    sig_up = df_view[df_view["signal"] == 1]
    sig_dn = df_view[df_view["signal"] == -1]
    if not sig_up.empty:
        fig.add_trace(go.Scatter(
            x=sig_up.index, y=sig_up["low"] * 0.995,
            mode="markers", name="매수 신호",
            marker=dict(symbol="triangle-up", size=12, color="#00e676"),
        ))
    if not sig_dn.empty:
        fig.add_trace(go.Scatter(
            x=sig_dn.index, y=sig_dn["high"] * 1.005,
            mode="markers", name="매도 신호",
            marker=dict(symbol="triangle-down", size=12, color="#ff1744"),
        ))

    fig.update_layout(
        height=500,
        plot_bgcolor="#1a1e2e", paper_bgcolor="#1a1e2e",
        font=dict(color="#c8cfff", family="Inter"),
        xaxis=dict(rangeslider=dict(visible=False),
                   gridcolor="rgba(120,130,200,0.12)", color="#8890b8"),
        yaxis=dict(gridcolor="rgba(120,130,200,0.12)", color="#8890b8", side="right"),
        legend=dict(bgcolor="rgba(30,34,54,0.8)", bordercolor="rgba(120,130,200,0.2)",
                    borderwidth=1, orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        margin=dict(l=0, r=60, t=30, b=10),
        hovermode="x unified",
    )
    st.plotly_chart(fig, use_container_width=True)

    # 거래량 차트
    vol_fig = go.Figure()
    colors = ["#ef5350" if c >= o else "#42a5f5"
              for c, o in zip(df_view["close"], df_view["open"])]
    vol_fig.add_trace(go.Bar(x=df_view.index, y=df_view["volume"],
                             marker_color=colors, opacity=0.8, name="거래량"))
    vol_fig.update_layout(
        height=160, plot_bgcolor="#1a1e2e", paper_bgcolor="#1a1e2e",
        font=dict(color="#c8cfff"),
        xaxis=dict(gridcolor="rgba(120,130,200,0.12)", color="#8890b8"),
        yaxis=dict(gridcolor="rgba(120,130,200,0.12)", color="#8890b8", side="right"),
        margin=dict(l=0, r=60, t=5, b=10), showlegend=False,
    )
    st.plotly_chart(vol_fig, use_container_width=True)

    # 신호 이력
    st.markdown("#### 📡 매매 신호 발생 이력")
    sig_df = df[df["signal"] != 0][["close", "signal", ma_s_col, ma_m_col]].copy()
    if sig_df.empty:
        st.info("분석 기간 내 매매 신호가 없습니다.")
    else:
        sig_df["신호"] = sig_df["signal"].map({1: "🟢 매수(골든크로스)", -1: "🔴 매도(데드크로스)"})
        display = sig_df[["신호", "close", ma_s_col, ma_m_col]].copy()
        display.index.name = "날짜"
        display.columns = ["신호", "종가", ma_s_col, ma_m_col]
        st.dataframe(
            display.style.format({
                "종가": "{:,.0f}", ma_s_col: "{:,.0f}", ma_m_col: "{:,.0f}",
            }).map(
                lambda v: "color: #4caf50" if "매수" in str(v)
                else ("color: #f44336" if "매도" in str(v) else ""),
                subset=["신호"],
            ),
            use_container_width=True, height=350,
        )

    log(f"KIS 전략 모니터링: {stock_code} {tf_label} MA({int(ma_short)}/{int(ma_mid)}/{int(ma_long)})",
        LEVEL_INFO, "KIS 전략")
