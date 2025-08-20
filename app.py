# app.py
# Flask-сервер для Telegram Webhook. Использует всех хэндлеров из bot.py.
import os
from flask import Flask, request, abort
import telebot

# импортируем уже настроенный bot и все хэндлеры из bot.py
# ВАЖНО: в bot.py поллинг запускается только если __name__ == "__main__", поэтому импорт безопасен
from bot import bot

app = Flask(__name__)

# .env / Railway переменные:
# BASE_URL      = публичный URL приложения на Railway, например: https://your-app.up.railway.app
# WEBHOOK_SECRET= любая длинная случайная строка (секретный хвост вебхука)
BASE_URL = os.getenv("BASE_URL")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "change_me_please")

@app.get("/")
def home():
    return "ok", 200

@app.post(f"/webhook/{WEBHOOK_SECRET}")
def webhook():
    if request.headers.get('content-type') == 'application/json':
        json_update = request.get_data().decode('utf-8')
        update = telebot.types.Update.de_json(json_update)
        # Передаём апдейт нашему боту (все хэндлеры уже зарегистрированы в bot.py)
        bot.process_new_updates([update])
        return "", 200
    else:
        abort(403)

if __name__ == "__main__":
    if not BASE_URL:
        print("❌ BASE_URL не задан. Укажи в переменных окружения.")
    else:
        # перестрахуемся: уберём старый вебхук и поставим новый
        try:
            bot.delete_webhook(drop_pending_updates=True)
        except Exception:
            pass
        ok = bot.set_webhook(url=f"{BASE_URL}/webhook/{WEBHOOK_SECRET}")
        print("✅ set_webhook:", ok)

    # Railway отдаёт PORT; локально используем 8000
    port = int(os.getenv("PORT", 8000))
    # Запускаем Flask
    app.run(host="0.0.0.0", port=port)
