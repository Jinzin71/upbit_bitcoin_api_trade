"""
tabs/tab_log.py
실시간 로그 뷰어 탭 + 프로그램 수정이력 탭.
"""

import streamlit as st
import pandas as pd
from utils.logger import get_log_file_content, LEVEL_INFO, LEVEL_WARNING, LEVEL_ERROR, LEVEL_ORDER
from utils import history as hist

LEVEL_COLORS = {
    LEVEL_INFO:    "#4caf50",
    LEVEL_WARNING: "#ff9800",
    LEVEL_ERROR:   "#f44336",
    LEVEL_ORDER:   "#2196f3",
}

LEVEL_ICONS = {
    LEVEL_INFO:    "ℹ️",
    LEVEL_WARNING: "⚠️",
    LEVEL_ERROR:   "❌",
    LEVEL_ORDER:   "🛒",
}


def render():
    """로그 + 프로그램 수정이력 탭 렌더링."""
    sub_log, sub_hist = st.tabs(["📜 작업 로그", "📝 프로그램 수정이력"])

    with sub_log:
        _render_log()

    with sub_hist:
        _render_prog_history()


def _render_log():
    """작업 로그 뷰어."""
    st.subheader("📜 작업 로그")
    logs = st.session_state.get("logs", [])

    c1, c2, c3 = st.columns([2, 2, 1])
    with c1:
        filter_levels = st.multiselect(
            "레벨 필터",
            [LEVEL_INFO, LEVEL_WARNING, LEVEL_ERROR, LEVEL_ORDER],
            default=[LEVEL_INFO, LEVEL_WARNING, LEVEL_ERROR, LEVEL_ORDER],
            key="log_filter",
        )
    with c2:
        filter_feature = st.text_input("기능 필터", placeholder="예: 연결 상태", key="log_feature_filter")
    with c3:
        if st.button("🗑️ 지우기", key="log_clear"):
            st.session_state["logs"] = []
            st.rerun()

    st.divider()

    filtered = [
        e for e in logs
        if e["level"] in filter_levels
        and (not filter_feature or filter_feature in e.get("feature", ""))
    ]

    if not filtered:
        st.info("표시할 로그가 없습니다.")
    else:
        st.caption(f"총 {len(filtered)}건 (전체 {len(logs)}건)")
        df = pd.DataFrame(filtered)[["time", "level", "feature", "message"]]
        df.columns = ["시각", "레벨", "기능", "메시지"]

        def hl(row):
            color = LEVEL_COLORS.get(row["레벨"], "#888")
            return [f"color: {color}" if col == "레벨" else "" for col in row.index]

        st.dataframe(df.style.apply(hl, axis=1),
                     use_container_width=True, height=400, hide_index=True)

    with st.expander("📋 최근 로그 (상위 10건)", expanded=False):
        for entry in filtered[:10]:
            level = entry["level"]
            icon = LEVEL_ICONS.get(level, "•")
            color = LEVEL_COLORS.get(level, "#888")
            st.markdown(
                f'<div style="border-left:4px solid {color};padding:6px 12px;'
                f'margin:4px 0;border-radius:4px;background:rgba(0,0,0,0.15);">'
                f'<small style="color:#aaa">{entry["time"]} | '
                f'<b style="color:{color}">{icon} {level}</b> | {entry["feature"]}</small><br>'
                f'{entry["message"]}</div>',
                unsafe_allow_html=True,
            )

    st.divider()
    log_content = get_log_file_content()
    st.download_button("⬇️ trade.log 다운로드", data=log_content.encode("utf-8"),
                       file_name="trade.log", mime="text/plain", key="log_download")


def _render_prog_history():
    """프로그램 수정이력 뷰어 — HISTORY.md 연동."""
    st.subheader("📝 프로그램 수정이력")
    st.caption("기능 상태 변경 및 코드 수정사항이 자동으로 기록됩니다.")

    prog_log = hist.get_prog_changelog()

    if prog_log:
        rows = [{"시각": e["time"], "작업": e["action"],
                 "상세": e.get("detail", ""), "작업자": e.get("author", "시스템")}
                for e in prog_log]
        df = pd.DataFrame(rows)
        st.dataframe(df, use_container_width=True, height=380, hide_index=True)
    else:
        st.info("아직 기록된 수정이력이 없습니다.")

    st.divider()

    # 수동 수정이력 추가
    with st.expander("✏️ 수동 수정이력 추가"):
        action_input = st.text_input("작업 제목", key="hist_action")
        detail_input = st.text_area("상세 설명", key="hist_detail", height=80)
        if st.button("📌 이력 추가", key="hist_add_btn"):
            if action_input:
                hist.record(action_input, detail_input, author="사용자")
                st.success("수정이력이 추가되었습니다.")
                st.rerun()
            else:
                st.warning("작업 제목을 입력해주세요.")

    st.divider()

    # HISTORY.md 전체 내용 및 다운로드
    history_md = hist.get_history_content()
    with st.expander("📄 HISTORY.md 전체 보기"):
        st.code(history_md, language="markdown")

    st.download_button("⬇️ HISTORY.md 다운로드",
                       data=history_md.encode("utf-8"),
                       file_name="HISTORY.md",
                       mime="text/markdown",
                       key="hist_download")
