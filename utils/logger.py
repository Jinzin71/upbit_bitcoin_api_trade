"""
utils/logger.py
모든 작업 로그를 기록하고 session_state에 저장하는 로거 유틸리티.
"""

import os
import logging
import streamlit as st
from datetime import datetime

LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")
LOG_FILE = os.path.join(LOG_DIR, "trade.log")

# 레벨 상수
LEVEL_INFO = "INFO"
LEVEL_WARNING = "WARNING"
LEVEL_ERROR = "ERROR"
LEVEL_ORDER = "ORDER"


def _ensure_log_dir():
    """로그 디렉토리가 없으면 생성."""
    os.makedirs(LOG_DIR, exist_ok=True)


def _get_file_logger() -> logging.Logger:
    """파일 로거 싱글톤 반환."""
    logger = logging.getLogger("upbit_trade")
    if not logger.handlers:
        _ensure_log_dir()
        handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s",
                              datefmt="%Y-%m-%d %H:%M:%S")
        )
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
    return logger


def log(message: str, level: str = LEVEL_INFO, feature: str = "시스템"):
    """
    메시지를 파일(trade.log)과 session_state["logs"]에 동시 기록.
    오류 발생 시 feature_status의 해당 기능 상태를 자동으로 '오류'로 전환.

    Args:
        message: 기록할 메시지
        level: INFO / WARNING / ERROR / ORDER
        feature: 어느 기능에서 발생한 로그인지 (대시보드 상태 연동용)
    """
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = {"time": now, "level": level, "feature": feature, "message": message}

    # 파일 기록
    file_logger = _get_file_logger()
    log_map = {
        LEVEL_INFO: file_logger.info,
        LEVEL_WARNING: file_logger.warning,
        LEVEL_ERROR: file_logger.error,
        LEVEL_ORDER: file_logger.info,
    }
    log_func = log_map.get(level, file_logger.info)
    log_func(f"[{feature}] {message}")

    # session_state 기록
    if "logs" not in st.session_state:
        st.session_state["logs"] = []
    st.session_state["logs"].insert(0, entry)

    # 로그 최대 1000개 유지
    if len(st.session_state["logs"]) > 1000:
        st.session_state["logs"] = st.session_state["logs"][:1000]

    # 오류 발생 시 feature_status 자동 업데이트
    if level == LEVEL_ERROR:
        _update_feature_status(feature, "오류", message)


def _update_feature_status(feature: str, status: str, detail: str = ""):
    """대시보드의 기능 상태를 업데이트하고 변경 이력을 기록."""
    if "feature_status" not in st.session_state:
        return

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if feature in st.session_state["feature_status"]:
        old_status = st.session_state["feature_status"][feature]["status"]
        st.session_state["feature_status"][feature]["status"] = status
        st.session_state["feature_status"][feature]["last_updated"] = now

        # 수정 이력 추가
        if "changelog" not in st.session_state:
            st.session_state["changelog"] = []
        st.session_state["changelog"].insert(0, {
            "time": now,
            "feature": feature,
            "from": old_status,
            "to": status,
            "detail": detail,
        })


def update_feature_ok(feature: str):
    """기능 상태를 '정상'으로 업데이트 (사용자 확인 후 호출)."""
    _update_feature_status(feature, "정상")


def get_log_file_content() -> str:
    """로그 파일 전체 내용 반환 (다운로드용)."""
    try:
        _ensure_log_dir()
        if os.path.exists(LOG_FILE):
            with open(LOG_FILE, encoding="utf-8") as f:
                return f.read()
        return "로그 파일이 없습니다."
    except Exception as e:
        return f"로그 파일 읽기 오류: {e}"
