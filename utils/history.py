"""
utils/history.py
프로그램 수정 이력을 HISTORY.md 파일에 자동 기록하는 모듈.
작업 시마다 자동 갱신되며, session_state["changelogs"]와 연동.
"""

import os
import streamlit as st
from datetime import datetime

HISTORY_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "HISTORY.md")


def _header_exists() -> bool:
    """HISTORY.md 파일이 존재하고 헤더가 있는지 확인."""
    return os.path.exists(HISTORY_FILE) and os.path.getsize(HISTORY_FILE) > 0


def _ensure_header():
    """HISTORY.md 헤더 초기화."""
    if not _header_exists():
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            f.write("# 프로그램 수정 이력 (HISTORY)\n\n")
            f.write("> 이 파일은 자동으로 갱신됩니다. 직접 수정하지 마세요.\n\n")
            f.write("---\n\n")


def record(action: str, detail: str = "", author: str = "시스템"):
    """
    수정 이력을 HISTORY.md에 기록하고 session_state["prog_changelog"]에도 추가.

    Args:
        action: 수정 제목 (예: "MA 버퍼 기능 추가")
        detail: 상세 내용
        author: 작업자 (기본: 시스템)
    """
    _ensure_header()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    entry_md = f"## [{now}] {action}\n"
    if detail:
        entry_md += f"{detail}\n"
    entry_md += f"- 작업자: {author}\n\n---\n\n"

    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(entry_md)

    # session_state에도 추가
    if "prog_changelog" not in st.session_state:
        st.session_state["prog_changelog"] = []

    st.session_state["prog_changelog"].insert(0, {
        "time": now,
        "action": action,
        "detail": detail,
        "author": author,
    })


def auto_record_from_changelog():
    """
    utils/state.py의 changelog에 새 항목이 생기면 자동으로 HISTORY.md에도 기록.
    app.py의 매 렌더링 사이클마다 호출.
    """
    changelog = st.session_state.get("changelog", [])
    recorded = st.session_state.get("_history_recorded_count", 0)

    if len(changelog) > recorded:
        new_entries = changelog[:len(changelog) - recorded]
        for entry in reversed(new_entries):
            feature_name = entry.get("feature_name", entry.get("feature", ""))
            action = f"기능 상태 변경: {feature_name} ({entry['from']} → {entry['to']})"
            record(action, detail=entry.get("detail", ""), author="대시보드")
        st.session_state["_history_recorded_count"] = len(changelog)


def get_history_content() -> str:
    """HISTORY.md 전체 내용 반환."""
    _ensure_header()
    with open(HISTORY_FILE, encoding="utf-8") as f:
        return f.read()


def get_prog_changelog() -> list:
    """session_state의 프로그램 수정 이력 반환."""
    return st.session_state.get("prog_changelog", [])
