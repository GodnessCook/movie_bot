# db.py
# PostgreSQL: подключение, миграции, добавление фильмов, поиск и утилиты.

import psycopg2
from config import DB_NAME, DB_USER, DB_PASSWORD, DB_HOST, DB_PORT

# ------------------ Подключение ------------------

conn = psycopg2.connect(
    dbname=DB_NAME,
    user=DB_USER,
    password=DB_PASSWORD,
    host=DB_HOST,
    port=DB_PORT
)
cursor = conn.cursor()


def ensure_conn():
    """Пинг БД; переподключиться, если соединение умерло."""
    global conn, cursor
    try:
        cursor.execute("SELECT 1;")
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        conn = psycopg2.connect(
            dbname=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD,
            host=DB_HOST,
            port=DB_PORT
        )
        cursor = conn.cursor()


# ------------------ Инициализация/миграции ------------------

def _create_base_table():
    """Базовая таблица (минимум полей)."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS movies (
            id SERIAL PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT,
            message_id BIGINT
        );
    """)
    conn.commit()


def _add_missing_columns():
    """Добавляем недостающие колонки (безопасно)."""
    alter_sqls = [
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS tags TEXT[];",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT now();",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS tsv tsvector;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS uploader_id BIGINT;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS views INTEGER DEFAULT 0;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS channel_id BIGINT;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS message_link TEXT;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS year INTEGER;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS country TEXT;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS language TEXT;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS duration_minutes INTEGER;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS quality TEXT;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS size_mb INTEGER;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS file_type TEXT;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS imdb_id TEXT;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS tmdb_id TEXT;",
        "ALTER TABLE movies ADD COLUMN IF NOT EXISTS rating NUMERIC(3,1);"
    ]
    for sql in alter_sqls:
        try:
            cursor.execute(sql)
            conn.commit()
        except Exception:
            conn.rollback()


def _fill_tsv_for_old_rows():
    """Заполняем tsv для старых записей."""
    try:
        cursor.execute("""
            UPDATE movies
            SET tsv = to_tsvector('russian',
                       coalesce(title,'') || ' ' || coalesce(description,''))
            WHERE tsv IS NULL;
        """)
        conn.commit()
    except Exception:
        conn.rollback()


def _create_extensions_and_indexes():
    """Расширения и индексы. Все операции безопасны."""
    try:
        cursor.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
    except Exception:
        conn.rollback()

    try:
        # триграммы для ILIKE
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_movies_title_trgm
            ON movies USING gin (title gin_trgm_ops);
        """)
        conn.commit()
    except Exception:
        conn.rollback()

    try:
        # полнотекст
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_movies_tsv
            ON movies USING gin (tsv);
        """)
        conn.commit()
    except Exception:
        conn.rollback()

    try:
        # ускорение проверок дублей
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_movies_title_msg_btree
            ON movies (lower(title), message_id);
        """)
        conn.commit()
    except Exception:
        conn.rollback()

    try:
        # теги
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_movies_tags_gin
            ON movies USING gin (tags);
        """)
        conn.commit()
    except Exception:
        conn.rollback()

    try:
        # сортировки
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_movies_created_at
            ON movies (created_at DESC);
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_movies_views
            ON movies (views DESC);
        """)
        conn.commit()
    except Exception:
        conn.rollback()


def _ensure_unique_constraint():
    """
    Добавляет ограничение уникальности (title, message_id), если его нет.
    Нужна для защиты от дублей. Безопасная проверка через каталоги.
    """
    try:
        cursor.execute("""
            SELECT 1
            FROM pg_constraint
            WHERE conname = 'uniq_movies_title_msg';
        """)
        exists = cursor.fetchone() is not None
        if not exists:
            cursor.execute("""
                ALTER TABLE movies
                ADD CONSTRAINT uniq_movies_title_msg UNIQUE (title, message_id);
            """)
            conn.commit()
    except Exception:
        conn.rollback()
        # Если нет прав на constraints — ок, дубли всё равно проверяем вручную по SELECT.


def create_table():
    """Вызывай при каждом старте: приведёт схему к актуальному виду."""
    ensure_conn()
    _create_base_table()
    _add_missing_columns()
    _fill_tsv_for_old_rows()
    _create_extensions_and_indexes()
    _ensure_unique_constraint()


# ------------------ Запись ------------------

def add_movie(
    title: str,
    description: str,
    message_id: int,
    tags=None,
    uploader_id: int | None = None,
    channel_id: int | None = None,
    message_link: str | None = None,
    file_type: str | None = None,
    year: int | None = None,
    country: str | None = None,
    language: str | None = None,
    duration_minutes: int | None = None,
    quality: str | None = None,
    size_mb: int | None = None,
    imdb_id: str | None = None,
    tmdb_id: str | None = None,
    rating: float | None = None
):
    """
    Добавляет фильм. Дубли по (lower(title), message_id) пропускаем.
    tsv рассчитывается для полнотекстового поиска.
    """
    ensure_conn()

    # 1) Проверка дубля
    try:
        cursor.execute(
            "SELECT 1 FROM movies WHERE lower(title)=lower(%s) AND message_id=%s LIMIT 1;",
            (title, message_id)
        )
        if cursor.fetchone():
            return
    except Exception:
        conn.rollback()

    # 2) Вставка
    try:
        cursor.execute("""
            INSERT INTO movies (
                title, description, message_id, tags, created_at, tsv,
                uploader_id, views, channel_id, message_link, file_type,
                year, country, language, duration_minutes, quality, size_mb,
                imdb_id, tmdb_id, rating
            )
            VALUES (
                %(title)s, %(description)s, %(message_id)s, %(tags)s, NOW(),
                to_tsvector('russian', coalesce(%(title)s,'') || ' ' || coalesce(%(description)s,'')),
                %(uploader_id)s, 0, %(channel_id)s, %(message_link)s, %(file_type)s,
                %(year)s, %(country)s, %(language)s, %(duration_minutes)s, %(quality)s, %(size_mb)s,
                %(imdb_id)s, %(tmdb_id)s, %(rating)s
            );
        """, {
            "title": title,
            "description": description,
            "message_id": message_id,
            "tags": tags,
            "uploader_id": uploader_id,
            "channel_id": channel_id,
            "message_link": message_link,
            "file_type": file_type,
            "year": year,
            "country": country,
            "language": language,
            "duration_minutes": duration_minutes,
            "quality": quality,
            "size_mb": size_mb,
            "imdb_id": imdb_id,
            "tmdb_id": tmdb_id,
            "rating": rating
        })
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e


# ------------------ Поиск и утилиты ------------------

def search_movies(query: str):
    """
    Базовый поиск: ILIKE по названию и описанию.
    Возвращает [(title, description, message_id), ...]
    """
    ensure_conn()
    like = f"%{query}%"
    cursor.execute("""
        SELECT title, description, message_id
        FROM movies
        WHERE title ILIKE %s OR description ILIKE %s
        ORDER BY created_at DESC
        LIMIT 50;
    """, (like, like))
    return cursor.fetchall()


def search_movies_smart(query: str):
    """
    Умный поиск: полнотекст по tsv.
    Если расширение недоступно — возвращает пустой список.
    """
    ensure_conn()
    try:
        cursor.execute("""
            SELECT title, description, message_id
            FROM movies
            WHERE tsv @@ plainto_tsquery('russian', %s)
            ORDER BY ts_rank(tsv, plainto_tsquery('russian', %s)) DESC,
                     created_at DESC
            LIMIT 50;
        """, (query, query))
        return cursor.fetchall()
    except Exception:
        conn.rollback()
        return []


def search_by_tag(tag: str):
    """Поиск по тегу."""
    ensure_conn()
    cursor.execute("""
        SELECT title, description, message_id
        FROM movies
        WHERE %s = ANY(tags)
        ORDER BY created_at DESC
        LIMIT 50;
    """, (tag.lower(),))
    return cursor.fetchall()


def list_movies(limit: int = 20, offset: int = 0):
    """Пагинированный список фильмов (например, для /list)."""
    ensure_conn()
    cursor.execute("""
        SELECT title, description, message_id
        FROM movies
        ORDER BY created_at DESC
        LIMIT %s OFFSET %s;
    """, (limit, offset))
    return cursor.fetchall()


def increment_view(message_id: int):
    """Увеличить счётчик просмотров у фильма (по message_id)."""
    ensure_conn()
    try:
        cursor.execute("""
            UPDATE movies SET views = views + 1 WHERE message_id = %s;
        """, (message_id,))
        conn.commit()
    except Exception:
        conn.rollback()
# ===== Админ-утилиты для списка/правки/удаления =====

def count_movies() -> int:
    ensure_conn()
    cursor.execute("SELECT COUNT(*) FROM movies;")
    return cursor.fetchone()[0]

def list_movies_admin(limit: int = 10, offset: int = 0):
    """
    Список для админа: покажем id, title, created_at, views, message_id, message_link.
    """
    ensure_conn()
    cursor.execute("""
        SELECT id, title, created_at, views, message_id, message_link
        FROM movies
        ORDER BY created_at DESC
        LIMIT %s OFFSET %s;
    """, (limit, offset))
    return cursor.fetchall()

def get_movie(movie_id: int):
    ensure_conn()
    cursor.execute("""
        SELECT id, title, description, tags, created_at, views, message_id, message_link
        FROM movies
        WHERE id = %s;
    """, (movie_id,))
    return cursor.fetchone()

def update_movie(movie_id: int, title=None, description=None, tags=None):
    """
    Обновляем только те поля, которые переданы (не None).
    """
    ensure_conn()
    fields, values = [], []
    if title is not None:
        fields.append("title = %s")
        values.append(title)
    if description is not None:
        fields.append("description = %s")
        values.append(description)
    if tags is not None:
        fields.append("tags = %s")
        values.append(tags)

    if not fields:
        return

    values.append(movie_id)
    sql = f"UPDATE movies SET {', '.join(fields)} WHERE id = %s;"
    try:
        cursor.execute(sql, tuple(values))
        # Обновим tsv, если менялись title/description
        if "title = %s" in fields or "description = %s" in fields:
            cursor.execute("""
                UPDATE movies
                SET tsv = to_tsvector('russian',
                          coalesce(title,'') || ' ' || coalesce(description,''))
                WHERE id = %s;
            """, (movie_id,))
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e

def delete_movie(movie_id: int):
    """
    Удаляем фильм из БД. Возвращаем message_id для возможного удаления поста в канале.
    """
    ensure_conn()
    cursor.execute("SELECT message_id FROM movies WHERE id = %s;", (movie_id,))
    row = cursor.fetchone()
    if not row:
        return None
    message_id = row[0]
    try:
        cursor.execute("DELETE FROM movies WHERE id = %s;", (movie_id,))
        conn.commit()
        return message_id
    except Exception as e:
        conn.rollback()
        raise e


# ------------------ Разовый прогон из консоли ------------------

if __name__ == "__main__":
    create_table()
    print("✅ Схема БД готова/обновлена.")
