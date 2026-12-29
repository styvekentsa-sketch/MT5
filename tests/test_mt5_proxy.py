"""
Proxy MetaTrader5 hors processus : conversion des structures, erreurs, redémarrage, et surtout
un appel MT5 lent ne doit plus geler les autres threads (API du dashboard).
Workers factices : aucun terminal MetaTrader requis.
"""

from __future__ import annotations

import sys
import textwrap
import threading
import time
from collections import namedtuple
from pathlib import Path

import pytest

from brokers.mt5_proxy import TIMEOUT_ERROR, MT5Proxy, from_portable
from brokers.mt5_worker import to_portable
from config.credentials import MT5Config
from config.env import ConfigError

ROOT = Path(__file__).resolve().parents[1]

Tick = namedtuple("Tick", "time bid ask")
Request = namedtuple("TradeRequest", "symbol volume")
Result = namedtuple("OrderSendResult", "retcode comment request")


def _fake_worker(tmp_path: Path, body: str) -> list[str]:
    """Worker qui répond avec `handle(name, args, kwargs)` en réutilisant le protocole réel."""
    script = tmp_path / "fake_worker.py"
    script.write_text(textwrap.dedent(f"""
        import os, sys, time
        sys.path.insert(0, {str(ROOT / "brokers")!r})
        from mt5_worker import read_frame, write_frame, to_portable
        out = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
        {textwrap.indent(textwrap.dedent(body), "        ").strip()}
        while (req := read_frame(sys.stdin.buffer)) is not None:
            write_frame(out, handle(*req))
    """), encoding="utf-8")
    return [sys.executable, "-u", str(script)]


@pytest.fixture
def make_proxy():
    proxies: list[MT5Proxy] = []

    def make(command: list[str]) -> MT5Proxy:
        proxies.append(MT5Proxy(command))
        return proxies[-1]

    yield make
    for proxy in proxies:
        proxy.close()


def test_structures_round_trip_keep_fields_and_nesting():
    value = (Tick(1, 1.1, 1.2), [Result(10009, "done", Request("EURUSD", 0.1))], None, {"k": Tick(2, 3.0, 4.0)})
    back = from_portable(to_portable(value))
    tick, [result], none, mapping = back
    assert (tick.bid, tick.ask, tick._asdict()) == (1.1, 1.2, {"time": 1, "bid": 1.1, "ask": 1.2})
    assert result.request.symbol == "EURUSD" and result[0] == 10009 and type(result).__name__ == "OrderSendResult"
    assert none is None and mapping["k"].ask == 4.0


def test_constants_are_local_and_functions_remote(make_proxy, tmp_path):
    import MetaTrader5 as real

    proxy = make_proxy(_fake_worker(tmp_path, """
        def handle(name, args, kwargs):
            return ("ok", to_portable((name, args, kwargs)))
    """))
    assert proxy.TIMEFRAME_M15 == real.TIMEFRAME_M15 and proxy._worker is None   # aucun processus pour une constante
    assert proxy.symbol_info_tick("EURUSD", x=1) == ("symbol_info_tick", ("EURUSD",), {"x": 1})
    with pytest.raises(AttributeError):
        proxy.not_an_mt5_function


def test_worker_exception_is_raised_in_caller(make_proxy, tmp_path):
    proxy = make_proxy(_fake_worker(tmp_path, """
        def handle(name, args, kwargs):
            return ("err", "TypeError", "bad args") if name == "order_send" else ("err", "WeirdError", "boom")
    """))
    with pytest.raises(TypeError, match="bad args"):
        proxy.order_send()
    with pytest.raises(RuntimeError, match="boom"):
        proxy.account_info()


def test_crashed_worker_returns_none_then_restarts(make_proxy, tmp_path):
    flag = tmp_path / "crashed_once"
    proxy = make_proxy(_fake_worker(tmp_path, f"""
        def handle(name, args, kwargs):
            if not os.path.exists({str(flag)!r}):
                open({str(flag)!r}, "w").close()
                os._exit(3)
            return ("ok", 42)
    """))
    assert proxy.terminal_info() is None       # crash pendant l'appel : échec MT5 classique
    assert proxy.terminal_info() == 42         # processus relancé


def test_slow_mt5_call_does_not_freeze_other_threads(make_proxy, tmp_path):
    """Régression : un appel MT5 lent gelait l'API (GIL gardé par MetaTrader5)."""
    proxy = make_proxy(_fake_worker(tmp_path, """
        def handle(name, args, kwargs):
            time.sleep(1.0)
            return ("ok", None)
    """))
    proxy.last_error                           # résolution de l'attribut hors mesure
    ticks = 0
    done = threading.Event()

    def other_thread():
        nonlocal ticks
        while not done.is_set():
            ticks += 1
            time.sleep(0.01)

    thread = threading.Thread(target=other_thread)
    thread.start()
    try:
        proxy.copy_rates_from_pos("EURUSD", 1, 0, 10)
    finally:
        done.set()
        thread.join()
    assert ticks > 30                           # ~100 attendus en 1 s ; 0 ou 1 si le thread était gelé


def test_hung_call_is_abandoned_after_timeout_then_worker_restarts(make_proxy, tmp_path):
    flag = tmp_path / "hung_once"
    proxy = make_proxy(_fake_worker(tmp_path, f"""
        def handle(name, args, kwargs):
            if name == "copy_rates_from_pos" and not os.path.exists({str(flag)!r}):
                open({str(flag)!r}, "w").close()
                time.sleep(60)                 # terminal bloqué
            return ("ok", "réponse")
    """))
    proxy._call_timeout, proxy._connect_timeout = 0.5, 0.5
    proxy.terminal_info()
    first_pid = proxy._worker.process.pid
    started = time.monotonic()
    assert proxy.copy_rates_from_pos("EURUSD", 1, 0, 10) is None
    assert time.monotonic() - started < 5                    # abandonné, pas 60 s d'attente
    assert proxy.last_error() == TIMEOUT_ERROR               # cause lisible par mt5_client._last_error()
    assert proxy.copy_rates_from_pos("EURUSD", 1, 0, 10) == "réponse"
    assert proxy._worker.process.pid != first_pid            # processus bloqué remplacé


def test_connection_calls_get_the_longer_timeout():
    proxy = MT5Proxy(["unused"], call_timeout=10, connect_timeout=90)
    assert (proxy.timeout_for("copy_rates_from_pos"), proxy.timeout_for("initialize"),
            proxy.timeout_for("login")) == (10, 90, 90)
    assert MT5Proxy(["unused"], call_timeout=120, connect_timeout=90).timeout_for("initialize") == 120


def test_connect_timeout_covers_terminal_timeout():
    cfg = MT5Config(account=0, password="", server="", path=None, timeout_ms=60_000, call_timeout_seconds=20)
    assert cfg.connect_timeout_seconds == 90                 # MT5_TIMEOUT_MS + 30 s
    with pytest.raises(ConfigError, match="MT5_CALL_TIMEOUT_SECONDS"):
        MT5Config(account=0, password="", server="", path=None, timeout_ms=60_000, call_timeout_seconds=1).validate()


def test_real_worker_without_terminal(make_proxy):
    """Le vrai worker démarre et répond (sans initialize, MT5 renvoie None)."""
    proxy = make_proxy([sys.executable, "-u", str(ROOT / "brokers" / "mt5_worker.py")])
    assert proxy.terminal_info() is None
    code, _message = proxy.last_error()
    assert isinstance(code, int)
