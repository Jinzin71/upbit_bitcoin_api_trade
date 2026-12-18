"""
app.py — 통합 트레이딩 대시보드 메인 진입점
업비트 + 한국투자증권 플랫폼 전환 가능.
"""

import os
import streamlit as st
from dotenv import load_dotenv
from datetime import datetime

# 유틸리티
from utils.state import init_session_state
from utils.logger import log, LEVEL_INFO
from utils import history as hist

# ─── 환경 변수 로드 ───
load_dotenv()

# ─── 페이지 설정 ───
st.set_page_config(
    page_title="Trading Dashboard",
    page_icon="🚀",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ─── CSS ───
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"] { font-family: 'Inter', sans-serif; }

/* ── 사이드바: 밝은 다크 + 선명한 텍스트 ── */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #1e2130 0%, #252a3d 100%);
    border-right: 1px solid rgba(150,160,255,0.12);
}
[data-testid="stSidebar"] * {
    color: #d8ddf0 !important;
}
[data-testid="stSidebar"] .stTextInput label,
[data-testid="stSidebar"] .stSlider label,
[data-testid="stSidebar"] .stCheckbox label,
[data-testid="stSidebar"] .stMarkdown p,
[data-testid="stSidebar"] h2,
[data-testid="stSidebar"] h3 {
    color: #e8ecff !important;
    font-weight: 600 !important;
}
[data-testid="stSidebar"] .stTextInput input {
    background: rgba(255,255,255,0.08) !important;
    color: #ffffff !important;
    border: 1px solid rgba(150,160,255,0.25) !important;
    border-radius: 8px !important;
}
[data-testid="stSidebar"] .stButton > button {
    background: rgba(103,126,234,0.25) !important;
    color: #dde3ff !important;
    border: 1px solid rgba(103,126,234,0.4) !important;
}
[data-testid="stSidebar"] .stSuccess {
    background: rgba(76,175,80,0.2) !important;
    color: #a5f3a8 !important;
    border-radius: 8px;
    font-weight: 600;
}
[data-testid="stSidebar"] .stError {
    background: rgba(244,67,54,0.2) !important;
    color: #ffb3ae !important;
    border-radius: 8px;
    font-weight: 600;
}

/* ── 메트릭 카드 ── */
[data-testid="stMetric"] {
    background: linear-gradient(135deg, #252a45 0%, #2e3560 100%);
    border: 1px solid rgba(120,130,255,0.2);
    border-radius: 12px;
    padding: 14px 18px;
    box-shadow: 0 4px 16px rgba(0,0,0,0.25);
}
[data-testid="stMetricValue"] { font-size: 1.45rem !important; font-weight: 700 !important; color: #eef0ff !important; }
[data-testid="stMetricLabel"] { font-size: 0.82rem !important; color: #a0a8d0 !important; font-weight: 500 !important; }
[data-testid="stMetricDelta"] { font-size: 0.85rem !important; font-weight: 600 !important; }

/* ── 탭 ── */
.stTabs [data-baseweb="tab-list"] {
    gap: 4px;
    background: rgba(30,33,48,0.7);
    border-radius: 12px;
    padding: 4px;
    flex-wrap: wrap;
}
.stTabs [data-baseweb="tab"] {
    border-radius: 8px;
    padding: 7px 13px;
    font-weight: 600;
    font-size: 0.88rem;
    color: #b0b8e0 !important;
}
.stTabs [aria-selected="true"] {
    background: rgba(103,126,234,0.3) !important;
    color: #ffffff !important;
}

/* ── 버튼 ── */
.stButton > button {
    border-radius: 8px; font-weight: 600;
    transition: all 0.2s ease; border: none;
}
.stButton > button:hover {
    transform: translateY(-1px);
    box-shadow: 0 4px 12px rgba(100,100,255,0.35);
}

/* ── 타이틀 그라데이션 ── */
h1 {
    background: linear-gradient(90deg, #7b9ef8, #a78bfa);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    font-weight: 800 !important;
}
h2, h3 { color: #c8cfff !important; }
hr { border-color: rgba(120,130,255,0.12) !important; }

/* ── 데이터프레임 ── */
.stDataFrame { border-radius: 10px; overflow: hidden; }

/* ── 캡션 ── */
[data-testid="stCaptionContainer"] { color: #8890b8 !important; }
</style>
""", unsafe_allow_html=True)

# ─── Session State 초기화 ───
init_session_state()

# ─── HISTORY 자동 갱신 (매 렌더링마다) ───
hist.auto_record_from_changelog()

# ═══════════════════════════════════════════════════════
# 사이드바: 플랫폼 선택
# ═══════════════════════════════════════════════════════
st.sidebar.markdown("## 🏦 플랫폼 선택")
platform = st.sidebar.radio(
    "거래소",
    ["🪙 업비트 (Upbit)", "📈 한국투자증권 (KIS)"],
    key="sb_platform",
    label_visibility="collapsed",
)
is_upbit = "업비트" in platform

st.sidebar.divider()

# ═══════════════════════════════════════════════════════
# 사이드바: API 키 입력 (플랫폼별)
# ═══════════════════════════════════════════════════════
if is_upbit:
    # ─── 업비트 모드 ───
    import utils.upbit_api as upbit_api
    from tabs import (
        tab_connection, tab_market, tab_balance, tab_order,
        tab_scheduled, tab_monitor, tab_dashboard, tab_log, tab_history, tab_agents,
        tab_backtest,
    )

    st.sidebar.markdown("## 🔑 Upbit API 설정")
    access_key = st.sidebar.text_input(
        "Access Key", value=os.getenv("UPBIT_ACCESS_KEY", ""),
        type="password", key="sb_access",
    )
    secret_key = st.sidebar.text_input(
        "Secret Key", value=os.getenv("UPBIT_SECRET_KEY", ""),
        type="password", key="sb_secret",
    )

    upbit = upbit_api.get_upbit_with_keys(access_key, secret_key)

    st.sidebar.divider()
    if upbit:
        st.sidebar.success("🟢 Upbit API 연결됨")
    else:
        st.sidebar.error("🔴 API 키 미입력")

    # 자동 새로고침
    st.sidebar.divider()
    st.sidebar.markdown("### ⏱️ 자동 새로고침")
    auto_refresh = st.sidebar.checkbox("자동 새로고침 활성화", key="sb_auto")
    refresh_sec = st.sidebar.slider("주기(초)", 5, 60, 15, disabled=not auto_refresh, key="sb_refresh_sec")

    # 헤더
    st.title("🪙 업비트 트레이딩 대시보드")
    st.caption(f"마지막 업데이트: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | pyupbit 기반")

    # KRW 티커
    @st.cache_data(ttl=300)
    def load_tickers():
        return upbit_api.get_krw_tickers()
    tickers = load_tickers()

    # 탭 구성 (11개)
    (tab_conn, tab_mkt, tab_bal, tab_ord, tab_sch,
     tab_mon, tab_his, tab_dash, tab_logs, tab_agt, tab_bt) = st.tabs([
        "🔌 연결 상태", "📊 시세/차트/호가", "💰 잔고",
        "🛒 수동 주문", "⏰ 예약 주문", "🔭 전략 모니터링",
        "📒 거래 내역", "📋 작업 대시보드", "📜 로그", "🤖 에이전트 팀", "🧪 백테스트·검증",
    ])

    with tab_conn:  tab_connection.render(upbit)
    with tab_mkt:   tab_market.render(tickers)
    with tab_bal:   tab_balance.render(upbit)
    with tab_ord:   tab_order.render(upbit, tickers)
    with tab_sch:   tab_scheduled.render(upbit, tickers)
    with tab_mon:   tab_monitor.render(tickers, upbit=upbit)
    with tab_his:   tab_history.render(upbit, tickers)
    with tab_dash:  tab_dashboard.render()
    with tab_logs:  tab_log.render()
    with tab_agt:   tab_agents.render(upbit)
    with tab_bt:    tab_backtest.render()

    # 자동 새로고침
    if auto_refresh:
        import time
        time.sleep(refresh_sec)
        st.rerun()

else:
    # ─── 한국투자증권 모드 ───
    import utils.kis_api as kis_api
    from tabs import (
        kis_tab_connection, kis_tab_market, kis_tab_balance, kis_tab_order,
        kis_tab_scheduled, kis_tab_monitor, kis_tab_history,
    )
    from tabs import tab_dashboard, tab_log

    st.sidebar.markdown("## 🔑 KIS API 설정")
    st.sidebar.text_input(
        "APP Key", value=os.getenv("KIS_APP_KEY", ""),
        type="password", key="sb_kis_app_key",
    )
    st.sidebar.text_input(
        "APP Secret", value=os.getenv("KIS_APP_SECRET", ""),
        type="password", key="sb_kis_app_secret",
    )
    st.sidebar.text_input(
        "계좌번호 (8자리)", value=os.getenv("KIS_ACCT_NO", ""),
        key="sb_kis_acct",
    )

    st.sidebar.divider()
    if kis_api._has_keys():
        st.sidebar.success("🟢 KIS API 키 설정됨")
        if kis_api._has_account():
            st.sidebar.success(f"🟢 계좌: {kis_api._ACCT_NO[:4]}****")
        else:
            st.sidebar.warning("⚠️ 계좌번호 미설정")
    else:
        st.sidebar.error("🔴 API 키 미입력")

    # 자동 새로고침
    st.sidebar.divider()
    st.sidebar.markdown("### ⏱️ 자동 새로고침")
    auto_refresh = st.sidebar.checkbox("자동 새로고침 활성화", key="sb_kis_auto")
    refresh_sec = st.sidebar.slider("주기(초)", 5, 60, 15, disabled=not auto_refresh, key="sb_kis_refresh_sec")

    # 헤더
    st.title("📈 한국투자증권 트레이딩 대시보드")
    st.caption(f"마지막 업데이트: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | KIS Open API 기반")

    # 탭 구성 (9개)
    (tab_conn, tab_mkt, tab_bal, tab_ord, tab_sch,
     tab_mon, tab_his, tab_dash, tab_logs) = st.tabs([
        "🔌 연결 상태", "📊 시세/차트/호가", "💰 잔고",
        "🛒 수동 주문", "⏰ 예약 주문", "🔭 전략 모니터링",
        "📒 거래 내역", "📋 작업 대시보드", "📜 로그",
    ])

    with tab_conn:  kis_tab_connection.render()
    with tab_mkt:   kis_tab_market.render()
    with tab_bal:   kis_tab_balance.render()
    with tab_ord:   kis_tab_order.render()
    with tab_sch:   kis_tab_scheduled.render()
    with tab_mon:   kis_tab_monitor.render()
    with tab_his:   kis_tab_history.render()
    with tab_dash:  tab_dashboard.render()
    with tab_logs:  tab_log.render()

    # 자동 새로고침
    if auto_refresh:
        import time
        time.sleep(refresh_sec)
        st.rerun()
