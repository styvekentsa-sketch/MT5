"""
Modules portés de analyste_adaptatif : qualité des données, critères codés et explication
déterministe contrôlée, vérificateur renforcé, journal des setups, calendrier CSV utilisateur.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from brokers.models import Tick
from config.settings import settings
from core import news_pipeline as npl
from core.data_quality import DataStatus, assess, check_bars
from core.engine import TradingEngine
from models.schemas import Criterion, MarketRegime, SetupStatus, Side, TradingSetup, TradingStyle
from risk.verifier import verify_order
from strategies import explainer
from strategies.base import BaseStrategy, BuyPlan, Quote, mirror_frame, mirror_quote
from strategies.pullback import PullbackStrategy
from tests.conftest import TEST_API_KEY
from tests.fakes import FakeBroker
from tests.test_strategies import NOW, _context, _pullback, _trigger
from utils.database import get_database


def _bars(n: int = 40, start: str = "2026-11-02") -> pd.DataFrame:
    close = 1.10 + 0.0001 * np.arange(n)
    return pd.DataFrame({"open": close, "high": close + 0.0002, "low": close - 0.0002, "close": close},
                        index=pd.date_range(start, periods=n, freq="h", tz="UTC"))


def _setup(**changes) -> TradingSetup:
    base = dict(symbol="EURUSD", side=Side.BUY, style=TradingStyle.DAY, strategy="pullback",
                regime=MarketRegime.TREND_UP, entry_price=1.1000, stop_loss=1.0980, take_profit=1.1070,
                status=SetupStatus.WATCHING, created_at=NOW, expires_at=NOW + timedelta(hours=2))
    return TradingSetup(**{**base, **changes})


# ----------------------------------------------------------------- qualité des données

def test_clean_bars_are_operational():
    assert check_bars(_bars(), 30, "H1") == []
    assert assess({"H1": _bars()}, {"H1": 30}).status == DataStatus.OPERATIONAL


def test_bar_anomalies_are_reported():
    df = _bars()
    assert "30 nécessaires" in check_bars(df.iloc[:10], 30, "H1")[0]
    assert any("dupliqués" in r for r in check_bars(pd.concat([df, df.iloc[[-1]]]), 30, "H1"))
    assert any("non croissants" in r for r in check_bars(df.iloc[::-1], 30, "H1"))
    broken = df.copy()
    broken.iloc[5, broken.columns.get_loc("high")] = 1.0            # plus haut sous l'ouverture
    broken.iloc[6, broken.columns.get_loc("close")] = np.nan
    assert "2 bougie(s) aux prix incohérents" in check_bars(broken, 30, "H1")[0]


def test_quality_status_unavailable_without_any_bar_and_degraded_on_anomaly():
    assert assess({"H1": pd.DataFrame()}, {"H1": 30}).status == DataStatus.UNAVAILABLE
    report = assess({"H1": _bars(), "M15": _bars(5)}, {"H1": 30, "M15": 30})
    assert report.status == DataStatus.DEGRADED and report.summary.startswith("dégradé : M15")


class _ReadyStrategy(BaseStrategy):
    name = "ready"

    def plan_buy(self, data, quote):
        return BuyPlan(SetupStatus.READY, 1.1000, 1.0980, 1.1070, 3.4, MarketRegime.TREND_UP, "test",
                       criteria=(Criterion(code="C1", label="tendance {tendance}", passed=True),))


def test_ready_setup_blocked_when_data_degraded():
    df = _bars()
    duplicated = pd.concat([df, df.iloc[[-1]]])
    setup = _ReadyStrategy().evaluate("EURUSD", {"H1": duplicated}, NOW, None, FakeBroker())
    assert setup.status == SetupStatus.INVALIDATED and "qualité des données dégradé" in setup.notes[-1]
    d1 = next(c for c in setup.criteria if c.code == "D1")
    assert not d1.passed and setup.data_quality.startswith("dégradé")


# ----------------------------------------------------------------- critères et explication

def test_pullback_ready_setup_carries_coded_criteria():
    setup, *_ = _pullback()
    assert setup.status == SetupStatus.READY
    assert [c.code for c in setup.criteria] == ["C1", "C2", "C3", "C4", "C5", "C6"]
    assert all(c.passed for c in setup.criteria)
    c6 = setup.criteria[-1]
    assert c6.threshold == 0.2 and 0 <= c6.value <= 0.2


def test_pullback_waiting_setup_has_unmet_trigger_criterion():
    waiting, *_ = _pullback(trig=_trigger(_context(), broken=False))
    c5 = next(c for c in waiting.criteria if c.code == "C5")
    assert waiting.status == SetupStatus.WATCHING and not c5.passed


def test_sell_criteria_use_mirrored_words():
    buy, ctx, trig, quote = _pullback()
    k = 10.0
    sell = PullbackStrategy().find_setup("EURUSD", {"H1": mirror_frame(ctx, k), "M15": mirror_frame(trig, k)}, NOW,
                                         mirror_quote(quote, k))
    labels = {c.code: c.label for c in sell.criteria}
    assert "baissière" in labels["C1"] and "creux confirmé cassé" in labels["C2"]
    assert "sommet structurel intact" in labels["C4"] and "au-dessus" in labels["C4"]


def test_explanation_cites_only_passed_criteria():
    setup = _setup(criteria=[Criterion(code="C1", label="tendance haussière", passed=True, value=31.0),
                             Criterion(code="C5", label="cassure du sommet", passed=False)])
    text = explainer.explain(setup)
    assert "[C1] tendance haussière (31.0)" in text and "[C5]" not in text and "cassure du sommet (C5)" in text
    assert "non estimable" in text
    assert explainer.check(setup.model_copy(update={"explanation": text})) == []


def test_explanation_check_blocks_unmet_or_missing_citations():
    criteria = [Criterion(code="C1", label="a", passed=True), Criterion(code="C2", label="b", passed=False)]
    setup = _setup(criteria=criteria)
    assert explainer.check(setup) == ["explication absente"]
    assert explainer.check(setup.model_copy(update={"explanation": "rien"})) == ["explication sans critère cité"]
    assert "C2" in explainer.check(setup.model_copy(update={"explanation": "[C1] [C2]"}))[0]
    assert explainer.check(_setup()) == []                        # stratégie sans critères : rien à contrôler


@pytest.fixture
def full_broker(account, eurusd_specs):
    broker = FakeBroker()
    broker.account = account
    broker.specs = {"EURUSD": eurusd_specs}
    broker.profit_fn = lambda side, symbol, volume, o, c: round((c - o if side == "BUY" else o - c) / 0.00001 * volume, 2)
    broker.margin_fn = lambda *a: 100.0
    return broker


def test_full_evaluation_adds_quality_risk_and_verifier_criteria(full_broker):
    setup, ctx, trig, quote = _pullback()
    full_broker.ticks = {"EURUSD": Tick("EURUSD", quote.bid, quote.ask, 0.0, 2, NOW)}
    quiet = npl.NewsPipeline([npl.SimulatedCalendarProvider([])], minutes_before=30, minutes_after=15, cache_seconds=0)
    result = PullbackStrategy().evaluate("EURUSD", {"H1": ctx, "M15": trig}, NOW, quote, full_broker, news=quiet)
    codes = {c.code for c in result.criteria}
    assert {"C1", "C6", "D1", "R1", "V0", "V1", "V7", "V8"} <= codes
    assert result.data_quality == "opérationnel"
    assert "[C1]" in result.explanation and explainer.check(result) == []
    if result.status == SetupStatus.READY:
        assert all(c.passed for c in result.criteria)
    else:                                                          # refus motivé : critère non satisfait affiché
        assert any(not c.passed for c in result.criteria) and result.notes


# ----------------------------------------------------------------- vérificateur renforcé

def test_verifier_rejects_incoherent_direction(full_broker):
    full_broker.ticks = {"EURUSD": Tick("EURUSD", 1.10000, 1.10002, 0.0, 2, datetime.now(timezone.utc))}
    verdict = verify_order("EURUSD", "BUY", 1.10002, 1.10500, 1.12000, full_broker)
    assert not verdict.approved and not verdict.checks["direction"]
    assert "incohérence de direction" in verdict.reason


def test_verifier_rejects_levels_inside_broker_stops_level(full_broker):
    full_broker.ticks = {"EURUSD": Tick("EURUSD", 1.10000, 1.10002, 0.0, 2, datetime.now(timezone.utc))}
    # stops level 10 points = 0.00010 : stop à 5 points de l'entrée
    verdict = verify_order("EURUSD", "BUY", 1.10002, 1.09997, 1.10500, full_broker)
    assert not verdict.checks["distance_broker"] and "distance minimale du broker" in verdict.reason


# ----------------------------------------------------------------- journal des setups

def test_journal_follows_one_setup_through_its_transitions():
    db = get_database()
    first = _setup()
    journal_id = db.record_setup(first, NOW)
    assert db.record_setup(_setup(), NOW + timedelta(minutes=1)) == journal_id        # même setup : pas de doublon
    db.record_setup(_setup(status=SetupStatus.READY), NOW + timedelta(minutes=2))
    db.record_setup(_setup(status=SetupStatus.INVALIDATED, notes=["vérificateur indépendant : spread"]),
                    NOW + timedelta(minutes=3))
    items, total = db.list_setup_journal()
    assert total == 1 and items[0]["status"] == "invalidé" and items[0]["id"] == first.id
    steps = [(t["from_status"], t["to_status"]) for t in db.setup_transitions(journal_id)]
    assert steps == [(None, "surveillance"), ("surveillance", "prêt"), ("prêt", "invalidé")]


def test_journal_deduplicates_repeated_refusals_but_keeps_new_ones():
    db = get_database()
    refused = _setup(status=SetupStatus.INVALIDATED, notes=["risque : exposition"])
    db.record_setup(refused, NOW)
    db.record_setup(_setup(status=SetupStatus.INVALIDATED, notes=["risque : exposition"]), NOW + timedelta(minutes=1))
    assert db.list_setup_journal()[1] == 1
    db.record_setup(_setup(status=SetupStatus.INVALIDATED, notes=["qualité des données dégradé"]),
                    NOW + timedelta(minutes=2))
    assert db.list_setup_journal()[1] == 2
    assert db.record_setup(_setup(status=SetupStatus.EXPIRED), NOW) is None or db.list_setup_journal()[1] == 2


def test_journal_expires_open_setups_after_validity():
    db = get_database()
    journal_id = db.record_setup(_setup(expires_at=NOW + timedelta(minutes=30)), NOW)
    assert db.expire_setups(NOW + timedelta(hours=1)) == 1
    assert db.list_setup_journal(status="expiré")[1] == 1
    assert db.setup_transitions(journal_id)[-1]["reason"] == "validité dépassée"


def test_live_analysis_is_journaled():
    class Watching(BaseStrategy):
        name = "watch"

        def plan_buy(self, data, quote):
            return BuyPlan(SetupStatus.WATCHING, 1.1000, 1.0980, 1.1070, 3.4, MarketRegime.TREND_UP, "attente")

    broker = FakeBroker()
    broker.bars = _bars()
    Watching().analyze(broker, "EURUSD", NOW)
    items, total = get_database().list_setup_journal(symbol="EURUSD")
    assert total >= 1 and items[0]["strategy"] == "watch" and items[0]["explanation"]


def test_journal_api_route(account, eurusd_specs, eurusd_tick):
    get_database().record_setup(_setup(), NOW)
    broker = FakeBroker()
    broker.account, broker.specs, broker.ticks = account, {"EURUSD": eurusd_specs}, {"EURUSD": eurusd_tick}
    client = TestClient(create_app(TradingEngine(symbols=["EURUSD"], broker=broker)))
    headers = {"X-API-Key": TEST_API_KEY}
    body = client.get("/api/analysis/journal", headers=headers, params={"status": "surveillance"}).json()
    assert body["total"] == 1 and body["items"][0]["symbol"] == "EURUSD"
    transitions = client.get(f"/api/analysis/journal/{body['items'][0]['id']}/transitions", headers=headers).json()
    assert transitions["transitions"][0]["to_status"] == "surveillance"
    assert client.get("/api/analysis/journal", headers=headers, params={"status": "inconnu"}).status_code == 422


# ----------------------------------------------------------------- calendrier CSV

CSV_HEADER = "title,currency,impact,scheduled_at_utc,consensus,actual,previous\n"


def test_csv_calendar_reads_valid_rows_and_skips_invalid(tmp_path):
    path = tmp_path / "calendar.csv"
    path.write_text(CSV_HEADER + "Non-Farm Employment Change,USD,high,2026-11-06T13:30:00Z,180K,,150K\n"
                    "Ligne cassée,USD,énorme,2026-11-06T13:30:00Z,,,\n"
                    "Taux BCE,eur,forte,2026-11-07T12:15:00,,,\n", encoding="utf-8")
    events = npl.CsvCalendarProvider(path).fetch()
    assert [(e.title, e.currency, e.importance) for e in events] == [
        ("Non-Farm Employment Change", "USD", npl.Importance.HIGH), ("Taux BCE", "EUR", npl.Importance.HIGH)]
    assert events[0].consensus == "180K" and events[0].actual is None and events[1].time.tzinfo is not None


def test_csv_calendar_errors_make_the_source_unavailable(tmp_path):
    with pytest.raises(FileNotFoundError):
        npl.CsvCalendarProvider(tmp_path / "absent.csv").fetch()
    bad = tmp_path / "bad.csv"
    bad.write_text("title,currency\nx,USD\n", encoding="utf-8")
    with pytest.raises(ValueError, match="colonnes manquantes"):
        npl.CsvCalendarProvider(bad).fetch()


def test_csv_calendar_blocks_setups_through_the_pipeline(tmp_path, monkeypatch):
    path = tmp_path / "calendar.csv"
    soon = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    path.write_text(CSV_HEADER + f"Réunion Fed,USD,high,{soon},,,\n", encoding="utf-8")
    monkeypatch.setattr(npl, "settings", replace(settings, news=replace(settings.news, calendar_csv=path)))
    providers = npl.build_providers()
    assert any(isinstance(p, npl.CsvCalendarProvider) for p in providers)
    pipeline = npl.NewsPipeline([npl.CsvCalendarProvider(path)], minutes_before=30, minutes_after=15, cache_seconds=0)
    assert pipeline.safety_check("EURUSD") is not None
