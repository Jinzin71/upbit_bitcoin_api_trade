"""
tabs/tab_monitor.py
전략 모니터링 탭: 이동평균선 전략 신호 캔들스틱 차트 + 계산 결과 테이블.
- 미마감 봉 제외, MA 워밍업 버퍼 적용
- 4시간봉 포함 타임프레임 선택
- MA 라인 개별 토글 + 종목 검색
"""

import pyupbit
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.upbit_api as api
import utils.strategy as strategy


TF_MAP = {
    "1분봉": "minute1",
    "5분봉": "minute5",
    "15분봉": "minute15",
    "30분봉": "minute30",
    "1시간봉": "minute60",
    "4시간봉": "minute240",
    "일봉": "day",
    "주봉": "week",
}


def render(tickers: list[str], upbit=None):
    """전략 모니터링 탭 렌더링.
    upbit: pyupbit.Upbit 객체 (실잠고 동기화용, 없으면 MA 신호만 표시)"""
    st.subheader("🔭 전략 모니터링 — 이동평균선(MA) 전략")
    st.caption("골든크로스/데드크로스 기반 매매 신호 | 미마감 봉 제외 | MA 워밍업 버퍼 자동 적용")

    # ─── 파라미터 설정 ───
    with st.expander("⚙️ 전략 파라미터 설정", expanded=True):
        c1, c2 = st.columns(2)
        with c1:
            # 종목 검색
            search_q = st.text_input("🔍 종목 검색", key="mon_search",
                                      placeholder="예: BTC, ETH, XRP")
            filtered_tickers = [t for t in tickers if search_q.strip().upper() in t.upper()] \
                if search_q else tickers
            default_idx = filtered_tickers.index("KRW-BTC") \
                if "KRW-BTC" in filtered_tickers else 0
            ticker = st.selectbox("종목", filtered_tickers, index=default_idx, key="mon_ticker")
            tf_label = st.selectbox("타임프레임", list(TF_MAP.keys()),
                                     index=list(TF_MAP.keys()).index("4시간봉"),
                                     key="mon_tf")
            interval = TF_MAP[tf_label]
            count = st.slider("표시 캔들 수", 50, 300, 150, 10, key="mon_count")

        with c2:
            ma_short = st.number_input("단기 MA", 3, 50, 5, key="mon_ma_short")
            ma_mid   = st.number_input("중기 MA", 5, 200, 20, key="mon_ma_mid")
            ma_long  = st.number_input("장기 MA", 10, 300, 60, key="mon_ma_long")

            # MA 라인 토글
            st.markdown("**차트 MA 라인 표시**")
            tc1, tc2, tc3 = st.columns(3)
            show_ma_s = tc1.checkbox(f"MA{int(ma_short)}", value=True, key="mon_show_s")
            show_ma_m = tc2.checkbox(f"MA{int(ma_mid)}",  value=True, key="mon_show_m")
            show_ma_l = tc3.checkbox(f"MA{int(ma_long)}", value=True, key="mon_show_l")

    if st.button("🔄 전략 갱신", key="mon_refresh"):
        st.cache_data.clear()

    # ─── 데이터 로드 (버퍼 포함, 미마감 봉 제외) ───
    max_ma = int(max(ma_short, ma_mid, ma_long))
    df_raw = api.get_ohlcv_with_buffer(ticker, interval=interval, count=int(count), max_ma=max_ma)

    if df_raw is None or df_raw.empty:
        st.warning("데이터를 가져오지 못했습니다.")
        return

    # ─── 전략 계산 ───
    summary = strategy.calc_strategy_summary(df_raw, int(ma_short), int(ma_mid), int(ma_long))
    df = summary.get("df", df_raw)

    # 표시용: 최신 count 개만
    df_view = df.iloc[-int(count):]

    # ─── 현재 상태 요약 ───
    st.divider()
    st.markdown("#### 📊 현재 전략 상태")

    last_row = df_view.iloc[-1]
    prev_row  = df_view.iloc[-2] if len(df_view) > 1 else last_row
    chg     = last_row["close"] - prev_row["close"]
    chg_pct = chg / prev_row["close"] * 100 if prev_row["close"] else 0

    # 1행: 가격 정보
    p1, p2, p3, p4, p5 = st.columns(5)
    p1.metric("전봉 종가", f"{last_row['close']:,.0f} ₩", f"{chg:+,.0f} ({chg_pct:+.2f}%)")
    p2.metric("시가",      f"{last_row['open']:,.0f}")
    p3.metric("고가",      f"{last_row['high']:,.0f}")
    p4.metric("저가",      f"{last_row['low']:,.0f}")
    p5.metric("거래량",    f"{last_row['volume']:,.4f}")

    # 2행: MA + 신호 정보
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(f"MA{int(ma_short)}", f"{summary.get('ma_short', 0):,.0f}")
    c2.metric(f"MA{int(ma_mid)}",   f"{summary.get('ma_mid', 0):,.0f}")
    c3.metric(f"MA{int(ma_long)}", f"{summary.get('ma_long', 0):,.0f}")
    c4.metric("현재 신호", summary.get("current_signal", "⚪ 홀드"))

    # 포지션: 실잠고(upbit) 및 MA 신호 동시 표시
    coin = ticker.replace("KRW-", "")  # 예: "BTC"
    real_balance = 0.0
    real_pos_label = "알 수 없음 (API 키 필요)"
    if upbit:
        try:
            real_balance = float(upbit.get_balance(coin) or 0)
            if real_balance >= 0.00001:
                real_pos_label = f"📦 보유중 ({real_balance:.6f} {coin})"
            else:
                real_pos_label = "💤 미보유 (0)"
        except Exception:
            real_pos_label = "⚠️ 잠고 조회 실패"

    ma_pos_label = summary.get("current_position", "💤 미보유")
    c5.metric("포지션 (실잠고)", real_pos_label)

    # 3행: 통계 + MA 코멘트
    i1, i2, i3, i4 = st.columns(4)
    i1.metric("MA 전략 포지션", ma_pos_label)
    i2.metric("총 신호 횟수",  summary.get("total_trades", 0))
    i3.metric("매수 신호",     summary.get("buy_signals", 0))
    i4.metric("마지막 신호",   summary.get("last_signal_time", "-"))

    if upbit and real_balance >= 0.00001:
        ma_pos_val = int(df_view.iloc[-1].get("position", 0))
        if ma_pos_val == 0:
            st.warning("⚠️ 실잠고에는 코인이 있지만 MA 전략은 '미보유' 상태입니다. 수동 매수 또는 다른 전략으로 보유 중일 수 있습니다.")

    st.divider()

    # ─── 캔들스틱 + MA 차트 ───
    st.markdown("#### 📈 캔들스틱 차트 & 이동평균선")
    ma_s_col = f"MA{int(ma_short)}"
    ma_m_col = f"MA{int(ma_mid)}"
    ma_l_col = f"MA{int(ma_long)}"

    fig = go.Figure()

    # 캔들스틱
    fig.add_trace(go.Candlestick(
        x=df_view.index,
        open=df_view["open"], high=df_view["high"],
        low=df_view["low"],   close=df_view["close"],
        name="캔들",
        increasing_line_color="#ef5350", decreasing_line_color="#42a5f5",
        increasing_fillcolor="#ef5350",  decreasing_fillcolor="#42a5f5",
    ))

    # MA 라인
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

    # ─── 거래량 차트 ───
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

    # ─── 신호 이력 테이블 ───
    st.markdown("#### 📡 매매 신호 발생 이력")
    sig_df = df[df["signal"] != 0][["close", "signal", ma_s_col, ma_m_col]].copy()

    if sig_df.empty:
        st.info("분석 기간 내 매매 신호가 없습니다. 캔들 수를 늘리거나 MA 파라미터를 조정해보세요.")
    else:
        sig_df["신호"] = sig_df["signal"].map({1: "🟢 매수(골든크로스)", -1: "🔴 매도(데드크로스)"})
        display = sig_df[["신호", "close", ma_s_col, ma_m_col]].copy()
        display.index.name = "시각"
        display.columns = ["신호", "현재가(전봉종가)", f"MA{int(ma_short)}", f"MA{int(ma_mid)}"]
        st.dataframe(
            display.style.format({
                "현재가(전봉종가)": "{:,.0f}",
                f"MA{int(ma_short)}": "{:,.0f}",
                f"MA{int(ma_mid)}": "{:,.0f}",
            }).map(
                lambda v: "color: #4caf50" if "매수" in str(v)
                else ("color: #f44336" if "매도" in str(v) else ""),
                subset=["신호"],
            ),
            use_container_width=True,
            height=350,
        )

    # ─── 전체 데이터 ───
    with st.expander("📄 전체 OHLCV + MA + 신호 데이터 (최신 순)"):
        display_cols = ["open", "high", "low", "close", "volume",
                        ma_s_col, ma_m_col, ma_l_col, "signal", "position"]
        display_cols = [c for c in display_cols if c in df_view.columns]
        fmt = {c: "{:,.0f}" for c in [ma_s_col, ma_m_col, ma_l_col, "open", "high", "low", "close"]}
        fmt.update({"volume": "{:,.4f}", "signal": "{:.0f}", "position": "{:.0f}"})
        st.dataframe(
            df_view[display_cols].dropna(subset=[ma_m_col]).iloc[::-1].style.format(fmt),
            use_container_width=True, height=400,
        )

    log(f"전략 모니터링: {ticker} {tf_label} MA({int(ma_short)}/{int(ma_mid)}/{int(ma_long)}) "
        f"버퍼={max_ma} 표시={len(df_view)}봉", LEVEL_INFO, "전략 모니터링")
    set_feature_status("ohlcv_chart", "정상")
