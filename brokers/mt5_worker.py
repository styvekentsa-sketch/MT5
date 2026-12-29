"""
Processus dédié aux appels MetaTrader5 (lancé par brokers.mt5_proxy, jamais importé par le bot).

Le module MetaTrader5 garde le GIL pendant ses appels : exécutés dans le processus du bot, un
appel lent (téléchargement d'historique, terminal qui rame) gèle tous les threads Python, API
comprise. Ici, il ne gèle que ce processus ; le bot attend la réponse sur un pipe, GIL relâché.

Protocole sur stdin / stdout : trames [longueur sur 4 octets][pickle].
  requête : (nom_de_fonction, args, kwargs)
  réponse : ("ok", résultat portable) ou ("err", nom_de_l_exception, message)
Les structures MT5 (AccountInfo, Tick...) ne sont pas picklables : elles sont envoyées sous la
forme ("__mt5_record__", nom_du_type, champs, valeurs) et reconstruites côté bot.

Fichier autonome (exécuté par son chemin) : n'importe rien du projet.
"""

from __future__ import annotations

import os
import pickle
import struct
import sys
from typing import Any, BinaryIO

RECORD_TAG = "__mt5_record__"
_HEADER = struct.Struct("<I")


def to_portable(value: Any) -> Any:
    """Convertit récursivement les structures MT5 (types C non picklables) en tuples simples."""
    if hasattr(value, "_asdict"):
        fields = tuple(value._asdict())
        return (RECORD_TAG, type(value).__name__, fields, tuple(to_portable(getattr(value, f)) for f in fields))
    if isinstance(value, tuple):
        return tuple(to_portable(v) for v in value)
    if isinstance(value, list):
        return [to_portable(v) for v in value]
    if isinstance(value, dict):
        return {k: to_portable(v) for k, v in value.items()}
    return value                               # None, nombres, chaînes, tableaux numpy (picklables)


def read_frame(stream: BinaryIO) -> Any | None:
    """Lit une trame ; None en fin de flux (processus parent arrêté)."""
    header = stream.read(_HEADER.size)
    if len(header) < _HEADER.size:
        return None
    (size,) = _HEADER.unpack(header)
    payload = stream.read(size)
    if len(payload) < size:
        return None
    return pickle.loads(payload)


def write_frame(stream: BinaryIO, message: Any) -> None:
    payload = pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL)
    stream.write(_HEADER.pack(len(payload)) + payload)
    stream.flush()


def serve(requests: BinaryIO, replies: BinaryIO) -> None:
    """Boucle requête / réponse jusqu'à la fermeture du flux d'entrée."""
    import MetaTrader5 as mt5

    while (request := read_frame(requests)) is not None:
        name, args, kwargs = request
        try:
            reply = ("ok", to_portable(getattr(mt5, name)(*args, **kwargs)))
        except Exception as exc:               # mauvais arguments... : relancée côté bot
            reply = ("err", type(exc).__name__, str(exc))
        write_frame(replies, reply)
    mt5.shutdown()


def main() -> None:
    # stdout est réservé au protocole : tout print() parasite part sur stderr
    replies = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    sys.stdout = sys.stderr
    serve(sys.stdin.buffer, replies)


if __name__ == "__main__":
    main()
