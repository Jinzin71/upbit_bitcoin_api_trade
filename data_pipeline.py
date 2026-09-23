"""
data_pipeline.py — 시세 데이터 수집 · 캐싱 · 기술적 지표 계산

수학적 정의 (P: 일봉 종가, H/L: 고가/저가)
  · EMA_n(t)  = α·P_t + (1 − α)·EMA_n(t−1),   α = 2 / (n + 1)
  · SMA_n(t)  = (1/n) · Σ_{i=0}^{n−1} P_{t−i}
  · TR_t      = max(H_t − L_t, |H_t − P_{t−1}|, |L_t − P_{t−1}|)
  · ATR_n(t)  = ATR_n(t−1) + (TR_t − ATR_n(t−1)) / n              (Wilder 평활)
  · r_t       = ln(P_t / P_{t−1})                                  (일간 로그수익률)
  · σ_annual  = std(r_{t−w+1}, …, r_t) × √365                      (연율화 변동성)

모든 지표는 '마감된 일봉'만 사용한다. 업비트 일봉은 매일 00:00 UTC(09:00 KST)에 마감된다.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterable, Mapping

import numpy as np
import pandas as pd

from config import StrategyParams
from upbit_client import UpbitAPIError, UpbitClient

logger = logging.getLogger("engine.data")


# ═══════════════════════════════════════════════════════
# 기술적 지표 (순수 함수)
# ═══════════════════════════════════════════════════════

def ema(series: pd.Series, span: int) -> pd.Series:
    """지수이동평균. EMA_t = α·P_t + (1−α)·EMA_{t−1}, α = 2/(span+1)."""
    return series.ewm(span=span, adjust=False).mean()


def sma(series: pd.Series, window: int) -> pd.Series:
    """단순이동평균. 데이터가 window 개 미만인 구간은 NaN."""
    return series.rolling(window, min_periods=window).mean()


def true_range(candles: pd.DataFrame) -> pd.Series:
    """TR_t = max(H−L, |H−C_{t−1}|, |L−C_{t−1}|). 첫 봉은 H−L."""
    prev_close = candles["close"].shift(1)
    ranges = pd.concat([
        candles["high"] - candles["low"],
        (candles["high"] - prev_close).abs(),
        (candles["low"] - prev_close).abs(),
    ], axis=1)
    return ranges.max(axis=1)


def atr(candles: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder ATR: ATR_t = ATR_{t−1} + (TR_t − ATR_{t−1}) / n (지수평활 α = 1/n)."""
    return true_range(candles).ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def log_returns(close: pd.Series) -> pd.Series:
    """일간 로그수익률 r_t = ln(P_t / P_{t−1})."""
    return np.log(close / close.shift(1))


def annualized_volatility(close: pd.Series, window: int, periods_per_year: int = 365) -> float:
    """최근 window 일 로그수익률 표준편차 × √periods_per_year. 표본이 window/2 미만이면 NaN."""
    rets = log_returns(close).dropna().tail(window)
    if len(rets) < max(2, window // 2):
        return float("nan")
    return float(rets.std(ddof=1) * math.sqrt(periods_per_year))


def build_returns(candles: Mapping[str, pd.DataFrame], markets: Iterable[str]) -> pd.DataFrame:
    """종목별 일간 로그수익률을 날짜 기준으로 정렬한 DataFrame (열 = 마켓)."""
    series = {m: log_returns(candles[m]["close"]) for m in markets if m in candles}
    if not series:
        return pd.DataFrame()
    return pd.DataFrame(series).sort_index()


def candles_to_frame(raw: list[dict], now_utc: datetime) -> pd.DataFrame:
    """
    업비트 일봉 응답 → DataFrame (index: UTC 일자, 오름차순).
    진행 중인 당일 봉(candle_date_time_utc ≥ 오늘 00:00 UTC)은 제외한다.
    """
    columns = ["open", "high", "low", "close", "volume", "value"]
    if not raw:
        return pd.DataFrame(columns=columns, dtype=float)
    frame = pd.DataFrame(
        {
            "open": [float(c["opening_price"]) for c in raw],
            "high": [float(c["high_price"]) for c in raw],
            "low": [float(c["low_price"]) for c in raw],
            "close": [float(c["trade_price"]) for c in raw],
            "volume": [float(c.get("candle_acc_trade_volume") or 0) for c in raw],
            "value": [float(c.get("candle_acc_trade_price") or 0) for c in raw],
        },
        index=pd.to_datetime([c["candle_date_time_utc"] for c in raw]),
    )
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    today_start = pd.Timestamp(now_utc.astimezone(timezone.utc).date())
    frame = frame[frame.index < today_start]
    return frame[(frame[["open", "high", "low", "close"]] > 0).all(axis=1)]


def has_market_warning(info: Mapping[str, Any]) -> bool:
    """유의종목(market_warning=CAUTION) 또는 market_event 의 경보·주의 플래그가 켜져 있는지."""
    if str(info.get("market_warning") or "NONE").upper() != "NONE":
        return True
    event = info.get("market_event")
    if isinstance(event, Mapping):
        if event.get("warning"):
            return True
        caution = event.get("caution")
        if isinstance(caution, Mapping) and any(bool(v) for v in caution.values()):
            return True
    return False


# ═══════════════════════════════════════════════════════
# 호가창
# ═══════════════════════════════════════════════════════

@dataclass(frozen=True)
class Orderbook:
    """호가창 스냅샷. asks: 매도호가(가격 오름차순), bids: 매수호가(가격 내림차순). (가격, 수량)."""

    market: str
    asks: tuple[tuple[float, float], ...]
    bids: tuple[tuple[float, float], ...]

    @property
    def best_ask(self) -> float:
        """최우선 매도호가."""
        return self.asks[0][0] if self.asks else float("nan")

    @property
    def best_bid(self) -> float:
        """최우선 매수호가."""
        return self.bids[0][0] if self.bids else float("nan")

    @property
    def spread_pct(self) -> float:
        """스프레드 = (매도1호가 − 매수1호가) / 중간가."""
        if not self.asks or not self.bids:
            return float("nan")
        mid = (self.best_ask + self.best_bid) / 2
        return (self.best_ask - self.best_bid) / mid if mid > 0 else float("nan")


def parse_orderbook(raw: Mapping[str, Any]) -> Orderbook:
    """업비트 호가 응답 → Orderbook."""
    units = raw.get("orderbook_units") or []
    asks = sorted(((float(u["ask_price"]), float(u["ask_size"])) for u in units
                   if float(u.get("ask_price") or 0) > 0 and float(u.get("ask_size") or 0) > 0),
                  key=lambda level: level[0])
    bids = sorted(((float(u["bid_price"]), float(u["bid_size"])) for u in units
                   if float(u.get("bid_price") or 0) > 0 and float(u.get("bid_size") or 0) > 0),
                  key=lambda level: -level[0])
    return Orderbook(str(raw.get("market", "")), tuple(asks), tuple(bids))


# ═══════════════════════════════════════════════════════
# 데이터 파이프라인
# ═══════════════════════════════════════════════════════

@dataclass(frozen=True)
class UniverseMember:
    """유니버스 편입 종목."""

    market: str
    name: str
    price: float
    value_24h: float
    spread_pct: float | None
    held: bool


class DataPipeline:
    """업비트 시세 수집 + 일봉 캐싱 + 유니버스 선정."""

    def __init__(self, client: UpbitClient, params: StrategyParams,
                 clock: Callable[[], datetime] | None = None) -> None:
        self.client = client
        self.params = params
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._candle_cache: dict[str, tuple[date, pd.DataFrame]] = {}
        self.market_names: dict[str, str] = {}

    def display_name(self, market: str) -> str:
        """알림용 종목명 (한글명이 없으면 마켓 코드)."""
        return self.market_names.get(market, market)

    def refresh_market_names(self) -> None:
        """KRW 마켓 한글 종목명 로드 (알림 표시용)."""
        for info in self.client.get_markets():
            market = str(info.get("market", ""))
            if market.startswith("KRW-"):
                self.market_names[market] = str(info.get("korean_name") or market)

    def select_universe(self, held_markets: Iterable[str] = ()) -> list[UniverseMember]:
        """
        유니버스 선정.
          1) KRW 마켓 중 스테이블코인 · 유의/주의 종목 제외
          2) 24h 거래대금(acc_trade_price_24h) ≥ 하한
          3) 거래대금 내림차순 상위 N개 (스프레드 상한 초과 종목은 건너뜀 → 슬리피지 위험 회피)
          4) 보유 종목은 순위 밖이어도 1)·2) 를 통과하면 유지 (순위 경계에서 잦은 교체 방지)
        API 오류는 예외로 올린다 — 조회 실패를 '유니버스 제외'로 오인해 전량 매도하지 않기 위함.
        """
        p = self.params
        held = set(held_markets)
        eligible: set[str] = set()
        for info in self.client.get_markets():
            market = str(info.get("market", ""))
            if not market.startswith("KRW-"):
                continue
            self.market_names[market] = str(info.get("korean_name") or market)
            if market.split("-", 1)[1] in p.excluded_currencies:
                continue
            if p.exclude_caution_markets and has_market_warning(info):
                continue
            eligible.add(market)
        if not eligible:
            raise RuntimeError("거래 가능한 KRW 마켓이 없습니다.")

        stats: dict[str, tuple[float, float]] = {}   # market → (현재가, 24h 거래대금)
        for t in self.client.get_tickers(sorted(eligible)):
            price = float(t.get("trade_price") or 0)
            if price > 0:
                stats[str(t["market"])] = (price, float(t.get("acc_trade_price_24h") or 0))

        if p.fixed_universe:
            candidates = [m for m in p.fixed_universe if m in stats]
            limit = len(candidates)
        else:
            ranked = sorted((m for m, (_, value) in stats.items() if value >= p.min_24h_value_krw),
                            key=lambda m: stats[m][1], reverse=True)
            if not ranked:
                # BTC 조차 하한 미달이면 시세 응답 이상일 가능성이 높다 → 전량 청산 대신 리밸런싱 연기
                raise RuntimeError("24h 거래대금 하한을 넘는 종목이 없습니다 (시세 데이터 확인 필요).")
            candidates = ranked[: p.universe_size * 2]
            limit = p.universe_size

        spreads = self._spreads(candidates)
        selected: list[UniverseMember] = []
        for market in candidates:
            if len(selected) >= limit:
                break
            spread = spreads.get(market)
            if spread is None or not math.isfinite(spread) or spread > p.max_spread_pct:
                logger.info("유니버스 제외(스프레드 %s): %s", f"{spread:.3%}" if spread else "N/A", market)
                continue
            price, value = stats[market]
            selected.append(UniverseMember(market, self.display_name(market), price, value,
                                           spread, market in held))

        chosen = {m.market for m in selected}
        for market in sorted(held - chosen):
            if market not in stats:
                continue  # 유의종목 지정 · 상장폐지 · 스테이블 → 유니버스 제외(청산 대상)
            price, value = stats[market]
            keep = market in p.fixed_universe if p.fixed_universe else value >= p.min_24h_value_krw
            if keep:
                selected.append(UniverseMember(market, self.display_name(market), price, value,
                                               spreads.get(market), True))
        return selected

    def _spreads(self, markets: list[str]) -> dict[str, float]:
        """마켓별 호가 스프레드."""
        if not markets:
            return {}
        books = [parse_orderbook(raw) for raw in self.client.get_orderbooks(markets)]
        return {book.market: book.spread_pct for book in books}

    def get_daily_candles(self, market: str) -> pd.DataFrame:
        """마감된 일봉 (index: UTC 일자). 같은 UTC 날짜 안에서는 캐시를 재사용한다."""
        now = self._clock()
        today = now.astimezone(timezone.utc).date()
        cached = self._candle_cache.get(market)
        if cached is not None and cached[0] == today:
            return cached[1]
        frame = candles_to_frame(self.client.get_day_candles(market, self.params.candle_count), now)
        self._candle_cache[market] = (today, frame)
        return frame

    def get_daily_candles_bulk(self, markets: Iterable[str]) -> dict[str, pd.DataFrame]:
        """여러 종목 일봉. 조회 실패 · 빈 데이터 종목은 결과에서 빠진다."""
        result: dict[str, pd.DataFrame] = {}
        for market in dict.fromkeys(markets):
            try:
                frame = self.get_daily_candles(market)
            except UpbitAPIError as exc:
                logger.warning("일봉 조회 실패 %s: %s", market, exc)
                continue
            if not frame.empty:
                result[market] = frame
        return result

    def get_current_prices(self, markets: Iterable[str]) -> dict[str, float]:
        """현재가(최근 체결가). 상장폐지 등으로 없는 코드가 섞여 있으면 개별 조회로 나머지를 살린다."""
        unique = list(dict.fromkeys(markets))
        if not unique:
            return {}
        try:
            tickers = self.client.get_tickers(unique)
        except UpbitAPIError as exc:
            if not exc.not_found:
                raise
            tickers = []
            for market in unique:
                try:
                    tickers.extend(self.client.get_tickers([market]))
                except UpbitAPIError as inner:
                    if not inner.not_found:
                        raise
                    logger.warning("현재가 조회 불가(마켓 없음): %s", market)
        return {str(t["market"]): float(t["trade_price"])
                for t in tickers if float(t.get("trade_price") or 0) > 0}
