"""
backtest.py — 현재 배포된 전략의 과거 성과 검증 (일봉 기준)

main.py/trading_bot.py(실시간 매매)와는 별개의 오프라인 분석 도구입니다.
같은 신호·비중·손절·서킷브레이커 로직(signal_generator, portfolio_allocator,
risk_manager, state_store)을 그대로 재사용하되, 실시간 호가창 체결 대신
**일봉 종가 기준 체결**로 근사합니다.

실행 (업비트 접속 가능한 서버에서):
    python backtest.py --start 2018-01-01 --output-prefix backtest

⚠️ 알려진 한계 (결과 해석 시 반드시 감안할 것)
  1. **생존 편향**: 현재 상장된 KRW 마켓만 대상으로 합니다. 과거에 상장폐지된
     코인(상당수가 폭락 후 상폐)은 포함되지 않아 실제보다 낙폭이 작게 나올 수 있습니다.
  2. **업비트 상장일 제약**: 업비트는 2017년 10월 개설이라 "최근 10년"을 그대로
     채울 수 없습니다. 코인마다 상장일부터만 데이터가 존재합니다.
  3. **체결 근사**: 실거래는 호가창 기준 슬리피지 보호 지정가(IOC)로 체결하지만,
     여기서는 당일 종가에 `--slippage-bps`만큼의 슬리피지를 더해 체결한 것으로
     가정합니다. 호가 스프레드·유동성 필터(유의종목, 스프레드 상한)는 과거 데이터가
     없어 적용하지 못합니다 — 거래대금 하한(`min_24h_value_krw`)만 적용됩니다.
  4. **손절/서킷브레이커 판정 주기**: 실거래는 5분마다 점검하지만 백테스트는
     일봉 단위입니다. ATR 손절은 그날의 저가가 손절가를 下회하면 손절가로 체결된
     것으로 간주하고, 서킷브레이커는 "24시간 최고 총자산 대비 하락률"을 일봉
     종가 기준으로 근사합니다 — 하루 안에서 급락 후 반등한 경우는 못 잡을 수 있습니다.
  5. 신호·비중 계산은 매일 장 마감(09:00 KST) 직후 수치를 그대로 쓰므로 실거래와
     동일하지만, 체결 가격이 실제 호가가 아닌 '근사 종가'라는 점이 가장 큰 차이입니다.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping

import numpy as np
import pandas as pd

from config import ExecutionParams, StrategyParams
from data_pipeline import atr as atr_series_of, candles_to_frame, log_returns
from execution_engine import Fill, floor_volume
from portfolio_allocator import allocate, detect_regime
from risk_manager import RiskManager, parse_ts
from signal_generator import trend_signal_series
from state_store import EngineState, apply_buy_fill, apply_sell_fill
from upbit_client import UpbitAPIError, UpbitClient

logger = logging.getLogger("backtest")

UTC = timezone.utc


# ═══════════════════════════════════════════════════════
# 과거 일봉 수집
# ═══════════════════════════════════════════════════════

def fetch_full_history(client: UpbitClient, market: str, start: date, end: date,
                       sleep: float = 0.0, now: datetime | None = None) -> pd.DataFrame:
    """
    market 의 [start, end] 구간 일봉 전체를 200개씩 페이지네이션으로 수집.
    pyupbit 의 페이지네이션 방식과 동일하게, 각 페이지의 가장 오래된 캔들
    시각을 다음 페이지의 `to` 로 사용해 뒤로 이동한다.
    now: 진행 중(미마감) 당일 봉 판정 기준 시각 — 생략하면 실제 현재 시각 (테스트에서 주입용).
    """
    now = now or datetime.now(UTC)
    raw: list[dict] = []
    to = (datetime.combine(end, datetime.min.time(), tzinfo=UTC) + timedelta(days=1))
    cursor: str | None = to.strftime("%Y-%m-%d %H:%M:%S")
    start_dt = datetime.combine(start, datetime.min.time(), tzinfo=UTC)
    seen: set[str] = set()
    while True:
        try:
            page = client.get_day_candles(market, count=200, to=cursor)
        except UpbitAPIError as exc:
            logger.warning("일봉 조회 실패 %s (to=%s): %s", market, cursor, exc)
            break
        if not page:
            break
        new = [c for c in page if c["candle_date_time_utc"] not in seen]
        if not new:
            break
        seen.update(c["candle_date_time_utc"] for c in new)
        raw.extend(new)
        oldest = min(page, key=lambda c: c["candle_date_time_utc"])
        oldest_dt = datetime.fromisoformat(oldest["candle_date_time_utc"]).replace(tzinfo=UTC)
        if oldest_dt <= start_dt or len(page) < 200:
            break
        cursor = oldest["candle_date_time_utc"]
        if sleep:
            time.sleep(sleep)
    frame = candles_to_frame(raw, now)
    return frame[(frame.index >= pd.Timestamp(start)) & (frame.index <= pd.Timestamp(end))]


def fetch_universe_history(client: UpbitClient, params: StrategyParams, start: date, end: date,
                           sleep: float = 0.05) -> dict[str, pd.DataFrame]:
    """
    스테이블코인을 제외한 전체 KRW 마켓의 과거 일봉을 수집.
    (현재 상장된 마켓만 대상 — 생존 편향, 모듈 docstring 참고)
    """
    markets = [
        str(m["market"]) for m in client.get_markets()
        if str(m["market"]).startswith("KRW-") and str(m["market"]).split("-", 1)[1] not in params.excluded_currencies
    ]
    history: dict[str, pd.DataFrame] = {}
    for i, market in enumerate(markets, 1):
        frame = fetch_full_history(client, market, start, end, sleep=sleep)
        if not frame.empty:
            history[market] = frame
        logger.info("[%d/%d] %s: %d일 수집", i, len(markets), market, len(frame))
    return history


# ═══════════════════════════════════════════════════════
# 벡터화된 신호 (일별 반복 호출 없이 전체 구간을 한 번에 계산)
# ═══════════════════════════════════════════════════════

def precompute_signals(candles: Mapping[str, pd.DataFrame], params: StrategyParams) -> dict[str, pd.Series]:
    """시장별 추세 신호 시계열. signal_generator.generate_signal 과 동일한 규칙이되
    매일 반복 호출하지 않도록 한 번에 벡터 계산 (min_history_days 미만 구간은 0)."""
    signals: dict[str, pd.Series] = {}
    need = max(params.min_history_days, params.tsmom_lookback + 1, params.ema_slow)
    for market, frame in candles.items():
        close = frame["close"].dropna()
        series = trend_signal_series(close, params.ema_fast, params.ema_slow, params.tsmom_lookback)
        series.iloc[: min(need, len(series))] = 0
        signals[market] = series.reindex(frame.index).fillna(0).astype(int)
    return signals


def precompute_atr(candles: Mapping[str, pd.DataFrame], period: int) -> dict[str, pd.Series]:
    """시장별 ATR 시계열 (손절가 계산용)."""
    return {m: atr_series_of(df, period) for m, df in candles.items()}


def precompute_returns(candles: Mapping[str, pd.DataFrame]) -> pd.DataFrame:
    """시장별 일간 로그수익률을 날짜 기준으로 합친 DataFrame (포트폴리오 변동성 계산용)."""
    series = {m: log_returns(df["close"]) for m, df in candles.items()}
    return pd.DataFrame(series).sort_index()


# ═══════════════════════════════════════════════════════
# 백테스트 실행기
# ═══════════════════════════════════════════════════════

@dataclass(frozen=True)
class BacktestConfig:
    initial_krw: float = 10_000_000.0
    slippage_bps: float = 10.0   # 종가 대비 추가 슬리피지 가정 (0.10%, 편도)


class BacktestRunner:
    """trading_bot.TradingBot 의 일일 리밸런싱·리스크 로직을 과거 일봉으로 재현."""

    def __init__(self, params: StrategyParams, exec_params: ExecutionParams, bt_config: BacktestConfig) -> None:
        self.params = params
        self.exec_params = exec_params
        self.bt = bt_config
        self.risk = RiskManager(params)
        self.state = EngineState(mode="backtest", cash_krw=bt_config.initial_krw)
        self.equity_curve: list[tuple[pd.Timestamp, float]] = []
        self.trade_log: list[dict] = []

    def run(self, candles: Mapping[str, pd.DataFrame], regime_market: str) -> pd.Series:
        signals = precompute_signals(candles, self.params)
        atrs = precompute_atr(candles, self.params.atr_period)
        returns = precompute_returns(candles)
        trading_days = sorted(set().union(*(df.index for df in candles.values())))
        if regime_market not in candles:
            raise ValueError(f"{regime_market} 데이터가 없습니다 (국면 판정 불가).")

        for day in trading_days:
            self._step(day, candles, signals, atrs, returns, regime_market)
        return pd.Series({d: e for d, e in self.equity_curve}, name="equity").sort_index()

    # ─── 하루 처리 ───

    def _step(self, day: pd.Timestamp, candles: Mapping[str, pd.DataFrame], signals: Mapping[str, pd.Series],
              atrs: Mapping[str, pd.Series], returns: pd.DataFrame, regime_market: str) -> None:
        st = self.state
        now = day.to_pydatetime().replace(tzinfo=UTC)
        prices = {m: float(df.loc[day, "close"]) for m, df in candles.items() if day in df.index}
        for m, pos in st.positions.items():
            if m in prices:
                pos.last_price = prices[m]

        # 1) 서킷브레이커 (run_risk_cycle 과 동일한 순서: 해제 확인 → 중지 중이면 자산 기록 없이 청산만 → 기록 → 판정)
        self.risk.release_expired_pause(st, now)
        if self.risk.is_paused(st, now):
            if st.positions:
                self._liquidate_all(day, prices, "서킷브레이커 청산(재시도)", urgent=True)
            self.equity_curve.append((day, st.equity(prices)))
            return
        equity_before = st.equity(prices)
        self.risk.record_equity(st, now, equity_before)
        check = self.risk.check_breaker(st, now, equity_before)
        if check.triggered:
            self.risk.trip_breaker(st, now)
            # 일봉 단위 백테스트는 하루 간격이 정확히 24시간이라, trip_breaker 가 설정하는
            # '24시간 후 해제' 시각이 바로 다음 날의 now 와 정확히 일치해 경계값 비교(now < until)가
            # 실패하면서 다음 날 바로 재개되어버린다 (중지 효과가 0일이 됨). 다음 거래일 하루는
            # 확실히 쉬도록 1시간 여유를 더해 보정한다 (실거래는 5분 단위라 이 문제가 없다).
            st.paused_until = (parse_ts(st.paused_until) + timedelta(hours=1)).isoformat(timespec="seconds")
            self._liquidate_all(day, prices, "서킷브레이커 청산", urgent=True)
            self.equity_curve.append((day, st.equity(prices)))
            return

        # 2) ATR 손절 (당일 저가가 손절가를 하회하면 손절가에 체결된 것으로 간주)
        # 쿨다운은 날짜 차이만 쓰므로 UTC 캔들 날짜를 그대로 '오늘'로 써도 일수 계산은 정확하다
        # (실거래의 KST 날짜와 라벨이 하루 어긋날 뿐, stop_cooldown_days 경과 여부는 동일).
        today = day.date()
        for market, pos in list(st.positions.items()):
            if market not in candles or day not in candles[market].index:
                continue
            low = float(candles[market].loc[day, "low"])
            if pos.stop_price > 0 and low < pos.stop_price:
                self._sell(day, market, pos.qty, pos.stop_price, "ATR 손절", urgent=True)
                self.risk.register_stop(st, market, today)

        # 3) 유니버스 · 신호 · 국면
        self.risk.prune_cooldowns(st, today)
        eligible = {m for m, df in candles.items() if day in df.index
                   and float(df.loc[day, "value"]) >= self.params.min_24h_value_krw}
        ranked = sorted(eligible, key=lambda m: float(candles[m].loc[day, "value"]), reverse=True)
        universe = set(ranked[: self.params.universe_size]) | (set(st.positions) & eligible)

        day_signals: dict[str, int] = {}
        for market in dict.fromkeys(list(universe) + list(st.positions)):
            if market not in candles or day not in candles[market].index:
                continue
            raw_signal = int(signals[market].get(day, 0))
            if market not in universe:
                day_signals[market] = 0
            elif raw_signal == 1 and self.risk.in_cooldown(st, market, today):
                day_signals[market] = 0
            else:
                day_signals[market] = raw_signal

        if regime_market not in candles or day not in candles[regime_market].index:
            self.equity_curve.append((day, st.equity(prices)))
            return
        regime = detect_regime(candles[regime_market]["close"].loc[:day], self.params)

        # 4) 목표 비중
        alloc = allocate(day_signals, returns.loc[:day], regime.target_vol, self.params)
        equity = st.equity(prices)
        targets = {m: alloc.weights.get(m, 0.0) * equity for m in day_signals}
        threshold = max(self.exec_params.min_order_krw, self.params.min_weight_delta * equity)

        # 5) 매도 (청산 · 비중 축소)
        for market, pos in list(st.positions.items()):
            if market not in day_signals or market not in prices:
                continue
            current, target = pos.qty * prices[market], targets.get(market, 0.0)
            if day_signals[market] == 0 or target < self.exec_params.min_order_krw:
                self._sell(day, market, pos.qty, prices[market], "청산")
            elif current - target >= threshold:
                self._sell(day, market, (current - target) / prices[market], prices[market], "비중 축소")

        # 6) 매수 (신규 · 비중 확대, 현금 부족 시 비례 축소)
        wanted: list[tuple[str, float]] = []
        for market, target in sorted(targets.items(), key=lambda kv: -kv[1]):
            if target <= 0 or market not in prices:
                continue
            pos = st.positions.get(market)
            need = target - (pos.qty * prices[market] if pos else 0.0)
            if need >= (self.exec_params.min_order_krw if pos is None else threshold):
                wanted.append((market, need))
        budget = max(0.0, st.cash_krw / (1 + self.exec_params.fee_rate) * 0.999)
        total_need = sum(n for _, n in wanted)
        factor = min(1.0, budget / total_need) if total_need > 0 else 0.0
        for market, need in wanted:
            amount = need * factor
            atr_now = float(atrs[market].get(day, float("nan")))
            if amount < self.exec_params.min_order_krw or not np.isfinite(atr_now) or atr_now <= 0:
                continue
            self._buy(day, market, amount, prices[market], atr_now, "추세 진입")

        # 7) 손절가 갱신
        for market, pos in st.positions.items():
            if market not in candles or day not in candles[market].index:
                continue
            close = float(candles[market].loc[day, "close"])
            pos.highest_close = max(pos.highest_close, close)
            self.risk.refresh_stop(pos, float(atrs[market].get(day, float("nan"))))

        self.equity_curve.append((day, st.equity(prices)))

    # ─── 체결 (종가 + 슬리피지 가정) ───

    def _buy(self, day: pd.Timestamp, market: str, krw_amount: float, price: float, atr_value: float,
             reason: str) -> None:
        fill_price = price * (1 + self.bt.slippage_bps / 10_000)
        volume = float(floor_volume(krw_amount / (fill_price * (1 + self.exec_params.fee_rate))))
        if volume <= 0 or volume * fill_price < self.exec_params.min_order_krw:
            return
        fill = self._make_fill(market, "bid", volume, fill_price, reason, day)
        pos = apply_buy_fill(self.state, fill, atr_value, day.isoformat())
        self.risk.refresh_stop(pos)
        self.trade_log.append({"date": day.isoformat(), "market": market, "side": "매수",
                               "volume": volume, "price": fill_price, "reason": reason})

    def _sell(self, day: pd.Timestamp, market: str, volume: float, price: float, reason: str,
              urgent: bool = False) -> None:
        volume = float(floor_volume(volume))
        if volume <= 0:
            return
        # 긴급 청산(손절·서킷브레이커)은 실거래의 urgent_slippage_pct 에 맞춰 더 나쁜 체결가를 가정한다.
        bps = self.exec_params.urgent_slippage_pct * 10_000 if urgent else self.bt.slippage_bps
        fill_price = price * (1 - bps / 10_000)
        fill = self._make_fill(market, "ask", volume, fill_price, reason, day)
        apply_sell_fill(self.state, fill, self.exec_params.min_order_krw)
        self.trade_log.append({"date": day.isoformat(), "market": market, "side": "매도",
                               "volume": volume, "price": fill_price, "reason": reason})

    def _make_fill(self, market: str, side: str, volume: float, price: float, reason: str,
                   day: pd.Timestamp) -> Fill:
        funds = volume * price
        return Fill(market=market, side=side, volume=volume, avg_price=price, funds=funds,
                   fee=funds * self.exec_params.fee_rate, paper=True, order_uuid="bt",
                   identifier="", reason=reason, timestamp=day.isoformat())

    def _liquidate_all(self, day: pd.Timestamp, prices: Mapping[str, float], reason: str, urgent: bool) -> None:
        for market, pos in list(self.state.positions.items()):
            if market in prices:
                self._sell(day, market, pos.qty, prices[market], reason, urgent=urgent)


# ═══════════════════════════════════════════════════════
# 성과 지표
# ═══════════════════════════════════════════════════════

def cagr(start_value: float, end_value: float, years: float) -> float:
    """연복리수익률. CAGR = (종료자산 / 시작자산)^(1/연수) − 1."""
    if start_value <= 0 or years <= 0 or end_value <= 0:
        return float("nan")
    return (end_value / start_value) ** (1.0 / years) - 1.0


def drawdown_series(equity: pd.Series) -> pd.Series:
    """전체 구간 누적 최고점 기준 드로다운 시계열 (음수, 예: -0.35 = −35%)."""
    peak = equity.cummax()
    return (equity - peak) / peak


def annual_report(equity: pd.Series) -> pd.DataFrame:
    """
    연도별 수익률 · MDD. MDD 는 해당 연도 시작 시점이 아니라 **전체 구간의 누적 고점**
    기준 드로다운 중 그 해에 속하는 최솟값 — 전년도 고점에서 시작해 해당 연도에
    바닥을 찍은 하락장도 올바르게 그 해의 MDD로 잡힌다 (pyfolio 등 표준 관례).
    """
    dd = drawdown_series(equity)
    rows = []
    for year, group in equity.groupby(equity.index.year):
        # 연간수익률은 "그 해 첫 거래일 시작가" 기준이 아니라 전년도 마지막 종가 대비로 계산한다
        # (연초 첫날 하루치 수익률이 누락되지 않도록). 첫 해는 데이터의 첫 값을 시작점으로 쓴다.
        prior = equity.loc[equity.index < group.index[0]]
        start_val = prior.iloc[-1] if not prior.empty else group.iloc[0]
        end_val = group.iloc[-1]
        rows.append({
            "연도": int(year),
            "시작일": group.index[0].date().isoformat(),
            "종료일": group.index[-1].date().isoformat(),
            "거래일수": len(group),
            "시작자산": round(start_val, 0),
            "종료자산": round(end_val, 0),
            "연간수익률": end_val / start_val - 1.0,
            "연중MDD": float(dd.loc[group.index].min()),
        })
    return pd.DataFrame(rows)


def overall_report(equity: pd.Series) -> dict:
    """전체 기간 CAGR · MDD · 변동성 · 샤프(무위험 0% 가정) 요약."""
    days = (equity.index[-1] - equity.index[0]).days
    years = days / 365.25
    rets = equity.pct_change().dropna()
    ann_vol = float(rets.std(ddof=1) * np.sqrt(365)) if len(rets) > 1 else float("nan")
    overall_cagr = cagr(equity.iloc[0], equity.iloc[-1], years)
    return {
        "시작일": equity.index[0].date().isoformat(),
        "종료일": equity.index[-1].date().isoformat(),
        "기간(년)": round(years, 2),
        "시작자산": round(float(equity.iloc[0]), 0),
        "종료자산": round(float(equity.iloc[-1]), 0),
        "총수익률": float(equity.iloc[-1] / equity.iloc[0] - 1.0),
        "CAGR": overall_cagr,
        "MDD": float(drawdown_series(equity).min()),
        "연변동성": ann_vol,
        "샤프(rf=0)": float(overall_cagr / ann_vol) if ann_vol and np.isfinite(ann_vol) and ann_vol > 0 else float("nan"),
    }


def format_pct(x: float) -> str:
    return f"{x:+.2%}" if np.isfinite(x) else "N/A"


def print_report(annual: pd.DataFrame, overall: dict) -> None:
    print("\n=== 연도별 성과 ===")
    header = f"{'연도':>6} {'거래일':>6} {'연간수익률':>12} {'연중MDD':>12} {'종료자산':>16}"
    print(header)
    print("-" * len(header))
    for _, row in annual.iterrows():
        print(f"{row['연도']:>6} {row['거래일수']:>6} {format_pct(row['연간수익률']):>12} "
              f"{format_pct(row['연중MDD']):>12} {row['종료자산']:>16,.0f}")
    print("\n=== 전체 기간 ===")
    for key in ["시작일", "종료일", "기간(년)", "시작자산", "종료자산", "총수익률", "CAGR", "MDD", "연변동성", "샤프(rf=0)"]:
        value = overall[key]
        if isinstance(value, float) and key in {"총수익률", "CAGR", "MDD", "연변동성"}:
            print(f"{key:>10}: {format_pct(value)}")
        elif isinstance(value, float):
            print(f"{key:>10}: {value:,.2f}")
        else:
            print(f"{key:>10}: {value}")


# ═══════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="현재 전략의 과거 성과 백테스트 (일봉 기준)")
    parser.add_argument("--start", default="2017-01-01", help="시작일 YYYY-MM-DD (기본: 2017-01-01)")
    parser.add_argument("--end", default=date.today().isoformat(), help="종료일 YYYY-MM-DD (기본: 오늘)")
    parser.add_argument("--initial-krw", type=float, default=10_000_000.0, help="시작 자금(원)")
    parser.add_argument("--slippage-bps", type=float, default=10.0, help="편도 슬리피지 가정 (bp, 기본 10bp=0.1%%)")
    parser.add_argument("--output-prefix", default="backtest", help="결과 파일 접두사")
    parser.add_argument("--cache-dir", default="backtest_cache", help="일봉 캐시 디렉터리 (재실행 시 재사용)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    params, exec_params = StrategyParams(), ExecutionParams()
    client = UpbitClient(params=exec_params)

    cache_dir = Path(args.cache_dir)
    cache_dir.mkdir(exist_ok=True)
    candles: dict[str, pd.DataFrame] = {}
    markets = [str(m["market"]) for m in client.get_markets()
              if str(m["market"]).startswith("KRW-")
              and str(m["market"]).split("-", 1)[1] not in params.excluded_currencies]
    logger.info("대상 마켓 %d개 — 일봉 수집 시작 (캐시: %s)", len(markets), cache_dir)
    for i, market in enumerate(markets, 1):
        cache_file = cache_dir / f"{market}.csv"
        if cache_file.exists():
            frame = pd.read_csv(cache_file, index_col=0, parse_dates=True)
        else:
            frame = fetch_full_history(client, market, start, end)
            frame.to_csv(cache_file)
        frame = frame[(frame.index >= pd.Timestamp(start)) & (frame.index <= pd.Timestamp(end))]
        if not frame.empty:
            candles[market] = frame
        logger.info("[%d/%d] %s: %d일", i, len(markets), market, len(frame))

    if params.regime_market not in candles:
        logger.error("%s 데이터를 수집하지 못해 백테스트를 진행할 수 없습니다.", params.regime_market)
        return 1

    bt_config = BacktestConfig(initial_krw=args.initial_krw, slippage_bps=args.slippage_bps)
    runner = BacktestRunner(params, exec_params, bt_config)
    equity = runner.run(candles, params.regime_market)

    annual = annual_report(equity)
    overall = overall_report(equity)
    print_report(annual, overall)

    equity.to_csv(f"{args.output_prefix}_equity.csv", header=["equity_krw"])
    annual.to_csv(f"{args.output_prefix}_annual.csv", index=False)
    with open(f"{args.output_prefix}_summary.json", "w", encoding="utf-8") as fh:
        json.dump({"annual": annual.to_dict(orient="records"), "overall": overall,
                   "params": {"universe_size": params.universe_size, "ema_fast": params.ema_fast,
                             "ema_slow": params.ema_slow, "tsmom_lookback": params.tsmom_lookback,
                             "target_vol_bullish": params.target_vol_bullish,
                             "target_vol_cautious": params.target_vol_cautious,
                             "atr_stop_mult": params.atr_stop_mult,
                             "trailing_atr_mult": params.trailing_atr_mult,
                             "circuit_breaker_drop": params.circuit_breaker_drop},
                   "slippage_bps": args.slippage_bps, "start": args.start, "end": args.end},
                  fh, ensure_ascii=False, indent=2, default=str)
    print(f"\n저장됨: {args.output_prefix}_equity.csv / _annual.csv / _summary.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
