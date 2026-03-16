"""
tabs/kis_tab_market.py
한국투자증권 시세/차트/호가 탭 UI.
"""

import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.kis_api as kis


def render():
    """시세/차트/호가 탭 렌더링."""
    sub_market, sub_chart, sub_ob = st.tabs(["📊 전체 시세", "📈 캔들 차트", "📋 호가"])

    with sub_market:
        _render_market()

    with sub_chart:
        _render_chart()

    with sub_ob:
        _render_orderbook()


def _render_market():
    """주요 종목 시세 테이블."""
    st.markdown("#### 📊 국내주식 주요 종목 시세")

    if not kis._has_keys():
        st.warning("⚠️ API 키를 설정해주세요.")
        return

    c1, c2 = st.columns([1, 1])
    with c1:
        if st.button("🔄 새로고침", key="kis_mkt_refresh"):
            pass
    with c2:
        sort_opt = st.selectbox("정렬 기준", ["거래대금", "등락률", "현재가", "종목명"], key="kis_mkt_sort")

    # 검색 필터
    search_q = st.text_input("🔍 종목 검색", key="kis_mkt_search",
                              placeholder="예: 삼성, SK, 005930")

    stocks = kis.get_stock_list()
    if search_q:
        q = search_q.strip().upper()
        stocks = [(c, n) for c, n in stocks if q in c or q in n.upper()]

    if not stocks:
        st.warning("검색 결과가 없습니다.")
        return

    rows = []
    with st.spinner("시세 조회 중..."):
        for code, name in stocks:
            info = kis.get_current_price(code)
            if info and info.get("현재가", 0) > 0:
                rows.append({
                    "종목코드": code,
                    "종목명": info.get("종목명", name),
                    "현재가": info["현재가"],
                    "전일대비": info.get("전일대비", 0),
                    "등락률(%)": info.get("등락률", 0),
                    "시가": info.get("시가", 0),
                    "고가": info.get("고가", 0),
                    "저가": info.get("저가", 0),
                    "거래량": info.get("누적거래량", 0),
                    "거래대금(백만)": round(info.get("누적거래대금", 0) / 1e6, 1),
                })

    if not rows:
        st.warning("시세 데이터를 가져오지 못했습니다. (장 운영시간 외일 수 있습니다)")
        return

    df = pd.DataFrame(rows)

    sort_map = {"거래대금": "거래대금(백만)", "등락률": "등락률(%)", "현재가": "현재가", "종목명": "종목명"}
    df = df.sort_values(sort_map[sort_opt], ascending=(sort_opt == "종목명"))

    # 상위 요약
    m1, m2, m3 = st.columns(3)
    m1.metric("조회 종목", f"{len(df)}개")
    if len(df) > 0:
        top = df.loc[df["등락률(%)"].idxmax()]
        m2.metric(f"🔺 최대 상승 {top['종목명']}", f"{top['현재가']:,.0f}", f"{top['등락률(%)']:+.2f}%")
        bot = df.loc[df["등락률(%)"].idxmin()]
        m3.metric(f"🔻 최대 하락 {bot['종목명']}", f"{bot['현재가']:,.0f}", f"{bot['등락률(%)']:+.2f}%")

    st.divider()
    st.dataframe(
        df.style.format({
            "현재가": "{:,.0f}", "전일대비": "{:+,.0f}", "시가": "{:,.0f}", "고가": "{:,.0f}", "저가": "{:,.0f}",
            "등락률(%)": "{:+.2f}%", "거래량": "{:,.0f}", "거래대금(백만)": "{:,.1f}",
        }).map(
            lambda v: "color: #ef5350" if isinstance(v, float) and v > 0
            else ("color: #42a5f5" if isinstance(v, float) and v < 0 else ""),
            subset=["등락률(%)"],
        ),
        use_container_width=True, height=500, hide_index=True,
    )
    set_feature_status("market_price", "정상")


def _render_chart():
    """캔들스틱 차트 + 이동평균선."""
    st.markdown("#### 📈 캔들스틱 차트")

    if not kis._has_keys():
        st.warning("⚠️ API 키를 설정해주세요.")
        return

    # 종목 검색 + 선택
    search_q = st.text_input("🔍 종목 검색", key="kis_chart_search",
                              placeholder="예: 삼성전자, 005930")
    stocks = kis.get_stock_list()
    if search_q:
        q = search_q.strip().upper()
        stocks = [(c, n) for c, n in stocks if q in c or q in n.upper()]
        if not stocks:
            st.warning("검색 결과가 없습니다.")
            return

    stock_labels = [f"{c} {n}" for c, n in stocks]
    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        selected = st.selectbox("종목", stock_labels, key="kis_chart_ticker")
        stock_code = selected.split()[0] if selected else "005930"
    with c2:
        tf_options = ["일봉", "주봉", "월봉"]
        tf_label = st.selectbox("타임프레임", tf_options, key="kis_chart_tf")
        period_map = {"일봉": "D", "주봉": "W", "월봉": "M"}
        period = period_map[tf_label]
    with c3:
        count = st.number_input("캔들 수", 20, 200, 60, 10, key="kis_chart_count")

    # MA 파라미터
    ma1, ma2, ma3, ma4 = st.columns(4)
    show_ma5  = ma1.checkbox("MA5",  value=True,  key="kis_chart_ma5")
    show_ma20 = ma2.checkbox("MA20", value=True,  key="kis_chart_ma20")
    show_ma60 = ma3.checkbox("MA60", value=False, key="kis_chart_ma60")
    show_vol  = ma4.checkbox("거래량", value=True, key="kis_chart_vol")

    # 데이터 로드
    from datetime import datetime, timedelta
    end_date = datetime.now().strftime("%Y%m%d")
    days_back = int(count) * (7 if period == "W" else 31 if period == "M" else 1) + 120
    start_date = (datetime.now() - timedelta(days=days_back)).strftime("%Y%m%d")

    df = kis.get_daily_price(stock_code, start_date=start_date, end_date=end_date,
                             period=period)
    if df is None or df.empty:
        st.warning("차트 데이터를 가져오지 못했습니다. (장 운영시간 외일 수 있습니다)")
        return

    df["MA5"]  = df["close"].rolling(5).mean()
    df["MA20"] = df["close"].rolling(20).mean()
    df["MA60"] = df["close"].rolling(60).mean()

    # 최신 count 개 표시
    df_view = df.iloc[-int(count):]

    if df_view.empty:
        st.warning("표시할 데이터가 없습니다.")
        return

    # 현재가 요약
    last = df_view.iloc[-1]
    prev_close = df_view.iloc[-2]["close"] if len(df_view) > 1 else last["close"]
    chg = last["close"] - prev_close
    chg_pct = chg / prev_close * 100 if prev_close else 0

    i1, i2, i3, i4, i5 = st.columns(5)
    i1.metric("종가", f"{last['close']:,.0f}", f"{chg:+,.0f} ({chg_pct:+.2f}%)")
    i2.metric("시가", f"{last['open']:,.0f}")
    i3.metric("고가", f"{last['high']:,.0f}")
    i4.metric("저가", f"{last['low']:,.0f}")
    i5.metric("거래량", f"{last['volume']:,.0f}")
    st.divider()

    # Plotly 캔들스틱
    fig = go.Figure()

    fig.add_trace(go.Candlestick(
        x=df_view.index,
        open=df_view["open"], high=df_view["high"],
        low=df_view["low"],  close=df_view["close"],
        name="캔들",
        increasing_line_color="#ef5350",
        decreasing_line_color="#42a5f5",
        increasing_fillcolor="#ef5350",
        decreasing_fillcolor="#42a5f5",
    ))

    if show_ma5:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view["MA5"],
            name="MA5", line=dict(color="#ffeb3b", width=1.3), mode="lines"))
    if show_ma20:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view["MA20"],
            name="MA20", line=dict(color="#ff9800", width=1.5), mode="lines"))
    if show_ma60:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view["MA60"],
            name="MA60", line=dict(color="#ab47bc", width=1.8), mode="lines"))

    fig.update_layout(
        height=480,
        plot_bgcolor="#1a1e2e", paper_bgcolor="#1a1e2e",
        font=dict(color="#c8cfff", family="Inter"),
        xaxis=dict(rangeslider=dict(visible=False),
                   gridcolor="rgba(120,130,200,0.12)", color="#8890b8"),
        yaxis=dict(gridcolor="rgba(120,130,200,0.12)", color="#8890b8", side="right"),
        legend=dict(bgcolor="rgba(30,34,54,0.8)", bordercolor="rgba(120,130,200,0.2)",
                    borderwidth=1, orientation="h",
                    yanchor="bottom", y=1.02, xanchor="left", x=0),
        margin=dict(l=0, r=60, t=30, b=10),
        hovermode="x unified",
    )
    st.plotly_chart(fig, use_container_width=True)

    # 거래량 차트
    if show_vol:
        vol_fig = go.Figure()
        colors = ["#ef5350" if c >= o else "#42a5f5"
                  for c, o in zip(df_view["close"], df_view["open"])]
        vol_fig.add_trace(go.Bar(x=df_view.index, y=df_view["volume"],
                                 marker_color=colors, opacity=0.8, name="거래량"))
        vol_fig.update_layout(
            height=160,
            plot_bgcolor="#1a1e2e", paper_bgcolor="#1a1e2e",
            font=dict(color="#c8cfff"),
            xaxis=dict(gridcolor="rgba(120,130,200,0.12)", color="#8890b8"),
            yaxis=dict(gridcolor="rgba(120,130,200,0.12)", color="#8890b8", side="right"),
            margin=dict(l=0, r=60, t=5, b=10), showlegend=False,
        )
        st.plotly_chart(vol_fig, use_container_width=True)

    with st.expander("📄 원본 데이터"):
        df_show = df_view.copy()
        fmt_cols = {c: "{:,.0f}" for c in ["open", "high", "low", "close", "MA5", "MA20", "MA60"]}
        fmt_cols["volume"] = "{:,.0f}"
        st.dataframe(
            df_show.iloc[::-1].style.format(fmt_cols),
            use_container_width=True, height=300,
        )

    set_feature_status("ohlcv_chart", "정상")


def _render_orderbook():
    """매수/매도 호가 오더북."""
    st.markdown("#### 📋 호가 (오더북)")

    if not kis._has_keys():
        st.warning("⚠️ API 키를 설정해주세요.")
        return

    # 검색 + 선택
    search_q = st.text_input("🔍 종목 검색", key="kis_ob_search", placeholder="예: 삼성전자, 005930")
    stocks = kis.get_stock_list()
    if search_q:
        q = search_q.strip().upper()
        stocks = [(c, n) for c, n in stocks if q in c or q in n.upper()]

    stock_labels = [f"{c} {n}" for c, n in stocks]
    selected = st.selectbox("종목", stock_labels if stock_labels else ["005930 삼성전자"],
                            key="kis_ob_ticker")
    stock_code = selected.split()[0] if selected else "005930"

    if st.button("🔄 새로고침", key="kis_ob_refresh"):
        pass

    ob = kis.get_orderbook(stock_code)
    asks = ob.get("asks", [])
    bids = ob.get("bids", [])

    if not asks and not bids:
        st.warning("호가 데이터 없음. (장 운영시간 외일 수 있습니다)")
        return

    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("🔴 **매도호가 (Asks)**")
        df_a = pd.DataFrame(asks[:10], columns=["가격", "수량"])
        df_a = df_a.sort_values("가격", ascending=False)
        df_a["금액(백만)"] = (df_a["가격"].astype(float) * df_a["수량"].astype(float) / 1e6).round(2)
        st.dataframe(df_a.style.format({"가격": "{:,.0f}", "수량": "{:,.0f}", "금액(백만)": "{:.2f}"}),
                     use_container_width=True, hide_index=True)

    with col_b:
        st.markdown("🟢 **매수호가 (Bids)**")
        df_b = pd.DataFrame(bids[:10], columns=["가격", "수량"])
        df_b["금액(백만)"] = (df_b["가격"].astype(float) * df_b["수량"].astype(float) / 1e6).round(2)
        st.dataframe(df_b.style.format({"가격": "{:,.0f}", "수량": "{:,.0f}", "금액(백만)": "{:.2f}"}),
                     use_container_width=True, hide_index=True)

    if asks and bids:
        best_ask, best_bid = asks[0][0], bids[0][0]
        spread = best_ask - best_bid
        s1, s2, s3 = st.columns(3)
        s1.metric("최우선 매도", f"{best_ask:,.0f}")
        s2.metric("최우선 매수", f"{best_bid:,.0f}")
        s3.metric("스프레드", f"{spread:,.0f} ({spread/best_bid*100:.3f}%)" if best_bid > 0 else f"{spread:,.0f}")

    set_feature_status("orderbook", "정상")
