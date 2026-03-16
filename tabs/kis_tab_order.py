"""
tabs/kis_tab_order.py
한국투자증권 수동 주문 탭: 시장가/지정가 매수·매도, 주문 취소.
"""

import streamlit as st
from utils.logger import log, LEVEL_INFO, LEVEL_ERROR
from utils.state import set_feature_status
import utils.kis_api as kis


def render():
    """수동 주문 탭 렌더링."""
    st.subheader("🛒 수동 주문")

    if not kis._has_keys():
        st.warning("⚠️ API 키를 설정해주세요.")
        return
    if not kis._has_account():
        st.warning("⚠️ .env 파일에 KIS_ACCT_NO (계좌번호)를 설정해주세요.")
        return

    # ─── 종목 선택 ───
    stocks = kis.get_stock_list()
    stock_labels = [f"{c} {n}" for c, n in stocks]

    col_sym, col_type = st.columns([2, 1])
    with col_sym:
        search_q = st.text_input("🔍 종목 검색", key="kis_ord_search", placeholder="예: 삼성전자, 005930")
        if search_q:
            q = search_q.strip().upper()
            filtered = [(c, n) for c, n in stocks if q in c or q in n.upper()]
            stock_labels = [f"{c} {n}" for c, n in filtered] if filtered else stock_labels

        selected = st.selectbox("종목 선택", stock_labels, key="kis_ord_ticker")
        stock_code = selected.split()[0] if selected else "005930"
        stock_name = " ".join(selected.split()[1:]) if selected else "삼성전자"

    with col_type:
        order_type = st.radio("주문 유형", ["시장가", "지정가"], horizontal=True, key="kis_ord_type")

    # 현재가 조회
    info = kis.get_current_price(stock_code)
    cur_price = info.get("현재가", 0) if info else 0

    # 잔고 조회
    bal = kis.get_balance()
    deposit = bal.get("deposit", 0) if bal else 0

    # 보유 수량 확인
    holding_qty = 0
    if bal and bal.get("holdings"):
        for h in bal["holdings"]:
            if h["종목코드"] == stock_code:
                holding_qty = h["보유수량"]
                break

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"{stock_name} 현재가", f"{cur_price:,.0f} ₩" if cur_price else "조회 실패")
    m2.metric("예수금", f"{deposit:,.0f} ₩")
    m3.metric("보유수량", f"{holding_qty:,.0f} 주")
    m4.metric("보유평가", f"{holding_qty * cur_price:,.0f} ₩" if cur_price else "-")
    st.divider()

    buy_col, sell_col = st.columns(2)

    # ══ 매수 ══
    with buy_col:
        st.markdown("#### 🟢 매수")
        available = deposit
        st.info(f"💰 주문가능: **{available:,.0f} KRW**")

        if order_type == "시장가":
            st.caption("빠른 입력 (KRW 기준)")
            q1, q2, q3, q4 = st.columns(4)

            if "kis_ord_buy_amt" not in st.session_state:
                st.session_state["kis_ord_buy_amt"] = 100000

            if q1.button("25%", key="kis_buy_pct25"):
                st.session_state["kis_ord_buy_amt"] = max(1000, int(available * 0.25))
            if q2.button("50%", key="kis_buy_pct50"):
                st.session_state["kis_ord_buy_amt"] = max(1000, int(available * 0.50))
            if q3.button("75%", key="kis_buy_pct75"):
                st.session_state["kis_ord_buy_amt"] = max(1000, int(available * 0.75))
            if q4.button("최대", key="kis_buy_pct100"):
                st.session_state["kis_ord_buy_amt"] = int(available)

            buy_amt = st.number_input("매수 금액 (KRW)", min_value=0,
                                       step=10000, key="kis_ord_buy_amt")
            buy_qty = buy_amt // cur_price if cur_price > 0 else 0
            if buy_qty > 0:
                st.caption(f"예상 수량: **{buy_qty:,}주** (현재가 {cur_price:,.0f}원 기준)")

            if st.button("✅ 시장가 매수", use_container_width=True, type="primary", key="kis_btn_mkt_buy"):
                if buy_qty <= 0:
                    st.error("매수 수량이 0 이하입니다.")
                else:
                    result = kis.buy_order(stock_code, int(buy_qty), order_type="01")
                    if "error" in result:
                        st.error(f"매수 실패: {result['error']}")
                        set_feature_status("manual_buy", "오류", result["error"])
                    else:
                        st.success(f"✅ 시장가 매수 완료! ({buy_qty}주)")
                        st.json(result)
                        set_feature_status("manual_buy", "정상")
        else:  # 지정가
            default_price = int(cur_price * 0.98) if cur_price else 0
            buy_price = st.number_input("매수 가격", min_value=0, value=default_price,
                                         step=100, key="kis_ord_buy_price")

            if "kis_ord_buy_qty" not in st.session_state:
                st.session_state["kis_ord_buy_qty"] = 1

            st.caption("빠른 입력")
            q1, q2, q3, q4 = st.columns(4)
            eff_price = buy_price if buy_price > 0 else (cur_price or 1)
            if q1.button("25%", key="kis_buy_lmt_pct25"):
                st.session_state["kis_ord_buy_qty"] = max(1, int(available * 0.25 / eff_price))
            if q2.button("50%", key="kis_buy_lmt_pct50"):
                st.session_state["kis_ord_buy_qty"] = max(1, int(available * 0.50 / eff_price))
            if q3.button("75%", key="kis_buy_lmt_pct75"):
                st.session_state["kis_ord_buy_qty"] = max(1, int(available * 0.75 / eff_price))
            if q4.button("최대", key="kis_buy_lmt_pct100"):
                st.session_state["kis_ord_buy_qty"] = max(1, int(available / eff_price))

            buy_qty = st.number_input("매수 수량 (주)", min_value=1, step=1,
                                       key="kis_ord_buy_qty")
            if buy_price > 0 and buy_qty > 0:
                total = buy_price * buy_qty
                st.caption(f"총 주문금액: **{total:,.0f} KRW**")

            if st.button("✅ 지정가 매수", use_container_width=True, type="primary", key="kis_btn_lmt_buy"):
                result = kis.buy_order(stock_code, int(buy_qty), int(buy_price), order_type="00")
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
        st.info(f"📦 주문가능: **{holding_qty:,.0f}주** "
                f"(약 {holding_qty * cur_price:,.0f} KRW)" if cur_price > 0 else
                f"📦 주문가능: **{holding_qty:,.0f}주**")

        if order_type == "시장가":
            if "kis_ord_sell_qty_mkt" not in st.session_state:
                st.session_state["kis_ord_sell_qty_mkt"] = max(1, holding_qty)

            st.caption("빠른 입력")
            s1, s2, s3, s4 = st.columns(4)
            if s1.button("25%", key="kis_sell_pct25"):
                st.session_state["kis_ord_sell_qty_mkt"] = max(1, int(holding_qty * 0.25))
            if s2.button("50%", key="kis_sell_pct50"):
                st.session_state["kis_ord_sell_qty_mkt"] = max(1, int(holding_qty * 0.50))
            if s3.button("75%", key="kis_sell_pct75"):
                st.session_state["kis_ord_sell_qty_mkt"] = max(1, int(holding_qty * 0.75))
            if s4.button("전량", key="kis_sell_pct100"):
                st.session_state["kis_ord_sell_qty_mkt"] = holding_qty

            sell_qty = st.number_input("매도 수량 (주)", min_value=0,
                                        max_value=max(1, holding_qty),
                                        step=1, key="kis_ord_sell_qty_mkt")
            if sell_qty > 0 and cur_price > 0:
                st.caption(f"예상 매도금액: ~{sell_qty * cur_price:,.0f} KRW")

            if st.button("🔻 시장가 매도", use_container_width=True, key="kis_btn_mkt_sell"):
                result = kis.sell_order(stock_code, int(sell_qty), order_type="01")
                if "error" in result:
                    st.error(f"매도 실패: {result['error']}")
                    set_feature_status("manual_sell", "오류", result["error"])
                else:
                    st.success("✅ 시장가 매도 완료!")
                    st.json(result)
                    set_feature_status("manual_sell", "정상")

        else:  # 지정가
            sell_price = st.number_input("매도 가격", min_value=0,
                                          value=int(cur_price * 1.02) if cur_price else 0,
                                          step=100, key="kis_ord_sell_price")

            if "kis_ord_sell_qty_lmt" not in st.session_state:
                st.session_state["kis_ord_sell_qty_lmt"] = max(1, holding_qty)

            st.caption("빠른 입력")
            s1, s2, s3, s4 = st.columns(4)
            if s1.button("25%", key="kis_sell_lmt_pct25"):
                st.session_state["kis_ord_sell_qty_lmt"] = max(1, int(holding_qty * 0.25))
            if s2.button("50%", key="kis_sell_lmt_pct50"):
                st.session_state["kis_ord_sell_qty_lmt"] = max(1, int(holding_qty * 0.50))
            if s3.button("75%", key="kis_sell_lmt_pct75"):
                st.session_state["kis_ord_sell_qty_lmt"] = max(1, int(holding_qty * 0.75))
            if s4.button("전량", key="kis_sell_lmt_pct100"):
                st.session_state["kis_ord_sell_qty_lmt"] = holding_qty

            sell_qty = st.number_input("매도 수량 (주)", min_value=0,
                                        max_value=max(1, holding_qty),
                                        step=1, key="kis_ord_sell_qty_lmt")
            if sell_price > 0 and sell_qty > 0:
                total = sell_price * sell_qty
                st.caption(f"총 매도금액: **{total:,.0f} KRW**")

            if st.button("🔻 지정가 매도", use_container_width=True, key="kis_btn_lmt_sell"):
                result = kis.sell_order(stock_code, int(sell_qty), int(sell_price), order_type="00")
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

    # 미체결 주문 목록 표시
    open_orders = kis.get_open_orders()
    if not open_orders.empty:
        st.dataframe(open_orders, use_container_width=True, hide_index=True)
    else:
        st.info("미체결 주문이 없습니다.")

    c1, c2 = st.columns(2)
    cancel_ord_no = c1.text_input("취소할 주문번호", key="kis_ord_cancel_no",
                                   placeholder="예: 0000012345")
    cancel_code = c2.text_input("종목코드", key="kis_ord_cancel_code",
                                 placeholder="예: 005930")

    if st.button("주문 취소 실행", key="kis_ord_btn_cancel"):
        if not cancel_ord_no.strip():
            st.warning("주문번호를 입력해주세요.")
        else:
            result = kis.cancel_order(cancel_ord_no.strip(), cancel_code.strip(), 0)
            if "error" in result:
                st.error(f"취소 실패: {result['error']}")
                set_feature_status("order_cancel", "오류", result["error"])
            else:
                st.success("✅ 주문이 취소되었습니다.")
                st.json(result)
                set_feature_status("order_cancel", "정상")

    st.divider()
    if st.button("✅ 주문 탭 확인 완료", key="kis_ord_confirm"):
        set_feature_status("manual_buy", "완료", "사용자 확인")
        set_feature_status("manual_sell", "완료", "사용자 확인")
        set_feature_status("order_cancel", "완료", "사용자 확인")
        st.success("주문 탭 기능이 완료 상태로 변경되었습니다.")
