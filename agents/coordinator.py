"""
agents/coordinator.py
중앙 판단자. 분석 에이전트들의 의견을 모아 최종 매수 여부를 정한다.

1) 규칙 기반 합의 (항상 실행)
   - 거부권(veto)이 하나라도 있으면 탈락
   - 가중 평균 점수 ≥ buy_score_threshold
   - 찬성(점수 > 0.2) 에이전트 수 ≥ min_agree_agents
2) 선택: LLM 2차 검토. Claude(ANTHROPIC_API_KEY)를 먼저 쓰고,
   Claude 의 사용 한도·예산이 소진되거나 호출이 실패하면 Gemini(GEMINI_API_KEY)로 넘어간다.
   LLM 은 '거부'만 할 수 있고 새 매수를 추가할 수는 없다 (안전장치).
"""

import json
import os
from datetime import date

import requests

from agents.base import Candidate, agent_log
from agents.config import AgentConfig

LLM_STATE_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs", "agent_llm_state.json")
# Claude 가 이 오류를 내면 '한도/예산 소진'으로 보고 오늘 하루는 Gemini 만 쓴다
EXHAUSTED_HINTS = ("credit balance", "billing", "spend limit", "quota", "usage limit")


class LlmExhausted(Exception):
    """사용 한도·예산 소진."""


def _load_llm_state() -> dict:
    """오늘 날짜 기준 Claude 사용 상태. 날짜가 바뀌면 초기화."""
    today = date.today().isoformat()
    try:
        with open(LLM_STATE_PATH, encoding="utf-8") as f:
            st = json.load(f)
        if st.get("date") == today:
            return st
    except Exception:
        pass
    return {"date": today, "claude_calls": 0, "claude_exhausted": False}


def _save_llm_state(st: dict):
    """Claude 사용 상태 저장."""
    try:
        os.makedirs(os.path.dirname(LLM_STATE_PATH), exist_ok=True)
        with open(LLM_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(st, f)
    except Exception as e:
        agent_log(f"LLM 상태 저장 실패: {e}", "WARNING")


WEIGHTS = {"Volume": 1.0, "Whales": 1.0, "Trend": 1.2, "VWAP": 1.2, "Regime": 0.8, "Breakout": 1.2, "RelStrength": 1.2}
AGREE_CUTOFF = 0.2


def rule_decide(c: Candidate, cfg: AgentConfig) -> Candidate:
    """규칙 기반 합의로 c.decision / c.final_score 를 채운다."""
    vetoes = [o for o in c.opinions if o.veto]
    total_w = sum(WEIGHTS.get(o.agent, 1.0) for o in c.opinions) or 1.0
    c.final_score = sum(o.score * WEIGHTS.get(o.agent, 1.0) for o in c.opinions) / total_w
    agree = sum(1 for o in c.opinions if o.score > AGREE_CUTOFF)
    if vetoes:
        c.decision, c.decision_reason = "REJECT", f"거부권: {vetoes[0].agent} - {vetoes[0].reason}"
    elif c.final_score >= cfg.buy_score_threshold and agree >= cfg.min_agree_agents:
        c.decision, c.decision_reason = "BUY", f"점수 {c.final_score:.2f}, 찬성 {agree}명"
    else:
        c.decision, c.decision_reason = "HOLD", f"점수 {c.final_score:.2f}, 찬성 {agree}명 (기준 미달)"
    return c


def _call_gemini(prompt: str, cfg: AgentConfig) -> str:
    """Gemini generateContent REST 호출 → 응답 텍스트."""
    resp = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{cfg.gemini_model}:generateContent",
        headers={"x-goog-api-key": cfg.gemini_api_key, "content-type": "application/json"},
        json={"contents": [{"role": "user", "parts": [{"text": prompt}]}],
              "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 800}},
        timeout=30,
    )
    resp.raise_for_status()
    parts = resp.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts)


def _call_claude(prompt: str, cfg: AgentConfig) -> str:
    """Claude Messages REST 호출 → 응답 텍스트."""
    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": cfg.llm_api_key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json={"model": cfg.llm_model, "max_tokens": 800,
              "messages": [{"role": "user", "content": prompt}]},
        timeout=30,
    )
    if resp.status_code in (400, 402, 403) and any(h in resp.text.lower() for h in EXHAUSTED_HINTS):
        raise LlmExhausted(f"HTTP {resp.status_code}: {resp.text[:200]}")
    # 429(분당 요청 제한)·529(과부하)는 일시적 → 이번 호출만 Gemini 로 넘기고 소진 표시는 안 함
    resp.raise_for_status()
    return "".join(b.get("text", "") for b in resp.json().get("content", []))


def _llm_review(buys: list[Candidate], cfg: AgentConfig) -> tuple[str, dict]:
    """
    검토 LLM 에게 매수 후보를 보여주고 (LLM 이름, {ticker: (승인여부, 사유)}) 를 받는다.
    Claude → Gemini 순서로 시도. 모두 실패하면 ("", {}) (= 규칙 결과 유지).
    """
    brief = [{
        "ticker": c.ticker, "price": c.price, "change_24h_pct": round(c.change_24h_pct, 2),
        "score": round(c.final_score, 2),
        "opinions": [{"agent": o.agent, "score": round(o.score, 2), "reason": o.reason} for o in c.opinions],
    } for c in buys]
    prompt = (
        "너는 업비트 원화마켓 현물 트레이딩 팀의 리스크 책임자다. 아래 후보는 규칙 기반 합의를 통과했다. "
        "각 후보를 승인 또는 거부하라. 확신이 없으면 거부한다. "
        '반드시 JSON 만 출력: {"decisions":[{"ticker":"KRW-XXX","approve":true,"reason":"한 문장"}]}\n\n'
        + json.dumps(brief, ensure_ascii=False)
    )
    for provider in cfg.llm_providers:
        name = PROVIDER_NAME[provider]
        try:
            if provider == "claude":
                text = _claude_with_budget(prompt, cfg)
            else:
                text = _call_gemini(prompt, cfg)
            return name, _parse_decisions(text)
        except LlmExhausted as e:
            agent_log(f"{name} 한도/예산 소진 → 다음 LLM 으로 전환: {e}", "WARNING")
        except Exception as e:
            agent_log(f"{name} 검토 실패 → 다음 LLM 으로 전환: {e}", "WARNING")
    return "", {}


PROVIDER_NAME = {"claude": "Claude", "gemini": "Gemini"}


def _claude_with_budget(prompt: str, cfg: AgentConfig) -> str:
    """오늘 Claude 가 소진 상태이거나 하루 호출 한도를 넘었으면 LlmExhausted, 아니면 호출."""
    st = _load_llm_state()
    if st["claude_exhausted"]:
        raise LlmExhausted("오늘 이미 한도/예산 소진")
    if cfg.claude_max_calls_per_day and st["claude_calls"] >= cfg.claude_max_calls_per_day:
        raise LlmExhausted(f"하루 호출 한도 {cfg.claude_max_calls_per_day}회 도달")
    st["claude_calls"] += 1
    try:
        return _call_claude(prompt, cfg)
    except LlmExhausted:
        st["claude_exhausted"] = True
        raise
    finally:
        _save_llm_state(st)


def _parse_decisions(text: str) -> dict:
    """LLM 응답 JSON → {ticker: (승인여부, 사유)}"""
    text = text[text.find("{"): text.rfind("}") + 1]
    out = {}
    for d in json.loads(text).get("decisions", []):
        out[d.get("ticker")] = (bool(d.get("approve")), str(d.get("reason", "")))
    return out


def decide_all(cands: list[Candidate], cfg: AgentConfig) -> list[Candidate]:
    """모든 후보에 대해 합의를 내고, 매수 후보는 (설정 시) LLM 이 2차 검토."""
    for c in cands:
        rule_decide(c, cfg)
    buys = [c for c in cands if c.decision == "BUY"]
    if buys and cfg.llm_providers:
        name, review = _llm_review(buys, cfg)
        for c in buys:
            if c.ticker in review and not review[c.ticker][0]:
                c.decision = "HOLD"
                c.decision_reason += f" → {name} 거부: {review[c.ticker][1]}"
            elif c.ticker in review:
                c.decision_reason += f" → {name} 승인: {review[c.ticker][1]}"
    cands.sort(key=lambda x: x.final_score, reverse=True)
    agent_log(f"[DEBATE] 매수 결정 {sum(c.decision == 'BUY' for c in cands)}개 / 후보 {len(cands)}개")
    return cands
