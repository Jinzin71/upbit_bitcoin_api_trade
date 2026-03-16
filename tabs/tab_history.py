"""
tabs/tab_history.py
거래 내역 탭: 체결 내역, 미체결 주문, 입출금 내역 조회.
"""

import pyupbit
import pandas as pd
import streamlit as st
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.upbit_api as api


def render(upbit: pyupbit.Upbit | None, tickers: list[str]):
    """거래 내역 탭 렌더링."""
    st.subheader("📒 거래 내역 & 미체결 주문")

    if not upbit:
        st.warning("⚠️ API 키를 사이드바에 입력해주세요.")
        return

    sub_open, sub_done, sub_deposit = st.tabs([
        "⏳ 미체결 주문",
        "✅ 체결 내역",
        "🏦 입출금 내역",
    ])

    with sub_open:
        _render_open_orders(upbit, tickers)

    with sub_done:
        _render_trade_history(upbit, tickers)

    with sub_deposit:
        _render_deposit_history(upbit)


def _render_open_orders(upbit: pyupbit.Upbit, tickers: list[str]):
    """미체결 주문 목록."""
    st.markdown("#### ⏳ 미체결 주문 현황")

    c1, c2 = st.columns([2, 1])
    with c1:
        open_ticker = st.selectbox("종목 선택 (전체 조회 시 KRW-BTC)", tickers, key="hist_open_ticker")
    with c2:
        if st.button("🔄 새로고침", key="hist_open_refresh"):
            pass

    df = api.get_open_orders(upbit, open_ticker)

    if df.empty:
        st.info("미체결 주문이 없습니다.")
        set_feature_status("order_cancel", "정상")
        return

    # 색상 강조
    def color_side(v):
        if v == "매수":
            return "color: #4caf50"
        elif v == "매도":
            return "color: #f44336"
        return ""

    st.dataframe(
        df.style.format({"가격": "{:,.0f}", "주문수량": "{:.6f}", "체결량": "{:.6f}", "남은수량": "{:.6f}"})
          .map(color_side, subset=["구분"]),
        use_container_width=True,
        hide_index=True,
    )
    st.caption(f"총 {len(df)}건의 미체결 주문")

    # 빠른 취소
    st.divider()
    cancel_uuid = st.text_input("UUID로 취소", key="hist_cancel_uuid",
                                 placeholder="UUID를 복사해서 붙여넣기")
    if st.button("🚫 주문 취소", key="hist_cancel_btn"):
        if cancel_uuid:
            result = api.cancel_order(upbit, cancel_uuid.strip())
            if "error" in result:
                st.error(f"취소 실패: {result['error']}")
            else:
                st.success("✅ 주문 취소 완료")
                st.json(result)
        else:
            st.warning("UUID를 입력해주세요.")

    log("미체결 주문 조회 완료", LEVEL_INFO, "미체결 주문")


def _render_trade_history(upbit, tickers: list[str]):
    """체결 완료 거래 내역."""
    st.markdown("#### ✅ 체결 내역")

    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        hist_ticker = st.selectbox("종목 선택", tickers, key="hist_done_ticker")
    with c2:
        page = st.number_input("페이지", 1, 20, 1, key="hist_done_page")
    with c3:
        if st.button("🔄 조회", key="hist_done_refresh"):
            st.rerun()

    with st.spinner("체결 내역 조회 중..."):
        df = api.get_trade_history(upbit, hist_ticker, page=int(page))

    if df is None or df.empty:
        st.info(f"체결 내역이 없습니다. (종목: {hist_ticker}, 페이지: {page})")
        st.caption("⚠️ 업비트 API는 최근 완료 주문 기준으로 조회됩니다.")
        return

    def color_side(v):
        if v == "매수": return "color: #4caf50"
        if v == "매도": return "color: #f44336"
        return ""

    # 합계 계산
    buy_total  = df[df["구분"] == "매수"]["체결금액"].sum()
    sell_total = df[df["구분"] == "매도"]["체결금액"].sum()
    fee_total  = df["수수료"].sum()

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("조회 건수",   f"{len(df)}건")
    m2.metric("총 매수금액", f"{buy_total:,.0f} ₩")
    m3.metric("총 매도금액", f"{sell_total:,.0f} ₩")
    m4.metric("총 수수료",   f"{fee_total:,.4f} ₩")

    st.divider()

    st.dataframe(
        df.style.format({
            "체결가": "{:,.0f}",
            "체결량": "{:.6f}",
            "체결금액": "{:,.0f}",
            "수수료": "{:,.4f}",
        }).map(color_side, subset=["구분"]),
        use_container_width=True,
        hide_index=True,
    )
    st.caption(f"페이지 {page} | {hist_ticker} 종목 체결 내역")
    log(f"체결 내역 조회 완료: {hist_ticker} {len(df)}건", LEVEL_INFO, "거래 내역")


def _render_deposit_history(upbit: pyupbit.Upbit):
    """입출금 내역 조회."""
    st.markdown("#### 🏦 입출금 내역")
    st.caption("pyupbit를 통해 원화(KRW) 입출금 내역을 조회합니다.")

    col1, col2 = st.columns(2)
    with col1:
        if st.button("📥 원화 입금 내역", key="hist_deposit_btn"):
            try:
                raw = upbit.get_deposit("KRW")
                if raw and isinstance(raw, list):
                    rows = []
                    for d in raw:
                        rows.append({
                            "유형": "입금",
                            "화폐": d.get("currency", "KRW"),
                            "금액": float(d.get("amount", 0)),
                            "상태": d.get("state", ""),
                            "시각": d.get("created_at", ""),
                        })
                    df = pd.DataFrame(rows)
                    st.dataframe(df.style.format({"금액": "{:,.0f}"}),
                                use_container_width=True, hide_index=True)
                else:
                    st.info("입금 내역이 없거나 조회 실패.")
            except Exception as e:
                st.error(f"입금 조회 실패: {e}")
                log(f"입금 내역 조회 실패: {e}", LEVEL_ERROR, "거래 내역")

    with col2:
        if st.button("📤 원화 출금 내역", key="hist_withdraw_btn"):
            try:
                raw = upbit.get_withdraw("KRW")
                if raw and isinstance(raw, list):
                    rows = []
                    for d in raw:
                        rows.append({
                            "유형": "출금",
                            "화폐": d.get("currency", "KRW"),
                            "금액": float(d.get("amount", 0)),
                            "상태": d.get("state", ""),
                            "시각": d.get("created_at", ""),
                        })
                    df = pd.DataFrame(rows)
                    st.dataframe(df.style.format({"금액": "{:,.0f}"}),
                                use_container_width=True, hide_index=True)
                else:
                    st.info("출금 내역이 없거나 조회 실패.")
            except Exception as e:
                st.error(f"출금 조회 실패: {e}")
                log(f"출금 내역 조회 실패: {e}", LEVEL_ERROR, "거래 내역")
