"""
tabs/tab_agents.py
에이전트 팀 탭: SCAN→FILTER→VERIFY→DEBATE→TRADE 파이프라인을 한 사이클 실행하고 결과를 보여준다.
기본은 모의거래이며, 실거래는 AGENT_LIVE_TRADING=true 와 API 연결, 확인 체크가 모두 필요하다.
"""

import pandas as pd
import streamlit as st

from utils.logger import log, LEVEL_ERROR


def _render_roster():
    """파이프라인 설명과 에이전트 명단 표를 표시한다."""
    try:
        from agents.team import TEAM_ROSTER
        st.caption("파이프라인: SCAN → FILTER → VERIFY → DEBATE → TRADE "
                   "(탐색 → 위험종목 제외 → 호가 검증 → 에이전트 토론 → 주문)")
        df = pd.DataFrame(TEAM_ROSTER, columns=["에이전트", "단계", "역할"])
        st.dataframe(df, use_container_width=True, hide_index=True)
    except Exception as e:
        log(f"에이전트 명단 로드 실패: {e}", LEVEL_ERROR, "에이전트 팀")
        st.error(f"에이전트 명단을 불러오지 못했습니다: {e}")


def _render_config(cfg):
    """주요 설정 값을 표시한다 (API 키 값은 절대 표시하지 않음)."""
    st.markdown("#### ⚙️ 현재 설정")
    c = st.columns(6)
    c[0].metric("손절(%)", cfg.stop_loss_pct)
    c[1].metric("트레일링(%)", cfg.trailing_stop_pct)
    c[2].metric("익절(%)", cfg.take_profit_pct)
    c[3].metric("거래당 위험(%)", cfg.risk_per_trade_pct)
    c[4].metric("최대 보유 종목", cfg.max_open_positions)
    c[5].metric("LLM 검토", " → ".join(p.capitalize() for p in cfg.llm_providers) or "비활성")


def _choose_mode(cfg, upbit) -> tuple[bool, bool]:
    """
    모드 선택 UI. 반환: (실거래 여부, 실행 버튼 활성 여부).
    실거래는 설정 허용 + upbit 연결 + 확인 체크가 모두 있어야 한다.
    """
    mode = st.radio("실행 모드", ["모의거래", "실거래"], index=0,
                    horizontal=True, key="agents_mode")
    if mode == "모의거래":
        return False, True
    if not cfg.live_trading_enabled or upbit is None:
        st.warning("실거래를 사용할 수 없습니다 (AGENT_LIVE_TRADING=true 설정 및 API 키 연결 필요). "
                   "모의거래로 실행됩니다.")
        return False, True
    try:
        from agents.validation import live_gate
        gate_ok, gate_reason = live_gate(cfg)
    except Exception as e:
        gate_ok, gate_reason = False, f"검증 관문 확인 실패: {e}"
    if not gate_ok:
        st.warning(f"실거래 관문 미통과: {gate_reason}. 모의거래로 실행됩니다. "
                   "('🧪 백테스트·검증' 탭에서 검증 합격 필요)")
        return False, True
    ok = st.checkbox("실제 자금으로 주문이 나가는 것을 이해하고 실거래를 실행합니다.",
                     key="agents_live_confirm")
    return True, ok


def _render_report(report: dict, trades: list):
    """마지막 사이클 결과를 표시한다."""
    st.markdown("#### 📋 마지막 사이클 결과")
    m = st.columns(3)
    m[0].metric("평가자산", f"{report.get('equity', 0):,.0f}원")
    m[1].metric("현금", f"{report.get('cash', 0):,.0f}원")
    m[2].metric("보유 종목 수", len(report.get("positions", {})))

    left, right = st.columns(2)
    with left:
        st.markdown("**청산**")
        exits = report.get("exits", [])
        if exits:
            for e in exits:
                st.write(f"- {e['ticker']}: {e['reason']}")
        else:
            st.caption("청산 없음")
    with right:
        st.markdown("**매수**")
        buys = report.get("buys", [])
        if buys:
            for b in buys:
                st.write(f"- {b['ticker']}: {b['krw']:,.0f}원")
        else:
            st.caption("매수 없음")

    cands = report.get("candidates", [])
    st.markdown("**후보 종목**")
    if cands:
        df = pd.DataFrame(cands)[["ticker", "decision", "score", "reason"]]
        st.dataframe(df, use_container_width=True, hide_index=True)
        with st.expander("에이전트별 의견 보기"):
            for c in cands:
                st.markdown(f"**{c['ticker']}** ({c['decision']}, {c['score']})")
                for agent, text in c.get("opinions", {}).items():
                    st.write(f"- {agent}: {text}")
    else:
        st.caption("후보 종목 없음")

    with st.expander(f"제외된 종목 ({len(report.get('rejected', []))})"):
        rej = report.get("rejected", [])
        if rej:
            for r in rej:
                st.write(f"- {r}")
        else:
            st.caption("없음")

    st.markdown("**보유 포지션**")
    pos = report.get("positions", {})
    if pos:
        st.dataframe(pd.DataFrame(list(pos.values())), use_container_width=True, hide_index=True)
    else:
        st.caption("보유 포지션 없음")

    st.markdown("**최근 거래 (최대 30건)**")
    if trades:
        st.dataframe(pd.DataFrame(trades[-30:][::-1]), use_container_width=True, hide_index=True)
    else:
        st.caption("거래 내역 없음")


def render(upbit):
    """에이전트 팀 탭을 렌더링한다."""
    st.subheader("🤖 에이전트 팀")
    try:
        from agents.config import AgentConfig
        cfg = AgentConfig()
    except Exception as e:
        log(f"에이전트 설정 로드 실패: {e}", LEVEL_ERROR, "에이전트 팀")
        st.error(f"에이전트 설정을 불러오지 못했습니다: {e}")
        return

    _render_roster()
    _render_config(cfg)
    st.divider()

    live, can_run = _choose_mode(cfg, upbit)
    if st.button("한 사이클 실행", disabled=not can_run, type="primary", key="agents_run"):
        try:
            from agents.executor import Executor
            from agents.team import run_cycle
            with st.spinner("에이전트 팀이 시장을 분석하는 중..."):
                executor = Executor(cfg, live=live, upbit=upbit if live else None)
                st.session_state["agent_report"] = run_cycle(cfg, executor)
                st.session_state["agent_trades"] = list(executor.trades)
            log(f"에이전트 사이클 완료 ({'실거래' if live else '모의'})", feature="에이전트 팀")
        except Exception as e:
            log(f"에이전트 사이클 실패: {e}", LEVEL_ERROR, "에이전트 팀")
            st.error(f"사이클 실행 중 오류: {e}")

    report = st.session_state.get("agent_report")
    if report:
        _render_report(report, st.session_state.get("agent_trades", []))
    else:
        st.info("아직 실행 결과가 없습니다. '한 사이클 실행'을 눌러 보세요.")
