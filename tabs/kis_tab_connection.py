"""
tabs/kis_tab_connection.py
한국투자증권 연결 상태 점검 탭 UI.
"""

import streamlit as st
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.kis_api as kis


def render():
    """KIS 연결 상태 탭 렌더링."""
    st.subheader("🔌 한국투자증권 연결 상태 점검")

    if not kis._has_keys():
        st.error("⚠️ API 키가 설정되지 않았습니다. .env 파일에서 KIS_APP_KEY, KIS_APP_SECRET을 설정하세요.")
        set_feature_status("connection", "오류", "KIS API 키 미입력")
        _show_public_status()
        return

    col_btn, col_status = st.columns([1, 3])

    with col_btn:
        run_check = st.button("🔄 연결 점검 실행", use_container_width=True, key="kis_conn_check_btn")

    if run_check or "kis_conn_result" not in st.session_state:
        with st.spinner("한국투자증권 서버에 연결 중..."):
            result = kis.check_connection()
            st.session_state["kis_conn_result"] = result

    result = st.session_state.get("kis_conn_result", {})
    is_ok = result.get("ok", False)

    if is_ok:
        st.success(f"🟢 **연결됨** — 응답속도: {result['response_ms']}ms")
        set_feature_status("connection", "정상")
    else:
        st.error(f"🔴 **연결 오류** — {result.get('error', '알 수 없는 오류')}")
        set_feature_status("connection", "오류", result.get("error", ""))

    if result.get("error") and is_ok:
        st.warning(f"⚠️ {result['error']}")

    st.divider()

    # 세부 점검 항목
    st.markdown("#### 📋 항목별 점검 결과")

    checks = [
        ("API 키 설정", True, "APP Key / APP Secret 로드 완료"),
        ("서버 응답", is_ok, f"{result.get('response_ms', '-')}ms"),
        ("토큰 발급", is_ok, "OAuth 토큰 정상 발급" if is_ok else result.get("error", "")),
        ("계좌 설정", kis._has_account(), f"계좌: {kis._ACCT_NO[:4]}****" if kis._has_account() else "계좌번호 미설정"),
        ("잔고 조회", result.get("deposit", 0) > 0,
         f"예수금: {result.get('deposit', 0):,.0f}원" if result.get("deposit", 0) > 0 else "미확인"),
    ]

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

    if is_ok:
        if st.button("✅ 연결 상태 확인 완료 (정상으로 표시)", key="kis_conn_confirm_ok"):
            set_feature_status("connection", "완료", "사용자 확인 완료")
            set_feature_status("env_setup", "완료", "KIS API 키 인증 성공")
            st.success("연결 상태가 완료로 업데이트되었습니다.")
            log("사용자가 KIS 연결 상태를 '완료'로 확인", LEVEL_INFO, "KIS 연결")


def _show_public_status():
    """주요 종목 현재가 (인증 필요)."""
    st.markdown("#### 📊 주요 종목 현재가")

    if not kis._has_keys():
        st.caption("API 키 설정 후 현재가를 조회할 수 있습니다.")
        return

    try:
        major_codes = [("005930", "삼성전자"), ("000660", "SK하이닉스"), ("035420", "NAVER")]
        cols = st.columns(len(major_codes))
        for i, (code, name) in enumerate(major_codes):
            info = kis.get_current_price(code)
            if info and info.get("현재가", 0) > 0:
                price = info["현재가"]
                change = info.get("등락률", 0)
                cols[i].metric(name, f"{price:,.0f} ₩", f"{change:+.2f}%")
            else:
                cols[i].metric(name, "조회 실패")
    except Exception as e:
        st.caption(f"시세 조회 오류: {e}")
