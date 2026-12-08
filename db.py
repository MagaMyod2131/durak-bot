"""Статистика игроков в PostgreSQL (например, бесплатный Neon).
Если переменная DATABASE_URL не задана, бот работает без статистики."""
import asyncio
import logging
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

pool = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    user_id     BIGINT PRIMARY KEY,
    name        TEXT NOT NULL,
    games       INT NOT NULL DEFAULT 0,
    wins        INT NOT NULL DEFAULT 0,
    losses      INT NOT NULL DEFAULT 0,
    draws       INT NOT NULL DEFAULT 0,
    last_played TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS users (
    user_id    BIGINT PRIMARY KEY,
    name       TEXT,
    username   TEXT,
    first_seen TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def clean_url(url):
    """Убираем параметры, которые asyncpg не понимает (например, channel_binding)."""
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "channel_binding"]
    return urlunsplit(parts._replace(query=urlencode(query)))


async def init(url):
    global pool
    if not url:
        logging.warning("DATABASE_URL не задан: статистика отключена")
        return
    try:
        pool = await asyncpg.create_pool(
            clean_url(url),
            min_size=1,
            max_size=3,
            statement_cache_size=0,            # совместимость с пулером Neon
            max_inactive_connection_lifetime=30,
        )
        async with pool.acquire() as c:
            await c.execute(SCHEMA)
        logging.info("База данных подключена")
    except Exception:
        logging.exception("Не удалось подключиться к базе: статистика отключена")
        pool = None


def enabled():
    return pool is not None


async def _retry(fn):
    """База на бесплатном тарифе может «просыпаться» — пробуем ещё раз."""
    try:
        return await fn()
    except Exception:
        await asyncio.sleep(1.5)
        return await fn()


async def record_game(results):
    """results: список (user_id, имя, 'win' | 'loss' | 'draw')."""
    if not pool:
        return

    async def run():
        async with pool.acquire() as c:
            async with c.transaction():
                for uid, name, outcome in results:
                    w, l, d = (outcome == "win"), (outcome == "loss"), (outcome == "draw")
                    await c.execute(
                        """
                        INSERT INTO players (user_id, name, games, wins, losses, draws)
                        VALUES ($1, $2, 1, $3, $4, $5)
                        ON CONFLICT (user_id) DO UPDATE SET
                            name = EXCLUDED.name,
                            games = players.games + 1,
                            wins = players.wins + EXCLUDED.wins,
                            losses = players.losses + EXCLUDED.losses,
                            draws = players.draws + EXCLUDED.draws,
                            last_played = now()
                        """,
                        uid, name, int(w), int(l), int(d),
                    )

    await _retry(run)


async def get_stats(uid):
    if not pool:
        return None

    async def run():
        async with pool.acquire() as c:
            return await c.fetchrow(
                "SELECT name, games, wins, losses, draws FROM players WHERE user_id = $1", uid
            )

    row = await _retry(run)
    return dict(row) if row else None


async def top(limit=10):
    if not pool:
        return []

    async def run():
        async with pool.acquire() as c:
            return await c.fetch(
                "SELECT name, games, wins, losses, draws FROM players "
                "ORDER BY wins DESC, games ASC LIMIT $1", limit
            )

    return [dict(r) for r in await _retry(run)]


async def register_user(uid, name, username):
    """Запоминает пользователя. Возвращает True, если он появился впервые."""
    if not pool:
        return False

    async def run():
        async with pool.acquire() as c:
            row = await c.fetchrow(
                "INSERT INTO users (user_id, name, username) VALUES ($1, $2, $3) "
                "ON CONFLICT (user_id) DO NOTHING RETURNING user_id",
                uid, name, username,
            )
            return row is not None

    return await _retry(run)


async def count_users():
    if not pool:
        return 0

    async def run():
        async with pool.acquire() as c:
            return await c.fetchval("SELECT count(*) FROM users")

    return await _retry(run)
