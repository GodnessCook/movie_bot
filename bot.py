# bot.py
import time
import math
import telebot
from telebot import apihelper
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, Message, CallbackQuery

from config import BOT_TOKEN, ADMIN_ID, CHANNEL_ID
from db import (
    create_table,
    add_movie,
    search_movies,
    increment_view,
    # админ-утилиты:
    count_movies,
    list_movies_admin,
    get_movie,
    update_movie,
    delete_movie,
)

# Попытаемся подключить "умный" поиск (если реализован в db.py)
try:
    from db import search_movies_smart
    HAS_SMART_SEARCH = True
except Exception:
    HAS_SMART_SEARCH = False

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")

# Инициализация/миграции БД
create_table()

# ================== Настройки UX ==================
RESULTS_PER_PAGE = 5      # пользователю за раз
RATE_LIMIT_SECONDS = 0.8  # анти-спам
ADMIN_PAGE_SIZE = 8       # карточек в /list
# ==================================================

# user_data:
# - добавление:   user_data[chat_id]["add"]   = {title, description, tags}
# - поиск:        user_data[chat_id]["search"]= {query, results, page}
# - админ-список: user_data[chat_id]["admin_list"] = {page, total}
# - админ-правка: user_data[chat_id]["edit"]  = {movie_id, title?, description?, tags?}
user_data: dict[int, dict] = {}
last_request_at: dict[int, float] = {}

# --------------- Вспомогалки ---------------

def allowed(uid: int, delay: float = RATE_LIMIT_SECONDS) -> bool:
    """Простейший анти-спам по пользователю."""
    t = time.time()
    last = last_request_at.get(uid, 0.0)
    if t - last < delay:
        return False
    last_request_at[uid] = t
    return True

def build_message_link(channel_id: int, message_id: int) -> str | None:
    """
    Ссылка на сообщение в канале (приват/паблик с id -100...):
    https://t.me/c/<без -100>/<message_id>
    """
    cid = str(channel_id)
    if cid.startswith("-100"):
        return f"https://t.me/c/{cid[4:]}/{message_id}"
    return None

def parse_tags(text: str) -> list[str] | None:
    """'комедия, боевик' -> ['комедия','боевик'] или None."""
    if not text:
        return None
    t = text.strip()
    if t == "-" or t == "":
        return None
    parts = [p.strip().lower() for p in t.split(",")]
    parts = [p for p in parts if p]
    return parts or None

def results_to_pages(total: int, per_page: int) -> int:
    return max(1, math.ceil(max(0, total) / max(1, per_page)))

def get_page_slice(results: list, page: int, per_page: int):
    start = (page - 1) * per_page
    end = start + per_page
    return results[start:end]

def search_in_db(query: str):
    """Сначала пробуем умный поиск (если есть), иначе ILIKE."""
    if HAS_SMART_SEARCH:
        res = search_movies_smart(query)
        if res:
            return res
    return search_movies(query)

def card_keyboard(message_id: int):
    """Кнопка «Открыть в канале» для пользователя."""
    link = build_message_link(CHANNEL_ID, message_id)
    if not link:
        return None
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("Открыть в канале", url=link))
    return kb

# --------- Админ-вспомогалки ---------

def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID  # легко расширить до множества ID

def admin_list_state(chat_id: int) -> dict:
    st = user_data.get(chat_id, {})
    if "admin_list" not in st:
        st["admin_list"] = {"page": 1, "total": 0}
        user_data[chat_id] = st
    return st["admin_list"]

def admin_edit_state(chat_id: int) -> dict:
    st = user_data.get(chat_id, {})
    if "edit" not in st:
        st["edit"] = {}
        user_data[chat_id] = st
    return st["edit"]

def admin_movie_card_kb(movie_id: int, message_link: str | None):
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("✏️ Править", callback_data=f"edit:{movie_id}"),
        InlineKeyboardButton("🗑 Удалить", callback_data=f"del:{movie_id}")
    )
    if message_link:
        kb.add(InlineKeyboardButton("🔗 Открыть пост", url=message_link))
    return kb

# ================== Команды ==================

@bot.message_handler(commands=['start'])
def start(message: Message):
    bot.send_message(
        message.chat.id,
        "👋 Привет! Я найду фильм в базе и пришлю оригинал из канала.\n\n"
        "🔎 Просто пришли часть названия.\n"
        "👑 Админ: /add — добавить, /list — список, /cancel — отмена.\n"
        "ℹ️ Если результатов много — появится кнопка «Показать ещё»."
    )

@bot.message_handler(commands=['cancel'])
def cancel(message: Message):
    user_data.pop(message.chat.id, None)
    bot.send_message(message.chat.id, "🛑 Действие отменено.")

@bot.message_handler(commands=['add'])
def add(message: Message):
    if not is_admin(message.from_user.id):
        return bot.send_message(message.chat.id, "❌ Только для админа.")
    user_data[message.chat.id] = user_data.get(message.chat.id, {})
    user_data[message.chat.id]["add"] = {}
    msg = bot.send_message(message.chat.id, "🎬 Введи название фильма (или /cancel):")
    bot.register_next_step_handler(msg, add_step_title)

# --------- Шаги добавления (админ) ---------

def add_step_title(message: Message):
    if message.text and message.text.startswith("/"):
        return
    st = user_data.get(message.chat.id, {}).get("add", {})
    st["title"] = (message.text or "").strip()
    user_data[message.chat.id]["add"] = st
    msg = bot.send_message(message.chat.id, "📝 Введи описание (или '-' ) (или /cancel):")
    bot.register_next_step_handler(msg, add_step_description)

def add_step_description(message: Message):
    if message.text and message.text.startswith("/"):
        return
    st = user_data.get(message.chat.id, {}).get("add", {})
    st["description"] = (message.text or "-").strip()
    user_data[message.chat.id]["add"] = st
    msg = bot.send_message(
        message.chat.id,
        "🏷 Введи теги через запятую (например: комедия, боевик) или '-' если не нужно:"
    )
    bot.register_next_step_handler(msg, add_step_tags)

def add_step_tags(message: Message):
    if message.text and message.text.startswith("/"):
        return
    st = user_data.get(message.chat.id, {}).get("add", {})
    st["tags"] = parse_tags(message.text or "")
    user_data[message.chat.id]["add"] = st

    msg = bot.send_message(
        message.chat.id,
        "📁 Теперь отправь файл: видео/документ/аудио.\n"
        "Можно просто переслать готовое сообщение.\n(или /cancel)"
    )
    bot.register_next_step_handler(msg, add_step_file)

def add_step_file(message: Message):
    if message.text and message.text.startswith("/"):
        return
    st = user_data.get(message.chat.id, {}).get("add", {})
    if not st:
        return bot.send_message(message.chat.id, "⚠️ Сессия добавления не найдена. Набери /add заново.")

    if message.content_type not in ("video", "document", "audio"):
        msg = bot.send_message(
            message.chat.id,
            "❗ Пожалуйста, отправь именно видео, документ или аудиофайл.\n"
            "Попробуй ещё раз отправить файл."
        )
        return bot.register_next_step_handler(msg, add_step_file)

    title = st.get("title", "Без названия")
    description = st.get("description", "-")
    tags = st.get("tags", None)
    file_type = message.content_type

    try:
        # публикуем копией в канал
        sent = bot.copy_message(
            chat_id=CHANNEL_ID,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
            caption=f"🎬 <b>{title}</b>\n\n{description}",
            parse_mode="HTML"
        )

        # сохраняем в БД с метаданными
        message_id = sent.message_id
        uploader_id = message.from_user.id
        channel_id = CHANNEL_ID
        message_link = build_message_link(CHANNEL_ID, message_id)

        add_movie(
            title=title,
            description=description,
            message_id=message_id,
            tags=tags,
            uploader_id=uploader_id,
            channel_id=channel_id,
            message_link=message_link,
            file_type=file_type
        )

        bot.send_message(
            message.chat.id,
            "✅ Фильм загружен в канал и добавлен в базу! Теперь его можно найти по названию."
        )
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Ошибка при загрузке: {e}")

    # чистим шаг
    user_data.get(message.chat.id, {}).pop("add", None)

# ================== Пользовательский поиск ==================

@bot.message_handler(func=lambda m: True, content_types=['text'])
def search_handler(message: Message):
    if not allowed(message.from_user.id):
        return

    query = (message.text or "").strip()
    if not query:
        return

    results = search_in_db(query)
    if not results:
        return bot.send_message(message.chat.id, "🔍 Ничего не найдено. Попробуй уточнить запрос.")

    # сохраняем состояние поиска
    st = user_data.get(message.chat.id, {})
    st["search"] = {"query": query, "results": results, "page": 1}
    user_data[message.chat.id] = st

    send_results_page(message.chat.id)

def send_results_page(chat_id: int):
    st = user_data.get(chat_id, {}).get("search", {})
    results = st.get("results", [])
    page = st.get("page", 1)
    total_pages = results_to_pages(len(results), RESULTS_PER_PAGE)

    page_slice = get_page_slice(results, page, RESULTS_PER_PAGE)

    for title, desc, message_id in page_slice:
        # карточка с кнопкой
        kb = card_keyboard(message_id)
        if kb:
            try:
                bot.send_message(chat_id, f"🎬 <b>{title}</b>", reply_markup=kb)
            except Exception:
                pass
        # сам файл из канала
        try:
            bot.copy_message(chat_id=chat_id, from_chat_id=CHANNEL_ID, message_id=message_id)
            increment_view(message_id)
        except Exception:
            bot.send_message(chat_id, f"⚠️ Не удалось отправить: <b>{title}</b>")

    # пагинация
    kb = InlineKeyboardMarkup()
    footer = f"Найдено: {len(results)} | Стр. {page}/{total_pages}"
    if page < total_pages:
        kb.add(InlineKeyboardButton("Показать ещё", callback_data="more"))
        bot.send_message(chat_id, footer, reply_markup=kb)
    else:
        bot.send_message(chat_id, footer)

@bot.callback_query_handler(func=lambda c: c.data == "more")
def more_callback(call: CallbackQuery):
    st = user_data.get(call.message.chat.id, {}).get("search", {})
    if not st:
        bot.answer_callback_query(call.id, "Нет активного поиска.")
        return

    st["page"] = st.get("page", 1) + 1
    user_data[call.message.chat.id]["search"] = st
    send_results_page(call.message.chat.id)
    bot.answer_callback_query(call.id)

# ================== Админ: список, правка, удаление ==================

@bot.message_handler(commands=['list'])
def admin_list(message: Message):
    if not is_admin(message.from_user.id):
        return bot.send_message(message.chat.id, "❌ Только для админа.")

    st = admin_list_state(message.chat.id)
    st["page"] = 1
    total = count_movies()
    st["total"] = total

    if total == 0:
        return bot.send_message(message.chat.id, "Пока фильмов нет.")

    send_admin_page(message.chat.id)

def send_admin_page(chat_id: int):
    st = admin_list_state(chat_id)
    page = st["page"]
    total = st["total"]

    pages = results_to_pages(total, ADMIN_PAGE_SIZE)
    if page > pages:
        page = pages
        st["page"] = page

    offset = (page - 1) * ADMIN_PAGE_SIZE
    rows = list_movies_admin(limit=ADMIN_PAGE_SIZE, offset=offset)

    for (movie_id, title, created_at, views, message_id, message_link) in rows:
        dt = created_at.strftime('%Y-%m-%d %H:%M') if created_at else '-'
        txt = (
            f"#{movie_id}  🎬 <b>{title}</b>\n"
            f"📅 {dt}   👁 {views or 0}\n"
            f"🧷 message_id: {message_id}"
        )
        kb = admin_movie_card_kb(movie_id, message_link)
        bot.send_message(chat_id, txt, reply_markup=kb)

    # навигация
    nav = InlineKeyboardMarkup()
    nav_text = f"Стр. {page}/{pages} • всего {total}"
    if page > 1:
        nav.add(InlineKeyboardButton("⬅️ Назад", callback_data="alist:prev"))
    if page < pages:
        nav.add(InlineKeyboardButton("Вперёд ➡️", callback_data="alist:next"))
    bot.send_message(chat_id, nav_text, reply_markup=nav)

@bot.callback_query_handler(func=lambda c: c.data in ("alist:prev", "alist:next"))
def admin_list_nav(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return bot.answer_callback_query(call.id, "Недоступно")

    st = admin_list_state(call.message.chat.id)
    if call.data.endswith("prev"):
        st["page"] = max(1, st["page"] - 1)
    else:
        pages = results_to_pages(st["total"], ADMIN_PAGE_SIZE)
        st["page"] = min(pages, st["page"] + 1)

    bot.answer_callback_query(call.id)
    send_admin_page(call.message.chat.id)

# ---- Правка ----

@bot.callback_query_handler(func=lambda c: c.data.startswith("edit:"))
def admin_edit_click(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return bot.answer_callback_query(call.id, "Недоступно")
    movie_id = int(call.data.split(":")[1])
    state = admin_edit_state(call.message.chat.id)
    state.clear()
    state["movie_id"] = movie_id
    bot.answer_callback_query(call.id)
    msg = bot.send_message(call.message.chat.id, "✏️ Новое название (или /skip):")
    bot.register_next_step_handler(msg, admin_edit_title)

def admin_edit_title(message: Message):
    st = admin_edit_state(message.chat.id)
    if not st.get("movie_id"):
        return bot.send_message(message.chat.id, "Сессия редактирования потерялась. Нажми снова «Править».")
    text = (message.text or "").strip()
    if text != "/skip":
        st["title"] = text
    msg = bot.send_message(message.chat.id, "📝 Новое описание (или /skip):")
    bot.register_next_step_handler(msg, admin_edit_description)

def admin_edit_description(message: Message):
    st = admin_edit_state(message.chat.id)
    text = (message.text or "").strip()
    if text != "/skip":
        st["description"] = text
    msg = bot.send_message(message.chat.id, "🏷 Новые теги через запятую (или /skip):")
    bot.register_next_step_handler(msg, admin_edit_tags)

def admin_edit_tags(message: Message):
    st = admin_edit_state(message.chat.id)
    mid = st.get("movie_id")
    if not mid:
        return bot.send_message(message.chat.id, "Сессия редактирования потерялась. Нажми снова «Править».")
    text = (message.text or "").strip()
    if text != "/skip":
        st["tags"] = parse_tags(text)

    # применяем изменения
    try:
        update_movie(
            mid,
            title=st.get("title"),
            description=st.get("description"),
            tags=st.get("tags")
        )
        bot.send_message(message.chat.id, "✅ Обновлено!")
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Не удалось обновить: {e}")
    finally:
        st.clear()

# ---- Удаление ----

@bot.callback_query_handler(func=lambda c: c.data.startswith("del:"))
def admin_delete_click(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return bot.answer_callback_query(call.id, "Недоступно")
    movie_id = int(call.data.split(":")[1])
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("✅ Да, удалить", callback_data=f"delok:{movie_id}"),
        InlineKeyboardButton("❌ Отмена", callback_data="delcancel")
    )
    bot.answer_callback_query(call.id)
    bot.send_message(call.message.chat.id, f"Точно удалить фильм #{movie_id}?", reply_markup=kb)

@bot.callback_query_handler(func=lambda c: c.data == "delcancel")
def admin_delete_cancel(call: CallbackQuery):
    bot.answer_callback_query(call.id, "Отменено")

@bot.callback_query_handler(func=lambda c: c.data.startswith("delok:"))
def admin_delete_confirm(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return bot.answer_callback_query(call.id, "Недоступно")
    movie_id = int(call.data.split(":")[1])
    bot.answer_callback_query(call.id)

    try:
        message_id = delete_movie(movie_id)  # удаляем из БД, возвращает message_id
        # (опционально) удалить пост из канала — нужно право "удалять сообщения" у бота в канале
        if message_id:
            try:
                bot.delete_message(CHANNEL_ID, message_id)
            except Exception:
                pass
        bot.send_message(call.message.chat.id, f"🗑 Удалено #{movie_id}. Обнови /list.")
    except Exception as e:
        bot.send_message(call.message.chat.id, f"❌ Не удалось удалить: {e}")

# ================== Живучий поллинг ==================

if __name__ == "__main__":
    print("🤖 Бот запускается...")
    # сбрасываем вебхук и висящие апдейты, чтобы исключить конфликты
    try:
        bot.delete_webhook(drop_pending_updates=True)
    except Exception:
        pass

    while True:
        try:
            bot.infinity_polling(timeout=20, long_polling_timeout=20)
        except KeyboardInterrupt:
            print("⏹ Остановлено пользователем")
            break
        except Exception as e:
            print(f"⚠️ Поллинг упал: {e}\n⏳ Перезапуск через 5 секунд...")
            time.sleep(5)
