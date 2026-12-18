"""
tests/test_agents.py
에이전트 팀 단위 테스트 (네트워크 없이 가짜 시세로 실행).

  python -m unittest tests/test_agents.py -v
"""

import os
import tempfile
import unittest

import numpy as np
import pandas as pd

from agents import analysts, executor as executor_mod
from agents.base import Candidate, Opinion
from agents.config import AgentConfig
from agents.coordinator import rule_decide
from agents.executor import Executor
from agents.risk import ExitAgent, Position, SizerAgent
from agents.team import run_cycle


def make_df(closes, volumes=None) -> pd.DataFrame:
    """종가 리스트로 OHLCV DataFrame 생성."""
    closes = np.asarray(closes, dtype=float)
    vol = np.asarray(volumes if volumes is not None else [100.0] * len(closes), dtype=float)
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="h")
    return pd.DataFrame({"open": closes, "high": closes * 1.005, "low": closes * 0.995,
                         "close": closes, "volume": vol}, index=idx)


class FakeMarket:
    """MarketData 대용 가짜 시세."""

    def __init__(self, series: dict, warnings=None):
        """series: {ticker: 종가 리스트}"""
        self.series = series
        self.warnings = warnings or {}

    def markets(self):
        """유의종목 정보."""
        return {t: {"name": t, "warning": self.warnings.get(t, False), "cautions": []} for t in self.series}

    def tickers_snapshot(self, tickers):
        """현재가 스냅샷."""
        return pd.DataFrame([{"ticker": t, "price": self.series[t][-1], "change_24h_pct": 3.0,
                              "trade_value_24h": 1e11} for t in tickers if t in self.series])

    def ohlcv(self, ticker, interval="minute60", count=120):
        """캔들 (거래량은 마지막 3봉 급증)."""
        closes = self.series[ticker]
        vols = [100.0] * (len(closes) - 3) + [300.0] * 3
        return make_df(closes, vols)

    def orderbook(self, ticker):
        """두꺼운 호가."""
        p = self.series[ticker][-1]
        return {"asks": [[p * 1.0005, 1e9 / p]] * 5, "bids": [[p, 1e9 / p]] * 5}

    def trades(self, ticker):
        """대형 매수 우위 체결."""
        p = self.series[ticker][-1]
        return pd.DataFrame({"price": [p, p], "volume": [5e7 / p, 1e7 / p],
                             "side": ["BID", "ASK"], "krw": [5e7, 1e7]})


def uptrend(n=120, start=100.0):
    """완만한 상승 추세 + 노이즈 (RSI 과열 방지)."""
    rng = np.random.default_rng(0)
    return list(start * np.cumprod(1 + 0.002 + rng.normal(0, 0.006, n)))


class AnalystTests(unittest.TestCase):
    """분석 에이전트 의견."""

    def test_fake_volume_detected(self):
        """거래량만 폭증하고 가격이 그대로면 감점."""
        df = make_df([100.0] * 30, [100.0] * 27 + [1000.0] * 3)
        self.assertLess(analysts.volume_opinion(df).score, 0)

    def test_whales_buy_side(self):
        """대형 매수 우위면 양수."""
        t = pd.DataFrame({"price": [1, 1], "volume": [1, 1], "side": ["BID", "ASK"], "krw": [3e7, 1e7]})
        self.assertGreater(analysts.whale_opinion(t).score, 0)

    def test_vwap_recovery(self):
        """급락 후 VWAP 회복 시 강한 매수."""
        closes = [100.0] * 20 + [92, 90, 91, 93, 95, 97, 99, 101.5, 103]
        op = analysts.vwap_opinion(make_df(closes))
        self.assertGreaterEqual(op.score, 0.8, op.reason)

    def test_regime_veto_on_btc_crash(self):
        """BTC 급락 시 거부권."""
        closes = [100.0] * 80 + list(np.linspace(100, 90, 30))
        self.assertTrue(analysts.regime_opinion(make_df(closes)).veto)

    def test_regime_veto_on_downtrend(self):
        """BTC가 이평 아래이고 이평도 하락 중이면 완만한 하락이어도 거부권."""
        closes = list(np.linspace(110, 100, 120))  # 24봉 하락폭 2% 미만, 이평 하락
        op = analysts.regime_opinion(make_df(closes))
        self.assertTrue(op.veto, op.reason)

    def test_regime_no_veto_in_uptrend(self):
        """BTC 상승 추세에서는 거부권 없음."""
        closes = list(np.linspace(100, 110, 120))
        self.assertFalse(analysts.regime_opinion(make_df(closes)).veto)


class RiskTests(unittest.TestCase):
    """Sizer / Exit."""

    def setUp(self):
        """기본 설정."""
        self.cfg = AgentConfig()
        self.cfg.stop_loss_pct, self.cfg.trailing_stop_pct = 8.0, 5.0
        self.cfg.take_profit_pct, self.cfg.take_profit_ratio = 10.0, 0.5
        self.cfg.risk_per_trade_pct, self.cfg.max_position_pct = 1.0, 20.0

    def test_sizer_caps(self):
        """자산 100만, 위험 1%, 손절 8% → 12.5만 → 점수 1.0 이면 12.5만원."""
        self.assertEqual(SizerAgent().size(1_000_000, 1_000_000, 1.0, self.cfg), 125_000)

    def test_stop_loss(self):
        """8% 하락 시 전량 손절."""
        p = Position("KRW-X", 1.0, 100, 100)
        qty, why = ExitAgent().decide(p, 91.9, self.cfg)
        self.assertEqual(qty, 1.0)
        self.assertIn("손절", why)

    def test_partial_then_trailing(self):
        """+10% 에서 절반 익절, 이후 고점 대비 5% 하락 시 나머지 청산."""
        p = Position("KRW-X", 1.0, 100, 100)
        qty, why = ExitAgent().decide(p, 111, self.cfg)
        self.assertAlmostEqual(qty, 0.5)
        p.partial_taken, p.qty = True, 0.5
        self.assertEqual(ExitAgent().decide(p, 120, self.cfg)[0], 0)
        qty, why = ExitAgent().decide(p, 113, self.cfg)
        self.assertEqual(qty, 0.5)
        self.assertIn("트레일링", why)


class CoordinatorTests(unittest.TestCase):
    """합의 규칙."""

    def test_veto_blocks_buy(self):
        """점수가 높아도 거부권 있으면 REJECT."""
        c = Candidate("KRW-X", 1, 0, 0, opinions=[Opinion("Trend", 1, ""), Opinion("VWAP", 1, ""),
                                                   Opinion("Volume", 1, ""), Opinion("Regime", -1, "", veto=True)])
        self.assertEqual(rule_decide(c, AgentConfig()).decision, "REJECT")


class LlmProviderTests(unittest.TestCase):
    """검토 LLM 순서: Claude 먼저, 한도·예산 소진 시 Gemini."""

    def setUp(self):
        """LLM 상태 파일을 임시 경로로."""
        from agents import coordinator
        self.co = coordinator
        coordinator.LLM_STATE_PATH = os.path.join(tempfile.mkdtemp(), "llm.json")
        self.cfg = AgentConfig()
        self.cfg.llm_provider_pref, self.cfg.llm_api_key, self.cfg.gemini_api_key = "auto", "c", "g"
        self.cfg.claude_max_calls_per_day = 0

    def _cand(self):
        """규칙상 매수 후보."""
        return Candidate("KRW-X", 1, 0, 0, opinions=[Opinion(n, 0.8, "") for n in ("Trend", "VWAP", "Volume")])

    def test_order(self):
        """auto 는 Claude → Gemini, 키 없는 쪽은 빠짐."""
        self.assertEqual(self.cfg.llm_providers, ["claude", "gemini"])
        self.cfg.llm_api_key = ""
        self.assertEqual(self.cfg.llm_providers, ["gemini"])
        self.cfg.llm_provider_pref = "none"
        self.assertEqual(self.cfg.llm_providers, [])

    def test_claude_used_first(self):
        """Claude 가 되면 Gemini 는 호출하지 않음."""
        from unittest import mock
        ok = '{"decisions":[{"ticker":"KRW-X","approve":true,"reason":"좋음"}]}'
        with mock.patch.object(self.co, "_call_claude", return_value=ok), \
                mock.patch.object(self.co, "_call_gemini") as gem:
            out = self.co.decide_all([self._cand()], self.cfg)
        gem.assert_not_called()
        self.assertIn("Claude 승인", out[0].decision_reason)

    def test_fallback_to_gemini_when_exhausted(self):
        """Claude 예산 소진 → Gemini 가 검토, 같은 날 다음 호출은 Claude 를 건너뜀."""
        from unittest import mock
        no = '{"decisions":[{"ticker":"KRW-X","approve":false,"reason":"과열"}]}'
        with mock.patch.object(self.co, "_call_claude", side_effect=self.co.LlmExhausted("credit balance")) as cl, \
                mock.patch.object(self.co, "_call_gemini", return_value=no):
            out = self.co.decide_all([self._cand()], self.cfg)
            self.co.decide_all([self._cand()], self.cfg)
        self.assertEqual(out[0].decision, "HOLD")
        self.assertIn("Gemini 거부", out[0].decision_reason)
        self.assertEqual(cl.call_count, 1)

    def test_daily_call_cap(self):
        """하루 호출 한도에 도달하면 Gemini 로."""
        from unittest import mock
        self.cfg.claude_max_calls_per_day = 1
        ok = '{"decisions":[{"ticker":"KRW-X","approve":true,"reason":"좋음"}]}'
        with mock.patch.object(self.co, "_call_claude", return_value=ok) as cl, \
                mock.patch.object(self.co, "_call_gemini", return_value=ok) as gem:
            self.co.decide_all([self._cand()], self.cfg)
            out = self.co.decide_all([self._cand()], self.cfg)
        self.assertEqual((cl.call_count, gem.call_count), (1, 1))
        self.assertIn("Gemini 승인", out[0].decision_reason)


class TeamCycleTests(unittest.TestCase):
    """전체 사이클 (모의거래)."""

    def test_full_cycle_paper(self):
        """상승 코인은 매수, 유의종목은 탈락, 실주문 없음."""
        tmp = tempfile.mkdtemp()
        executor_mod.STATE_DIR = tmp
        cfg = AgentConfig()
        cfg.llm_provider_pref = "none"
        md = FakeMarket({"KRW-BTC": uptrend(), "KRW-AAA": uptrend(start=50), "KRW-BAD": uptrend()},
                        warnings={"KRW-BAD": True})
        ex = Executor(cfg, live=True, upbit=None)  # 키 없으면 강제로 모의거래
        self.assertFalse(ex.live)
        rep = run_cycle(cfg, ex, md)
        self.assertIn("KRW-BAD", [r["ticker"] for r in rep["rejected"]])
        self.assertTrue(rep["buys"], rep["candidates"])
        self.assertLess(rep["cash"], cfg.paper_krw)
        self.assertTrue(os.path.exists(ex.path))


def synthetic_histories(n=700, coins=4, seed=1) -> dict:
    """가짜 과거 캔들 (BTC + 알트 몇 개, 추세·급락 섞인 랜덤워크)."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-01", periods=n, freq="h")
    out = {}
    for k, t in enumerate(["KRW-BTC"] + [f"KRW-C{i}" for i in range(coins)]):
        r = rng.normal(0.0004 * (k % 3), 0.012, n)
        r[rng.integers(150, n, 3)] -= 0.07  # 급락 몇 번
        close = 100 * np.cumprod(1 + r)
        opn = np.r_[close[0], close[:-1]]
        out[t] = pd.DataFrame({"open": opn, "high": np.maximum(opn, close) * 1.004,
                               "low": np.minimum(opn, close) * 0.996, "close": close,
                               "volume": rng.uniform(50, 150, n) * (1 + 3 * (rng.random(n) > 0.95))}, index=idx)
    return out


class BacktestValidationTests(unittest.TestCase):
    """백테스트·검증·실거래 관문."""

    def setUp(self):
        """임시 검증 파일 경로."""
        from agents import validation
        self.v = validation
        self.path = os.path.join(tempfile.mkdtemp(), "val.json")
        self.cfg = AgentConfig()

    def test_simulate_accounting(self):
        """평가자산 기록, 지표 계산, 손절은 -8% 근처에서."""
        from agents.backtest import simulate
        res = simulate(synthetic_histories(), self.cfg)
        m = res.metrics
        self.assertEqual(m["bars"], 700 - 120)
        self.assertGreater(m["trades"], 0)
        for t in res.trades:
            if t["reason"].startswith("손절"):
                self.assertLess(t["exit"] / t["entry"] - 1, -0.07)
        self.assertGreater(res.equity.min(), 0)

    def test_validate_report_and_gate(self):
        """검증 보고서 형식 + 관문: 불합격·설정 변경·기간 경과 시 차단."""
        rep = self.v.validate(synthetic_histories(), self.cfg, folds=3, sensitivity=False)
        self.assertIn(rep["verdict"], ("PASS", "FAIL"))
        self.assertEqual(len(rep["folds"]), 3)
        rep["verdict"] = "FAIL"
        self.v.save_report(rep, self.path)
        self.assertFalse(self.v.live_gate(self.cfg, self.path)[0])
        rep["verdict"] = "PASS"
        self.v.save_report(rep, self.path)
        self.assertTrue(self.v.live_gate(self.cfg, self.path)[0])
        self.cfg.stop_loss_pct = 5.0
        self.assertIn("재검증", self.v.live_gate(self.cfg, self.path)[1])

    def test_no_report_blocks_live(self):
        """검증 기록이 없으면 실거래 불가."""
        self.assertFalse(self.v.live_gate(self.cfg, self.path)[0])


if __name__ == "__main__":
    unittest.main()
