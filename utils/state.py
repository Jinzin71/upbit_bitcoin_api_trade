"""
utils/state.py
Streamlit session_state 초기화 및 기능 상태 관리.
"""

import streamlit as st

# ─── 프로젝트 기능 목록 (대시보드 체크박스용) ───
FEATURE_LIST = [
    {"key": "env_setup",        "name": "환경 설정 (.env / API 키)",          "desc": ".env 파일에서 API 키 로드 및 pyupbit 연결"},
    {"key": "connection",       "name": "업비트 연결 상태 확인",                "desc": "API 응답, 서버 상태, 키 유효성 점검"},
    {"key": "market_price",     "name": "시세 조회 (KRW 전체 마켓)",           "desc": "현재가, 등락률, 거래대금 실시간 조회"},
    {"key": "ohlcv_chart",      "name": "OHLCV 차트 (분봉/일봉)",              "desc": "캔들 데이터 조회 및 이동평균선 계산"},
    {"key": "orderbook",        "name": "호가 조회 (오더북)",                   "desc": "매수/매도 호가 및 스프레드 표시"},
    {"key": "balance",          "name": "잔고 조회",                           "desc": "KRW 및 보유 코인, 평가손익, 수익률 표시"},
    {"key": "manual_buy",       "name": "수동 매수 (시장가/지정가)",           "desc": "원하는 금액/수량으로 즉시 매수"},
    {"key": "manual_sell",      "name": "수동 매도 (시장가/지정가)",           "desc": "보유 코인 즉시 매도"},
    {"key": "order_cancel",     "name": "주문 취소",                           "desc": "UUID로 미체결 주문 취소"},
    {"key": "scheduled_order",  "name": "예약 주문",                           "desc": "지정 시각에 자동 주문 실행"},
    {"key": "rebalancing",      "name": "리밸런싱 예약",                       "desc": "전략 기반 비중 조정 예약 주문"},
    {"key": "dashboard",        "name": "작업 대시보드",                       "desc": "기능별 상태 추적 및 수정 이력 관리"},
    {"key": "log_viewer",       "name": "로그 뷰어",                           "desc": "실시간 거래/오류 로그 표시 및 다운로드"},
]

# ─── 상태 표시 설정 ───
STATUS_ICONS = {
    "대기":    "⏳ 대기",
    "정상":    "✅ 정상",
    "오류":    "⚠️ 오류",
    "수정중":  "🔧 수정중",
    "완료":    "🏁 완료",
}

STATUS_COLORS = {
    "대기":   "#888888",
    "정상":   "#4caf50",
    "오류":   "#f44336",
    "수정중": "#ff9800",
    "완료":   "#2196f3",
}


def init_session_state():
    """앱 시작 시 session_state를 초기화."""
    # 로그 리스트
    if "logs" not in st.session_state:
        st.session_state["logs"] = []

    # 수정 이력
    if "changelog" not in st.session_state:
        st.session_state["changelog"] = []

    # 기능 상태 딕셔너리
    if "feature_status" not in st.session_state:
        st.session_state["feature_status"] = {
            f["key"]: {
                "name": f["name"],
                "desc": f["desc"],
                "status": "대기",
                "last_updated": None,
            }
            for f in FEATURE_LIST
        }

    # 예약 주문 목록
    if "scheduled_orders" not in st.session_state:
        st.session_state["scheduled_orders"] = []

    # 연결 상태
    if "connection_status" not in st.session_state:
        st.session_state["connection_status"] = "미확인"


def set_feature_status(key: str, status: str, detail: str = ""):
    """
    특정 기능의 상태를 업데이트하고 changelog에 기록.
    단, '정상'/'완료'는 반드시 사용자 확인 버튼을 통해 호출할 것.
    """
    from datetime import datetime
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if "feature_status" not in st.session_state:
        init_session_state()

    old_status = st.session_state["feature_status"].get(key, {}).get("status", "대기")

    if old_status == status:
        return  # 변경 없음

    st.session_state["feature_status"][key]["status"] = status
    st.session_state["feature_status"][key]["last_updated"] = now

    if "changelog" not in st.session_state:
        st.session_state["changelog"] = []

    st.session_state["changelog"].insert(0, {
        "time": now,
        "feature": key,
        "feature_name": st.session_state["feature_status"][key]["name"],
        "from": old_status,
        "to": status,
        "detail": detail,
    })
