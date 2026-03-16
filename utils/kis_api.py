"""
utils/kis_api.py
한국투자증권 REST API 래퍼 함수 모음.
.env 기반 인증, 토큰 관리, 시세/잔고/주문 API 호출.
"""

import os
import json
import time
import requests
import pandas as pd
from datetime import datetime
from dotenv import load_dotenv
from utils.logger import log, LEVEL_ERROR, LEVEL_INFO, LEVEL_ORDER

load_dotenv()

# ─── 설정 ───
_APP_KEY = os.getenv("KIS_APP_KEY", "")
_APP_SECRET = os.getenv("KIS_APP_SECRET", "")
_ACCT_NO = os.getenv("KIS_ACCT_NO", "")
_ACCT_PROD = os.getenv("KIS_ACCT_PROD", "01")
_HTS_ID = os.getenv("KIS_HTS_ID", "")
_DOMAIN = os.getenv("KIS_DOMAIN", "https://openapi.koreainvestment.com:9443")
_WS_DOMAIN = os.getenv("KIS_WS_DOMAIN", "ws://ops.koreainvestment.com:21000")
_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36")

# ─── 토큰 캐시 ───
_token_cache = {"token": "", "expires": datetime.min}


def _has_keys() -> bool:
    return bool(_APP_KEY and _APP_SECRET)


def _has_account() -> bool:
    return bool(_ACCT_NO and _ACCT_NO != "YOUR_ACCT_8DIGIT")


def get_token() -> str:
    """OAuth 액세스 토큰 발급/캐시 반환."""
    global _token_cache
    now = datetime.now()
    if _token_cache["token"] and _token_cache["expires"] > now:
        return _token_cache["token"]

    if not _has_keys():
        return ""

    url = f"{_DOMAIN}/oauth2/tokenP"
    body = {
        "grant_type": "client_credentials",
        "appkey": _APP_KEY,
        "appsecret": _APP_SECRET,
    }
    headers = {"Content-Type": "application/json"}
    try:
        resp = requests.post(url, data=json.dumps(body), headers=headers, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            token = data.get("access_token", "")
            expires_str = data.get("access_token_token_expired", "")
            if expires_str:
                _token_cache["expires"] = datetime.strptime(expires_str, "%Y-%m-%d %H:%M:%S")
            else:
                from datetime import timedelta
                _token_cache["expires"] = now + timedelta(hours=23)
            _token_cache["token"] = token
            log("KIS 토큰 발급 성공", LEVEL_INFO, "KIS 연결")
            return token
        else:
            log(f"KIS 토큰 발급 실패: {resp.status_code} {resp.text}", LEVEL_ERROR, "KIS 연결")
            return ""
    except Exception as e:
        log(f"KIS 토큰 발급 오류: {e}", LEVEL_ERROR, "KIS 연결")
        return ""


def _base_headers(tr_id: str) -> dict:
    """공통 REST 헤더 생성."""
    token = get_token()
    return {
        "Content-Type": "application/json; charset=utf-8",
        "authorization": f"Bearer {token}",
        "appkey": _APP_KEY,
        "appsecret": _APP_SECRET,
        "tr_id": tr_id,
        "custtype": "P",
        "User-Agent": _USER_AGENT,
    }


def _get(api_path: str, tr_id: str, params: dict) -> dict | None:
    """REST GET 호출."""
    url = f"{_DOMAIN}{api_path}"
    headers = _base_headers(tr_id)
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=10)
        if resp.status_code == 200:
            return resp.json()
        else:
            log(f"KIS GET 오류 [{tr_id}]: {resp.status_code} {resp.text[:200]}",
                LEVEL_ERROR, "KIS API")
            return None
    except Exception as e:
        log(f"KIS GET 예외 [{tr_id}]: {e}", LEVEL_ERROR, "KIS API")
        return None


def _post(api_path: str, tr_id: str, body: dict) -> dict | None:
    """REST POST 호출."""
    url = f"{_DOMAIN}{api_path}"
    headers = _base_headers(tr_id)
    try:
        resp = requests.post(url, headers=headers, data=json.dumps(body), timeout=10)
        if resp.status_code == 200:
            return resp.json()
        else:
            log(f"KIS POST 오류 [{tr_id}]: {resp.status_code} {resp.text[:200]}",
                LEVEL_ERROR, "KIS API")
            return None
    except Exception as e:
        log(f"KIS POST 예외 [{tr_id}]: {e}", LEVEL_ERROR, "KIS API")
        return None


# ═══════════════════════════════════════════════════════
# 연결 상태 점검
# ═══════════════════════════════════════════════════════

def check_connection() -> dict:
    """연결 상태 점검: 토큰 발급 + 잔고 조회 시도."""
    result = {"ok": False, "response_ms": 0, "error": "", "deposit": 0}
    if not _has_keys():
        result["error"] = "APP Key / Secret 미입력"
        return result
    start = time.time()
    token = get_token()
    elapsed = int((time.time() - start) * 1000)
    result["response_ms"] = elapsed
    if not token:
        result["error"] = "토큰 발급 실패"
        return result
    if _has_account():
        try:
            bal = get_balance()
            if bal is not None:
                result["deposit"] = bal.get("deposit", 0)
                result["ok"] = True
            else:
                result["ok"] = True  # 토큰은 성공
                result["error"] = "잔고 조회 실패 (계좌번호 확인 필요)"
        except Exception as e:
            result["ok"] = True
            result["error"] = f"잔고 조회 오류: {e}"
    else:
        result["ok"] = True
        result["error"] = "계좌번호 미설정 (토큰은 정상)"
    log("KIS 연결 점검 완료", LEVEL_INFO, "KIS 연결")
    return result


# ═══════════════════════════════════════════════════════
# 시세 조회
# ═══════════════════════════════════════════════════════

def get_current_price(stock_code: str) -> dict:
    """주식현재가 시세 조회 [v1_국내주식-008]."""
    params = {
        "FID_COND_MRKT_DIV_CODE": "J",
        "FID_INPUT_ISCD": stock_code,
    }
    data = _get("/uapi/domestic-stock/v1/quotations/inquire-price", "FHKST01010100", params)
    if not data or data.get("rt_cd") != "0":
        return {}
    out = data.get("output", {})
    return {
        "종목코드": stock_code,
        "종목명": out.get("hts_kor_isnm", ""),
        "현재가": int(out.get("stck_prpr", 0)),
        "전일대비": int(out.get("prdy_vrss", 0)),
        "등락률": float(out.get("prdy_ctrt", 0)),
        "시가": int(out.get("stck_oprc", 0)),
        "고가": int(out.get("stck_hgpr", 0)),
        "저가": int(out.get("stck_lwpr", 0)),
        "누적거래량": int(out.get("acml_vol", 0)),
        "누적거래대금": int(out.get("acml_tr_pbmn", 0)),
    }


def get_daily_price(stock_code: str, start_date: str = "", end_date: str = "",
                    period: str = "D", adj_price: str = "1") -> pd.DataFrame:
    """국내주식기간별시세(일/주/월/년) [v1_국내주식-016]."""
    if not end_date:
        end_date = datetime.now().strftime("%Y%m%d")
    if not start_date:
        from datetime import timedelta
        start_date = (datetime.now() - timedelta(days=365)).strftime("%Y%m%d")

    params = {
        "FID_COND_MRKT_DIV_CODE": "J",
        "FID_INPUT_ISCD": stock_code,
        "FID_INPUT_DATE_1": start_date,
        "FID_INPUT_DATE_2": end_date,
        "FID_PERIOD_DIV_CODE": period,
        "FID_ORG_ADJ_PRC": adj_price,
    }
    data = _get("/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
                "FHKST03010100", params)
    if not data or data.get("rt_cd") != "0":
        return pd.DataFrame()

    output2 = data.get("output2", [])
    if not output2:
        return pd.DataFrame()

    rows = []
    for item in output2:
        rows.append({
            "date": item.get("stck_bsop_date", ""),
            "open": int(item.get("stck_oprc", 0)),
            "high": int(item.get("stck_hgpr", 0)),
            "low": int(item.get("stck_lwpr", 0)),
            "close": int(item.get("stck_clpr", 0)),
            "volume": int(item.get("acml_vol", 0)),
        })

    df = pd.DataFrame(rows)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date").sort_index()
    return df


def get_minute_price(stock_code: str, time_unit: str = "60") -> pd.DataFrame:
    """주식당일분봉조회 [v1_국내주식-022]."""
    now = datetime.now()
    params = {
        "FID_ETC_CLS_CODE": "",
        "FID_COND_MRKT_DIV_CODE": "J",
        "FID_INPUT_ISCD": stock_code,
        "FID_INPUT_HOUR_1": now.strftime("%H%M%S"),
        "FID_PW_DATA_INCU_YN": "Y",
    }
    data = _get("/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice",
                "FHKST03010200", params)
    if not data or data.get("rt_cd") != "0":
        return pd.DataFrame()

    output2 = data.get("output2", [])
    if not output2:
        return pd.DataFrame()

    rows = []
    for item in output2:
        dt_str = item.get("stck_bsop_date", "") + item.get("stck_cntg_hour", "")
        rows.append({
            "datetime": dt_str,
            "open": int(item.get("stck_oprc", 0)),
            "high": int(item.get("stck_hgpr", 0)),
            "low": int(item.get("stck_lwpr", 0)),
            "close": int(item.get("stck_prpr", 0)),
            "volume": int(item.get("cntg_vol", 0)),
        })

    df = pd.DataFrame(rows)
    if not df.empty and df["datetime"].str.len().gt(0).all():
        try:
            df["datetime"] = pd.to_datetime(df["datetime"], format="%Y%m%d%H%M%S")
            df = df.set_index("datetime").sort_index()
        except Exception:
            pass
    return df


def get_orderbook(stock_code: str) -> dict:
    """주식현재가 호가/예상체결 [v1_국내주식-011]."""
    params = {
        "FID_COND_MRKT_DIV_CODE": "J",
        "FID_INPUT_ISCD": stock_code,
    }
    data = _get("/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn",
                "FHKST01010200", params)
    if not data or data.get("rt_cd") != "0":
        return {"asks": [], "bids": []}

    out = data.get("output1", {})
    asks = []
    bids = []
    for i in range(1, 11):
        ask_price = int(out.get(f"askp{i}", 0))
        ask_qty = int(out.get(f"askp_rsqn{i}", 0))
        bid_price = int(out.get(f"bidp{i}", 0))
        bid_qty = int(out.get(f"bidp_rsqn{i}", 0))
        if ask_price > 0:
            asks.append([ask_price, ask_qty])
        if bid_price > 0:
            bids.append([bid_price, bid_qty])

    return {"asks": asks, "bids": bids}


# ═══════════════════════════════════════════════════════
# 잔고 조회
# ═══════════════════════════════════════════════════════

def get_balance() -> dict | None:
    """주식잔고조회 [v1_국내주식-006]."""
    if not _has_account():
        return None

    params = {
        "CANO": _ACCT_NO,
        "ACNT_PRDT_CD": _ACCT_PROD,
        "AFHR_FLPR_YN": "N",
        "OFL_YN": "",
        "INQR_DVSN": "01",
        "UNPR_DVSN": "01",
        "FUND_STTL_ICLD_YN": "N",
        "FNCG_AMT_AUTO_RDPT_YN": "N",
        "PRCS_DVSN": "00",
        "CTX_AREA_FK100": "",
        "CTX_AREA_NK100": "",
    }
    data = _get("/uapi/domestic-stock/v1/trading/inquire-balance", "TTTC8434R", params)
    if not data or data.get("rt_cd") != "0":
        return None

    holdings = []
    for item in data.get("output1", []):
        if int(item.get("hldg_qty", 0)) > 0:
            holdings.append({
                "종목코드": item.get("pdno", ""),
                "종목명": item.get("prdt_name", ""),
                "보유수량": int(item.get("hldg_qty", 0)),
                "매수평균가": float(item.get("pchs_avg_pric", 0)),
                "현재가": int(item.get("prpr", 0)),
                "평가금액": int(item.get("evlu_amt", 0)),
                "평가손익": int(item.get("evlu_pfls_amt", 0)),
                "수익률": float(item.get("evlu_pfls_rt", 0)),
                "매입금액": int(item.get("pchs_amt", 0)),
            })

    output2 = data.get("output2", [{}])
    summary = output2[0] if output2 else {}
    deposit = int(summary.get("dnca_tot_amt", 0))
    total_eval = int(summary.get("tot_evlu_amt", 0))

    return {
        "deposit": deposit,
        "total_eval": total_eval,
        "holdings": holdings,
    }


def get_balance_df() -> pd.DataFrame:
    """잔고를 DataFrame으로 반환."""
    bal = get_balance()
    if not bal or not bal["holdings"]:
        return pd.DataFrame()
    return pd.DataFrame(bal["holdings"])


# ═══════════════════════════════════════════════════════
# 주문
# ═══════════════════════════════════════════════════════

def buy_order(stock_code: str, qty: int, price: int = 0, order_type: str = "00") -> dict:
    """
    매수 주문.
    order_type: "00"=지정가, "01"=시장가, "02"=조건부지정가, ...
    """
    if not _has_account():
        return {"error": "계좌번호 미설정"}

    body = {
        "CANO": _ACCT_NO,
        "ACNT_PRDT_CD": _ACCT_PROD,
        "PDNO": stock_code,
        "ORD_DVSN": order_type,
        "ORD_QTY": str(qty),
        "ORD_UNPR": str(price) if order_type == "00" else "0",
    }
    data = _post("/uapi/domestic-stock/v1/trading/order-cash", "TTTC0802U", body)
    if not data:
        return {"error": "API 호출 실패"}
    if data.get("rt_cd") != "0":
        return {"error": data.get("msg1", "주문 실패")}

    result = data.get("output", {})
    log(f"KIS 매수 주문: {stock_code} {qty}주 @ {price} → {result}",
        LEVEL_ORDER, "KIS 매수")
    return result


def sell_order(stock_code: str, qty: int, price: int = 0, order_type: str = "00") -> dict:
    """
    매도 주문.
    order_type: "00"=지정가, "01"=시장가
    """
    if not _has_account():
        return {"error": "계좌번호 미설정"}

    body = {
        "CANO": _ACCT_NO,
        "ACNT_PRDT_CD": _ACCT_PROD,
        "PDNO": stock_code,
        "ORD_DVSN": order_type,
        "ORD_QTY": str(qty),
        "ORD_UNPR": str(price) if order_type == "00" else "0",
    }
    data = _post("/uapi/domestic-stock/v1/trading/order-cash", "TTTC0801U", body)
    if not data:
        return {"error": "API 호출 실패"}
    if data.get("rt_cd") != "0":
        return {"error": data.get("msg1", "주문 실패")}

    result = data.get("output", {})
    log(f"KIS 매도 주문: {stock_code} {qty}주 @ {price} → {result}",
        LEVEL_ORDER, "KIS 매도")
    return result


def cancel_order(org_ord_no: str, stock_code: str, qty: int, price: int = 0) -> dict:
    """주문 정정/취소 [v1_국내주식-003]."""
    if not _has_account():
        return {"error": "계좌번호 미설정"}

    body = {
        "CANO": _ACCT_NO,
        "ACNT_PRDT_CD": _ACCT_PROD,
        "KRX_FWDG_ORD_ORGNO": "",
        "ORGN_ODNO": org_ord_no,
        "ORD_DVSN": "00",
        "RVSE_CNCL_DVSN_CD": "02",  # 02=취소
        "ORD_QTY": str(qty),
        "ORD_UNPR": str(price),
        "QTY_ALL_ORD_YN": "Y",
    }
    data = _post("/uapi/domestic-stock/v1/trading/order-rvsecncl", "TTTC0803U", body)
    if not data:
        return {"error": "API 호출 실패"}
    if data.get("rt_cd") != "0":
        return {"error": data.get("msg1", "취소 실패")}

    result = data.get("output", {})
    log(f"KIS 주문 취소: {org_ord_no} → {result}", LEVEL_ORDER, "KIS 취소")
    return result


# ═══════════════════════════════════════════════════════
# 주문 체결 내역 조회
# ═══════════════════════════════════════════════════════

def get_daily_orders(start_date: str = "", end_date: str = "") -> pd.DataFrame:
    """주식일별주문체결조회 [v1_국내주식-005]."""
    if not _has_account():
        return pd.DataFrame()

    if not end_date:
        end_date = datetime.now().strftime("%Y%m%d")
    if not start_date:
        start_date = end_date  # 오늘 날짜 기본

    params = {
        "CANO": _ACCT_NO,
        "ACNT_PRDT_CD": _ACCT_PROD,
        "INQR_STRT_DT": start_date,
        "INQR_END_DT": end_date,
        "SLL_BUY_DVSN_CD": "00",  # 전체
        "INQR_DVSN": "00",
        "PDNO": "",
        "CCLD_DVSN": "00",
        "ORD_GNO_BRNO": "",
        "ODNO": "",
        "INQR_DVSN_3": "00",
        "INQR_DVSN_1": "",
        "CTX_AREA_FK100": "",
        "CTX_AREA_NK100": "",
    }
    data = _get("/uapi/domestic-stock/v1/trading/inquire-daily-ccld", "TTTC8001R", params)
    if not data or data.get("rt_cd") != "0":
        return pd.DataFrame()

    output1 = data.get("output1", [])
    if not output1:
        return pd.DataFrame()

    rows = []
    for item in output1:
        rows.append({
            "주문번호": item.get("odno", ""),
            "종목코드": item.get("pdno", ""),
            "종목명": item.get("prdt_name", ""),
            "구분": "매수" if item.get("sll_buy_dvsn_cd") == "02" else "매도",
            "주문유형": item.get("ord_dvsn_name", ""),
            "주문수량": int(item.get("ord_qty", 0)),
            "체결수량": int(item.get("tot_ccld_qty", 0)),
            "주문가격": int(item.get("ord_unpr", 0)),
            "체결평균가": int(float(item.get("avg_prvs", 0))),
            "체결금액": int(item.get("tot_ccld_amt", 0)),
            "주문시각": item.get("ord_tmd", ""),
        })

    return pd.DataFrame(rows)


def get_open_orders() -> pd.DataFrame:
    """미체결 주문 조회 (정정/취소 가능 주문) [v1_국내주식-004]."""
    if not _has_account():
        return pd.DataFrame()

    params = {
        "CANO": _ACCT_NO,
        "ACNT_PRDT_CD": _ACCT_PROD,
        "INQR_DVSN_1": "1",
        "INQR_DVSN_2": "0",
        "CTX_AREA_FK200": "",
        "CTX_AREA_NK200": "",
    }
    data = _get("/uapi/domestic-stock/v1/trading/inquire-psbl-rvsecncl",
                "TTTC8036R", params)
    if not data or data.get("rt_cd") != "0":
        return pd.DataFrame()

    output = data.get("output", [])
    if not output:
        return pd.DataFrame()

    rows = []
    for item in output:
        remaining = int(item.get("psbl_qty", 0))
        if remaining <= 0:
            continue
        rows.append({
            "주문번호": item.get("odno", ""),
            "종목코드": item.get("pdno", ""),
            "종목명": item.get("prdt_name", ""),
            "구분": "매수" if item.get("sll_buy_dvsn_cd") == "02" else "매도",
            "주문수량": int(item.get("ord_qty", 0)),
            "체결수량": int(item.get("tot_ccld_qty", 0)),
            "남은수량": remaining,
            "주문가격": int(item.get("ord_unpr", 0)),
            "주문시각": item.get("ord_tmd", ""),
        })

    return pd.DataFrame(rows)


def get_buyable_amount(stock_code: str, price: int) -> int:
    """매수가능 조회 [v1_국내주식-007]."""
    if not _has_account():
        return 0
    params = {
        "CANO": _ACCT_NO,
        "ACNT_PRDT_CD": _ACCT_PROD,
        "PDNO": stock_code,
        "ORD_UNPR": str(price),
        "ORD_DVSN": "01",
        "CMA_EVLU_AMT_ICLD_YN": "N",
        "OVRS_ICLD_YN": "N",
    }
    data = _get("/uapi/domestic-stock/v1/trading/inquire-psbl-order",
                "TTTC8908R", params)
    if not data or data.get("rt_cd") != "0":
        return 0
    out = data.get("output", {})
    return int(out.get("nrcvb_buy_qty", 0))


# ═══════════════════════════════════════════════════════
# 종목 검색 (KOSPI/KOSDAQ 주요 종목 하드코딩 + API)
# ═══════════════════════════════════════════════════════

POPULAR_STOCKS = [
    ("005930", "삼성전자"), ("000660", "SK하이닉스"), ("035420", "NAVER"),
    ("035720", "카카오"), ("005380", "현대차"), ("006400", "삼성SDI"),
    ("051910", "LG화학"), ("003670", "포스코퓨처엠"), ("068270", "셀트리온"),
    ("105560", "KB금융"), ("055550", "신한지주"), ("028260", "삼성물산"),
    ("066570", "LG전자"), ("003550", "LG"), ("034730", "SK"),
    ("032830", "삼성생명"), ("012330", "현대모비스"), ("096770", "SK이노베이션"),
    ("017670", "SK텔레콤"), ("030200", "KT"),
    ("373220", "LG에너지솔루션"), ("207940", "삼성바이오로직스"),
    ("000270", "기아"), ("018260", "삼성에스디에스"), ("259960", "크래프톤"),
    ("247540", "에코프로비엠"), ("086520", "에코프로"),
    ("009150", "삼성전기"), ("010130", "고려아연"), ("003490", "대한항공"),
]


def get_stock_list() -> list[tuple[str, str]]:
    """주요 종목 리스트 반환 [(code, name), ...]."""
    return POPULAR_STOCKS.copy()


def search_stock(query: str) -> list[tuple[str, str]]:
    """종목 검색 (코드 또는 이름)."""
    q = query.strip().upper()
    results = []
    for code, name in POPULAR_STOCKS:
        if q in code or q in name.upper():
            results.append((code, name))
    return results

