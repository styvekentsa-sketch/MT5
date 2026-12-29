"""
Remplaçant du module MetaTrader5 qui exécute les appels dans un processus séparé.

Pourquoi : MetaTrader5 garde le GIL pendant ses appels. Dans le processus du bot, un appel lent
(premier téléchargement d'historique, terminal surchargé) gelait tous les threads Python : l'API
du dashboard ne répondait plus, même sur /docs. Les appels passent maintenant par
brokers/mt5_worker.py ; le bot attend la réponse sur un pipe, ce qui relâche le GIL, et l'API
reste disponible pendant que MT5 travaille.

Délai maximal : un appel sans réponse après MT5_CALL_TIMEOUT_SECONDS (connexion : au moins
MT5_TIMEOUT_MS + 30 s) est abandonné. Le processus dédié, bloqué, est tué ; l'appel renvoie None
comme un échec MT5 et le last_error() suivant renvoie le code -10005 (délai dépassé). Le processus
est relancé à l'appel suivant et la reconnexion automatique du client rétablit la session.

Usage (transparent pour brokers.mt5_client) :
    from brokers.mt5_proxy import mt5
    mt5.initialize(...)          # exécuté dans le processus dédié
    mt5.TIMEFRAME_M15            # constante lue localement, sans aller-retour

Les structures MT5 (AccountInfo, Tick, SymbolInfo...) reviennent sous forme de namedtuples aux
mêmes champs : accès par attribut, _asdict() et indexation fonctionnent comme avant.
"""

from __future__ import annotations

import atexit
import builtins
import collections
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import MetaTrader5 as _real_mt5             # constantes uniquement : importer n'ouvre aucune connexion

from brokers.mt5_worker import RECORD_TAG, read_frame, write_frame
from utils.logger import get_logger

log = get_logger(__name__)

WORKER_SCRIPT = Path(__file__).with_name("mt5_worker.py")
WORKER_STOP_TIMEOUT_SECONDS = 5
CONNECT_FUNCTIONS = frozenset({"initialize", "login"})
# Codes renvoyés par last_error() après un appel abandonné (mêmes codes que MetaTrader5)
TIMEOUT_ERROR = (-10005, "IPC timeout : appel MT5 sans réponse, abandonné")
WORKER_LOST_ERROR = (-10004, "processus MT5 dédié arrêté pendant l'appel")


@lru_cache(maxsize=None)
def _record_type(name: str, fields: tuple[str, ...]) -> type:
    return collections.namedtuple(name, fields)


def from_portable(value: Any) -> Any:
    """Inverse de mt5_worker.to_portable : reconstruit les structures en namedtuples."""
    if isinstance(value, tuple):
        if len(value) == 4 and value[0] == RECORD_TAG:
            _, name, fields, values = value
            return _record_type(name, fields)(*(from_portable(v) for v in values))
        return tuple(from_portable(v) for v in value)
    if isinstance(value, list):
        return [from_portable(v) for v in value]
    if isinstance(value, dict):
        return {k: from_portable(v) for k, v in value.items()}
    return value


def _settings_timeouts() -> tuple[float, float]:
    from config import settings                # import tardif : le proxy reste utilisable sans configuration

    return settings.mt5.call_timeout_seconds, settings.mt5.connect_timeout_seconds


@dataclass
class _Worker:
    """Processus dédié et file de ses réponses, alimentée par un thread lecteur."""
    process: subprocess.Popen[bytes]
    replies: queue.Queue[Any] = field(default_factory=queue.Queue)

    def start_reader(self) -> None:
        threading.Thread(target=self._read_loop, name=f"mt5-reader-{self.process.pid}", daemon=True).start()

    def _read_loop(self) -> None:
        assert self.process.stdout is not None
        try:
            while (reply := read_frame(self.process.stdout)) is not None:
                self.replies.put(reply)
        except (OSError, EOFError, ValueError):
            pass
        self.replies.put(None)                 # fin de flux : processus arrêté


class MT5Proxy:
    """Même interface que le module MetaTrader5 ; les fonctions s'exécutent hors du processus."""

    def __init__(self, command: list[str] | None = None, call_timeout: float | None = None,
                 connect_timeout: float | None = None) -> None:
        """Délais en secondes ; None = MT5_CALL_TIMEOUT_SECONDS / délai de connexion de la configuration."""
        self._command = command or [sys.executable, "-u", str(WORKER_SCRIPT)]
        self._call_timeout = call_timeout
        self._connect_timeout = connect_timeout
        self._worker: _Worker | None = None
        self._lock = threading.Lock()          # une requête à la fois sur le pipe
        self._pending_error: tuple[int, str] | None = None
        atexit.register(self.close)

    def __getattr__(self, name: str) -> Any:
        attr = getattr(_real_mt5, name)        # AttributeError si MT5 ne connaît pas ce nom
        value: Any = self._remote(name) if callable(attr) else attr
        setattr(self, name, value)             # mis en cache : __getattr__ n'est plus appelé pour ce nom
        return value

    def _remote(self, name: str) -> Callable[..., Any]:
        def call(*args: Any, **kwargs: Any) -> Any:
            return self.call(name, *args, **kwargs)
        call.__name__ = name
        return call

    def timeout_for(self, name: str) -> float:
        """Délai maximal de mt5.<name>() en secondes."""
        if self._call_timeout is None or self._connect_timeout is None:
            call_timeout, connect_timeout = _settings_timeouts()
        call_timeout = self._call_timeout if self._call_timeout is not None else call_timeout
        connect_timeout = self._connect_timeout if self._connect_timeout is not None else connect_timeout
        return max(call_timeout, connect_timeout) if name in CONNECT_FUNCTIONS else call_timeout

    # ------------------------------------------------------------------ processus dédié

    def _ensure_worker(self) -> _Worker:
        if self._worker is None or self._worker.process.poll() is not None:
            if self._worker is not None:
                log.warning("Processus MT5 arrêté (code %s) : redémarrage", self._worker.process.returncode)
            process = subprocess.Popen(self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self._worker = _Worker(process)
            self._worker.start_reader()
            log.info("Processus MT5 dédié démarré (pid %d)", process.pid)
        return self._worker

    def call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        """Exécute mt5.<name>(*args, **kwargs) dans le processus dédié (les arguments ne sont jamais logués)."""
        if name == "last_error" and self._pending_error is not None:
            error, self._pending_error = self._pending_error, None
            return error                       # cause de l'appel abandonné juste avant
        timeout = self.timeout_for(name)
        with self._lock:
            self._pending_error = None
            worker = self._ensure_worker()
            started = time.monotonic()
            try:
                assert worker.process.stdin is not None
                write_frame(worker.process.stdin, (name, args, kwargs))
                reply = worker.replies.get(timeout=timeout)      # attente : GIL relâché
            except queue.Empty:
                self._discard(worker)
                self._pending_error = TIMEOUT_ERROR
                log.error("Appel mt5.%s() sans réponse après %gs : abandonné, processus MT5 relancé "
                          "au prochain appel", name, timeout)
                return None
            except OSError as exc:
                log.debug("Pipe MT5 interrompu : %r", exc)
                reply = None
            if reply is None:
                self._discard(worker)
                self._pending_error = WORKER_LOST_ERROR
                log.error("Processus MT5 arrêté pendant mt5.%s() : relancé au prochain appel", name)
                return None
            elapsed = time.monotonic() - started
            if elapsed > timeout / 2:
                log.warning("Appel mt5.%s() lent : %.1fs (délai maximal %gs)", name, elapsed, timeout)
        if reply[0] == "ok":
            return from_portable(reply[1])
        _, exc_name, message = reply
        exc_type = getattr(builtins, exc_name, None)
        if not (isinstance(exc_type, type) and issubclass(exc_type, Exception)):
            exc_type = RuntimeError
        raise exc_type(message)

    def _discard(self, worker: _Worker) -> None:
        if worker.process.poll() is None:
            worker.process.kill()
        worker.process.wait()
        if self._worker is worker:
            self._worker = None

    def close(self) -> None:
        """Arrête le processus dédié (fin de flux : il appelle mt5.shutdown() et se termine).
        Sans verrou : un appel MT5 bloqué ne doit pas empêcher l'arrêt du bot."""
        worker, self._worker = self._worker, None
        if worker is None or worker.process.poll() is not None:
            return
        try:
            assert worker.process.stdin is not None
            worker.process.stdin.close()
            worker.process.wait(timeout=WORKER_STOP_TIMEOUT_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            worker.process.kill()
            worker.process.wait()


mt5 = MT5Proxy()
