"""
tabs/kis_tab_scheduled.py
한국투자증권 예약 주문 탭: 지정 시각에 자동 주문 실행.
"""

import streamlit as st
import pandas as pd
from datetime import datetime, timedelta
from utils.logger import log, LEVEL_INFO, LEVEL_WARNING, LEVEL_ORDER, LEVEL_ERROR
from utils.state import set_feature_status
import utils.kis_api as kis


def render():
    """예약 주문 탭 렌더링."""
    st.subheader("⏰ 예약 주문")
    st.caption("⚠️ 예약 주문은 세션 메모리에 저장됩니다. 앱 재시작 시 초기화됩니다.")

    if not kis._has_keys():
        st.warning("⚠️ API 키를 설정해주세요.")
        return

    sub_new, sub_list = st.tabs(["➕ 새 예약 주문", "📋 예약 목록"])

    with sub_new:
        _render_new_order()

    with sub_list:
        _render_order_list()


def _render_new_order():
    """새 예약 주문 등록."""
    st.markdown("#### ➕ 예약 주문 등록")

    stocks = kis.get_stock_list()
    stock_labels = [f"{c} {n}" for c, n in stocks]

    c1, c2 = st.columns(2)
    with c1:
        selected = st.selectbox("종목", stock_labels, key="kis_sch_ticker")
        stock_code = selected.split()[0] if selected else "005930"
        stock_name = " ".join(selected.split()[1:]) if selected else "삼성전자"
        order_side = st.radio("구분", ["매수", "매도"], horizontal=True, key="kis_sch_side")
        order_type = st.radio("주문 유형", ["시장가", "지정가"], horizontal=True, key="kis_sch_type")

    with c2:
        exec_date = st.date_input("실행 날짜", value=datetime.now().date(), key="kis_sch_date")
        exec_time = st.time_input("실행 시각",
                                   value=datetime.now().replace(second=0, microsecond=0).time(),
                                   key="kis_sch_time", step=60)
        note = st.text_input("메모 (전략 설명)", key="kis_sch_note",
                             placeholder="예: 삼성전자 분할매수 / 리밸런싱")

    st.divider()

    # 현재가 조회
    info = kis.get_current_price(stock_code)
    cur_price = info.get("현재가", 0) if info else 0

    # 주문 파라미터
    if order_side == "매수":
        qty = st.number_input("매수 수량 (주)", min_value=1, value=1, step=1, key="kis_sch_buy_qty")
        if order_type == "지정가":
            price = st.number_input("지정가", min_value=0,
                                     value=int(cur_price * 0.98) if cur_price else 0,
                                     step=100, key="kis_sch_buy_price")
        else:
            price = 0
        if cur_price > 0:
            est_total = qty * (price if price > 0 else cur_price)
            st.caption(f"예상 총 금액: **{est_total:,.0f} KRW**")
    else:  # 매도
        qty = st.number_input("매도 수량 (주)", min_value=1, value=1, step=1, key="kis_sch_sell_qty")
        if order_type == "지정가":
            price = st.number_input("지정가", min_value=0,
                                     value=int(cur_price * 1.02) if cur_price else 0,
                                     step=100, key="kis_sch_sell_price")
        else:
            price = 0
        if cur_price > 0:
            est_total = qty * (price if price > 0 else cur_price)
            st.caption(f"예상 매도금액: **{est_total:,.0f} KRW**")

    exec_dt = datetime.combine(exec_date, exec_time)

    if st.button("📌 예약 주문 등록", use_container_width=True, type="primary", key="kis_sch_add_btn"):
        if exec_dt <= datetime.now():
            st.error("실행 시각은 현재보다 미래여야 합니다.")
            return

        if "kis_scheduled_orders" not in st.session_state:
            st.session_state["kis_scheduled_orders"] = []

        order = {
            "id": f"KIS-{len(st.session_state['kis_scheduled_orders'])+1:04d}",
            "code": stock_code,
            "name": stock_name,
            "side": order_side,
            "type": order_type,
            "exec_dt": exec_dt,
            "qty": qty,
            "price": price,
            "note": note,
            "status": "대기",
            "result": None,
        }
        st.session_state["kis_scheduled_orders"].append(order)
        log(f"KIS 예약 주문 등록: {stock_name} {order_side} {qty}주 @ {exec_dt.strftime('%H:%M')}",
            LEVEL_INFO, "KIS 예약")
        set_feature_status("scheduled_order", "정상")
        st.success(f"✅ 예약 주문 등록 완료! (ID: {order['id']})")


def _render_order_list():
    """등록된 예약 주문 목록."""
    st.markdown("#### 📋 예약 주문 목록")

    if "kis_scheduled_orders" not in st.session_state:
        st.session_state["kis_scheduled_orders"] = []

    orders = st.session_state["kis_scheduled_orders"]
    now = datetime.now()

    if not orders:
        st.info("등록된 예약 주문이 없습니다.")
        return

    # 자동 실행 체크
    for order in orders:
        if order["status"] != "대기":
            continue
        if order["exec_dt"] <= now:
            _execute_order(order)

    # 목록 표시
    rows = []
    for o in orders:
        exec_dt = o["exec_dt"]
        remaining = exec_dt - now
        remaining_str = (
            "실행 완료" if o["status"] != "대기"
            else f"{int(remaining.total_seconds() // 60)}분 후"
            if remaining.total_seconds() > 0 else "실행 대기 중..."
        )
        status_icon = {"대기": "⏳", "완료": "✅", "오류": "⚠️"}.get(o["status"], "❓")
        rows.append({
            "ID": o["id"],
            "종목": f"{o['code']} {o['name']}",
            "구분": o["side"],
            "유형": o["type"],
            "수량": o["qty"],
            "실행시각": exec_dt.strftime("%m/%d %H:%M"),
            "남은시간": remaining_str,
            "상태": f"{status_icon} {o['status']}",
            "메모": o.get("note", ""),
        })

    df = pd.DataFrame(rows)
    st.dataframe(df, use_container_width=True, hide_index=True)

    st.divider()
    cancel_id = st.text_input("취소할 예약 ID", key="kis_sch_cancel_id", placeholder="예: KIS-0001")
    if st.button("🗑️ 예약 취소", key="kis_sch_cancel_btn"):
        before = len(st.session_state["kis_scheduled_orders"])
        st.session_state["kis_scheduled_orders"] = [
            o for o in st.session_state["kis_scheduled_orders"] if o["id"] != cancel_id
        ]
        if len(st.session_state["kis_scheduled_orders"]) < before:
            st.success(f"예약 {cancel_id}이 취소되었습니다.")
        else:
            st.warning("해당 ID를 찾을 수 없습니다.")

    if st.button("🗑️ 완료 주문 정리", key="kis_sch_clean_btn"):
        st.session_state["kis_scheduled_orders"] = [
            o for o in st.session_state["kis_scheduled_orders"] if o["status"] == "대기"
        ]
        st.success("완료된 예약 주문이 정리되었습니다.")


def _execute_order(order: dict):
    """예약 시각 도달 시 자동으로 주문 실행."""
    try:
        ot = "01" if order["type"] == "시장가" else "00"
        if order["side"] == "매수":
            result = kis.buy_order(order["code"], order["qty"], order.get("price", 0), order_type=ot)
        else:
            result = kis.sell_order(order["code"], order["qty"], order.get("price", 0), order_type=ot)

        if "error" in result:
            order["status"] = "오류"
            order["result"] = result
            log(f"KIS 예약 주문 실행 실패: {order['id']} → {result['error']}", LEVEL_ERROR, "KIS 예약")
        else:
            order["status"] = "완료"
            order["result"] = result
            log(f"KIS 예약 주문 실행 완료: {order['id']} {order['name']} {order['side']}",
                LEVEL_ORDER, "KIS 예약")
            set_feature_status("scheduled_order", "정상")
    except Exception as e:
        order["status"] = "오류"
        order["result"] = {"error": str(e)}
        log(f"KIS 예약 주문 오류: {order['id']} → {e}", LEVEL_ERROR, "KIS 예약")
