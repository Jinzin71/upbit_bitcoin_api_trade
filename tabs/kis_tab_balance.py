"""
tabs/kis_tab_balance.py
한국투자증권 잔고 조회 탭: 예수금, 보유 종목, 평단가, 현재가, 평가손익, 수익률.
"""

import pandas as pd
import streamlit as st
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.kis_api as kis


def render():
    """잔고 탭 렌더링."""
    st.subheader("💰 내 잔고 현황")

    if not kis._has_keys():
        st.warning("⚠️ API 키를 설정해주세요.")
        return
    if not kis._has_account():
        st.warning("⚠️ .env 파일에 KIS_ACCT_NO (계좌번호)를 설정해주세요.")
        return

    if st.button("🔄 잔고 새로고침", key="kis_bal_refresh"):
        pass

    bal = kis.get_balance()
    if bal is None:
        st.error("잔고 조회에 실패했습니다.")
        return

    # 예수금 정보
    deposit = bal.get("deposit", 0)
    total_eval = bal.get("total_eval", 0)

    c1, c2 = st.columns(2)
    c1.metric("💵 예수금 (KRW)", f"{deposit:,.0f} 원")
    c2.metric("💼 총 평가금액", f"{total_eval:,.0f} 원")

    st.divider()

    # 보유 종목
    holdings = bal.get("holdings", [])
    if not holdings:
        st.info("보유 중인 종목이 없습니다.")
        set_feature_status("balance", "정상")
        return

    st.markdown("#### 📦 보유 종목 상세")

    total_eval_sum = sum(h["평가금액"] for h in holdings)
    total_buy_sum = sum(h["매입금액"] for h in holdings)
    total_pnl = total_eval_sum - total_buy_sum
    total_pnl_pct = (total_pnl / total_buy_sum * 100) if total_buy_sum > 0 else 0

    s1, s2, s3 = st.columns(3)
    s1.metric("📊 총 종목 평가금액", f"{total_eval_sum:,.0f} ₩")
    s2.metric("📈 총 평가손익", f"{total_pnl:+,.0f} ₩", f"{total_pnl_pct:+.2f}%")
    s3.metric("💼 포트폴리오 총합", f"{deposit + total_eval_sum:,.0f} ₩")

    st.divider()

    df = pd.DataFrame(holdings)

    def color_pnl(v):
        if isinstance(v, (int, float)):
            if v > 0: return "color: #ef5350"
            if v < 0: return "color: #42a5f5"
        return ""

    st.dataframe(
        df.style.format({
            "보유수량": "{:,.0f}",
            "매수평균가": "{:,.0f}",
            "현재가": "{:,.0f}",
            "평가금액": "{:,.0f}",
            "평가손익": "{:+,.0f}",
            "수익률": "{:+.2f}%",
            "매입금액": "{:,.0f}",
        }).map(color_pnl, subset=["평가손익", "수익률"]),
        use_container_width=True,
        hide_index=True,
    )

    log("KIS 잔고 조회 완료", LEVEL_INFO, "KIS 잔고")
    set_feature_status("balance", "정상")

    if st.button("✅ 잔고 확인 완료", key="kis_bal_confirm"):
        set_feature_status("balance", "완료", "사용자 확인 완료")
        st.success("잔고 탭이 완료 상태로 변경되었습니다.")
