"""
tabs/kis_tab_history.py
한국투자증권 거래 내역 탭: 미체결 주문, 체결 내역 조회.
"""

import pandas as pd
import streamlit as st
from datetime import datetime, timedelta
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.kis_api as kis


def render():
    """거래 내역 탭 렌더링."""
    st.subheader("📒 거래 내역 & 미체결 주문")

    if not kis._has_keys():
        st.warning("⚠️ API 키를 설정해주세요.")
        return
    if not kis._has_account():
        st.warning("⚠️ .env 파일에 KIS_ACCT_NO (계좌번호)를 설정해주세요.")
        return

    sub_open, sub_done = st.tabs(["⏳ 미체결 주문", "✅ 체결 내역"])

    with sub_open:
        _render_open_orders()

    with sub_done:
        _render_trade_history()


def _render_open_orders():
    """미체결(정정/취소 가능) 주문 현황."""
    st.markdown("#### ⏳ 미체결 주문 현황")

    if st.button("🔄 새로고침", key="kis_hist_open_refresh"):
        pass

    df = kis.get_open_orders()

    if df.empty:
        st.info("미체결 주문이 없습니다.")
        set_feature_status("order_cancel", "정상")
        return

    def color_side(v):
        if v == "매수": return "color: #ef5350"
        if v == "매도": return "color: #42a5f5"
        return ""

    st.dataframe(
        df.style.format({
            "주문수량": "{:,.0f}", "체결수량": "{:,.0f}",
            "남은수량": "{:,.0f}", "주문가격": "{:,.0f}",
        }).map(color_side, subset=["구분"]),
        use_container_width=True,
        hide_index=True,
    )
    st.caption(f"총 {len(df)}건의 미체결 주문")

    # 빠른 취소
    st.divider()
    c1, c2 = st.columns(2)
    cancel_no = c1.text_input("주문번호로 취소", key="kis_hist_cancel_no", placeholder="주문번호")
    cancel_code = c2.text_input("종목코드", key="kis_hist_cancel_code", placeholder="종목코드")

    if st.button("🚫 주문 취소", key="kis_hist_cancel_btn"):
        if cancel_no:
            result = kis.cancel_order(cancel_no.strip(), cancel_code.strip(), 0)
            if "error" in result:
                st.error(f"취소 실패: {result['error']}")
            else:
                st.success("✅ 주문 취소 완료")
                st.json(result)
        else:
            st.warning("주문번호를 입력해주세요.")

    log("KIS 미체결 주문 조회 완료", LEVEL_INFO, "KIS 거래내역")


def _render_trade_history():
    """체결 완료 거래 내역."""
    st.markdown("#### ✅ 체결 내역")

    c1, c2, c3 = st.columns([1, 1, 1])
    with c1:
        start_date = st.date_input("시작일",
                                    value=(datetime.now() - timedelta(days=7)).date(),
                                    key="kis_hist_start")
    with c2:
        end_date = st.date_input("종료일",
                                  value=datetime.now().date(),
                                  key="kis_hist_end")
    with c3:
        if st.button("🔄 조회", key="kis_hist_done_refresh"):
            pass

    with st.spinner("체결 내역 조회 중..."):
        df = kis.get_daily_orders(
            start_date=start_date.strftime("%Y%m%d"),
            end_date=end_date.strftime("%Y%m%d"),
        )

    if df is None or df.empty:
        st.info(f"체결 내역이 없습니다. ({start_date} ~ {end_date})")
        return

    def color_side(v):
        if v == "매수": return "color: #ef5350"
        if v == "매도": return "color: #42a5f5"
        return ""

    # 합계 계산
    buy_total = df[df["구분"] == "매수"]["체결금액"].sum()
    sell_total = df[df["구분"] == "매도"]["체결금액"].sum()

    m1, m2, m3 = st.columns(3)
    m1.metric("조회 건수", f"{len(df)}건")
    m2.metric("총 매수금액", f"{buy_total:,.0f} ₩")
    m3.metric("총 매도금액", f"{sell_total:,.0f} ₩")

    st.divider()

    st.dataframe(
        df.style.format({
            "주문수량": "{:,.0f}",
            "체결수량": "{:,.0f}",
            "주문가격": "{:,.0f}",
            "체결평균가": "{:,.0f}",
            "체결금액": "{:,.0f}",
        }).map(color_side, subset=["구분"]),
        use_container_width=True,
        hide_index=True,
    )
    st.caption(f"{start_date} ~ {end_date} 주문 체결 내역")
    log(f"KIS 체결 내역 조회: {len(df)}건", LEVEL_INFO, "KIS 거래내역")
