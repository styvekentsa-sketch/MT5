"""
Stratégie C - Rejet de range (achat sur la borne basse ; la vente sur la borne haute est le
symétrique exact, calculé sur la série miroir par strategies/base.py).

Conditions (timeframe du signal, H1 par défaut, bougies clôturées) :
  1. Contexte, évalué AVANT le balayage : ADX <= 20 et range B / H, soit validé par le détecteur
     causal, soit, à défaut, enveloppe des pivots confirmés des 72 dernières bougies (largeur
     >= 2 ATR, clôture à l'intérieur) ; dans les deux cas au moins 2 contacts sur chaque borne
     (pivots confirmés dans les 20 % extrêmes du range). Le détecteur n'exige que l'alignement des
     DEUX derniers sommets / creux : l'enveloppe reconnaît aussi un range aux pivots irréguliers.
  2. Balayage : une bougie dont le plus bas passe sous la borne basse B (contact avec les 20 %
     inférieurs du range, puis au-delà)
  3. Réintégration : une clôture revenue au-dessus de B au plus tard 3 bougies après le balayage
  4. Confirmation : la dernière bougie clôturée (la bougie de réintégration ou la suivante) est
     haussière et clôture dans le tiers supérieur de son amplitude
Plan :
  - entrée   : premier Ask après la confirmation, refusé s'il s'écarte de plus de 0.20 ATR de la
               clôture de confirmation
  - stop     : extrême du balayage - b, avec b = max(0.10 ATR, 2 spreads, 1 tick)
  - objectif : borne opposée H - b
  - rejet automatique (INVALIDÉ) si le ratio net estimé (gain net / perte prévue) est < 3
Surveillance : range valide, sans confirmation, et dernière clôture dans le tiers bas du range
(ou sous B de moins de 0.5 ATR : balayage en cours). Niveaux indicatifs : entrée B, stop
B - 0.5 ATR - b (balayage supposé), objectif H - b ; aucun ordre possible avant la confirmation.
"""

from __future__ import annotations

import pandas as pd

from core.regime_detector import ADX_RANGE, RANGE_MIN_WIDTH_ATR, WARMUP_BARS, RegimeReading, confirmed_pivots, detect_regime
from models.schemas import Criterion, MarketRegime, SetupStatus, Side, TradingStyle
from strategies.base import (
    ENTRY_MAX_DRIFT_ATR,
    MIN_NET_REWARD_RISK,
    BaseStrategy,
    BuyPlan,
    Quote,
    net_reward_risk,
    protection_margin,
)

EDGE_ZONE = 0.20                     # 20 % extrêmes du range
MIN_CONTACTS = 2
MAX_REINTEGRATION_BARS = 3
CLOSE_IN_TOP = 2 / 3                 # clôture dans le tiers supérieur de la bougie
RANGE_LOOKBACK_BARS = 72             # enveloppe des pivots : 3 jours en H1
APPROACH_ZONE = 1 / 3                # surveillance : clôture dans le tiers bas du range
SWEEP_ALLOWANCE_ATR = 0.5            # surveillance : balayage supposé sous B (stop indicatif)
NO_RANGE_REGIMES = (MarketRegime.SHOCK, MarketRegime.TREND_UP, MarketRegime.TREND_DOWN, MarketRegime.UNKNOWN)


def range_context(df: pd.DataFrame, reading: RegimeReading) -> tuple[float, float, int, int] | None:
    """
    (borne basse, borne haute, contacts bas, contacts haut) du range à la clôture de `df`, ou None.
    Bornes du détecteur si elles sont validées, sinon enveloppe des pivots des RANGE_LOOKBACK_BARS
    dernières bougies ; ADX <= ADX_RANGE et au moins MIN_CONTACTS contacts par borne exigés.
    """
    if reading.regime in NO_RANGE_REGIMES or not reading.atr or reading.adx is None or reading.adx > ADX_RANGE:
        return None
    pivots = confirmed_pivots(df)
    if reading.regime == MarketRegime.RANGE and reading.range_bounds is not None:
        low_bound, high_bound = reading.range_bounds
    else:
        recent = [p for p in pivots if p.position >= len(df) - RANGE_LOOKBACK_BARS]
        highs = [p.price for p in recent if p.kind == "high"]
        lows = [p.price for p in recent if p.kind == "low"]
        if len(highs) < MIN_CONTACTS or len(lows) < MIN_CONTACTS:
            return None
        low_bound, high_bound = min(lows), max(highs)
        close = float(df["close"].iloc[-1])
        if high_bound - low_bound < RANGE_MIN_WIDTH_ATR * reading.atr or not low_bound <= close <= high_bound:
            return None
        pivots = recent
    width = high_bound - low_bound
    low_contacts = sum(p.kind == "low" and p.price <= low_bound + EDGE_ZONE * width for p in pivots)
    high_contacts = sum(p.kind == "high" and p.price >= high_bound - EDGE_ZONE * width for p in pivots)
    if low_contacts < MIN_CONTACTS or high_contacts < MIN_CONTACTS:
        return None
    return low_bound, high_bound, low_contacts, high_contacts


def context_criteria(tf: str, reading: RegimeReading, low_contacts: int, high_contacts: int) -> tuple[Criterion, ...]:
    return (
        Criterion(code="C1", label=f"range validé en {tf} (ADX faible, largeur >= {RANGE_MIN_WIDTH_ATR:g} ATR)",
                  passed=True, value=round(reading.adx or 0.0, 1), threshold=ADX_RANGE),
        Criterion(code="C2", label=f"au moins {MIN_CONTACTS} contacts sur chaque borne", passed=True,
                  value=min(low_contacts, high_contacts), threshold=MIN_CONTACTS),
    )


class RangeRejectionStrategy(BaseStrategy):
    name = "range_rejet"
    style = TradingStyle.DAY
    bars = 400
    validity_bars = 1

    def __init__(self, timeframe: str = "H1", style: TradingStyle = TradingStyle.DAY) -> None:
        self.timeframes = (timeframe,)
        self.style = style

    def plan_buy(self, data: dict[str, pd.DataFrame], quote: Quote | None) -> BuyPlan | None:
        df = data.get(self.timeframes[0], pd.DataFrame())
        n = len(df)
        if n < WARMUP_BARS + MAX_REINTEGRATION_BARS + 2:
            return None

        # 4. Confirmation : dernière bougie haussière, clôture dans son tiers supérieur
        last = df.iloc[-1]
        amplitude = float(last["high"] - last["low"])
        confirmed = (last["close"] > last["open"] and amplitude > 0
                     and float(last["close"] - last["low"]) >= CLOSE_IN_TOP * amplitude)
        confirm = n - 1

        # Balayage le plus récent compatible : réintégration <= 3 bougies, confirmation = réintégration ou suivante
        for sweep in range(confirm, max(confirm - MAX_REINTEGRATION_BARS - 1, WARMUP_BARS) - 1, -1):
            if not confirmed:
                break
            reading = detect_regime(df.iloc[:sweep])                 # contexte d'avant le balayage
            context = range_context(df.iloc[:sweep], reading)
            if context is None:
                continue
            low_bound, high_bound, low_contacts, high_contacts = context
            if float(df["low"].iloc[sweep]) >= low_bound:
                continue                                             # pas de balayage de la borne basse
            closes = df["close"].iloc[sweep:min(sweep + MAX_REINTEGRATION_BARS, confirm) + 1]
            back = [i for i, close in enumerate(closes) if close > low_bound]
            if not back:
                continue
            reintegration = sweep + back[0]
            if not reintegration <= confirm <= reintegration + 1:
                continue
            return self._plan(df, sweep, confirm, reading, low_bound, high_bound, low_contacts, high_contacts, quote)
        return self._watch(df, quote)

    def _watch(self, df: pd.DataFrame, quote: Quote | None) -> BuyPlan | None:
        """Surveillance : range valide et prix revenu près de la borne basse, en attente du balayage."""
        reading = detect_regime(df)
        context = range_context(df, reading)
        if context is None:
            return None
        low_bound, high_bound, low_contacts, high_contacts = context
        atr, width = reading.atr, high_bound - low_bound
        close = float(df["close"].iloc[-1])
        position = (close - low_bound) / width
        if position > APPROACH_ZONE or close < low_bound - SWEEP_ALLOWANCE_ATR * atr:
            return None
        spread = quote.spread if quote else 0.0
        margin = protection_margin(atr, spread, quote.tick_size if quote else 0.0)
        entry, stop, take_profit = low_bound, low_bound - SWEEP_ALLOWANCE_ATR * atr - margin, high_bound - margin
        ratio = net_reward_risk(Side.BUY, entry, stop, take_profit, spread)
        status = SetupStatus.WATCHING if ratio >= MIN_NET_REWARD_RISK - 1e-6 else SetupStatus.INVALIDATED
        notes = ["niveaux indicatifs : stop calculé pour un balayage supposé de "
                 f"{SWEEP_ALLOWANCE_ATR:g} ATR, recalculé à la confirmation"]
        if status == SetupStatus.INVALIDATED:
            notes.append(f"rejet automatique : ratio net estimé {ratio:.2f} < {MIN_NET_REWARD_RISK:g}")
        where = "sous la borne {borne} (balayage en cours)" if close < low_bound else \
            f"dans le tiers {{bas}} du range ({position:.0%} de la largeur)"
        reason = (f"Range validé (ADX {reading.adx:.0f}, {low_contacts} contacts {{bas}} / {high_contacts} {{haut}}) ; "
                  f"prix {where} ; attente du balayage de la borne {{borne}} puis d'une bougie {{bougie}} "
                  "clôturant dans son tiers {tiers}")
        criteria = context_criteria(self.timeframes[0], reading, low_contacts, high_contacts) + (
            Criterion(code="C3", label="balayage de la borne {borne} puis réintégration", passed=False),
            Criterion(code="C5", label="bougie {bougie} clôturant dans son tiers {tiers}", passed=False),
        )
        levels = (("borne_basse", low_bound), ("borne_haute", high_bound))
        indicators = (("atr", atr), ("marge_b", margin), ("adx", reading.adx or 0.0),
                      ("contacts_bas", float(low_contacts)), ("contacts_haut", float(high_contacts)),
                      ("position_range", round(position, 3)))
        return BuyPlan(status, entry, stop, take_profit, ratio, MarketRegime.RANGE, reason, tuple(notes), levels,
                       indicators, criteria)

    def _plan(self, df: pd.DataFrame, sweep: int, confirm: int, reading, low_bound: float, high_bound: float,
              low_contacts: int, high_contacts: int, quote: Quote | None) -> BuyPlan | None:
        atr = reading.atr
        sweep_low = float(df["low"].iloc[sweep:confirm + 1].min())
        confirm_close = float(df["close"].iloc[confirm])
        spread = quote.spread if quote else 0.0
        margin = protection_margin(atr, spread, quote.tick_size if quote else 0.0)
        stop = sweep_low - margin
        take_profit = high_bound - margin
        entry = quote.entry(Side.BUY) if quote else confirm_close
        if not stop < entry < take_profit:
            return None
        ratio = net_reward_risk(Side.BUY, entry, stop, take_profit, spread)
        levels = (("borne_basse", low_bound), ("borne_haute", high_bound), ("extrême_balayage", sweep_low),
                  ("clôture_confirmation", confirm_close))
        indicators = (("atr", atr), ("marge_b", margin), ("adx", reading.adx or 0.0),
                      ("contacts_bas", float(low_contacts)), ("contacts_haut", float(high_contacts)))
        reason = (f"Range validé (ADX {reading.adx:.0f}, {low_contacts} contacts {{bas}} / {high_contacts} {{haut}}) ; "
                  f"balayage de la borne {{borne}}, réintégration en {confirm - sweep} bougie(s), "
                  "bougie {bougie} clôturant dans son tiers {tiers}")
        notes: list[str] = []
        status = SetupStatus.READY
        if quote is None:
            status = SetupStatus.WATCHING
            notes.append("prix exécutable indisponible : entrée estimée à la clôture de confirmation")
        elif abs(entry - confirm_close) > ENTRY_MAX_DRIFT_ATR * atr:
            status = SetupStatus.INVALIDATED
            notes.append(f"entrée refusée : prix à {abs(entry - confirm_close) / atr:.2f} ATR de la clôture de "
                         f"confirmation (maximum {ENTRY_MAX_DRIFT_ATR:g})")
        if ratio < MIN_NET_REWARD_RISK - 1e-6:                  # tolérance virgule flottante
            status = SetupStatus.INVALIDATED
            notes.append(f"rejet automatique : ratio net estimé {ratio:.2f} < {MIN_NET_REWARD_RISK:g}")
        drift = abs(entry - confirm_close) / atr
        criteria = context_criteria(self.timeframes[0], reading, low_contacts, high_contacts) + (
            Criterion(code="C3", label="balayage de la borne {borne} puis réintégration", passed=True),
            Criterion(code="C4", label=f"réintégration en {MAX_REINTEGRATION_BARS} bougies au plus", passed=True,
                      value=confirm - sweep, threshold=MAX_REINTEGRATION_BARS),
            Criterion(code="C5", label="bougie {bougie} clôturant dans son tiers {tiers}", passed=True),
        )
        if quote is not None:
            criteria += (Criterion(code="C6", label="entrée proche de la clôture de confirmation",
                                   passed=drift <= ENTRY_MAX_DRIFT_ATR, value=round(drift, 2),
                                   threshold=ENTRY_MAX_DRIFT_ATR),)
        return BuyPlan(status, entry, stop, take_profit, ratio, MarketRegime.RANGE, reason, tuple(notes), levels,
                       indicators, criteria)
