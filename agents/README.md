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

## 백테스트·검증 부서 (실거래 관문)
> AI 는 제안하고, 코드가 검증하고, 리스크가 최종 거부권을 갖는다. 사용자가 승인하기 전엔 실거래 없음.

- **백테스트** (`agents/backtest.py`): 업비트 원화마켓 과거 캔들로 라이브와 **같은 에이전트 코드**를 돌립니다.
  수수료 0.05%, 슬리피지 0.1%, 손절은 저가 기준으로 보수적으로 체결합니다.
  과거 데이터가 없는 Whales·Liquidity·RugGate·LLM 검토는 빠지고, 종목은 현재 거래대금 상위라 생존 편향이 있습니다.
- **검증** (`agents/validation.py`): 아래를 모두 통과해야 합격(PASS)입니다.
  거래 30회 이상 · 손익비 1.2 이상 · 최대낙폭 -25% 이내 · 시간순 4구간 중 60% 이상 수익 · 가장 최근 구간 수익 · 매수 기준 ±0.1 에서도 손익비 1.0 이상
- **실거래 관문**: 현재 설정으로 최근 30일 안에 합격해야 실거래가 열립니다. 설정(손절·익절·기준 점수 등)을 바꾸면 재검증해야 합니다.

```bash
python run_backtest.py                      # 거래대금 상위 15개, 1시간봉 2000개 (몇 분 걸림)
python run_backtest.py --top 20 --count 3000 --interval minute240
```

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
AGENT_REQUIRE_VALIDATION=true # 검증 합격 전 실거래 차단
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
