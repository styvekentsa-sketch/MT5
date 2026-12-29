"""
Explication déterministe d'un setup (portée de analyste_adaptatif) : elle ne cite, sous la forme
[CODE], que des critères réellement évalués ET satisfaits. `check()` contrôle cette correspondance :
une explication qui citerait un critère non satisfait (ou inconnu) bloque le setup.

Codes : C = stratégie (contexte, déclencheur, entrée), D = qualité des données, V = vérificateur
indépendant. Aucune probabilité n'est affichée : aucun modèle calibré n'existe (« non estimable »).
Un futur module LLM pourra reformuler ce texte, jamais modifier un prix, une taille ou un critère.
"""

from __future__ import annotations

import re

from models.schemas import Side, TradingSetup

_CODE = re.compile(r"\[([A-Z]\d+)\]")
PROBABILITY_NOTE = "Probabilité : non estimable (aucun modèle calibré)."


def _criterion_line(code: str, label: str, value, threshold) -> str:
    detail = ""
    if value is not None and threshold is not None:
        detail = f" (valeur {value}, seuil {threshold})"
    elif value is not None:
        detail = f" ({value})"
    return f"  [{code}] {label}{detail}"


def explain(setup: TradingSetup) -> str:
    """Texte stable pour un même setup : mêmes entrées, même explication."""
    side = "Achat" if setup.side == Side.BUY else "Vente"
    lines = [f"{side} {setup.symbol} — {setup.style.value} — stratégie {setup.strategy} — régime {setup.regime.value}"]
    passed = [c for c in setup.criteria if c.passed]
    pending = [c for c in setup.criteria if not c.passed]
    if passed:
        lines.append("Critères satisfaits :")
        lines += [_criterion_line(c.code, c.label, c.value, c.threshold) for c in passed]
    if pending:                                      # codes hors crochets : jamais cités comme satisfaits
        lines.append("Critères non satisfaits : " + " ; ".join(f"{c.label} ({c.code})" for c in pending))
    plan = f"Plan : entrée {setup.entry_price:.6g}, stop {setup.stop_loss:.6g}"
    if setup.take_profit is not None:
        plan += f", objectif {setup.take_profit:.6g}"
    if setup.net_reward_risk is not None:
        plan += f", ratio net estimé {setup.net_reward_risk:.2f}"
    if setup.volume:
        plan += f", taille {setup.volume:g}, perte prévue {setup.risk_amount:.2f} ({setup.risk_pct:.2f} %)"
    lines.append(plan + ".")
    if setup.expires_at is not None:
        lines.append(f"Expiration : {setup.expires_at:%Y-%m-%d %H:%M} UTC.")
    lines.append("Arguments défavorables : " + ("; ".join(setup.notes) if setup.notes else "aucun détecté par les règles"))
    lines.append(PROBABILITY_NOTE)
    return "\n".join(lines)


def check(setup: TradingSetup) -> list[str]:
    """Motifs de blocage : explication absente, sans critère cité, ou citant un critère non satisfait."""
    if not setup.criteria:
        return []                                    # stratégie sans critères codés : rien à contrôler
    if not setup.explanation:
        return ["explication absente"]
    passed = {c.code for c in setup.criteria if c.passed}
    cited = set(_CODE.findall(setup.explanation))
    if not cited:
        return ["explication sans critère cité"]
    if cited - passed:
        return ["explication citant des critères non satisfaits : " + ", ".join(sorted(cited - passed))]
    return []
