"""
Configuration des alertes Telegram, en deux étapes :

  1. Créer un bot avec @BotFather (/newbot), copier son token dans le .env :
         TELEGRAM_BOT_TOKEN=123456:ABC...
     puis envoyer un message quelconque (« bonjour ») à ce bot depuis Telegram.
  2. Lancer :  .venv\\Scripts\\python.exe scripts\\telegram_setup.py
     Le script trouve le chat_id de la conversation, l'écrit dans le .env (TELEGRAM_CHAT_ID)
     et envoie un message de test. Redémarrer ensuite le bot pour activer les alertes.

Le token n'est jamais affiché : seuls le nom du bot et le chat_id le sont.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import requests

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
API = "https://api.telegram.org/bot{token}/{method}"
TIMEOUT = 15


def read_env_value(text: str, key: str) -> str:
    match = re.search(rf"^{key}=(.*)$", text, flags=re.MULTILINE)
    return match.group(1).strip().strip('"').strip("'") if match else ""


def write_env_value(text: str, key: str, value: str) -> str:
    """Remplace (ou ajoute) la ligne KEY=... sans toucher au reste du fichier."""
    line = f"{key}={value}"
    if re.search(rf"^{key}=.*$", text, flags=re.MULTILINE):
        return re.sub(rf"^{key}=.*$", line, text, count=1, flags=re.MULTILINE)
    return text.rstrip("\n") + f"\n{line}\n"


def call(token: str, method: str, **params) -> dict:
    try:
        response = requests.post(API.format(token=token, method=method), json=params, timeout=TIMEOUT)
    except requests.RequestException as exc:                 # message sans l'URL (elle contient le token)
        raise SystemExit(f"Telegram injoignable ({type(exc).__name__}) : vérifiez la connexion Internet.") from None
    data = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
    if not data.get("ok"):
        raise SystemExit(f"Telegram a refusé la requête {method} : {data.get('description', response.status_code)}")
    return data["result"]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not ENV_PATH.exists():
        raise SystemExit(f"Fichier introuvable : {ENV_PATH}")
    text = ENV_PATH.read_text(encoding="utf-8")
    token = read_env_value(text, "TELEGRAM_BOT_TOKEN")
    if not re.fullmatch(r"\d+:[\w-]{30,}", token):
        raise SystemExit("TELEGRAM_BOT_TOKEN absent ou invalide dans le .env : collez le token donné par @BotFather.")

    bot = call(token, "getMe")
    print(f"Bot Telegram : @{bot.get('username')} ({bot.get('first_name')})")

    chat_id = read_env_value(text, "TELEGRAM_CHAT_ID")
    if not chat_id:
        updates = call(token, "getUpdates")
        chats = {}
        for update in updates:
            message = update.get("message") or update.get("channel_post") or {}
            chat = message.get("chat") or {}
            if "id" in chat:
                chats[chat["id"]] = chat.get("first_name") or chat.get("title") or chat.get("username") or "?"
        if not chats:
            raise SystemExit(f"Aucun message reçu : ouvrez @{bot.get('username')} dans Telegram, envoyez « bonjour », "
                             "puis relancez ce script.")
        chat_id, name = list(chats.items())[-1]
        chat_id = str(chat_id)
        if len(chats) > 1:
            print(f"Plusieurs conversations trouvées, la plus récente est retenue : {name}")
        ENV_PATH.write_text(write_env_value(text, "TELEGRAM_CHAT_ID", chat_id), encoding="utf-8")
        print(f"TELEGRAM_CHAT_ID={chat_id} ({name}) écrit dans le .env")

    call(token, "sendMessage", chat_id=chat_id,
         text="✅ MT5 Bot : alertes Telegram configurées.\nVous recevrez ici les trades ouverts et fermés, "
              "les setups prêts, les coupures de connexion et les blocages de sécurité.")
    print("Message de test envoyé : vérifiez Telegram. Redémarrez le bot pour activer les alertes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
