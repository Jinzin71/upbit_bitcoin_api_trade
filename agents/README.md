# 🤖 업비트 멀티 에이전트 트레이딩 팀

참고한 두 사례(밈코인 10-에이전트 봇)의 구조를 **업비트 원화마켓 현물**에 맞게 옮긴 것입니다.
DEX 전용 신호(개발자 지갑, LP 락, 홀더 분포, X 인플루언서)는 업비트에서 얻을 수 없어 같은 역할을 하는 업비트 데이터로 대체했습니다.

## 파이프라인
`EXIT(보유 점검) → SCAN → FILTER → VERIFY → DEBATE → TRADE`

| 에이전트 | 단계 | 역할 | 사진 속 대응 |
|---|---|---|---|
| Scanner | SCAN | 원화마켓 거래대금 상위 코인 탐색 (24h 거래대금 50억↑, 등락 ±25% 이내) | Scanner |
| RugGate | FILTER | 업비트 투자유의·주의(가격 급등락, 거래량 급등, 입금 급등, 소수계정 집중) 제외 | Rug Gate / 스나이퍼 집중 |
| Liquidity | VERIFY | 호가 스프레드 0.3% 이하, 상위 5호가 3천만원 이상 | LP Lock |
| Volume | DEBATE | 거래량 급증 + 가짜 거래량(거래량만 폭증·가격 정체) 감지 | Volume |
| Whales | DEBATE | 1천만원 이상 대형 체결의 매수/매도 우위 | Whales |
| Trend | DEBATE | MA5/20/60 정배열 + RSI 과열 | Dev Watch 자리 |
| VWAP | DEBATE | 큰 하락 후 VWAP 회복 시 매수 | VWAP 신호 |
| Regime | DEBATE | BTC 추세, BTC 급락 시 전체 매수 거부권 | KOL 자리 |
| Sizer | TRADE | 1회 손실 ≤ 자산 1% 가 되도록 금액 계산 (종목당 최대 20%) | Sizer |
| Exit | TRADE | 8% 손절 · +10% 절반 익절 · 고점 대비 5% 트레일링 · 물타기 금지 | Exit |

**중앙 판단(Coordinator)**: 가중 평균 점수 ≥ 0.35, 찬성 3명 이상, 거부권 없음 → 매수.
LLM 2차 검토는 **Claude(`ANTHROPIC_API_KEY`, 기본 `claude-haiku-5-5`)를 먼저** 쓰고,
Claude 의 크레딧·사용 한도·예산이 소진되면 그날은 **Gemini(`GEMINI_API_KEY`, 기본 `gemini-3.5-flash-lite`)로 자동 전환**합니다.
분당 요청 제한(429)이나 일시 오류는 그 호출만 Gemini 로 넘기고, 날짜가 바뀌면 다시 Claude 부터 시도합니다.
`AGENT_CLAUDE_MAX_CALLS_PER_DAY` 로 Claude 하루 호출 수를 직접 제한할 수도 있습니다 (0 = 무제한).
LLM 은 **거부만 가능**하며, 키가 하나도 없으면 규칙만으로 판단합니다.
Gemini 키는 [Google AI Studio](https://aistudio.google.com/apikey)에서 무료 등급으로 발급할 수 있습니다.

## 실행
```bash
python run_agents.py            # 모의거래 1회
python run_agents.py --loop     # 모의거래 반복 (기본 5분)
python run_agents.py --live     # 실거래: .env 에 AGENT_LIVE_TRADING=true 도 있어야 함
python -m unittest tests.test_agents -v
```
대시보드에서는 **🤖 에이전트 팀** 탭에서 한 사이클씩 실행할 수 있습니다.
상태(가상 잔고·포지션·체결)는 `logs/agent_state_paper.json` / `agent_state_live.json` 에 저장됩니다.

## .env 로 조정 가능한 값 (기본값)
```
AGENT_LIVE_TRADING=false      AGENT_PAPER_KRW=1000000
AGENT_STOP_LOSS_PCT=8         AGENT_TRAILING_PCT=5
AGENT_TAKE_PROFIT_PCT=10      AGENT_TAKE_PROFIT_RATIO=0.5
AGENT_RISK_PER_TRADE_PCT=1    AGENT_MAX_POSITION_PCT=20   AGENT_MAX_POSITIONS=3
AGENT_SCAN_TOP_N=40           AGENT_MIN_TRADE_VALUE_24H=5000000000
AGENT_BUY_SCORE=0.35          AGENT_MIN_AGREE=3           AGENT_CANDLE_INTERVAL=minute60
ANTHROPIC_API_KEY=            AGENT_LLM_MODEL=claude-haiku-5-5
AGENT_CLAUDE_MAX_CALLS_PER_DAY=0
GEMINI_API_KEY=               AGENT_GEMINI_MODEL=gemini-3.5-flash-lite
AGENT_LLM_PROVIDER=auto       # auto(Claude 먼저 → Gemini) / claude / gemini / none
```

> ⚠️ 사진 속 수익(50달러→3,354달러 등)은 검증되지 않은 주장입니다. 이 팀은 수익을 보장하지 않으며,
> 충분히 모의거래로 검증한 뒤 소액으로만 실거래하세요.
