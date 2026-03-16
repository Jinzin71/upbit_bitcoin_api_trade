"""
tabs/tab_order.py
수동 주문 탭: 시장가/지정가 매수·매도, 주문 취소.
- 매수: KRW 잔고 기반 주문가능 + 25/50/75/100% 버튼
- 매도: 코인 잔고 기반 주문가능 + 25/50/75/전량 버튼
"""

import pyupbit
import streamlit as st
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.upbit_api as api

# ── session_state 기본값 초기화 헬퍼 ──
_DEFAULTS = {
    "ord_buy_krw":        10000,
    "ord_buy_qty":        0.0,
    "ord_sell_qty_mkt":   0.0,
    "ord_sell_qty_lmt":   0.0,
}


def _init_order_state():
    for k, v in _DEFAULTS.items():
        if k not in st.session_state:
            st.session_state[k] = v


def render(upbit: pyupbit.Upbit | None, tickers: list[str]):
    """수동 주문 탭 렌더링."""
    st.subheader("🛒 수동 주문")

    if not upbit:
        st.warning("⚠️ API 키를 사이드바에 입력해주세요.")
        return

    _init_order_state()

    # ─── 종목 및 현재가 ───
    col_sym, col_type = st.columns([2, 1])
    with col_sym:
        ticker = st.selectbox("종목 선택", tickers, key="ord_ticker")
    with col_type:
        order_type = st.radio("주문 유형", ["시장가", "지정가"], horizontal=True, key="ord_type")

    coin = ticker.split("-")[1]

    try:
        cur_price = float(pyupbit.get_current_price(ticker) or 0)
    except Exception:
        cur_price = 0.0
    try:
        krw_bal = float(upbit.get_balance("KRW") or 0)
    except Exception:
        krw_bal = 0.0
    try:
        coin_bal = float(upbit.get_balance(ticker) or 0)
    except Exception:
        coin_bal = 0.0

    FEE_RATE = 0.0005
    krw_available = krw_bal * (1 - FEE_RATE)
    coin_value = coin_bal * cur_price

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"{ticker} 현재가", f"{cur_price:,.0f} ₩" if cur_price else "조회 실패")
    m2.metric("KRW 잔고",        f"{krw_bal:,.0f} ₩")
    m3.metric(f"{coin} 보유",    f"{coin_bal:,.6f}")
    m4.metric(f"{coin} 평가액",  f"{coin_value:,.0f} ₩" if cur_price else "-")
    st.divider()

    buy_col, sell_col = st.columns(2)

    # ══ 매수 ══
    with buy_col:
        st.markdown("#### 🟢 매수")
        max_buy = max(5000, int(krw_available))
        st.info(f"💰 주문가능: **{krw_available:,.0f} KRW** (수수료 0.05% 제외)")

        if order_type == "시장가":
            st.caption("빠른 입력")
            q1, q2, q3, q4 = st.columns(4)
            if q1.button("25%",  key="ord_buy_pct25"):
                st.session_state["ord_buy_krw"] = min(max(5000, int(krw_available * 0.25)), max_buy)
            if q2.button("50%",  key="ord_buy_pct50"):
                st.session_state["ord_buy_krw"] = min(max(5000, int(krw_available * 0.50)), max_buy)
            if q3.button("75%",  key="ord_buy_pct75"):
                st.session_state["ord_buy_krw"] = min(max(5000, int(krw_available * 0.75)), max_buy)
            if q4.button("최대", key="ord_buy_pct100"):
                st.session_state["ord_buy_krw"] = max_buy

            # value= 미사용 — session_state[key]가 위젯 값 제어
            st.session_state["ord_buy_krw"] = min(st.session_state["ord_buy_krw"], max_buy)
            buy_krw = st.number_input(
                "매수 금액 (KRW)",
                min_value=5000, max_value=max_buy, step=1000,
                key="ord_buy_krw",
            )
            if cur_price > 0:
                st.caption(f"예상 수량: ~{buy_krw / cur_price:,.6f} {coin}")

            if st.button("✅ 시장가 매수", use_container_width=True, type="primary", key="ord_btn_mkt_buy"):
                result = api.buy_market_order(upbit, ticker, buy_krw)
                if "error" in result:
                    st.error(f"매수 실패: {result['error']}")
                    set_feature_status("manual_buy", "오류", result["error"])
                else:
                    st.success("✅ 시장가 매수 완료!")
                    st.json(result)
                    set_feature_status("manual_buy", "정상")

        else:  # 지정가
            st.caption("빠른 입력 (KRW 기준)")
            q1, q2, q3, q4 = st.columns(4)
            default_price = int(cur_price * 0.98) if cur_price else 0
            # 지정가를 먼저 읽어야 수량 계산 가능 → 레이아웃상 price 먼저
            buy_price = st.number_input("매수 가격 (KRW)", min_value=0,
                                        value=default_price, step=100, key="ord_buy_price")
            effective_price = buy_price if buy_price > 0 else (cur_price or 1)

            if q1.button("25%",  key="ord_buy_lmt_pct25"):
                st.session_state["ord_buy_qty"] = round((krw_available * 0.25) / effective_price, 6)
            if q2.button("50%",  key="ord_buy_lmt_pct50"):
                st.session_state["ord_buy_qty"] = round((krw_available * 0.50) / effective_price, 6)
            if q3.button("75%",  key="ord_buy_lmt_pct75"):
                st.session_state["ord_buy_qty"] = round((krw_available * 0.75) / effective_price, 6)
            if q4.button("최대", key="ord_buy_lmt_pct100"):
                st.session_state["ord_buy_qty"] = round(krw_available / effective_price, 6)

            buy_qty = st.number_input(
                f"매수 수량 ({coin})",
                min_value=0.0, step=0.001, format="%.6f",
                key="ord_buy_qty",
            )
            if buy_price > 0 and buy_qty > 0:
                total = buy_price * buy_qty
                pct_used = total / krw_bal * 100 if krw_bal else 0
                st.caption(f"총 주문금액: **{total:,.0f} KRW** ({pct_used:.1f}% 사용)")

            if st.button("✅ 지정가 매수", use_container_width=True, type="primary", key="ord_btn_lmt_buy"):
                result = api.buy_limit_order(upbit, ticker, buy_price, buy_qty)
                if "error" in result:
                    st.error(f"매수 실패: {result['error']}")
                    set_feature_status("manual_buy", "오류", result["error"])
                else:
                    st.success("✅ 지정가 매수 완료!")
                    st.json(result)
                    set_feature_status("manual_buy", "정상")

    # ══ 매도 ══
    with sell_col:
        st.markdown("#### 🔴 매도")
        st.info(f"📦 주문가능: **{coin_bal:,.6f} {coin}** "
                f"(약 {coin_value:,.0f} KRW)" if cur_price > 0 else
                f"📦 주문가능: **{coin_bal:,.6f} {coin}**")

        if order_type == "시장가":
            st.caption("빠른 입력")
            s1, s2, s3, s4 = st.columns(4)
            if s1.button("25%",  key="ord_sell_pct25"):
                st.session_state["ord_sell_qty_mkt"] = round(coin_bal * 0.25, 6)
            if s2.button("50%",  key="ord_sell_pct50"):
                st.session_state["ord_sell_qty_mkt"] = round(coin_bal * 0.50, 6)
            if s3.button("75%",  key="ord_sell_pct75"):
                st.session_state["ord_sell_qty_mkt"] = round(coin_bal * 0.75, 6)
            if s4.button("전량", key="ord_sell_pct100"):
                st.session_state["ord_sell_qty_mkt"] = coin_bal

            # max_value 초과 방지
            if st.session_state["ord_sell_qty_mkt"] > coin_bal:
                st.session_state["ord_sell_qty_mkt"] = coin_bal

            sell_qty = st.number_input(
                f"매도 수량 ({coin})",
                min_value=0.0,
                max_value=max(0.000001, coin_bal),
                step=0.0001, format="%.6f",
                key="ord_sell_qty_mkt",
            )
            if sell_qty > 0 and cur_price > 0:
                pct = sell_qty / coin_bal * 100 if coin_bal else 0
                st.caption(f"예상 매도금액: ~{sell_qty * cur_price:,.0f} KRW ({pct:.1f}%)")

            if st.button("🔻 시장가 매도", use_container_width=True, key="ord_btn_mkt_sell"):
                result = api.sell_market_order(upbit, ticker, sell_qty)
                if "error" in result:
                    st.error(f"매도 실패: {result['error']}")
                    set_feature_status("manual_sell", "오류", result["error"])
                else:
                    st.success("✅ 시장가 매도 완료!")
                    st.json(result)
                    set_feature_status("manual_sell", "정상")

        else:  # 지정가
            st.caption("빠른 입력")
            s1, s2, s3, s4 = st.columns(4)
            if s1.button("25%",  key="ord_sell_lmt_pct25"):
                st.session_state["ord_sell_qty_lmt"] = round(coin_bal * 0.25, 6)
            if s2.button("50%",  key="ord_sell_lmt_pct50"):
                st.session_state["ord_sell_qty_lmt"] = round(coin_bal * 0.50, 6)
            if s3.button("75%",  key="ord_sell_lmt_pct75"):
                st.session_state["ord_sell_qty_lmt"] = round(coin_bal * 0.75, 6)
            if s4.button("전량", key="ord_sell_lmt_pct100"):
                st.session_state["ord_sell_qty_lmt"] = coin_bal

            if st.session_state["ord_sell_qty_lmt"] > coin_bal:
                st.session_state["ord_sell_qty_lmt"] = coin_bal

            sell_price = st.number_input("매도 가격 (KRW)", min_value=0,
                                         value=int(cur_price * 1.02) if cur_price else 0,
                                         step=100, key="ord_sell_price")
            sell_qty = st.number_input(
                f"매도 수량 ({coin})",
                min_value=0.0,
                max_value=max(0.000001, coin_bal),
                step=0.001, format="%.6f",
                key="ord_sell_qty_lmt",
            )
            if sell_price > 0 and sell_qty > 0:
                total = sell_price * sell_qty
                pct = sell_qty / coin_bal * 100 if coin_bal else 0
                st.caption(f"총 매도금액: **{total:,.0f} KRW** (보유의 {pct:.1f}%)")

            if st.button("🔻 지정가 매도", use_container_width=True, key="ord_btn_lmt_sell"):
                result = api.sell_limit_order(upbit, ticker, sell_price, sell_qty)
                if "error" in result:
                    st.error(f"매도 실패: {result['error']}")
                    set_feature_status("manual_sell", "오류", result["error"])
                else:
                    st.success("✅ 지정가 매도 완료!")
                    st.json(result)
                    set_feature_status("manual_sell", "정상")

    # ─── 주문 취소 ───
    st.divider()
    st.markdown("#### 🚫 주문 취소")
    cancel_uuid = st.text_input("취소할 주문 UUID", key="ord_cancel_uuid",
                                placeholder="예: b75ce6c4-0c38-4193-acc0-93cde3295eb6")
    if st.button("주문 취소 실행", key="ord_btn_cancel"):
        if not cancel_uuid.strip():
            st.warning("UUID를 입력해주세요.")
        else:
            result = api.cancel_order(upbit, cancel_uuid.strip())
            if "error" in result:
                st.error(f"취소 실패: {result['error']}")
                set_feature_status("order_cancel", "오류", result["error"])
            else:
                st.success("✅ 주문이 취소되었습니다.")
                st.json(result)
                set_feature_status("order_cancel", "정상")

    st.divider()
    if st.button("✅ 주문 탭 확인 완료", key="ord_confirm"):
        set_feature_status("manual_buy", "완료", "사용자 확인")
        set_feature_status("manual_sell", "완료", "사용자 확인")
        set_feature_status("order_cancel", "완료", "사용자 확인")
        st.success("주문 탭 기능이 완료 상태로 변경되었습니다.")
