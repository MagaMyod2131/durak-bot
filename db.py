"""Статистика игроков в PostgreSQL (например, бесплатный Neon).
Если переменная DATABASE_URL не задана, бот работает без статистики."""
import asyncio
import logging
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

pool = None

ELO_START = 0           # рейтинг начинается с нуля и ниже нуля не опускается
ELO_STEP = 33          # как на Faceit: фиксированные ±33 за победу/поражение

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
ALTER TABLE players ADD COLUMN IF NOT EXISTS elo INT;
ALTER TABLE players ADD COLUMN IF NOT EXISTS cards_played INT NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS active_games (
    code       TEXT PRIMARY KEY,
    data       JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS instance_lease (
    id        INT PRIMARY KEY,
    owner     TEXT,
    heartbeat TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS user_lang (
    user_id BIGINT PRIMARY KEY,
    lang    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS finished_games (
    id          BIGSERIAL PRIMARY KEY,
    finished_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    size        INT,
    vs_bot      BOOLEAN NOT NULL,
    reason      TEXT NOT NULL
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
            await migrate_elo(c)
        logging.info("База данных подключена")
    except Exception:
        logging.exception("Не удалось подключиться к базе: статистика отключена")
        pool = None


async def migrate_elo(c):
    """Однократный пересчёт рейтинга по итогам прошлых партий: старт с 0
    (по формуле «побед − поражений», умноженной на шаг; ниже нуля не бывает)."""
    async with c.transaction():
        claimed = await c.fetchval(
            "INSERT INTO meta (key, value) VALUES ('elo_start_0', '1') "
            "ON CONFLICT (key) DO NOTHING RETURNING key"
        )
        if claimed:                                   # другая копия бота уже могла это сделать
            await c.execute("UPDATE players SET elo = GREATEST(0, $1 * (wins - losses))", ELO_STEP)
            logging.info("Рейтинг пересчитан: старт с 0")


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
    """results: список (user_id, имя, 'win' | 'loss' | 'draw', выброшено_карт).
    Возвращает {user_id: {'elo': новый, 'delta': изменение}}."""
    if not pool:
        return {}

    async def run():
        out = {}
        async with pool.acquire() as c:
            async with c.transaction():
                for uid, name, outcome, cards in results:
                    delta = ELO_STEP if outcome == "win" else -ELO_STEP if outcome == "loss" else 0
                    row = await c.fetchrow("SELECT elo FROM players WHERE user_id = $1 FOR UPDATE", uid)
                    old = row["elo"] if row and row["elo"] is not None else ELO_START
                    new = max(0, old + delta)
                    await c.execute(
                        """
                        INSERT INTO players (user_id, name, games, wins, losses, draws, elo, cards_played)
                        VALUES ($1, $2, 1, $3, $4, $5, $6, $7)
                        ON CONFLICT (user_id) DO UPDATE SET
                            name = EXCLUDED.name,
                            games = players.games + 1,
                            wins = players.wins + EXCLUDED.wins,
                            losses = players.losses + EXCLUDED.losses,
                            draws = players.draws + EXCLUDED.draws,
                            elo = EXCLUDED.elo,
                            cards_played = players.cards_played + EXCLUDED.cards_played,
                            last_played = now()
                        """,
                        uid, name, int(outcome == "win"), int(outcome == "loss"),
                        int(outcome == "draw"), new, cards,
                    )
                    out[uid] = {"elo": new, "delta": new - old}
        return out

    return await _retry(run)


async def get_stats(uid):
    if not pool:
        return None

    async def run():
        async with pool.acquire() as c:
            return await c.fetchrow(
                "SELECT name, games, wins, losses, draws, COALESCE(elo, 0) AS elo, cards_played "
                "FROM players WHERE user_id = $1", uid
            )

    row = await _retry(run)
    return dict(row) if row else None


async def top(limit=10):
    if not pool:
        return []

    async def run():
        async with pool.acquire() as c:
            return await c.fetch(
                "SELECT name, games, wins, COALESCE(elo, 0) AS elo FROM players "
                "WHERE games > 0 ORDER BY COALESCE(elo, 0) DESC, wins DESC LIMIT $1", limit
            )

    return [dict(r) for r in await _retry(run)]


async def get_lang(uid):
    if not pool:
        return None

    async def run():
        async with pool.acquire() as c:
            return await c.fetchval("SELECT lang FROM user_lang WHERE user_id = $1", uid)

    return await _retry(run)


async def set_lang(uid, lang):
    if not pool:
        return

    async def run():
        async with pool.acquire() as c:
            await c.execute(
                "INSERT INTO user_lang (user_id, lang) VALUES ($1, $2) "
                "ON CONFLICT (user_id) DO UPDATE SET lang = EXCLUDED.lang", uid, lang
            )

    await _retry(run)


async def log_game(size, vs_bot, reason):
    """Журнал всех завершённых партий (для вашей админ-статистики)."""
    if not pool:
        return

    async def run():
        async with pool.acquire() as c:
            await c.execute(
                "INSERT INTO finished_games (size, vs_bot, reason) VALUES ($1, $2, $3)",
                size, vs_bot, reason,
            )

    await _retry(run)


async def admin_stats():
    if not pool:
        return None

    async def run():
        async with pool.acquire() as c:
            r = {}
            r["users_total"] = await c.fetchval("SELECT count(*) FROM users")
            r["users_day"] = await c.fetchval(
                "SELECT count(*) FROM users WHERE first_seen > now() - interval '1 day'")
            r["users_week"] = await c.fetchval(
                "SELECT count(*) FROM users WHERE first_seen > now() - interval '7 days'")
            r["players_total"] = await c.fetchval("SELECT count(*) FROM players")
            r["active_week"] = await c.fetchval(
                "SELECT count(*) FROM players WHERE last_played > now() - interval '7 days'")
            g = await c.fetchrow(
                "SELECT count(*) AS total, "
                "count(*) FILTER (WHERE finished_at > now() - interval '1 day') AS day, "
                "count(*) FILTER (WHERE finished_at > now() - interval '7 days') AS week, "
                "count(*) FILTER (WHERE vs_bot) AS bot, "
                "count(*) FILTER (WHERE NOT vs_bot) AS pvp, "
                "count(*) FILTER (WHERE reason <> 'normal') AS early "
                "FROM finished_games")
            r.update(dict(g))
            rows = await c.fetch(
                "SELECT name, games, wins, COALESCE(elo, 0) AS elo FROM players "
                "WHERE games > 0 ORDER BY COALESCE(elo, 0) DESC LIMIT 5")
            r["top"] = [dict(x) for x in rows]
            return r

    return await _retry(run)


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


# ---------- незавершённые партии (переживают перезапуск бота) ----------
async def save_game(code, data_json):
    if not pool:
        return

    async def run():
        async with pool.acquire() as c:
            await c.execute(
                "INSERT INTO active_games (code, data) VALUES ($1, $2::jsonb) "
                "ON CONFLICT (code) DO UPDATE SET data = EXCLUDED.data, updated_at = now()",
                code, data_json,
            )

    await _retry(run)


async def delete_game(code):
    if not pool:
        return

    async def run():
        async with pool.acquire() as c:
            await c.execute("DELETE FROM active_games WHERE code = $1", code)

    await _retry(run)


async def load_games():
    """[(код, json-строка)] всех сохранённых партий."""
    if not pool:
        return []

    async def run():
        async with pool.acquire() as c:
            return await c.fetch("SELECT code, data::text AS data FROM active_games")

    return [(r["code"], r["data"]) for r in await _retry(run)]


# ---------- «замок»: чтобы при обновлении одновременно не работали две копии бота ----------
LEASE_SECONDS = 15


async def acquire_lease(owner):
    """True, если замок свободен, наш или давно не обновлялся."""
    if not pool:
        return True

    async def run():
        async with pool.acquire() as c:
            got = await c.fetchval(
                "INSERT INTO instance_lease (id, owner, heartbeat) VALUES (1, $1, now()) "
                "ON CONFLICT (id) DO UPDATE SET owner = $1, heartbeat = now() "
                "WHERE instance_lease.owner IS NULL OR instance_lease.owner = $1 "
                "OR instance_lease.heartbeat < now() - make_interval(secs => $2) "
                "RETURNING owner",
                owner, float(LEASE_SECONDS),
            )
            return got is not None

    return await _retry(run)


async def heartbeat(owner):
    """Подтверждает, что копия жива. False — замок уже у другой копии."""
    if not pool:
        return True

    async def run():
        async with pool.acquire() as c:
            return await c.fetchval(
                "UPDATE instance_lease SET heartbeat = now() WHERE id = 1 AND owner = $1 RETURNING id", owner
            ) is not None

    return await _retry(run)


async def release_lease(owner):
    if not pool:
        return

    async def run():
        async with pool.acquire() as c:
            await c.execute("UPDATE instance_lease SET owner = NULL WHERE id = 1 AND owner = $1", owner)

    await _retry(run)
