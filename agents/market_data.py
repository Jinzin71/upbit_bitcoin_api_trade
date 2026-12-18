"""
agents/market_data.py
에이전트들이 공유하는 업비트 시세 조회 모듈 (공개 API, 키 불필요).

캔들은 pyupbit, pyupbit 에 없는 기능(유의종목, 다중 시세, 체결 틱)은
기존 utils/upbit_api.py 와 같은 방식으로 REST 를 직접 호출한다.
한 번의 사이클 안에서는 같은 요청을 반복하지 않도록 캐시한다.
"""

import time
import requests
import pandas as pd
import pyupbit

from agents.base import agent_log

UPBIT = "https://api.upbit.com/v1"


class MarketData:
    """한 사이클 동안 쓰는 시세 캐시."""

    def __init__(self):
        """캐시를 비운 상태로 생성."""
        self._cache: dict = {}

    def _get(self, path: str, params: dict) -> list | dict | None:
        """REST GET + 간단한 재시도 (업비트 초당 요청 제한 대응)."""
        for attempt in range(3):
            try:
                resp = requests.get(f"{UPBIT}{path}", params=params, timeout=5)
                if resp.status_code == 429:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                resp.raise_for_status()
                return resp.json()
            except Exception as e:
                if attempt == 2:
                    agent_log(f"시세 API 실패 {path} {params}: {e}", "ERROR")
                time.sleep(0.3)
        return None

    def markets(self) -> dict:
        """
        KRW 마켓 목록과 유의/주의 정보.
        반환: {ticker: {"name": 한글명, "warning": bool, "cautions": [주의 사유]}}
        """
        if "markets" in self._cache:
            return self._cache["markets"]
        raw = self._get("/market/all", {"is_details": "true"}) or []
        out = {}
        for m in raw:
            ticker = m.get("market", "")
            if not ticker.startswith("KRW-"):
                continue
            event = m.get("market_event") or {}
            caution = event.get("caution") or {}
            cautions = [k for k, v in caution.items() if v]
            warning = bool(event.get("warning")) or m.get("market_warning") == "CAUTION"
            out[ticker] = {"name": m.get("korean_name", ""), "warning": warning, "cautions": cautions}
        self._cache["markets"] = out
        return out

    def tickers_snapshot(self, tickers: list[str]) -> pd.DataFrame:
        """
        여러 티커의 현재가·24시간 거래대금·등락률을 한 번에 조회.
        컬럼: ticker, price, change_24h_pct, trade_value_24h
        """
        rows = []
        for i in range(0, len(tickers), 100):
            chunk = tickers[i:i + 100]
            data = self._get("/ticker", {"markets": ",".join(chunk)}) or []
            for d in data:
                rows.append({
                    "ticker": d.get("market"),
                    "price": float(d.get("trade_price") or 0),
                    "change_24h_pct": float(d.get("signed_change_rate") or 0) * 100,
                    "trade_value_24h": float(d.get("acc_trade_price_24h") or 0),
                })
        return pd.DataFrame(rows)

    def ohlcv(self, ticker: str, interval: str = "minute60", count: int = 120) -> pd.DataFrame | None:
        """캔들 조회 (pyupbit). 진행 중인 마지막 봉은 제외."""
        key = ("ohlcv", ticker, interval, count)
        if key in self._cache:
            return self._cache[key]
        try:
            df = pyupbit.get_ohlcv(ticker, interval=interval, count=count + 1)
            time.sleep(0.1)
            df = df.iloc[:-1] if df is not None and len(df) > 1 else None
        except Exception as e:
            agent_log(f"캔들 조회 실패({ticker}): {e}", "ERROR")
            df = None
        self._cache[key] = df
        return df

    def orderbook(self, ticker: str) -> dict:
        """호가 조회. 반환: {asks: [[가격, 수량]...], bids: [...]} (가까운 호가부터)."""
        key = ("orderbook", ticker)
        if key not in self._cache:
            data = self._get("/orderbook", {"markets": ticker}) or []
            units = data[0].get("orderbook_units", []) if data else []
            self._cache[key] = {
                "asks": [[u["ask_price"], u["ask_size"]] for u in units],
                "bids": [[u["bid_price"], u["bid_size"]] for u in units],
            }
        return self._cache[key]

    def trades(self, ticker: str, count: int = 200) -> pd.DataFrame:
        """
        최근 체결 틱. 컬럼: price, volume, krw, side(BID=매수 체결, ASK=매도 체결)
        """
        key = ("trades", ticker)
        if key not in self._cache:
            data = self._get("/trades/ticks", {"market": ticker, "count": count}) or []
            rows = [{
                "price": float(t.get("trade_price") or 0),
                "volume": float(t.get("trade_volume") or 0),
                "side": t.get("ask_bid", ""),
            } for t in data]
            df = pd.DataFrame(rows)
            if not df.empty:
                df["krw"] = df["price"] * df["volume"]
            self._cache[key] = df
        return self._cache[key]
