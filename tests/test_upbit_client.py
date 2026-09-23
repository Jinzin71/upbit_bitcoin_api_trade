"""upbit_client: 재시도 · 백오프 · 멱등 주문 · JWT 인증."""

import hashlib
from urllib.parse import unquote, urlencode

import jwt
import pytest
import requests

from config import ExecutionParams
from upbit_client import RateLimiter, UpbitAmbiguousError, UpbitAPIError, UpbitClient

PARAMS = ExecutionParams(backoff_base_sec=0.0, max_retries=3)
SECRET = "test-secret-key-that-is-at-least-32-bytes"


class FakeResponse:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.text = str(body)

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession:
    """미리 정한 응답(또는 예외)을 순서대로 돌려주는 requests.Session 대역."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        self.calls.append({"method": method, "url": url, "params": params, "json": json, "headers": headers})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_client(script, keys=True):
    session = FakeSession(script)
    client = UpbitClient("access", SECRET, PARAMS, session=session, sleep=lambda s: None) if keys \
        else UpbitClient(params=PARAMS, session=session, sleep=lambda s: None)
    return client, session


def test_retries_http_429_then_succeeds():
    client, session = make_client([FakeResponse(429, {"error": {"name": "too_many_requests"}}),
                                   FakeResponse(200, [{"market": "KRW-BTC"}])])
    assert client.get_markets() == [{"market": "KRW-BTC"}]
    assert len(session.calls) == 2


def test_retries_timeout_and_5xx_for_queries():
    client, session = make_client([requests.Timeout(), FakeResponse(502, None), FakeResponse(200, [])])
    assert client.get_tickers(["KRW-BTC"]) == []
    assert len(session.calls) == 3


def test_client_error_is_not_retried():
    client, session = make_client([FakeResponse(400, {"error": {"name": "invalid_parameter", "message": "bad"}})])
    with pytest.raises(UpbitAPIError) as err:
        client.get_day_candles("KRW-BTC")
    assert err.value.status == 400 and err.value.name == "invalid_parameter"
    assert len(session.calls) == 1


def test_gives_up_after_max_retries():
    client, session = make_client([FakeResponse(503, None)] * (PARAMS.max_retries + 1))
    with pytest.raises(UpbitAmbiguousError):
        client.get_markets()
    assert len(session.calls) == PARAMS.max_retries + 1


def test_order_timeout_then_found_by_identifier_does_not_duplicate():
    order = {"uuid": "abc", "state": "wait"}
    client, session = make_client([requests.Timeout(), FakeResponse(200, order)])
    body = {"market": "KRW-BTC", "side": "bid", "ord_type": "limit", "price": "100", "volume": "1",
            "identifier": "te-1"}
    assert client.place_order(body) == order
    posts = [c for c in session.calls if c["method"] == "POST"]
    assert len(posts) == 1
    assert session.calls[1]["params"] == {"identifier": "te-1"}


def test_order_timeout_not_found_is_retried_with_same_identifier():
    client, session = make_client([
        requests.Timeout(),
        FakeResponse(404, {"error": {"name": "order_not_found"}}),
        FakeResponse(201, {"uuid": "new"}),
    ])
    body = {"market": "KRW-BTC", "side": "ask", "ord_type": "limit", "price": "100", "volume": "1",
            "identifier": "te-2"}
    assert client.place_order(body) == {"uuid": "new"}
    posts = [c for c in session.calls if c["method"] == "POST"]
    assert len(posts) == 2 and all(p["json"]["identifier"] == "te-2" for p in posts)


def test_order_requires_identifier():
    client, _ = make_client([])
    with pytest.raises(ValueError):
        client.place_order({"market": "KRW-BTC"})


def test_jwt_carries_sha512_query_hash():
    client, session = make_client([FakeResponse(200, {"uuid": "u"})])
    client.get_order(uuid_="u")
    token = session.calls[0]["headers"]["Authorization"].split(" ", 1)[1]
    payload = jwt.decode(token, SECRET, algorithms=["HS256"])
    expected = hashlib.sha512(unquote(urlencode({"uuid": "u"})).encode()).hexdigest()
    assert payload["access_key"] == "access"
    assert payload["query_hash"] == expected and payload["query_hash_alg"] == "SHA512"


def test_private_call_without_keys_fails_fast():
    client, session = make_client([], keys=False)
    with pytest.raises(UpbitAPIError):
        client.get_accounts()
    assert session.calls == []


def test_rate_limiter_enforces_calls_per_second():
    now = [0.0]
    limiter = RateLimiter(8, period=1.0, clock=lambda: now[0],
                          sleep=lambda s: now.__setitem__(0, now[0] + s))
    for _ in range(8):
        limiter.acquire()
    assert now[0] == 0.0          # 처음 8회는 대기 없음
    limiter.acquire()
    assert now[0] == pytest.approx(1.0)   # 9번째 호출은 1초 창이 지날 때까지 대기


def test_remaining_req_zero_pauses_group():
    client, _ = make_client([FakeResponse(200, [], headers={"Remaining-Req": "group=market; min=10; sec=0"})])
    client.get_markets()
    assert client._limiters["quotation"]._blocked_until > 0
