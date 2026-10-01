# 업비트 추세추종 적응형 포트폴리오 엔진

업비트 원화 마켓을 대상으로 하는 자동매매 엔진입니다. 두 논문의 아이디어를 결합했습니다.

1. **Rozario et al. (2020)** — "A Decade of Evidence of Trend Following Investing in Cryptocurrencies"
   : EMA 교차 + 시계열 모멘텀(TSMOM) 추세 신호
2. **Systematic Trend-Following with Adaptive Portfolio Construction (2026)**
   : 시장 국면별 목표 변동성, 역변동성(리스크 패리티) 비중, 변동성 타깃 스케일링

체결 · 리밸런싱 · 손절 · 서킷브레이커 · 오류는 **텔레그램**으로 알립니다.

---

## 전략 요약

| 단계 | 규칙 |
|---|---|
| 유니버스 | 원화 마켓 24h 거래대금 상위 10개 (스테이블코인 · 유의/주의 종목 · 거래대금 100억 미만 · 호가 스프레드 0.3% 초과 제외) |
| 추세 신호 | `Signal = 1` ⇔ `EMA12 > EMA26` **그리고** `TSMOM20 = P_t / P_{t−20} − 1 > 0`, 아니면 현금 |
| 시장 국면 | BTC 종가 > SMA50 → 강세(목표 변동성 20%), 아니면 경계(10%) |
| 비중 | `w_raw_i = (1/σ_i) / Σ_{j∈S}(1/σ_j)` (σ: 30일 로그수익률 연율화 변동성) |
| 변동성 타깃 | `Scale = min(1, σ_target / σ_portfolio)`, `w_i = w_raw_i × Scale`, 나머지는 원화 현금 |
| 청산 | 신호 0 전환 시 다음 리밸런싱에서 청산 · 하드 손절 `진입가 − 2×ATR14` · 트레일링 손절 `최고 종가 − 3×ATR14` |
| 서킷브레이커 | 24시간 최고 총자산 대비 5% 초과 하락 → 전량 청산 + 24시간 거래 중지 |

- 모든 신호는 **마감된 일봉**만 사용합니다 (업비트 일봉 마감 = 매일 09:00 KST).
- 리밸런싱: 매일 **09:05 KST** (매도 먼저, 매수 나중). 비중 차이 1%p 미만 조정은 생략합니다.
- 리스크 점검: **5분마다** 손절 · 서킷브레이커를 확인합니다.
- 손절된 종목은 3일간 재진입하지 않습니다.

> **투자 비중에 대해:** 목표 변동성 20%/10% 는 코인 기준으로 보수적인 값입니다.
> 코인 포트폴리오 변동성은 보통 연 50~80% 라서 강세 국면에서도 투자 비중은 대략 25~40%,
> 경계 국면은 12~20% 정도이고 나머지는 원화로 보유합니다. 더 공격적으로 운용하려면
> `config.py` 의 `target_vol_bullish` / `target_vol_cautious` 를 높이세요.

---

## 파일 구조

```
config.py               설정 · 모의투자 토글(PAPER_TRADING) · 전략 하이퍼파라미터
data_pipeline.py        시세 수집 · 일봉 캐시 · 유니버스 선정 · 지표(EMA · SMA · ATR · 변동성)
signal_generator.py     EMA12/26 + TSMOM20 추세 신호
portfolio_allocator.py  국면 판정 · 역변동성 비중 · 변동성 타깃 스케일
execution_engine.py     호가 단위 반올림 · 최소 주문금액 · 슬리피지 보호 IOC 주문 · 모의 체결
risk_manager.py         ATR 하드/트레일링 손절 · 재진입 쿨다운 · 24h 서킷브레이커
trading_bot.py          리밸런싱 · 리스크 사이클 실행 (체결 즉시 장부 저장 + 텔레그램 알림)
main.py                 스케줄러 루프 · 로그 · 중복 실행 방지 (진입점)
upbit_client.py         업비트 REST 클라이언트 (레이트 리밋 · 지수 백오프 · 멱등 주문 · JWT)
notifier.py             텔레그램 알림
state_store.py          장부(state_<paper|live>.json) 원자적 저장
tests/                  pytest 단위 · 통합 테스트 (네트워크 불필요)
runtime/                상태 · 잠금 파일 (git 제외)
logs/trade.log          실행 로그
```

기존 Streamlit 대시보드(`app.py`, `tabs/`, `utils/`)는 수동 주문 · 조회용으로 그대로 남아 있습니다.
자동매매는 이 엔진(`main.py`)이 담당합니다.

---

## 설치

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # 값 입력
```

Python 3.10 이상이 필요합니다.

## 설정 (.env)

| 변수 | 설명 |
|---|---|
| `UPBIT_ACCESS_KEY`, `UPBIT_SECRET_KEY` | 업비트 API 키 (실거래 필수). 권한: 자산조회 · 주문조회 · 주문하기, 허용 IP 에 서버 IP 등록 |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | 텔레그램 알림. 비워두면 알림 없이 동작 |
| `PAPER_TRADING` | `true`(기본): 모의투자, `false`: 실거래 |
| `PAPER_INITIAL_KRW` | 모의투자 시작 자금 (기본 1,000만 원) |
| `MAX_CAPITAL_KRW` | 실거래 운용 한도. `0` 이면 원화 잔고 전체 |
| `RISK_CHECK_INTERVAL_MIN` | 손절 · 서킷브레이커 점검 주기 (기본 5분) |

전략 파라미터(유니버스 크기, EMA 기간, 목표 변동성, 손절 배수 등)는 `config.py` 의 `StrategyParams` 에서 바꿉니다.

## 실행

```bash
python main.py --once            # 리밸런싱 1회 즉시 실행 후 종료 — 먼저 모의투자로 확인하세요
python main.py                   # 상시 실행 (Ctrl+C 로 안전 종료)
python main.py --reset-breaker   # 서킷브레이커 수동 해제 (엔진을 멈춘 상태에서 실행)
```

1. `PAPER_TRADING=true` 로 며칠 돌려 텔레그램 알림과 `logs/trade.log` 를 확인합니다.
2. 실거래 전환: `.env` 에서 `PAPER_TRADING=false`, 처음에는 `MAX_CAPITAL_KRW` 로 소액만 운용하세요.
   모의투자와 실거래 장부는 `runtime/state_paper.json` / `runtime/state_live.json` 으로 분리됩니다.

### GCP VM 상시 실행 (systemd)

자동 설치: 저장소 폴더에서 `bash deploy/install.sh` — 가상환경 · 패키지 설치, `.env` 생성(처음 1회),
테스트, 모의투자 1회 점검, systemd 서비스 등록 · 시작까지 한 번에 합니다. 수동으로 하려면 아래 설정을 쓰세요.

`/etc/systemd/system/upbit-trend.service`:

```ini
[Unit]
Description=Upbit trend-following engine
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=/home/<사용자>/upbit_bitcoin_api_trade
ExecStart=/home/<사용자>/upbit_bitcoin_api_trade/.venv/bin/python main.py
Restart=always
RestartSec=30
User=<사용자>

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now upbit-trend
journalctl -u upbit-trend -f      # 로그 확인
```

기존에 돌던 봇 프로세스가 있다면 먼저 중지하세요. 같은 모드의 엔진은 잠금 파일로 중복 실행이 막힙니다.

---

## 주문 · 안전장치

- **슬리피지 보호:** 매수는 `매도1호가 × 1.005` 이하, 매도는 `매수1호가 × 0.995` 이상의 지정가 **IOC** 주문
  (보호 가격을 넘는 체결은 없고 미체결 잔량은 즉시 취소). 손절 · 서킷브레이커 청산은 ±3% 까지 허용합니다.
- **호가 단위 · 최소 주문금액:** 원화 마켓 호가 단위 표 + 마켓별 호가 정책에 맞춰 가격을 반올림하고,
  수량은 소수점 8자리로 절사하며, 5,000원 미만 주문은 내지 않습니다.
- **레이트 리밋 · 재시도:** 시세 초당 10회, 주문 초당 8회 제한. 타임아웃 · 429 · 5xx 는 지수 백오프로 재시도합니다.
- **중복 주문 방지:** 모든 주문에 `identifier` 를 붙이고, 응답을 못 받으면 조회로 접수 여부를 확인한 뒤에만 재주문합니다.
  응답을 끝내 못 받은 주문은 장부에 기록해 두었다가 다음 점검에서 확인해 반영합니다.
- **기존 보유 코인 보호:** 엔진은 **자신이 산 수량만** 관리 · 매도합니다. 계정에 원래 있던 코인은 건드리지 않습니다.
- **입출금 보정:** 원화 입출금이나 수동 매매로 생긴 자산 변화는 서킷브레이커 계산에서 제외합니다.
- **장부 보호:** 상태 파일은 원자적으로 저장되며, 손상되면 엔진이 시작을 거부합니다 (장부 유실 방지).

## 테스트

```bash
pip install -r requirements-dev.txt
python -m pytest
```

신호 · 비중 수식, 호가 단위, 재시도 · 멱등 주문, 손절 · 서킷브레이커, 모의/실거래 리밸런싱 전체 흐름을
가짜 업비트 클라이언트로 검증합니다 (네트워크 불필요).

## 백테스트

현재 배포된 전략 그대로(같은 신호·비중·손절·서킷브레이커 로직)를 과거 일봉으로 돌려
연도별·전체 기간 CAGR·MDD 를 뽑는 오프라인 분석 도구입니다. **업비트 접속이 되는 서버에서
실행**해야 합니다 (`main.py` 실거래와는 완전히 별개, 주문을 내지 않습니다).

```bash
python backtest.py --start 2018-01-01 --output-prefix backtest
```

- 현재 상장된 전체 KRW 마켓(스테이블 제외)의 일봉을 수집해 `backtest_cache/`에 캐시하고
  (재실행 시 재사용), 연도별 수익률·MDD 표를 터미널에 출력한 뒤
  `backtest_equity.csv`(일별 총자산) · `backtest_annual.csv`(연도별 표) · `backtest_summary.json`을 남깁니다.
- 체결은 당일 종가 + `--slippage-bps`(기본 0.1%) 가정으로 근사합니다 (실거래 호가창 체결과 다름).
- **생존 편향**: 현재 상장 종목만 대상이라, 과거 상장폐지 코인(대개 폭락 후 상폐)은 빠집니다.
- 처음 전체 마켓 수집은 몇 분 정도 걸립니다. 전체 한계는 `backtest.py` 상단 docstring 참고.
