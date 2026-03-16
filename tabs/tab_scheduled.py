"""
tabs/tab_scheduled.py
예약 주문 탭: 지정 시각에 자동 주문 실행, 리밸런싱 예약.
- 세션 메모리 기반 (앱 재시작 시 초기화)
"""

import pyupbit
import streamlit as st
import pandas as pd
from datetime import datetime, timedelta
from utils.logger import log, LEVEL_INFO, LEVEL_WARNING, LEVEL_ORDER, LEVEL_ERROR
from utils.state import set_feature_status
import utils.upbit_api as api


def render(upbit: pyupbit.Upbit | None, tickers: list[str]):
    """예약 주문 탭 렌더링."""
    st.subheader("⏰ 예약 주문")
    st.caption("⚠️ 예약 주문은 세션 메모리에 저장됩니다. 앱 재시작 시 초기화됩니다.")

    if not upbit:
        st.warning("⚠️ API 키를 사이드바에 입력해주세요.")
        return

    sub_new, sub_list, sub_rebal = st.tabs(["➕ 새 예약 주문", "📋 예약 목록", "⚖️ 리밸런싱 예약"])

    with sub_new:
        _render_new_order(upbit, tickers)

    with sub_list:
        _render_order_list(upbit)

    with sub_rebal:
        _render_rebalancing(upbit, tickers)


def _render_new_order(upbit, tickers: list[str]):
    """새 예약 주문 등록."""
    st.markdown("#### ➕ 예약 주문 등록")

    c1, c2 = st.columns(2)
    with c1:
        ticker = st.selectbox("종목", tickers, key="sch_ticker")
        order_side = st.radio("구분", ["매수", "매도"], horizontal=True, key="sch_side")
        order_type = st.radio("주문 유형", ["시장가", "지정가"], horizontal=True, key="sch_type")

    with c2:
        exec_date = st.date_input("실행 날짜", value=datetime.now().date(), key="sch_date")
        exec_time = st.time_input("실행 시각", value=datetime.now().replace(second=0, microsecond=0).time(),
                                  key="sch_time", step=60)
        note = st.text_input("메모 (전략 설명)", key="sch_note",
                             placeholder="예: BTC 변동성 돌파 매수 / 일일 리밸런싱")

    st.divider()

    # 잠고 조회
    coin = ticker.replace("KRW-", "")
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

    FEE = 0.0005
    krw_available = krw_bal * (1 - FEE)
    max_buy_krw = max(5000, int(krw_available))
    max_coin = max(0.000001, coin_bal)

    # session_state 기본값 초기화 (위젯보다 먼저)
    for k, v in {"sch_buy_krw": 100000, "sch_buy_qty": 0.0,
                 "sch_sell_qty": 0.0, "sch_sell_qty_lmt": 0.0}.items():
        if k not in st.session_state:
            st.session_state[k] = v

    # 주문 수량/금액
    if order_side == "매수":
        st.info(f"💰 주문가능 KRW: **{krw_available:,.0f} ₩** (수수료 0.05% 제외)")
        if order_type == "시장가":
            st.caption("빠른 입력")
            q1, q2, q3, q4 = st.columns(4)
            pct = 0
            if q1.button("25%", key="sch_buy_pct25"):  st.session_state["sch_buy_krw"] = min(max(5000, int(krw_available * 0.25)), max_buy_krw)
            if q2.button("50%", key="sch_buy_pct50"):  st.session_state["sch_buy_krw"] = min(max(5000, int(krw_available * 0.50)), max_buy_krw)
            if q3.button("75%", key="sch_buy_pct75"):  st.session_state["sch_buy_krw"] = min(max(5000, int(krw_available * 0.75)), max_buy_krw)
            if q4.button("전액", key="sch_buy_pct100"): st.session_state["sch_buy_krw"] = max_buy_krw
            st.session_state["sch_buy_krw"] = min(st.session_state["sch_buy_krw"], max_buy_krw)

            amount = st.number_input("매수 금액 (KRW)", min_value=5000,
                                     max_value=max_buy_krw, step=10000, key="sch_buy_krw")
            qty = 0.0
            price = 0.0
            if cur_price > 0:
                st.caption(f"예상 수량: ~{amount / cur_price:,.6f} {coin}")
        else:
            price = st.number_input("지정가 (KRW)", min_value=0,
                                    value=int(cur_price * 0.98) if cur_price else 0,
                                    step=100, key="sch_buy_price")
            st.caption("빠른 입력 (KRW 기준)")
            q1, q2, q3, q4 = st.columns(4)
            pct = 0
            if q1.button("25%", key="sch_buy_lmt_pct25"):  st.session_state["sch_buy_qty"] = round((krw_available * 0.25) / (price or 1), 6)
            if q2.button("50%", key="sch_buy_lmt_pct50"):  st.session_state["sch_buy_qty"] = round((krw_available * 0.50) / (price or 1), 6)
            if q3.button("75%", key="sch_buy_lmt_pct75"):  st.session_state["sch_buy_qty"] = round((krw_available * 0.75) / (price or 1), 6)
            if q4.button("전액", key="sch_buy_lmt_pct100"): st.session_state["sch_buy_qty"] = round(krw_available / (price or 1), 6)

            qty = st.number_input("수량", min_value=0.0,
                                  step=0.001, format="%.6f", key="sch_buy_qty")
            amount = price * qty
            if price > 0 and qty > 0:
                st.caption(f"총 주문금액: **{amount:,.0f} KRW**")

    else:  # 매도
        st.info(f"📦 주문가능: **{coin_bal:,.6f} {coin}** "
                f"(약 {coin_bal * cur_price:,.0f} KRW)" if cur_price else
                f"📦 주문가능: **{coin_bal:,.6f} {coin}**")
        if order_type == "시장가":
            st.caption("빠른 입력")
            s1, s2, s3, s4 = st.columns(4)
            pct = 0
            if s1.button("25%", key="sch_sell_pct25"):  st.session_state["sch_sell_qty"] = round(coin_bal * 0.25, 6)
            if s2.button("50%", key="sch_sell_pct50"):  st.session_state["sch_sell_qty"] = round(coin_bal * 0.50, 6)
            if s3.button("75%", key="sch_sell_pct75"):  st.session_state["sch_sell_qty"] = round(coin_bal * 0.75, 6)
            if s4.button("전량", key="sch_sell_pct100"): st.session_state["sch_sell_qty"] = coin_bal
            if st.session_state["sch_sell_qty"] > coin_bal:
                st.session_state["sch_sell_qty"] = coin_bal

            qty = st.number_input("매도 수량", min_value=0.0,
                                  max_value=max_coin, step=0.0001, format="%.6f",
                                  key="sch_sell_qty")
            amount = 0.0
            price = 0.0
            if qty > 0 and cur_price > 0:
                st.caption(f"예상 매도금액: ~{qty * cur_price:,.0f} KRW")
        else:
            price = st.number_input("지정가 (KRW)", min_value=0,
                                    value=int(cur_price * 1.02) if cur_price else 0,
                                    step=100, key="sch_sell_price")
            st.caption("빠른 입력")
            s1, s2, s3, s4 = st.columns(4)
            pct = 0
            if s1.button("25%", key="sch_sell_lmt_pct25"):  st.session_state["sch_sell_qty_lmt"] = round(coin_bal * 0.25, 6)
            if s2.button("50%", key="sch_sell_lmt_pct50"):  st.session_state["sch_sell_qty_lmt"] = round(coin_bal * 0.50, 6)
            if s3.button("75%", key="sch_sell_lmt_pct75"):  st.session_state["sch_sell_qty_lmt"] = round(coin_bal * 0.75, 6)
            if s4.button("전량", key="sch_sell_lmt_pct100"): st.session_state["sch_sell_qty_lmt"] = coin_bal
            if st.session_state["sch_sell_qty_lmt"] > coin_bal:
                st.session_state["sch_sell_qty_lmt"] = coin_bal

            qty = st.number_input("매도 수량", min_value=0.0,
                                  max_value=max_coin, step=0.001, format="%.6f",
                                  key="sch_sell_qty_lmt")
            amount = price * qty
            if price > 0 and qty > 0:
                st.caption(f"총 매도금액: **{amount:,.0f} KRW**")

    exec_dt = datetime.combine(exec_date, exec_time)

    # 미리보기
    with st.expander("📋 주문 미리보기"):
        preview = {
            "종목": ticker, "구분": order_side, "유형": order_type,
            "실행 시각": exec_dt.strftime("%Y-%m-%d %H:%M"),
            "금액/수량": f"{amount:,.0f} KRW" if order_type == "시장가" and order_side == "매수"
            else f"{qty:.6f}",
            "메모": note,
        }
        for k, v in preview.items():
            st.write(f"**{k}**: {v}")

    if st.button("📌 예약 주문 등록", use_container_width=True, type="primary", key="sch_add_btn"):
        if exec_dt <= datetime.now():
            st.error("실행 시각은 현재보다 미래여야 합니다.")
            return

        order = {
            "id": f"SCH-{len(st.session_state['scheduled_orders'])+1:04d}",
            "ticker": ticker,
            "side": order_side,
            "type": order_type,
            "exec_dt": exec_dt,
            "amount": amount,
            "qty": qty,
            "price": price,
            "note": note,
            "status": "대기",
            "result": None,
        }
        st.session_state["scheduled_orders"].append(order)
        log(f"예약 주문 등록: {ticker} {order_side} {order_type} @ {exec_dt.strftime('%Y-%m-%d %H:%M')}",
            LEVEL_INFO, "예약 주문")
        set_feature_status("scheduled_order", "정상")
        st.success(f"✅ 예약 주문 등록 완료! (ID: {order['id']})")


def _render_order_list(upbit: pyupbit.Upbit):
    """등록된 예약 주문 목록 + 자동 실행 + 삭제."""
    st.markdown("#### 📋 예약 주문 목록")

    orders = st.session_state.get("scheduled_orders", [])
    now = datetime.now()

    if not orders:
        st.info("등록된 예약 주문이 없습니다.")
        return

    # ─── 자동 실행 체크 ───
    for order in orders:
        if order["status"] != "대기":
            continue
        if order["exec_dt"] <= now:
            _execute_scheduled_order(upbit, order)

    # ─── 목록 표시 ───
    rows = []
    for o in orders:
        exec_dt: datetime = o["exec_dt"]
        remaining = exec_dt - now
        remaining_str = (
            "실행 완료" if o["status"] != "대기"
            else f"{int(remaining.total_seconds() // 60)}분 후"
            if remaining.total_seconds() > 0 else "실행 대기 중..."
        )
        status_icon = {"대기": "⏳", "완료": "✅", "오류": "⚠️"}.get(o["status"], "❓")
        rows.append({
            "ID": o["id"],
            "종목": o["ticker"],
            "구분": o["side"],
            "유형": o["type"],
            "실행 시각": exec_dt.strftime("%m/%d %H:%M"),
            "남은 시간": remaining_str,
            "상태": f"{status_icon} {o['status']}",
            "메모": o.get("note", ""),
        })

    df = pd.DataFrame(rows)
    st.dataframe(df, use_container_width=True, hide_index=True)

    # 개별 취소
    st.divider()
    cancel_id = st.text_input("취소할 예약 ID", key="sch_cancel_id",
                               placeholder="예: SCH-0001")
    if st.button("🗑️ 예약 취소", key="sch_cancel_btn"):
        before = len(st.session_state["scheduled_orders"])
        st.session_state["scheduled_orders"] = [
            o for o in st.session_state["scheduled_orders"] if o["id"] != cancel_id
        ]
        if len(st.session_state["scheduled_orders"]) < before:
            log(f"예약 주문 취소: {cancel_id}", LEVEL_INFO, "예약 주문")
            st.success(f"예약 {cancel_id}이 취소되었습니다.")
        else:
            st.warning("해당 ID를 찾을 수 없습니다.")

    if st.button("🗑️ 전체 완료 주문 정리", key="sch_clean_btn"):
        st.session_state["scheduled_orders"] = [
            o for o in st.session_state["scheduled_orders"] if o["status"] == "대기"
        ]
        st.success("완료된 예약 주문이 정리되었습니다.")


def _execute_scheduled_order(upbit: pyupbit.Upbit, order: dict):
    """예약 시각 도달 시 자동으로 주문 실행."""
    t = order["ticker"]
    try:
        if order["side"] == "매수":
            if order["type"] == "시장가":
                result = api.buy_market_order(upbit, t, order["amount"])
            else:
                result = api.buy_limit_order(upbit, t, order["price"], order["qty"])
        else:
            if order["type"] == "시장가":
                result = api.sell_market_order(upbit, t, order["qty"])
            else:
                result = api.sell_limit_order(upbit, t, order["price"], order["qty"])

        order["status"] = "완료"
        order["result"] = result
        log(f"예약 주문 자동 실행 완료: {order['id']} {t} {order['side']}",
            LEVEL_ORDER, "예약 주문")
        set_feature_status("scheduled_order", "정상")
        st.toast(f"✅ 예약 주문 실행: {order['id']} {t} {order['side']}", icon="✅")

    except Exception as e:
        order["status"] = "오류"
        order["result"] = {"error": str(e)}
        log(f"예약 주문 실행 실패: {order['id']} → {e}", LEVEL_ERROR, "예약 주문")
        set_feature_status("scheduled_order", "오류", str(e))
        st.toast(f"⚠️ 예약 주문 실패: {order['id']}", icon="⚠️")


def _render_rebalancing(upbit: pyupbit.Upbit, tickers: list[str]):
    """리밸런싱 전략 예약 주문."""
    st.markdown("#### ⚖️ 리밸런싱 예약")
    st.caption("포트폴리오 비중을 설정하고, 지정 시각에 리밸런싱 주문을 자동 등록합니다.")

    st.info("ℹ️ 리밸런싱은 현재 잔고를 기준으로 목표 비중에 맞게 매수/매도 주문을 예약합니다.")

    # 리밸런싱 대상 코인 및 비중 설정
    st.markdown("**목표 비중 설정 (합계 100%)**")
    rebal_coins = st.multiselect("리밸런싱 대상 코인", tickers,
                                  default=["KRW-BTC", "KRW-ETH"] if "KRW-BTC" in tickers else [],
                                  key="rebal_coins")
    weights = {}
    if rebal_coins:
        cols = st.columns(len(rebal_coins))
        total_w = 0
        for i, coin in enumerate(rebal_coins):
            w = cols[i].number_input(coin.replace("KRW-", ""),
                                      min_value=0, max_value=100, value=int(100 // len(rebal_coins)),
                                      key=f"rebal_w_{coin}")
            weights[coin] = w
            total_w += w
        if total_w != 100:
            st.warning(f"비중 합계: {total_w}% (100%가 되어야 합니다)")

    # 실행 시각
    rebal_date = st.date_input("리밸런싱 날짜", key="rebal_date")
    rebal_time = st.time_input("리밸런싱 시각", key="rebal_time", step=60)
    rebal_note = st.text_input("메모", value="정기 리밸런싱", key="rebal_note")

    if st.button("⚖️ 리밸런싱 예약 등록", use_container_width=True, key="rebal_add_btn"):
        total_w = sum(weights.values())
        if total_w != 100:
            st.error("비중 합계가 100%여야 합니다.")
            return
        if not rebal_coins:
            st.error("리밸런싱할 코인을 선택해주세요.")
            return

        exec_dt = datetime.combine(rebal_date, rebal_time)
        if exec_dt <= datetime.now():
            st.error("실행 시각은 현재보다 미래여야 합니다.")
            return

        # 리밸런싱 주문을 그룹으로 등록
        for coin, w in weights.items():
            order = {
                "id": f"REBAL-{len(st.session_state['scheduled_orders'])+1:04d}",
                "ticker": coin,
                "side": "리밸런싱",
                "type": f"비중{w}%",
                "exec_dt": exec_dt,
                "amount": w,
                "qty": 0.0,
                "price": 0.0,
                "note": f"{rebal_note} ({w}%)",
                "status": "대기",
                "result": None,
                "is_rebalancing": True,
                "target_weight": w,
            }
            st.session_state["scheduled_orders"].append(order)

        log(f"리밸런싱 예약 등록: {rebal_coins} @ {exec_dt.strftime('%Y-%m-%d %H:%M')}",
            LEVEL_INFO, "리밸런싱")
        set_feature_status("rebalancing", "정상")
        st.success(f"✅ 리밸런싱 예약 완료! {len(rebal_coins)}개 코인 등록됨")
