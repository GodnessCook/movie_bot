# config.py
from dotenv import load_dotenv
import os

load_dotenv()

def require_env(name, cast=str):
    """Бросаем ошибку, если переменной нет"""
    val = os.getenv(name)
    if val is None or val == "":
        raise RuntimeError(f"ENV {name} is missing")
    return cast(val)

BOT_TOKEN  = require_env("BOT_TOKEN")
ADMIN_ID   = require_env("ADMIN_ID", int)
CHANNEL_ID = require_env("CHANNEL_ID", int)

DB_NAME     = require_env("DB_NAME")
DB_USER     = require_env("DB_USER")
DB_PASSWORD = require_env("DB_PASSWORD")
DB_HOST     = require_env("DB_HOST")
DB_PORT     = require_env("DB_PORT")
