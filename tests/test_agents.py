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
    """검토 LLM 선택 규칙."""

    def test_gemini_preferred_in_auto(self):
        """auto 에서 두 키가 다 있으면 Gemini, Gemini 키만 없으면 Claude."""
        cfg = AgentConfig()
        cfg.llm_provider_pref, cfg.gemini_api_key, cfg.llm_api_key = "auto", "g", "c"
        self.assertEqual(cfg.llm_provider, "gemini")
        cfg.gemini_api_key = ""
        self.assertEqual(cfg.llm_provider, "claude")
        cfg.llm_provider_pref = "none"
        self.assertEqual(cfg.llm_provider, "")

    def test_gemini_reject_keeps_rule_safety(self):
        """Gemini 가 거부하면 매수 취소 (응답은 가짜)."""
        from unittest import mock
        from agents import coordinator
        cfg = AgentConfig()
        cfg.llm_provider_pref, cfg.gemini_api_key = "gemini", "g"
        c = Candidate("KRW-X", 1, 0, 0, opinions=[Opinion(n, 0.8, "") for n in ("Trend", "VWAP", "Volume")])
        fake = '{"decisions":[{"ticker":"KRW-X","approve":false,"reason":"과열"}]}'
        with mock.patch.object(coordinator, "_call_gemini", return_value=fake):
            out = coordinator.decide_all([c], cfg)
        self.assertEqual(out[0].decision, "HOLD")
        self.assertIn("Gemini 거부", out[0].decision_reason)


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


if __name__ == "__main__":
    unittest.main()
