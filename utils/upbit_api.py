"""
utils/upbit_api.py
pyupbit 기반 업비트 API 래퍼 함수 모음.
모든 함수는 try/except + 로거 연동.
"""

import os
import pyupbit
import pandas as pd
from dotenv import load_dotenv
from utils.logger import log, LEVEL_ERROR, LEVEL_INFO, LEVEL_ORDER

load_dotenv()


def get_upbit() -> pyupbit.Upbit | None:
    """
    .env에서 API 키를 읽어 pyupbit 객체 반환.
    키가 없거나 인증 실패 시 None 반환.
    """
    access = os.getenv("UPBIT_ACCESS_KEY", "")
    secret = os.getenv("UPBIT_SECRET_KEY", "")
    if not access or not secret:
        return None
    try:
        return pyupbit.Upbit(access, secret)
    except Exception as e:
        log(f"pyupbit 객체 생성 실패: {e}", LEVEL_ERROR, "연결 상태")
        return None


def get_upbit_with_keys(access: str, secret: str) -> pyupbit.Upbit | None:
    """사용자가 입력한 키로 pyupbit 객체 생성."""
    if not access or not secret:
        return None
    try:
        return pyupbit.Upbit(access, secret)
    except Exception as e:
        log(f"pyupbit 인증 실패: {e}", LEVEL_ERROR, "연결 상태")
        return None


def get_krw_tickers() -> list[str]:
    """KRW 마켓 전체 티커 목록 반환."""
    try:
        tickers = pyupbit.get_tickers(fiat="KRW")
        return tickers if tickers else []
    except Exception as e:
        log(f"티커 목록 조회 실패: {e}", LEVEL_ERROR, "시세 조회")
        return ["KRW-BTC", "KRW-ETH", "KRW-XRP"]


def get_all_tickers_df() -> pd.DataFrame:
    """KRW 마켓 전체 현재가 정보를 DataFrame으로 반환."""
    try:
        tickers = get_krw_tickers()
        if not tickers:
            return pd.DataFrame()
        data = pyupbit.get_current_price(tickers)
        if not isinstance(data, dict):
            return pd.DataFrame()
        rows = []
        for ticker, price in data.items():
            rows.append({"티커": ticker, "현재가": price})
        return pd.DataFrame(rows)
    except Exception as e:
        log(f"전체 시세 조회 실패: {e}", LEVEL_ERROR, "시세 조회")
        return pd.DataFrame()


def get_ticker_detail(ticker: str) -> dict:
    """
    단일 티커의 상세 시세 정보 반환.
    반환: {현재가, 시가, 고가, 저가, 전일종가, 거래량, 거래대금, 변동률}
    """
    try:
        url = f"https://api.upbit.com/v1/ticker?markets={ticker}"
        import requests
        resp = requests.get(url, timeout=5)
        d = resp.json()[0]
        price = d.get("trade_price", 0)
        prev = d.get("prev_closing_price", price)
        change_rate = ((price - prev) / prev * 100) if prev else 0
        return {
            "현재가": d.get("trade_price", 0),
            "시가": d.get("opening_price", 0),
            "고가": d.get("high_price", 0),
            "저가": d.get("low_price", 0),
            "전일종가": prev,
            "거래량": d.get("acc_trade_volume_24h", 0),
            "거래대금": d.get("acc_trade_price_24h", 0),
            "변동률": round(change_rate, 2),
        }
    except Exception as e:
        log(f"시세 상세 조회 실패({ticker}): {e}", LEVEL_ERROR, "시세 조회")
        return {}


def get_ohlcv(ticker: str, interval: str = "day", count: int = 100,
              ma_buffer: int = 0) -> pd.DataFrame | None:
    """
    OHLCV 캔들 데이터 반환.
    ma_buffer: MA 워밍업을 위한 추가 캔들 수 (MA 기간의 최댓값을 더해서 요청)
    현재 마감되지 않은 봉(마지막 봉)은 제외하고 반환.
    interval: day / minute1 / minute3 / minute5 / minute15 / minute30 / minute60 / minute240 / week / month
    """
    try:
        fetch_count = count + ma_buffer + 1  # +1 은 마지막 미체결 봉 제거용
        df = pyupbit.get_ohlcv(ticker, interval=interval, count=min(fetch_count, 500))
        if df is None:
            return None
        # 현재 진행 중(마감 안 된) 봉 제거 — 마지막 행 드롭
        df = df.iloc[:-1]
        # 버퍼를 제외한 최신 count 개만 반환
        return df.iloc[-count:] if len(df) >= count else df
    except Exception as e:
        log(f"OHLCV 조회 실패({ticker}/{interval}): {e}", LEVEL_ERROR, "차트")
        return None


def get_ohlcv_with_buffer(ticker: str, interval: str, count: int, max_ma: int) -> pd.DataFrame | None:
    """
    MA 계산 가능하도록 충분한 캔들 포함해서 반환 (마지막 미마감 봉 제외).
    전체 데이터를 반환하므로 MA가 앞쪽에서 NaN 없이 계산됨.
    """
    try:
        fetch_count = count + max_ma + 1
        df = pyupbit.get_ohlcv(ticker, interval=interval, count=min(fetch_count, 500))
        if df is None:
            return None
        # 마지막 미마감 봉 제거
        return df.iloc[:-1]
    except Exception as e:
        log(f"OHLCV(버퍼) 조회 실패({ticker}/{interval}): {e}", LEVEL_ERROR, "차트")
        return None


def get_orderbook(ticker: str) -> dict:
    """
    호가(오더북) 조회 — Upbit REST API 직접 호출.
    반환: {asks: [[가격,수량],...], bids: [[가격,수량],...]}
    """
    try:
        import requests as _req
        resp = _req.get(
            "https://api.upbit.com/v1/orderbook",
            params={"markets": ticker},
            timeout=5,
        )
        data = resp.json()
        if not data or not isinstance(data, list):
            return {"asks": [], "bids": []}
        units = data[0].get("orderbook_units", [])
        asks = [[u["ask_price"], u["ask_size"]] for u in units]
        bids = [[u["bid_price"], u["bid_size"]] for u in units]
        return {"asks": asks, "bids": bids}
    except Exception as e:
        log(f"호가 조회 실패({ticker}): {e}", LEVEL_ERROR, "호가 조회")
        return {"asks": [], "bids": []}


def get_balances(upbit: pyupbit.Upbit) -> pd.DataFrame:
    """잔고 전체 조회 → DataFrame 반환."""
    try:
        raw = upbit.get_balances()
        if not raw:
            return pd.DataFrame()
        rows = []
        for item in raw:
            balance = float(item.get("balance", 0))
            locked = float(item.get("locked", 0))
            avg_price = float(item.get("avg_buy_price", 0))
            currency = item.get("currency", "")
            rows.append({
                "화폐": currency,
                "보유량": balance,
                "거래중(locked)": locked,
                "총보유": balance + locked,
                "평균 매수가": avg_price,
            })
        return pd.DataFrame(rows)
    except Exception as e:
        log(f"잔고 조회 실패: {e}", LEVEL_ERROR, "잔고 조회")
        return pd.DataFrame()


def get_balance_krw(upbit: pyupbit.Upbit) -> float:
    """원화 잔고만 반환."""
    try:
        return float(upbit.get_balance("KRW") or 0)
    except Exception as e:
        log(f"KRW 잔고 조회 실패: {e}", LEVEL_ERROR, "잔고 조회")
        return 0.0


def buy_market_order(upbit: pyupbit.Upbit, ticker: str, krw_amount: float) -> dict:
    """시장가 매수 (KRW 금액 기준)."""
    try:
        result = upbit.buy_market_order(ticker, krw_amount)
        log(f"시장가 매수: {ticker} {krw_amount:,.0f}원 → {result}", LEVEL_ORDER, "수동 매수")
        return result or {}
    except Exception as e:
        log(f"시장가 매수 실패({ticker}): {e}", LEVEL_ERROR, "수동 매수")
        return {"error": str(e)}


def buy_limit_order(upbit: pyupbit.Upbit, ticker: str, price: float, qty: float) -> dict:
    """지정가 매수."""
    try:
        result = upbit.buy_limit_order(ticker, price, qty)
        log(f"지정가 매수: {ticker} {price:,.0f}원 x {qty} → {result}", LEVEL_ORDER, "수동 매수")
        return result or {}
    except Exception as e:
        log(f"지정가 매수 실패({ticker}): {e}", LEVEL_ERROR, "수동 매수")
        return {"error": str(e)}


def sell_market_order(upbit: pyupbit.Upbit, ticker: str, qty: float) -> dict:
    """시장가 매도 (수량 기준)."""
    try:
        result = upbit.sell_market_order(ticker, qty)
        log(f"시장가 매도: {ticker} {qty} → {result}", LEVEL_ORDER, "수동 매도")
        return result or {}
    except Exception as e:
        log(f"시장가 매도 실패({ticker}): {e}", LEVEL_ERROR, "수동 매도")
        return {"error": str(e)}


def sell_limit_order(upbit: pyupbit.Upbit, ticker: str, price: float, qty: float) -> dict:
    """지정가 매도."""
    try:
        result = upbit.sell_limit_order(ticker, price, qty)
        log(f"지정가 매도: {ticker} {price:,.0f}원 x {qty} → {result}", LEVEL_ORDER, "수동 매도")
        return result or {}
    except Exception as e:
        log(f"지정가 매도 실패({ticker}): {e}", LEVEL_ERROR, "수동 매도")
        return {"error": str(e)}


def cancel_order(upbit: pyupbit.Upbit, uuid: str) -> dict:
    """주문 UUID로 취소."""
    try:
        result = upbit.cancel_order(uuid)
        log(f"주문 취소: UUID={uuid} → {result}", LEVEL_ORDER, "주문 취소")
        return result or {}
    except Exception as e:
        log(f"주문 취소 실패(UUID={uuid}): {e}", LEVEL_ERROR, "주문 취소")
        return {"error": str(e)}


def _upbit_request(upbit: pyupbit.Upbit, url: str, params: dict = None) -> list | dict:
    """
    Upbit REST API에 JWT 인증으로 직접 GET 요청.
    pyupbit Upbit 객체에서 access/secret_key를 추출해 사용.
    """
    import jwt
    import uuid
    import hashlib
    from urllib.parse import urlencode
    import requests as _req

    # pyupbit Upbit 클래스는 .access / .secret 으로 키를 저장
    access = getattr(upbit, "access", None) or getattr(upbit, "access_key", "")
    secret = getattr(upbit, "secret", None) or getattr(upbit, "secret_key", "")

    query_string = urlencode(params).encode() if params else b""
    if query_string:
        m = hashlib.sha512()
        m.update(query_string)
        query_hash = m.hexdigest()
        payload = {
            "access_key": access,
            "nonce": str(uuid.uuid4()),
            "query_hash": query_hash,
            "query_hash_alg": "SHA512",
        }
    else:
        payload = {"access_key": access, "nonce": str(uuid.uuid4())}

    token = jwt.encode(payload, secret, algorithm="HS256")
    headers = {"Authorization": f"Bearer {token}"}
    resp = _req.get(url, params=params, headers=headers, timeout=10)
    return resp.json()


def get_open_orders(upbit: pyupbit.Upbit, ticker: str = None) -> pd.DataFrame:
    """
    미체결 주문 목록 조회 (Upbit REST API 직접 호출).
    """
    try:
        params = {"state": "wait", "page": 1, "limit": 100, "order_by": "desc"}
        if ticker:
            params["market"] = ticker
        raw = _upbit_request(upbit, "https://api.upbit.com/v1/orders", params)

        if isinstance(raw, dict) and "error" in raw:
            log(f"미체결 주문 API 오류: {raw['error']}", LEVEL_ERROR, "미체결 주문")
            return pd.DataFrame()
        if not raw:
            return pd.DataFrame()

        rows = []
        for o in (raw if isinstance(raw, list) else [raw]):
            rows.append({
                "UUID": o.get("uuid", ""),
                "종목": o.get("market", ""),
                "구분": "매수" if o.get("side") == "bid" else "매도",
                "유형": o.get("ord_type", ""),
                "가격": float(o.get("price") or 0),
                "주문수량": float(o.get("volume") or 0),
                "체결량": float(o.get("executed_volume") or 0),
                "남은수량": float(o.get("remaining_volume") or 0),
                "주문시각": o.get("created_at", ""),
            })
        df = pd.DataFrame(rows)
        log(f"미체결 주문 조회: {len(df)}건", LEVEL_INFO, "미체결 주문")
        return df
    except Exception as e:
        log(f"미체결 주문 조회 실패: {e}", LEVEL_ERROR, "미체결 주문")
        return pd.DataFrame()


def get_trade_history(upbit: pyupbit.Upbit, ticker: str = "KRW-BTC",
                      page: int = 1, limit: int = 50) -> pd.DataFrame:
    """
    체결완료 거래 내역 조회 (Upbit REST API 직접 호출).
    """
    try:
        params = {
            "market": ticker,
            "state": "done",
            "page": page,
            "limit": limit,
            "order_by": "desc",
        }
        raw = _upbit_request(upbit, "https://api.upbit.com/v1/orders", params)

        if isinstance(raw, dict) and "error" in raw:
            log(f"거래 내역 API 오류: {raw['error']}", LEVEL_ERROR, "거래 내역")
            return pd.DataFrame()
        if not raw:
            return pd.DataFrame()

        rows = []
        for o in (raw if isinstance(raw, list) else [raw]):
            rows.append({
                "UUID": o.get("uuid", ""),
                "종목": o.get("market", ""),
                "구분": "매수" if o.get("side") == "bid" else "매도",
                "유형": o.get("ord_type", ""),
                "체결가": float(o.get("avg_price") or o.get("price") or 0),
                "체결량": float(o.get("executed_volume") or 0),
                "체결금액": float(o.get("executed_funds") or 0),
                "수수료": float(o.get("paid_fee") or 0),
                "체결시각": o.get("created_at", ""),
            })
        df = pd.DataFrame(rows)
        log(f"거래 내역 조회: {ticker} {len(df)}건", LEVEL_INFO, "거래 내역")
        return df
    except Exception as e:
        log(f"거래 내역 조회 실패({ticker}): {e}", LEVEL_ERROR, "거래 내역")
        return pd.DataFrame()


def check_connection(upbit: pyupbit.Upbit) -> dict:
    """
    연결 상태 전체 점검.
    반환: {ok: bool, krw: float, response_ms: int, error: str}
    """
    import time as _time
    result = {"ok": False, "krw": 0.0, "response_ms": 0, "error": ""}
    try:
        start = _time.time()
        krw = float(upbit.get_balance("KRW") or 0)
        elapsed = int((_time.time() - start) * 1000)
        result.update({"ok": True, "krw": krw, "response_ms": elapsed})
        log("연결 상태 점검 성공", LEVEL_INFO, "연결 상태")
    except Exception as e:
        result["error"] = str(e)
        log(f"연결 상태 점검 실패: {e}", LEVEL_ERROR, "연결 상태")
    return result
