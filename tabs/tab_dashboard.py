"""
tabs/tab_dashboard.py
작업 대시보드: 기능별 상태 체크박스 + 수정 이력 서브탭.
"""

import streamlit as st
import pandas as pd
from datetime import datetime
from utils.state import FEATURE_LIST, STATUS_ICONS, STATUS_COLORS, set_feature_status
from utils.logger import log, LEVEL_INFO


def render():
    """작업 대시보드 탭 렌더링."""
    st.subheader("📋 작업 대시보드")
    st.caption("프로젝트 기능별 상태를 추적합니다. 사용자 확인 후 '완료'로 변경 가능합니다.")

    sub_status, sub_log = st.tabs(["🗂️ 기능 현황", "📝 수정 이력"])

    with sub_status:
        _render_status()

    with sub_log:
        _render_changelog()


def _render_status():
    """기능별 상태 체크박스 + 상태 변경 UI."""
    feature_status = st.session_state.get("feature_status", {})

    # 요약 통계
    counts = {"대기": 0, "정상": 0, "오류": 0, "수정중": 0, "완료": 0}
    for item in feature_status.values():
        s = item.get("status", "대기")
        counts[s] = counts.get(s, 0) + 1

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("⏳ 대기", counts["대기"])
    c2.metric("✅ 정상", counts["정상"])
    c3.metric("⚠️ 오류", counts["오류"])
    c4.metric("🔧 수정중", counts["수정중"])
    c5.metric("🏁 완료", counts["완료"])

    st.divider()

    # 필터
    filter_status = st.multiselect(
        "상태 필터",
        ["대기", "정상", "오류", "수정중", "완료"],
        default=["대기", "정상", "오류", "수정중", "완료"],
        key="dash_filter",
    )

    st.markdown("---")

    # 기능별 행 렌더링
    for feat in FEATURE_LIST:
        key = feat["key"]
        item = feature_status.get(key, {})
        status = item.get("status", "대기")

        if status not in filter_status:
            continue

        icon_txt = STATUS_ICONS.get(status, status)
        color = STATUS_COLORS.get(status, "#888")
        last_upd = item.get("last_updated", "-")

        row = st.columns([3, 2, 2, 2, 1])

        # 기능명 + 설명
        with row[0]:
            st.markdown(f"**{feat['name']}**")
            st.caption(feat["desc"])

        # 현재 상태 배지
        with row[1]:
            st.markdown(
                f'<span style="background:{color};color:#fff;padding:4px 10px;border-radius:6px;'
                f'font-size:0.85rem;font-weight:600;">{icon_txt}</span>',
                unsafe_allow_html=True,
            )

        # 마지막 업데이트
        with row[2]:
            st.caption(f"업데이트: {last_upd or '-'}")

        # 상태 변경 셀렉트
        with row[3]:
            new_status = st.selectbox(
                "상태 선택",
                ["대기", "정상", "오류", "수정중", "완료"],
                index=["대기", "정상", "오류", "수정중", "완료"].index(status),
                key=f"dash_sel_{key}",
                label_visibility="collapsed",
            )

        # 변경 적용 버튼
        with row[4]:
            if st.button("적용", key=f"dash_btn_{key}"):
                if new_status in ("정상", "완료"):
                    st.toast(f"'{feat['name']}'이 {STATUS_ICONS[new_status]}로 변경되었습니다.")
                set_feature_status(key, new_status, "대시보드에서 수동 변경")
                log(f"[대시보드] {feat['name']} 상태 변경: {status} → {new_status}",
                    LEVEL_INFO, "작업 대시보드")
                st.rerun()

        st.markdown('<hr style="margin:4px 0;border-color:rgba(100,100,255,0.08)">', unsafe_allow_html=True)

    # 전체 완료 처리 버튼
    st.divider()
    if st.button("🏁 정상 항목 전체 완료 처리", key="dash_all_complete"):
        for key_name, item in feature_status.items():
            if item.get("status") == "정상":
                set_feature_status(key_name, "완료", "일괄 완료 처리")
        log("정상 상태 항목 전체 완료 처리", LEVEL_INFO, "작업 대시보드")
        st.success("정상 상태의 모든 기능이 완료로 변경되었습니다.")
        st.rerun()


def _render_changelog():
    """수정 이력 표시."""
    st.markdown("#### 📝 수정 이력")
    changelog = st.session_state.get("changelog", [])

    if not changelog:
        st.info("아직 수정 이력이 없습니다.")
        return

    rows = []
    for c in changelog:
        from_icon = STATUS_ICONS.get(c["from"], c["from"])
        to_icon = STATUS_ICONS.get(c["to"], c["to"])
        rows.append({
            "시각": c["time"],
            "기능": c.get("feature_name", c.get("feature", "")),
            "변경 전": from_icon,
            "변경 후": to_icon,
            "상세": c.get("detail", ""),
        })

    df = pd.DataFrame(rows)
    st.dataframe(df, use_container_width=True, hide_index=True, height=400)

    # 이력 초기화
    if st.button("🗑️ 수정 이력 초기화", key="dash_clear_log"):
        st.session_state["changelog"] = []
        log("수정 이력 초기화", LEVEL_INFO, "작업 대시보드")
        st.success("수정 이력이 초기화되었습니다.")
        st.rerun()
