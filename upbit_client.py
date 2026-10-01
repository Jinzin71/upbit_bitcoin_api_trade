"""
upbit_client.py — 업비트 REST API 저수준 클라이언트

엔진의 모든 업비트 호출은 이 모듈을 거친다.
  · 레이트 리밋: 시세 API 초당 10회, 주문 API 초당 8회, 기타 거래 API 초당 30회 (슬라이딩 윈도우)
  · 응답 헤더 Remaining-Req 의 잔여 호출 수(sec)가 0 이면 해당 그룹을 1초간 멈춤
  · 타임아웃 · 연결 오류 · HTTP 5xx · 429(요청 과다) · 418(일시 차단) → 지수 백오프 후 재시도
  · 인증: JWT(HS256) + query_hash(SHA512)
  · 주문 생성은 identifier(클라이언트 주문 ID)로 멱등성을 보장한다.
    응답이 불확실하면(타임아웃·5xx) identifier 로 조회해 실제 접수 여부를 확인한 뒤에만 재주문한다.

pyupbit 의 주문 함수는 예외를 삼키고 None 을 반환해 '타임아웃'과 '거절'을 구분할 수 없고,
그 상태에서 재시도하면 중복 주문이 날 수 있다. 그래서 엔진은 REST API 를 직접 호출한다.
"""

from __future__ import annotations

import hashlib
import logging
import random
import re
import threading
import time
import uuid
from collections import deque
from typing import Any, Callable, Iterator, Sequence
from urllib.parse import unquote, urlencode

import jwt
import requests

from config import ExecutionParams

logger = logging.getLogger("engine.upbit")

BASE_URL = "https://api.upbit.com/v1"

GROUP_QUOTATION = "quotation"   # 시세 조회 (IP 단위 초당 10회)
GROUP_ORDER = "order"           # 주문 생성 · 취소 (계정 단위 초당 8회)
GROUP_EXCHANGE = "exchange"     # 잔고 · 주문 조회 (계정 단위 초당 30회)

_REMAINING_SEC = re.compile(r"sec=(\d+)")


class UpbitAPIError(Exception):
    """업비트 API 오류. status: HTTP 상태코드, name: 업비트 에러 코드."""

    def __init__(self, message: str, status: int | None = None,
                 name: str = "", payload: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.name = name
        self.payload = payload

    @property
    def not_found(self) -> bool:
        """주문·마켓이 존재하지 않는다는 응답인지."""
        return self.status == 404 or "not_found" in self.name


class UpbitAmbiguousError(UpbitAPIError):
    """서버가 요청을 처리했는지 알 수 없는 오류 (타임아웃 · 연결 끊김 · 5xx)."""


class RateLimiter:
    """슬라이딩 윈도우 레이트 리미터 — period 초 동안 최대 max_calls 회 (스레드 안전)."""

    def __init__(self, max_calls: int, period: float = 1.0,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.max_calls = max(1, int(max_calls))
        self.period = float(period)
        self._clock = clock
        self._sleep = sleep
        self._calls: deque[float] = deque()
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> None:
        """호출 슬롯을 얻을 때까지 대기한다."""
        while True:
            with self._lock:
                now = self._clock()
                while self._calls and now - self._calls[0] >= self.period:
                    self._calls.popleft()
                wait = self._blocked_until - now
                if wait <= 0:
                    if len(self._calls) < self.max_calls:
                        self._calls.append(now)
                        return
                    wait = self.period - (now - self._calls[0])
            self._sleep(max(wait, 0.001))

    def block_for(self, seconds: float) -> None:
        """429 응답 등으로 그룹 전체를 seconds 초 동안 멈춘다."""
        with self._lock:
            self._blocked_until = max(self._blocked_until, self._clock() + seconds)


def _chunks(items: Sequence[str], size: int) -> Iterator[list[str]]:
    """리스트를 size 개씩 나눈다 (URL 길이 제한 대비)."""
    for i in range(0, len(items), size):
        yield list(items[i:i + size])


class UpbitClient:
    """업비트 REST API 클라이언트 (시세 + 거래)."""

    def __init__(self, access_key: str = "", secret_key: str = "",
                 params: ExecutionParams | None = None,
                 session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.params = params or ExecutionParams()
        self._access_key = access_key
        self._secret_key = secret_key
        self._session = session or requests.Session()
        self._sleep = sleep
        self._limiters = {
            GROUP_QUOTATION: RateLimiter(self.params.quotation_rps, sleep=sleep),
            GROUP_ORDER: RateLimiter(self.params.order_rps, sleep=sleep),
            GROUP_EXCHANGE: RateLimiter(self.params.exchange_rps, sleep=sleep),
        }

    @property
    def has_credentials(self) -> bool:
        """API 키가 설정되어 있는지."""
        return bool(self._access_key and self._secret_key)

    # ─── 시세(Quotation) API ───

    def get_markets(self) -> list[dict]:
        """전체 마켓 목록 + 유의종목 · 주의 경보 정보."""
        return self._request("GET", "/market/all", params={"isDetails": "true"})

    def get_tickers(self, markets: Sequence[str]) -> list[dict]:
        """현재가 · 24h 누적 거래대금 (100개씩 나눠 조회)."""
        result: list[dict] = []
        for chunk in _chunks(list(markets), 100):
            result.extend(self._request("GET", "/ticker", params={"markets": ",".join(chunk)}))
        return result

    def get_day_candles(self, market: str, count: int = 200, to: str | None = None) -> list[dict]:
        """
        일봉 (최신순, 진행 중인 당일 봉 포함). count 최대 200.
        to: 이 시각(UTC, 'YYYY-MM-DD HH:MM:SS') 이전 캔들만 조회 — 과거 이력 페이지네이션용
            (backtest.py 가 사용. 실시간 매매 경로는 호출하지 않는다).
        """
        count = max(1, min(int(count), 200))
        params = {"market": market, "count": count}
        if to:
            params["to"] = to
        return self._request("GET", "/candles/days", params=params)

    def get_orderbooks(self, markets: Sequence[str]) -> list[dict]:
        """호가창 (10개 마켓씩 나눠 조회)."""
        result: list[dict] = []
        for chunk in _chunks(list(markets), 10):
            result.extend(self._request("GET", "/orderbook", params={"markets": ",".join(chunk)}))
        return result

    def get_orderbook_instruments(self, markets: Sequence[str]) -> list[dict]:
        """마켓별 호가 단위(tick_size) 정책."""
        return self._request("GET", "/orderbook/instruments", params={"markets": ",".join(markets)})

    # ─── 거래(Exchange) API ───

    def get_accounts(self) -> list[dict]:
        """보유 자산 목록 (balance: 주문 가능, locked: 주문 중)."""
        return self._request("GET", "/accounts", private=True, group=GROUP_EXCHANGE)

    def get_order(self, *, uuid_: str | None = None, identifier: str | None = None) -> dict:
        """개별 주문 조회 (uuid 또는 identifier)."""
        if not uuid_ and not identifier:
            raise ValueError("uuid_ 또는 identifier 중 하나가 필요합니다.")
        params = {"uuid": uuid_} if uuid_ else {"identifier": identifier}
        return self._request("GET", "/order", params=params, private=True, group=GROUP_EXCHANGE)

    def cancel_order(self, uuid_: str) -> dict:
        """주문 취소."""
        return self._request("DELETE", "/order", params={"uuid": uuid_}, private=True, group=GROUP_ORDER)

    def place_order(self, body: dict[str, str]) -> dict:
        """
        주문 생성 (멱등).
        타임아웃·5xx 로 접수 여부가 불확실하면 identifier 로 조회하고,
        '미접수'가 확인된 경우에만 같은 identifier 로 다시 주문한다.
        """
        identifier = body.get("identifier")
        if not identifier:
            raise ValueError("주문에는 identifier 가 필요합니다 (중복 주문 방지).")
        uncertain = False
        for attempt in range(self.params.max_retries + 1):
            try:
                return self._request("POST", "/orders", body=body, private=True,
                                     group=GROUP_ORDER, retry_ambiguous=False)
            except UpbitAmbiguousError as exc:
                uncertain = True
                logger.warning("주문 응답 불확실(%s) → identifier=%s 로 접수 여부 확인", exc, identifier)
                self._sleep(self._backoff_delay(attempt))
                try:
                    return self.get_order(identifier=identifier)
                except UpbitAPIError as lookup_exc:
                    if lookup_exc.not_found:
                        continue  # 미접수 확인 → 같은 identifier 로 재주문
                    raise
            except UpbitAPIError:
                # 앞선 시도가 불확실했다면 이미 접수된 주문 때문에 거절됐을 수 있다 (identifier 중복)
                if uncertain:
                    try:
                        return self.get_order(identifier=identifier)
                    except UpbitAPIError:
                        pass
                raise
        raise UpbitAmbiguousError(f"주문 접수 여부 확인 실패 (identifier={identifier})")

    # ─── 내부 구현 ───

    def _request(self, method: str, path: str, *, params: dict | None = None,
                 body: dict | None = None, private: bool = False,
                 group: str = GROUP_QUOTATION, retry_ambiguous: bool = True) -> Any:
        """
        레이트 리밋 + 재시도가 적용된 HTTP 요청.
        retry_ambiguous=False 이면 서버 처리 여부가 불확실한 오류를 재시도하지 않고
        UpbitAmbiguousError 로 올린다 (주문 생성처럼 멱등하지 않은 요청용).
        429/418 은 서버가 요청을 처리하지 않았음이 확실하므로 항상 재시도한다.
        """
        url = BASE_URL + path
        p = self.params
        last_error: UpbitAPIError | None = None
        for attempt in range(p.max_retries + 1):
            self._limiters[group].acquire()
            headers = {"Accept": "application/json"}
            if private:
                headers["Authorization"] = self._authorization(body if body is not None else params)
            try:
                resp = self._session.request(method, url, params=params, json=body,
                                             headers=headers, timeout=p.request_timeout_sec)
            except requests.RequestException as exc:
                last_error = UpbitAmbiguousError(f"{method} {path} 네트워크 오류: {type(exc).__name__}")
                if not retry_ambiguous:
                    raise last_error from exc
                self._backoff(attempt, f"{method} {path} 네트워크 오류({type(exc).__name__})")
                continue

            self._observe_remaining(resp, group)
            status = resp.status_code
            if status in (418, 429):
                last_error = self._to_error(resp)
                delay = self._backoff_delay(attempt)
                if status == 418:  # 429 무시 후 계속 요청하면 일시 차단 → 길게 대기
                    delay = max(delay, 60.0)
                self._limiters[group].block_for(delay)
                logger.warning("%s %s → HTTP %s (요청 과다) %.1f초 대기 후 재시도", method, path, status, delay)
                continue
            if status >= 500:
                last_error = self._to_error(resp, ambiguous=True)
                if not retry_ambiguous:
                    raise last_error
                self._backoff(attempt, f"{method} {path} HTTP {status}")
                continue
            if status >= 400:
                raise self._to_error(resp)
            try:
                return resp.json()
            except ValueError as exc:
                raise UpbitAPIError(f"{method} {path} 응답 JSON 파싱 실패", status=status) from exc
        raise last_error or UpbitAPIError(f"{method} {path} 재시도 한도 초과")

    def _authorization(self, query: dict | None) -> str:
        """JWT 인증 헤더 생성. 파라미터가 있으면 query_hash(SHA512)를 포함한다."""
        if not self.has_credentials:
            raise UpbitAPIError("업비트 API 키가 설정되지 않았습니다 (UPBIT_ACCESS_KEY / UPBIT_SECRET_KEY).")
        payload: dict[str, str] = {"access_key": self._access_key, "nonce": str(uuid.uuid4())}
        if query:
            query_string = unquote(urlencode(query, doseq=True)).encode("utf-8")
            payload["query_hash"] = hashlib.sha512(query_string).hexdigest()
            payload["query_hash_alg"] = "SHA512"
        token = jwt.encode(payload, self._secret_key, algorithm="HS256")
        if isinstance(token, bytes):  # PyJWT 1.x 호환
            token = token.decode("utf-8")
        return f"Bearer {token}"

    def _observe_remaining(self, resp: requests.Response, group: str) -> None:
        """Remaining-Req 헤더(예: 'group=default; min=1800; sec=29')의 잔여 호출 수 확인."""
        header = resp.headers.get("Remaining-Req", "")
        match = _REMAINING_SEC.search(header)
        if match and int(match.group(1)) <= 0:
            self._limiters[group].block_for(1.0)

    def _backoff_delay(self, attempt: int) -> float:
        """지수 백오프 대기 시간: base × 2^attempt (상한 적용) × 지터(0.5~1.0)."""
        p = self.params
        delay = min(p.backoff_max_sec, p.backoff_base_sec * (2 ** attempt))
        return delay * (0.5 + random.random() / 2)

    def _backoff(self, attempt: int, what: str) -> None:
        """재시도 전 대기 (마지막 시도 후에는 기다리지 않고 바로 실패 처리)."""
        if attempt >= self.params.max_retries:
            return
        delay = self._backoff_delay(attempt)
        logger.warning("%s → %.1f초 후 재시도 (%d/%d)", what, delay, attempt + 1, self.params.max_retries)
        self._sleep(delay)

    @staticmethod
    def _to_error(resp: requests.Response, ambiguous: bool = False) -> UpbitAPIError:
        """HTTP 오류 응답을 예외 객체로 변환."""
        name, message, payload = "", "", None
        try:
            payload = resp.json()
            err = payload.get("error", {}) if isinstance(payload, dict) else {}
            name = str(err.get("name", "")) if isinstance(err, dict) else ""
            message = str(err.get("message", "")) if isinstance(err, dict) else ""
        except ValueError:
            message = (resp.text or "")[:200]
        cls = UpbitAmbiguousError if ambiguous else UpbitAPIError
        return cls(f"HTTP {resp.status_code} {name} {message}".strip(),
                   status=resp.status_code, name=name, payload=payload)
