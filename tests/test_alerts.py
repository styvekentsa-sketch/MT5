

# ----------------------------------------------------------------- ouverture et gain

def test_trade_opened_alert_paper_and_live():
    from brokers.models import OrderResult
    from utils.alerts import format_opened

    paper = format_opened(OrderResult(True, "XAUUSD", "BUY", 1.0, 2650.5, 2648.0, 2653.5, ticket=42, dry_run=True),
                          "Petits trades", "rebond sur l'EMA 20")
    assert paper.title == "Trade ouvert · XAUUSD BUY" and "PAPER · simulé" in paper.message
    assert "1 lot @ 2650.5" in paper.message and "SL 2648" in paper.message and "Motif : rebond" in paper.message
    assert paper.dedup_key == "open:42"
    live = format_opened(OrderResult(True, "EURUSD", "SELL", 0.5, 1.1, 1.101, 1.098, ticket=7), "day")
    assert "LIVE" in live.message and "Motif" not in live.message


def test_trade_closed_alerts_wins_and_losses():
    from utils.alerts import format_loss, format_win

    win = {"outcome": "win", "trade": {"ticket": 5, "symbol": "EURUSD", "side": "BUY", "net_profit": 45.0,
                                       "close_reason": "tp", "close_price": 1.1012, "entry_price": 1.1,
                                       "duration_seconds": 300, "mode": "scalping"}}
    alert = format_win(win)
    assert alert.title == "Gain · EURUSD BUY +45.00" and "durée 5 min" in alert.message
    assert format_loss(win) is None and format_win({**win, "outcome": "loss"}) is None
