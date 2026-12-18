"""
tabs/tab_backtest.py
백테스트·검증 탭: 에이전트 팀 로직을 업비트 과거 캔들로 돌려 합격/불합격을 판정하고,
실거래 관문(live_gate) 상태를 보여준다.
"""

import copy

import pandas as pd
import streamlit as st

from utils.logger import log, LEVEL_ERROR

FEATURE = "백테스트"
INTERVALS = {"minute60": "1시간봉", "minute240": "4시간봉", "minute30": "30분봉", "day": "일봉"}


def _render_intro():
    """백테스트·검증 부서 설명과 제외 항목을 표시한다."""
    st.caption(
        "백테스트·검증 부서: 라이브와 같은 코드(분석 에이전트 → Coordinator 규칙 합의 → Sizer → Exit)를 "
        "업비트 원화마켓 과거 캔들로 돌려 '운'이나 '과최적화'가 아닌지 확인합니다. "
        "AI 는 제안하고, 코드가 검증하고, 리스크가 최종 거부권을 가집니다."
    )
    st.caption(
        "⚠️ 백테스트에서 빠지는 것: Whales(체결 틱), Liquidity(과거 호가), RugGate(과거 유의종목 이력), "
        "LLM 2차 검토(규칙만 사용). 종목은 '현재' 거래대금 상위라 상장폐지 코인이 빠지는 생존 편향이 있습니다."
    )


def _render_gate(cfg):
    """실거래 관문 상태를 표시한다."""
    try:
        from agents.validation import live_gate, VALID_DAYS
        ok, reason = live_gate(cfg)
    except Exception as e:
        log(f"실거래 관문 확인 실패: {e}", LEVEL_ERROR, FEATURE)
        st.error(f"실거래 관문 확인 실패: {e}")
        return
    (st.success if ok else st.warning)(f"실거래 관문: {'열림' if ok else '닫힘'} - {reason}")
    st.caption(f"실거래는 현재 매매 설정으로 최근 {VALID_DAYS}일 안에 검증 합격(PASS)한 기록이 있어야 가능합니다. "
               "설정이 바뀌면 다시 검증해야 합니다.")


def _run_validation(cfg, top_n, manual, interval, count, folds, slippage, sens):
    """과거 캔들을 받아 검증을 실행하고 보고서를 저장·반환한다 (실패 시 None)."""
    try:
        from agents.backtest import load_history, top_krw_tickers
        from agents.validation import validate, save_report
        c = copy.copy(cfg)
        c.candle_interval = interval
        tickers = [t.strip().upper() for t in manual.split(",") if t.strip()] or top_krw_tickers(int(top_n))
        if "KRW-BTC" not in tickers:
            tickers.insert(0, "KRW-BTC")
        hist = load_history(tickers, interval, int(count))
        if "KRW-BTC" not in hist:
            st.error("KRW-BTC 캔들을 받지 못해 중단합니다. 네트워크를 확인하세요.")
            log("백테스트 중단: KRW-BTC 캔들 조회 실패", LEVEL_ERROR, FEATURE)
            return None
        rep = validate(hist, c, int(folds), float(slippage), bool(sens))
        save_report(rep)
        log(f"백테스트·검증 완료: {rep['verdict']} ({len(hist)}개 코인, {interval})", feature=FEATURE)
        return rep
    except Exception as e:
        log(f"백테스트·검증 실패: {e}", LEVEL_ERROR, FEATURE)
        st.error(f"백테스트·검증 중 오류: {e}")
        return None


def _render_report(rep: dict):
    """검증 보고서를 표시한다."""
    try:
        full = rep.get("full", {})
        if rep.get("verdict") == "PASS":
            st.success(f"## 합격 (PASS) - 검증 시각 {rep.get('validated_at', '')}")
        else:
            st.error(f"## 불합격 (FAIL) - 검증 시각 {rep.get('validated_at', '')}")
        st.caption(f"기간 {full.get('start', '')} ~ {full.get('end', '')} | {len(rep.get('tickers', []))}개 코인 | "
                   f"{INTERVALS.get(rep.get('interval'), rep.get('interval'))} | 슬리피지 {rep.get('slippage_pct')}%")
        m = st.columns(5)
        m[0].metric("수익률", f"{full.get('return_pct')}%",
                    f"BTC 보유 {full.get('btc_hold_return_pct')}%", delta_color="off")
        m[1].metric("최대낙폭", f"{full.get('max_drawdown_pct')}%")
        m[2].metric("거래 수", full.get("trades"))
        m[3].metric("승률", f"{full.get('win_rate_pct')}%")
        m[4].metric("손익비", full.get("profit_factor"))

        st.markdown("#### ✅ 합격 기준 검사")
        st.dataframe(pd.DataFrame([{"항목": c["name"], "결과": "통과" if c["ok"] else "실패", "상세": c["detail"]}
                                   for c in rep.get("checks", [])]), use_container_width=True, hide_index=True)

        st.markdown("#### 🧩 구간별 검증 (시간순)")
        st.dataframe(pd.DataFrame([{"구간": i, "시작": str(f.get("start", ""))[:10], "끝": str(f.get("end", ""))[:10],
                                    "수익률(%)": f.get("return_pct"), "거래 수": f.get("trades"),
                                    "손익비": f.get("profit_factor")}
                                   for i, f in enumerate(rep.get("folds", []), 1)]),
                     use_container_width=True, hide_index=True)

        sens = rep.get("sensitivity") or {}
        if sens:
            st.markdown("#### 🎚️ 파라미터 민감도 (매수 기준 점수 ±0.1)")
            st.dataframe(pd.DataFrame([{"매수 기준": k, "수익률(%)": v.get("return_pct"), "거래 수": v.get("trades"),
                                        "손익비": v.get("profit_factor"), "최대낙폭(%)": v.get("max_drawdown_pct")}
                                       for k, v in sens.items()]), use_container_width=True, hide_index=True)

        eq = rep.get("equity") or {}
        if eq:
            st.markdown("#### 📈 자산 곡선")
            s = pd.Series(eq, dtype=float)
            s.index = pd.to_datetime(s.index, errors="coerce")
            st.line_chart(s.rename("자산(원)"))

        trades = rep.get("recent_trades") or []
        if trades:
            st.markdown("#### 🧾 최근 거래 (최대 50건)")
            st.dataframe(pd.DataFrame(trades), use_container_width=True, hide_index=True)
    except Exception as e:
        log(f"검증 보고서 표시 실패: {e}", LEVEL_ERROR, FEATURE)
        st.error(f"보고서를 표시하지 못했습니다: {e}")


def render():
    """백테스트·검증 탭 전체 렌더링."""
    st.subheader("🧪 백테스트·검증")
    _render_intro()
    try:
        from agents.config import AgentConfig
        cfg = AgentConfig()
    except Exception as e:
        log(f"에이전트 설정 로드 실패: {e}", LEVEL_ERROR, FEATURE)
        st.error(f"에이전트 설정을 불러오지 못했습니다: {e}")
        return
    _render_gate(cfg)

    c1, c2, c3 = st.columns(3)
    top_n = c1.number_input("거래대금 상위 N개", 3, 50, 15, key="backtest_top_n")
    interval = c2.selectbox("캔들 단위", list(INTERVALS), format_func=INTERVALS.get, key="backtest_interval")
    count = c3.slider("코인별 캔들 수", 500, 4000, 2000, 100, key="backtest_count")
    manual = st.text_input("직접 지정 (쉼표 구분, 비우면 상위 N개 사용)", placeholder="KRW-BTC,KRW-ETH,KRW-XRP",
                           key="backtest_tickers")
    c4, c5, c6 = st.columns(3)
    folds = c4.slider("구간 수", 2, 6, 4, key="backtest_folds")
    slippage = c5.number_input("슬리피지(%)", 0.0, 2.0, 0.1, 0.05, key="backtest_slippage")
    sens = c6.checkbox("파라미터 민감도 검사", value=True, key="backtest_sensitivity")

    st.warning("실행에는 코인 수와 캔들 수에 따라 수 분이 걸릴 수 있습니다. 완료될 때까지 기다려 주세요.")
    if st.button("백테스트·검증 실행", type="primary", key="backtest_run"):
        with st.spinner("과거 캔들 수집 및 검증 중... (수 분 소요)"):
            rep = _run_validation(cfg, top_n, manual, interval, count, folds, slippage, sens)
        if rep:
            st.session_state["backtest_report"] = rep

    try:
        from agents.validation import load_report
        rep = st.session_state.get("backtest_report") or load_report()
    except Exception as e:
        log(f"검증 보고서 로드 실패: {e}", LEVEL_ERROR, FEATURE)
        rep = {}
    if rep:
        _render_report(rep)
    else:
        st.info("저장된 검증 보고서가 없습니다. 위에서 백테스트·검증을 실행하세요.")
