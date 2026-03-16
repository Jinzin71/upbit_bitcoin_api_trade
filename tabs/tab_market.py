"""
tabs/tab_market.py
시세 조회, OHLCV 캔들스틱 차트, 호가(오더북) 탭 UI.
"""

import pyupbit
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
import requests
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.upbit_api as api


def render(tickers: list[str]):
    """시세/차트/호가 탭 렌더링."""
    sub_market, sub_chart, sub_ob = st.tabs(["📊 전체 시세", "📈 캔들 차트", "📋 호가"])

    with sub_market:
        _render_market(tickers)

    with sub_chart:
        _render_chart(tickers)

    with sub_ob:
        _render_orderbook(tickers)


def _ticker_search(tickers: list[str], search_key: str) -> list[str]:
    """검색어로 티커 목록 필터링 (대소문자 무시)."""
    q = st.text_input("🔍 종목 검색 (예: BTC, ETH, 비트)", key=search_key, placeholder="코인 심볼 또는 이름 입력")
    if q:
        q_up = q.strip().upper()
        return [t for t in tickers if q_up in t.upper()]
    return tickers


def _render_market(tickers: list[str]):
    """KRW 마켓 전체 시세 테이블."""
    st.markdown("#### 📊 KRW 마켓 실시간 시세")

    c1, c2 = st.columns([1, 1])
    with c1:
        if st.button("🔄 새로고침", key="mkt_refresh"):
            st.cache_data.clear()
    with c2:
        sort_opt = st.selectbox("정렬 기준", ["거래대금", "등락률", "현재가", "티커"], key="mkt_sort")

    try:
        url = "https://api.upbit.com/v1/ticker"
        params = {"markets": ",".join(tickers[:200])}
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()

        rows = []
        for d in data:
            ticker = d.get("market", "")
            rows.append({
                "티커": ticker,
                "현재가": d.get("trade_price", 0),
                "시가": d.get("opening_price", 0),
                "고가": d.get("high_price", 0),
                "저가": d.get("low_price", 0),
                "등락률(%)": round(d.get("signed_change_rate", 0) * 100, 2),
                "거래대금(백만)": round(d.get("acc_trade_price_24h", 0) / 1e6, 1),
            })

        df = pd.DataFrame(rows)
        if df.empty:
            st.warning("데이터가 없습니다.")
            return

        # 검색 필터
        search_q = st.text_input("🔍 종목 검색", key="mkt_search",
                                  placeholder="예: BTC, ETH, XRP")
        if search_q:
            df = df[df["티커"].str.contains(search_q.strip().upper(), case=False)]

        sort_map = {"거래대금": "거래대금(백만)", "등락률": "등락률(%)", "현재가": "현재가", "티커": "티커"}
        df = df.sort_values(sort_map[sort_opt], ascending=(sort_opt == "티커"))

        m1, m2, m3 = st.columns(3)
        m1.metric("KRW 마켓 종목", f"{len(df)}개")
        if len(df) > 0:
            top = df.loc[df["등락률(%)"].idxmax()]
            m2.metric(f"🔺 최대 상승 {top['티커']}", f"{top['현재가']:,.0f}", f"{top['등락률(%)']:+.2f}%")
            bot = df.loc[df["등락률(%)"].idxmin()]
            m3.metric(f"🔻 최대 하락 {bot['티커']}", f"{bot['현재가']:,.0f}", f"{bot['등락률(%)']:+.2f}%")

        st.divider()
        st.dataframe(
            df.style.format({
                "현재가": "{:,.0f}", "시가": "{:,.0f}", "고가": "{:,.0f}", "저가": "{:,.0f}",
                "등락률(%)": "{:+.2f}%", "거래대금(백만)": "{:,.1f}",
            }).map(
                lambda v: "color: #4caf50" if isinstance(v, float) and v > 0
                else ("color: #f44336" if isinstance(v, float) and v < 0 else ""),
                subset=["등락률(%)"],
            ),
            use_container_width=True, height=500, hide_index=True,
        )
        set_feature_status("market_price", "정상")

    except Exception as e:
        log(f"전체 시세 조회 오류: {e}", LEVEL_ERROR, "시세 조회")
        st.error(f"시세 조회 오류: {e}")


def _render_chart(tickers: list[str]):
    """캔들스틱 차트 + 이동평균선."""
    st.markdown("#### 📈 캔들스틱 차트")

    # ── 종목 검색 + 선택 ──
    search_q = st.text_input("🔍 종목 검색", key="chart_search",
                              placeholder="예: BTC, ETH, XRP — 입력하면 목록이 좁혀집니다")
    filtered = tickers
    if search_q:
        filtered = [t for t in tickers if search_q.strip().upper() in t.upper()]
        if not filtered:
            st.warning("검색 결과가 없습니다.")
            return

    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        symbol = st.selectbox("종목", filtered, key="chart_ticker")
    with c2:
        tf_map = {
            "1분봉": "minute1", "3분봉": "minute3", "5분봉": "minute5",
            "15분봉": "minute15", "30분봉": "minute30",
            "1시간봉": "minute60", "4시간봉": "minute240",
            "일봉": "day", "주봉": "week",
        }
        tf_label = st.selectbox("타임프레임", list(tf_map.keys()), index=6, key="chart_tf")
        interval = tf_map[tf_label]
    with c3:
        count = st.number_input("캔들 수", 20, 400, 100, 10, key="chart_count")

    # MA 파라미터
    ma1, ma2, ma3, ma4 = st.columns(4)
    show_ma5  = ma1.checkbox("MA5",  value=True, key="chart_ma5")
    show_ma20 = ma2.checkbox("MA20", value=True, key="chart_ma20")
    show_ma60 = ma3.checkbox("MA60", value=False, key="chart_ma60")
    show_vol  = ma4.checkbox("거래량", value=True, key="chart_vol")

    # 데이터 로드 (미마감 봉 제외, 버퍼 60개)
    df = api.get_ohlcv_with_buffer(symbol, interval=interval, count=int(count), max_ma=60)
    if df is None or df.empty:
        st.warning("차트 데이터를 가져오지 못했습니다.")
        return

    df["MA5"]  = df["close"].rolling(5).mean()
    df["MA20"] = df["close"].rolling(20).mean()
    df["MA60"] = df["close"].rolling(60).mean()

    # 최신 count 개 표시
    df_view = df.iloc[-int(count):]

    # ── 현재가 요약 (차트 위) ──
    last = df_view.iloc[-1]
    prev_close = df_view.iloc[-2]["close"] if len(df_view) > 1 else last["close"]
    chg = last["close"] - prev_close
    chg_pct = chg / prev_close * 100 if prev_close else 0

    i1, i2, i3, i4, i5 = st.columns(5)
    i1.metric("전봉 종가",   f"{last['close']:,.0f}",  f"{chg:+,.0f} ({chg_pct:+.2f}%)")
    i2.metric("시가",        f"{last['open']:,.0f}")
    i3.metric("고가",        f"{last['high']:,.0f}")
    i4.metric("저가",        f"{last['low']:,.0f}")
    i5.metric("거래량",      f"{last['volume']:,.4f}")
    st.divider()

    # ── Plotly 캔들스틱 ──
    fig = go.Figure()

    # 캔들
    fig.add_trace(go.Candlestick(
        x=df_view.index,
        open=df_view["open"],
        high=df_view["high"],
        low=df_view["low"],
        close=df_view["close"],
        name="캔들",
        increasing_line_color="#ef5350",   # 양봉: 빨강
        decreasing_line_color="#42a5f5",   # 음봉: 파랑
        increasing_fillcolor="#ef5350",
        decreasing_fillcolor="#42a5f5",
    ))

    # MA 라인
    if show_ma5:
        fig.add_trace(go.Scatter(
            x=df_view.index, y=df_view["MA5"],
            name="MA5", line=dict(color="#ffeb3b", width=1.3), mode="lines"
        ))
    if show_ma20:
        fig.add_trace(go.Scatter(
            x=df_view.index, y=df_view["MA20"],
            name="MA20", line=dict(color="#ff9800", width=1.5), mode="lines"
        ))
    if show_ma60:
        fig.add_trace(go.Scatter(
            x=df_view.index, y=df_view["MA60"],
            name="MA60", line=dict(color="#ab47bc", width=1.8), mode="lines"
        ))

    fig.update_layout(
        height=480,
        plot_bgcolor="#1a1e2e",
        paper_bgcolor="#1a1e2e",
        font=dict(color="#c8cfff", family="Inter"),
        xaxis=dict(
            rangeslider=dict(visible=False),
            gridcolor="rgba(120,130,200,0.12)",
            color="#8890b8",
        ),
        yaxis=dict(
            gridcolor="rgba(120,130,200,0.12)",
            color="#8890b8",
            side="right",
        ),
        legend=dict(
            bgcolor="rgba(30,34,54,0.8)",
            bordercolor="rgba(120,130,200,0.2)",
            borderwidth=1,
            orientation="h",
            yanchor="bottom", y=1.02, xanchor="left", x=0,
        ),
        margin=dict(l=0, r=60, t=30, b=10),
        hovermode="x unified",
    )
    st.plotly_chart(fig, use_container_width=True)

    # ── 거래량 차트 ──
    if show_vol:
        vol_fig = go.Figure()
        colors = ["#ef5350" if c >= o else "#42a5f5"
                  for c, o in zip(df_view["close"], df_view["open"])]
        vol_fig.add_trace(go.Bar(
            x=df_view.index, y=df_view["volume"],
            name="거래량", marker_color=colors, opacity=0.8,
        ))
        vol_fig.update_layout(
            height=160,
            plot_bgcolor="#1a1e2e", paper_bgcolor="#1a1e2e",
            font=dict(color="#c8cfff"),
            xaxis=dict(gridcolor="rgba(120,130,200,0.12)", color="#8890b8"),
            yaxis=dict(gridcolor="rgba(120,130,200,0.12)", color="#8890b8", side="right"),
            margin=dict(l=0, r=60, t=5, b=10),
            showlegend=False,
        )
        st.plotly_chart(vol_fig, use_container_width=True)


    with st.expander("📄 원본 데이터"):
        df_show = df_view.copy()
        fmt_cols = {c: "{:,.0f}" for c in ["open", "high", "low", "close", "MA5", "MA20", "MA60"]}
        fmt_cols["volume"] = "{:,.4f}"
        st.dataframe(
            df_show.iloc[::-1].style.format(fmt_cols),
            use_container_width=True, height=300,
        )

    set_feature_status("ohlcv_chart", "정상")


def _render_orderbook(tickers: list[str]):
    """매수/매도 호가 오더북."""
    st.markdown("#### 📋 호가 (오더북)")

    # 검색 + 선택
    search_q = st.text_input("🔍 종목 검색", key="ob_search", placeholder="예: BTC, ETH")
    filtered = tickers
    if search_q:
        filtered = [t for t in tickers if search_q.strip().upper() in t.upper()]
    symbol = st.selectbox("종목", filtered if filtered else tickers, key="ob_ticker")

    if st.button("🔄 새로고침", key="ob_refresh"):
        pass

    ob = api.get_orderbook(symbol)
    asks = ob.get("asks", [])
    bids = ob.get("bids", [])

    if not asks and not bids:
        st.warning("호가 데이터 없음.")
        return

    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("🔴 **매도호가 (Asks)**")
        df_a = pd.DataFrame(asks[:15], columns=["가격", "수량"])
        df_a = df_a.sort_values("가격", ascending=False)
        df_a["금액(백만)"] = (df_a["가격"] * df_a["수량"] / 1e6).round(2)
        st.dataframe(df_a.style.format({"가격": "{:,.0f}", "수량": "{:.6f}", "금액(백만)": "{:.2f}"}),
                     use_container_width=True, hide_index=True)

    with col_b:
        st.markdown("🟢 **매수호가 (Bids)**")
        df_b = pd.DataFrame(bids[:15], columns=["가격", "수량"])
        df_b["금액(백만)"] = (df_b["가격"] * df_b["수량"] / 1e6).round(2)
        st.dataframe(df_b.style.format({"가격": "{:,.0f}", "수량": "{:.6f}", "금액(백만)": "{:.2f}"}),
                     use_container_width=True, hide_index=True)

    if asks and bids:
        best_ask, best_bid = asks[0][0], bids[0][0]
        spread = best_ask - best_bid
        s1, s2, s3 = st.columns(3)
        s1.metric("최우선 매도", f"{best_ask:,.0f}")
        s2.metric("최우선 매수", f"{best_bid:,.0f}")
        s3.metric("스프레드", f"{spread:,.0f} ({spread/best_bid*100:.3f}%)")

    set_feature_status("orderbook", "정상")
