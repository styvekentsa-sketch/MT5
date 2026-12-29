"""
Contrôle de qualité des données avant toute proposition (porté de analyste_adaptatif, section 6).

État explicite pour chaque analyse :
  - opérationnel   : aucune anomalie, une proposition est possible
  - dégradé        : anomalie sur les bougies (manquantes, dupliquées, désordonnées, prix
                     incohérents) : la proposition est bloquée, le motif est affiché
  - indisponible   : aucune bougie reçue du broker

Le prix exécutable et le diagnostic du broker (tick périmé, marché fermé, spread et sa médiane
60 minutes) restent contrôlés par le vérificateur indépendant (risk/verifier.py) : ce module ne le
duplique pas, il contrôle ce que les stratégies consomment, les bougies clôturées.

Utilisé par strategies/base.py (setups) : identique en direct et en backtest.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import numpy as np
import pandas as pd


class DataStatus(str, Enum):
    OPERATIONAL = "opérationnel"
    DEGRADED = "dégradé"
    UNAVAILABLE = "indisponible"


@dataclass(frozen=True)
class QualityReport:
    status: DataStatus
    reasons: tuple[str, ...] = ()

    @property
    def operational(self) -> bool:
        return self.status == DataStatus.OPERATIONAL

    @property
    def summary(self) -> str:
        return self.status.value if self.operational else f"{self.status.value} : {'; '.join(self.reasons)}"


def check_bars(df: pd.DataFrame | None, needed: int, label: str) -> list[str]:
    """Anomalies d'une série de bougies clôturées (liste vide si elle est exploitable)."""
    if df is None or len(df) < needed:
        return [f"{label} : {0 if df is None else len(df)} bougies clôturées < {needed} nécessaires"]
    reasons: list[str] = []
    if df.index.has_duplicates:
        reasons.append(f"{label} : horodatages dupliqués")
    if not df.index.is_monotonic_increasing:
        reasons.append(f"{label} : horodatages non croissants")
    o, h, low, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    with np.errstate(invalid="ignore"):
        bad = ~np.isfinite(o + h + low + c) | (h < np.maximum(o, c)) | (low > np.minimum(o, c)) | (low <= 0)
    if bad.any():
        reasons.append(f"{label} : {int(bad.sum())} bougie(s) aux prix incohérents")
    return reasons


def assess(data: dict[str, pd.DataFrame], needed: dict[str, int]) -> QualityReport:
    """
    Qualité des bougies `data` (timeframe -> bougies clôturées) au regard du nombre minimal
    `needed` par timeframe. Indisponible : aucune bougie sur aucun timeframe ; dégradé : anomalie.
    """
    if needed and all(data.get(tf) is None or len(data[tf]) == 0 for tf in needed):
        return QualityReport(DataStatus.UNAVAILABLE, ("aucune bougie reçue du broker",))
    reasons = [r for tf, n in needed.items() for r in check_bars(data.get(tf), n, tf)]
    return QualityReport(DataStatus.DEGRADED, tuple(reasons)) if reasons else QualityReport(DataStatus.OPERATIONAL)
