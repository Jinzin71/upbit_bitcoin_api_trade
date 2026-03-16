"""
tabs/tab_connection.py
업비트 연결 상태를 점검하는 탭 UI.
"""

import time
import pyupbit
import streamlit as st
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.upbit_api as api


def render(upbit: pyupbit.Upbit | None):
    """연결 상태 탭 렌더링."""
    st.subheader("🔌 업비트 연결 상태 점검")

    if not upbit:
        st.error("⚠️ API 키가 설정되지 않았습니다. 사이드바에서 키를 입력하세요.")
        set_feature_status("connection", "오류", "API 키 미입력")
        _show_public_status()
        return

    col_btn, col_status = st.columns([1, 3])

    with col_btn:
        run_check = st.button("🔄 연결 점검 실행", use_container_width=True, key="conn_check_btn")

    if run_check or "conn_result" not in st.session_state:
        with st.spinner("업비트 서버에 연결 중..."):
            result = api.check_connection(upbit)
            st.session_state["conn_result"] = result

    result = st.session_state.get("conn_result", {})
    is_ok = result.get("ok", False)

    # 상태 배지
    if is_ok:
        st.success(f"🟢 **연결됨** — 응답속도: {result['response_ms']}ms")
        set_feature_status("connection", "정상")
    else:
        st.error(f"🔴 **연결 오류** — {result.get('error', '알 수 없는 오류')}")
        set_feature_status("connection", "오류", result.get("error", ""))

    st.divider()

    # 세부 점검 항목
    st.markdown("#### 📋 항목별 점검 결과")

    checks = [
        ("API 키 설정", True, "Access Key / Secret Key 로드 완료"),
        ("서버 응답", is_ok, f"{result.get('response_ms', '-')}ms"),
        ("인증 (잔고 조회)", is_ok, f"KRW: {result.get('krw', 0):,.0f}원" if is_ok else result.get("error", "")),
        ("공개 API (시세)", None, ""),  # 별도 체크
    ]

    # 공개 API 점검
    try:
        price = pyupbit.get_current_price("KRW-BTC")
        pub_ok = price is not None and price > 0
        pub_msg = f"BTC 현재가: {price:,.0f}원" if pub_ok else "조회 실패"
    except Exception as e:
        pub_ok = False
        pub_msg = str(e)

    checks[3] = ("공개 API (시세)", pub_ok, pub_msg)

    for name, ok, detail in checks:
        row = st.columns([3, 1, 4])
        row[0].write(f"**{name}**")
        if ok is True:
            row[1].success("✅ 정상")
        elif ok is False:
            row[1].error("❌ 오류")
        else:
            row[1].warning("⏳ 대기")
        row[2].caption(detail)

    st.divider()
    _show_public_status()

    # 사용자 확인 버튼
    if is_ok:
        if st.button("✅ 연결 상태 확인 완료 (정상으로 표시)", key="conn_confirm_ok"):
            set_feature_status("connection", "완료", "사용자 확인 완료")
            set_feature_status("env_setup", "완료", "API 키 인증 성공")
            st.success("연결 상태가 완료로 업데이트되었습니다.")
            log("사용자가 연결 상태를 '완료'로 확인", LEVEL_INFO, "연결 상태")


def _show_public_status():
    """공개 API 시세 정보 (인증 없이 표시)."""
    st.markdown("#### 📊 실시간 주요 지수 (공개 API)")
    try:
        major = ["KRW-BTC", "KRW-ETH", "KRW-XRP"]
        prices = pyupbit.get_current_price(major)
        if prices:
            cols = st.columns(len(major))
            for i, ticker in enumerate(major):
                price = prices.get(ticker, 0)
                cols[i].metric(ticker.replace("KRW-", ""), f"{price:,.0f} ₩")
    except Exception as e:
        st.caption(f"공개 시세 조회 오류: {e}")
