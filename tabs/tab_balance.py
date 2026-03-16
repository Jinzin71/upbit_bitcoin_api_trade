"""
tabs/tab_balance.py
잔고 조회 탭: 보유 자산, 평단가, 현재가, 평가손익, 수익률.
"""

import pyupbit
import pandas as pd
import streamlit as st
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.upbit_api as api


def render(upbit: pyupbit.Upbit | None):
    """잔고 탭 렌더링."""
    st.subheader("💰 내 잔고 현황")

    if not upbit:
        st.warning("⚠️ API 키를 사이드바에 입력해주세요.")
        return

    if st.button("🔄 잔고 새로고침", key="bal_refresh"):
        pass  # 아래에서 바로 조회

    df = api.get_balances(upbit)

    if df.empty:
        st.info("보유 중인 자산이 없습니다.")
        return

    # ─── KRW 잔고 강조 ───
    krw_df = df[df["화폐"] == "KRW"]
    coin_df = df[df["화폐"] != "KRW"].copy()

    if not krw_df.empty:
        krw_free = float(krw_df.iloc[0]["보유량"])
        krw_locked = float(krw_df.iloc[0]["거래중(locked)"])
        c1, c2, c3 = st.columns(3)
        c1.metric("💵 원화(KRW) 가용", f"{krw_free:,.0f} 원")
        c2.metric("🔒 거래중(locked)", f"{krw_locked:,.0f} 원")
        c3.metric("💰 총 원화", f"{krw_free + krw_locked:,.0f} 원")

    st.divider()

    # ─── 코인 보유 현황 ───
    if coin_df.empty:
        st.info("보유 중인 코인이 없습니다.")
        set_feature_status("balance", "정상")
        return

    st.markdown("#### 📦 보유 코인 상세")

    # 현재가 일괄 조회
    coin_tickers = [f"KRW-{row['화폐']}" for _, row in coin_df.iterrows()]
    try:
        prices = pyupbit.get_current_price(coin_tickers) or {}
    except Exception:
        prices = {}

    rows = []
    total_eval = 0.0
    total_buy_val = 0.0

    for _, row in coin_df.iterrows():
        currency = row["화폐"]
        ticker = f"KRW-{currency}"
        qty = float(row["총보유"])
        avg_price = float(row["평균 매수가"])
        cur_price = prices.get(ticker, avg_price)

        eval_val = qty * cur_price
        buy_val = qty * avg_price
        pnl = eval_val - buy_val
        pnl_pct = (pnl / buy_val * 100) if buy_val > 0 else 0

        total_eval += eval_val
        total_buy_val += buy_val

        rows.append({
            "코인": currency,
            "보유량": qty,
            "평균 매수가": avg_price,
            "현재가": cur_price,
            "평가금액(KRW)": eval_val,
            "평가손익(KRW)": pnl,
            "수익률(%)": round(pnl_pct, 2),
        })

    df_coins = pd.DataFrame(rows)

    # ─── 총 평가 요약 ───
    total_pnl = total_eval - total_buy_val
    total_pnl_pct = (total_pnl / total_buy_val * 100) if total_buy_val > 0 else 0
    krw_total = float(krw_df.iloc[0]["총보유"]) if not krw_df.empty else 0
    portfolio_total = total_eval + krw_total

    s1, s2, s3 = st.columns(3)
    s1.metric("📊 총 코인 평가금액", f"{total_eval:,.0f} ₩")
    s2.metric("📈 총 평가손익", f"{total_pnl:+,.0f} ₩", f"{total_pnl_pct:+.2f}%")
    s3.metric("💼 포트폴리오 총합", f"{portfolio_total:,.0f} ₩")

    st.divider()

    # ─── 코인 테이블 ───
    def color_pnl(v):
        if isinstance(v, (int, float)):
            if v > 0:
                return "color: #4caf50"
            if v < 0:
                return "color: #f44336"
        return ""

    st.dataframe(
        df_coins.style.format({
            "보유량": "{:.8f}",
            "평균 매수가": "{:,.0f}",
            "현재가": "{:,.0f}",
            "평가금액(KRW)": "{:,.0f}",
            "평가손익(KRW)": "{:+,.0f}",
            "수익률(%)": "{:+.2f}%",
        }).applymap(color_pnl, subset=["평가손익(KRW)", "수익률(%)"]),
        use_container_width=True,
        hide_index=True,
    )

    log("잔고 조회 완료", LEVEL_INFO, "잔고 조회")
    set_feature_status("balance", "정상")

    # 사용자 확인
    if st.button("✅ 잔고 확인 완료", key="bal_confirm"):
        set_feature_status("balance", "완료", "사용자 확인 완료")
        st.success("잔고 탭이 완료 상태로 변경되었습니다.")
