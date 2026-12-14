import asyncio
import json
import logging
import math
import os
import random
import re
import time
import uuid
from urllib.parse import quote

from aiogram import BaseMiddleware, Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiohttp import web

import ai
import db
import notify
from art import waiting_image
from cards import card_image, render_board
from game import Game, Player, cs, parse_card, sort_hand
from i18n import ABOUT_RU_CODES, BOT_ABOUT, card_label, detect_lang, t
from ranks import level_label, level_of, level_short, level_tag, stats_image

logging.basicConfig(level=logging.INFO)

bot = Bot(token=os.environ["BOT_TOKEN"])
dp = Dispatcher()

games = {}      # код игры -> Game
user_game = {}  # id пользователя -> код игры
locks = {}      # код игры -> asyncio.Lock
final_msg = {}  # id пользователя -> последнее сообщение-экран с кнопками
user_lang = {}  # id пользователя -> 'ru' | 'en'
last_match = {}      # id пользователя -> данные прошлой партии (для реванша)
rematch_offers = {}  # (кто предложил, кому) -> {ts, size, name, prompt}
last_say = {}        # id пользователя -> когда отправил последнюю реплику

_admin = os.environ.get("ADMIN_ID", "").strip()
ADMIN_ID = int(_admin) if _admin.lstrip("-").isdigit() else None   # ваш Telegram ID
bg_tasks = set()

awaiting_code = {}                                          # id пользователя -> (когда нажал, id сообщения-подсказки)

INSTANCE_ID = uuid.uuid4().hex[:8]    # «имя» этой копии бота (нужно для замка при обновлении)
persist_tasks = set()                 # фоновые записи партий в базу
persist_locks = {}                    # код партии -> замок: записи идут строго по порядку

TURN_TIMEOUT = int(os.environ.get("TURN_TIMEOUT", "180"))   # сек. на ход, потом поражение
WARN_BEFORE = 30                                            # за сколько секунд начать отсчёт
COUNTDOWN_STEP = 2                                          # как часто менять число (сек.)
LOBBY_TIMEOUT = 30 * 60                                     # сколько ждём друга, сек.
REMATCH_TTL = 10 * 60                                       # сколько живёт предложение реванша
SAY_COOLDOWN = 4                                            # пауза между репликами, сек.
SAYS = ("ok", "haha", "hurry", "gg")
SAY_ICONS = {"ok": "👍", "haha": "😂", "hurry": "⏳", "gg": "🤝"}

FEEDBACK_MAX = 1500          # макс. длина отзыва (с фото — 800, из-за лимита подписи)
FEEDBACK_MAX_PHOTO = 800
FEEDBACK_COOLDOWN = 30       # сек. между отзывами одного человека
awaiting_feedback = {}       # id пользователя -> (когда нажал, id сообщения-подсказки)
last_feedback = {}           # id пользователя -> когда отправил последний отзыв


# ---------- язык ----------
def L(uid):
    return user_lang.get(uid, "ru")


async def load_lang(uid, code=None):
    """Загружает язык пользователя: сохранённый выбор, иначе язык его Telegram."""
    if uid in user_lang:
        return
    lang = None
    if db.enabled():
        try:
            lang = await db.get_lang(uid)
        except Exception:
            logging.exception("Не удалось прочитать язык")
    user_lang[uid] = lang or detect_lang(code)


async def ensure_lang(user):
    await load_lang(user.id, getattr(user, "language_code", None))


class LangMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user is not None:
            await ensure_lang(user)
        return await handler(event, data)


# ---------- мелкие помощники ----------
def nick(user):
    return user.username or user.first_name or str(user.id)


def humans(game):
    return [p for p in game.players if not p.is_bot]


def photo(card, w=170, lang="ru"):
    return BufferedInputFile(card_image(card, w, lang), filename="card.png")


def fmt_delta(d):
    return f"+{d}" if d > 0 else f"−{-d}" if d < 0 else "±0"


def winrate(s):
    return round(s["wins"] / s["games"] * 100) if s["games"] else 0


def new_code():
    code = str(random.randint(1000, 9999))
    while code in games:
        code = str(random.randint(1000, 9999))
    return code


def spawn(coro):
    """Запускает задачу в фоне, чтобы не задерживать ответ пользователю."""
    task = asyncio.create_task(coro)
    bg_tasks.add(task)
    task.add_done_callback(bg_tasks.discard)


async def notify_admin(text):
    if ADMIN_ID:
        try:
            await bot.send_message(ADMIN_ID, text)
        except Exception:
            logging.exception("Не удалось отправить уведомление владельцу")
    await notify.send_email("Новый пользователь в дурак-боте", text)


async def track_new_user(user):
    """Если пользователь заходит впервые — сообщаем владельцу (Telegram и/или почта)."""
    if not db.enabled() or user.id == ADMIN_ID:
        return
    try:
        if not await db.register_user(user.id, user.full_name, user.username):
            return
        total = await db.count_users()
    except Exception:
        logging.exception("Не удалось записать пользователя")
        return
    uname = f"@{user.username}" if user.username else "без username"
    await notify_admin(
        f"🆕 Новый пользователь: {user.full_name} ({uname}, id {user.id})\n"
        f"Всего пользователей: {total}"
    )


async def safe_delete(chat_id, msg_id):
    try:
        await bot.delete_message(chat_id, msg_id)
    except Exception:
        pass


async def delete_many(chat_id, ids):
    """Удаляет пачкой (до 100 за запрос); если не вышло — по одному."""
    ids = sorted(set(ids))
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        try:
            await bot.delete_messages(chat_id, chunk)
        except Exception:
            for mid in chunk:
                await safe_delete(chat_id, mid)


# ---------- клавиатуры ----------
def _btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def _url(text, url):
    return InlineKeyboardButton(text=text, url=url)


def _copy(text, value):
    return InlineKeyboardButton(text=text, copy_text=CopyTextButton(text=value))


def _kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _stats_row(lang):
    return [_btn(t(lang, "btn_stats"), "menu|stats"), _btn(t(lang, "btn_top"), "menu|top")]


def home_kb(uid):
    lang = L(uid)
    rows = [[_btn(t(lang, "btn_play"), "menu|play")]]
    if db.enabled():
        rows.append(_stats_row(lang))
    last = [_btn(t(lang, "btn_rules"), "menu|rules")]
    if ADMIN_ID:
        last.append(_btn(t(lang, "btn_feedback"), "menu|feedback"))
    rows.append(last)
    bottom = [_btn(t(lang, "btn_lang"), "menu|lang")]
    if uid == ADMIN_ID:
        bottom.append(_btn("🔧 Админ", "menu|admin"))     # видна только владельцу
    rows.append(bottom)
    return _kb(rows)


def back_kb(uid, target="home"):
    return _kb([[_btn(t(L(uid), "btn_back"), f"menu|{target}")]])


def feedback_cancel_kb(uid):
    return _kb([[_btn(t(L(uid), "btn_cancel"), "fb|cancel")]])


def mode_kb(uid):
    lang = L(uid)
    return _kb([
        [_btn(t(lang, "btn_friend"), "mode|friend"), _btn(t(lang, "btn_bot"), "mode|bot")],
        [_btn(t(lang, "btn_back"), "menu|home")],
    ])


def friend_kb(uid):
    lang = L(uid)
    return _kb([
        [_btn(t(lang, "btn_create"), "friend|create"), _btn(t(lang, "btn_join"), "friend|join")],
        [_btn(t(lang, "btn_back"), "menu|play")],
    ])


def size_kb(uid, mode):
    lang = L(uid)
    back = "mode|friend" if mode == "friend" else "menu|play"
    return _kb([
        [_btn(t(lang, "btn_size", n=n), f"size|{mode}|{n}") for n in (24, 36, 52)],
        [_btn(t(lang, "btn_back"), back)],
    ])


def join_prompt_kb(uid):
    return _kb([[_btn(t(L(uid), "btn_back"), "mode|friend")]])


def lobby_kb(uid, code, link):
    """Кнопки под сообщением «ждём соперника»."""
    lang = L(uid)
    share = (f"https://t.me/share/url?url={quote(link, safe='')}"
             f"&text={quote(t(lang, 'invite_text', code=code), safe='')}")
    return _kb([
        [_url(t(lang, "btn_invite"), share)],
        [_copy(t(lang, "btn_copy_link"), link), _copy(t(lang, "btn_copy_code"), code)],
        [_btn(t(lang, "btn_cancel_game"), f"lobby|cancel|{code}")],
    ])


def after_kb(uid, rematch=False):
    lang = L(uid)
    rows = []
    if rematch:
        rows.append([_btn(t(lang, "btn_rematch"), "rm|go")])
    rows.append([_btn(t(lang, "btn_newgame"), "menu|play")])
    if db.enabled():
        rows.append(_stats_row(lang))
    rows.append([_btn(t(lang, "btn_menu"), "menu|home")])
    return _kb(rows)


def stats_kb(uid):
    lang = L(uid)
    return _kb([[_btn(t(lang, "btn_top"), "menu|top"), _btn(t(lang, "btn_back"), "menu|home")]])


def admin_kb():
    return _kb([[_btn("🔄 Обновить", "menu|admin"), _btn("« Назад", "menu|home")]])


async def send_screen(uid, text, kb):
    """Экран с кнопками. Прошлый такой экран убираем, чтобы чат не разрастался."""
    old = final_msg.pop(uid, None)
    if old:
        await safe_delete(uid, old)
    m = await bot.send_message(uid, text, reply_markup=kb)
    final_msg[uid] = m.message_id


async def send_final(uid, text, rematch=False):
    await send_screen(uid, text, after_kb(uid, rematch))


async def show(cb, text, kb):
    """Меняет текст и кнопки того же сообщения (без новых сообщений в чате).
    Если сообщение — картинка (например, экран статистики), оно заменяется новым."""
    try:
        await cb.message.edit_text(text, reply_markup=kb)
        return cb.message.message_id
    except Exception as e:
        if "not modified" in str(e):
            return cb.message.message_id
        uid = cb.from_user.id
        await safe_delete(cb.message.chat.id, cb.message.message_id)
        final_msg.pop(uid, None)
        await send_screen(uid, text, kb)
        return final_msg.get(uid)


# ---------- отправка событий и поля ----------
async def send_events(game, events):
    for key, data, card in events:
        for p in humans(game):
            lang = L(p.id)
            text = t(lang, "ev_" + key, c=card_label(card, lang) if card else "", **data)
            if card:
                m = await bot.send_photo(p.id, photo(card, 170, lang), caption=text)
            else:
                m = await bot.send_message(p.id, text)
            p.msgs.append(m.message_id)


def caption(game, p):
    lang = L(p.id)
    if game.actor is p:
        if game.phase == "defend":
            return t(lang, "cap_defend", c=card_label(game.table[-1][0], lang))
        if game.phase == "take":
            return t(lang, "cap_take", name=game.defender.name)
        if not game.table:
            return t(lang, "cap_first")
        return t(lang, "cap_add")
    return t(lang, "cap_wait", name=game.actor.name)


def board_photo(game, p):
    opp = game.other(p)
    playable = set(game.options()) if game.actor is p else None
    data = render_board(game.trump_card, len(game.deck), opp.name, len(opp.hand),
                        game.table, sort_hand(p.hand), playable, L(p.id))
    return BufferedInputFile(data, filename="board.jpg")


def say_row(game):
    return [_btn(SAY_ICONS[k], f"say|{game.id}|{k}") for k in SAYS]


def keyboard(game, p):
    lang = L(p.id)
    rows = []
    if game.actor is p:
        row = []
        for c in sort_hand(game.options()):
            row.append(_btn(card_label(c, lang), f"c|{game.id}|{cs(c)}"))
            if len(row) == 4:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        if game.phase == "defend":
            rows.append([_btn(t(lang, "btn_take"), f"t|{game.id}")])
        elif game.phase == "take":
            rows.append([_btn(t(lang, "btn_done"), f"b|{game.id}")])
        elif game.table:
            rows.append([_btn(t(lang, "btn_bito"), f"b|{game.id}")])
    if not game.vs_bot:
        rows.append(say_row(game))
    return _kb(rows) if rows else None


async def clear_warning(game):
    """Убирает сообщение с отсчётом, если оно есть."""
    if game.warn_msg:
        chat_id, msg_id = game.warn_msg
        game.warn_msg = None
        await safe_delete(chat_id, msg_id)


async def refresh(game):
    await clear_warning(game)
    for p in humans(game):
        if p.status_msg:
            await safe_delete(p.id, p.status_msg)
        m = await bot.send_photo(p.id, board_photo(game, p), caption=caption(game, p),
                                 reply_markup=keyboard(game, p))
        p.status_msg = m.message_id
    save(game)


def snapshot(game):
    """Состояние партии + язык каждого игрока (язык из настроек Telegram иначе не сохраняется)."""
    d = game.to_dict()
    d["langs"] = {str(p.id): L(p.id) for p in humans(game)}
    return json.dumps(d, ensure_ascii=False)


def save(game):
    """Сохраняет состояние партии в базу (в фоне), чтобы она пережила обновление бота."""
    if not db.enabled() or games.get(game.id) is not game or game.finished:
        return
    data = snapshot(game)                                   # снимок делаем сразу
    task = asyncio.create_task(_write_game(game.id, data))
    persist_tasks.add(task)
    task.add_done_callback(persist_tasks.discard)


async def _write_game(code, data):
    async with persist_locks.setdefault(code, asyncio.Lock()):      # записи идут по порядку
        try:
            await db.save_game(code, data)
        except Exception:
            logging.exception("Не удалось сохранить партию")


def unsave(code):
    if not db.enabled():
        return
    task = asyncio.create_task(_delete_game(code))
    persist_tasks.add(task)
    task.add_done_callback(persist_tasks.discard)


async def _delete_game(code):
    async with persist_locks.setdefault(code, asyncio.Lock()):
        try:
            await db.delete_game(code)
        except Exception:
            logging.exception("Не удалось удалить сохранённую партию")


async def cleanup(game):
    """Завершает партию и удаляет из чатов все её сообщения."""
    for p in game.players:
        user_game.pop(p.id, None)
        ids = list(p.msgs)
        if p.status_msg:
            ids.append(p.status_msg)
        p.msgs.clear()
        p.status_msg = None
        if not p.is_bot and ids:
            await delete_many(p.id, ids)
    if game.lobby_msg:
        await safe_delete(*game.lobby_msg)
        game.lobby_msg = None
    games.pop(game.id, None)
    locks.pop(game.id, None)
    unsave(game.id)


# ---------- экран статистики ----------
async def stats_screen(uid, base_msg_id=None):
    """Короткая «анимация» подсчёта, затем карточка: значок уровня, ELO, шкала прогресса.
    base_msg_id — сообщение, которое превращаем в «Подсчёт ELO…» (иначе создаём новое)."""
    lang = L(uid)
    s = await db.get_stats(uid)
    if not s:
        return False
    base = base_msg_id
    base_text = t(lang, "calc_elo")
    try:
        for i, dots in enumerate((".", "..", "...")):
            if base is None:
                base = (await bot.send_message(uid, base_text + dots)).message_id
            else:
                await bot.edit_message_text(base_text + dots, chat_id=uid, message_id=base)
            await asyncio.sleep(0.5)
    except Exception:
        logging.debug("Не удалось показать анимацию подсчёта", exc_info=True)
    level = level_of(s["elo"])
    caption_text = t(lang, "stats_caption", name=s["name"], elo=s["elo"],
                     lvl=level_label(level, lang), wr=winrate(s), cards=s["cards_played"])
    old = final_msg.pop(uid, None)
    msg = await bot.send_photo(
        uid, BufferedInputFile(stats_image(lang, s["elo"]), filename="stats.png"),
        caption=caption_text, reply_markup=stats_kb(uid),
    )
    final_msg[uid] = msg.message_id
    for mid in {base, old} - {None, msg.message_id}:
        await safe_delete(uid, mid)
    return True


# ---------- результат партии: ELO и статистика ----------
async def settle(game, loser=None, reason="normal"):
    """Записывает результат в базу. Возвращает {id игрока: строка про ELO}."""
    lines = {}
    try:
        await db.log_game(game.size, game.vs_bot, reason)
        if game.vs_bot or not db.enabled():
            return lines
        if game.draw:
            outcome = {p.id: "draw" for p in game.players}
        elif loser is not None:
            outcome = {p.id: ("loss" if p is loser else "win") for p in game.players}
        else:
            outcome = {p.id: ("win" if p is game.winner else "loss") for p in game.players}
        res = await db.record_game(
            [(p.id, p.name, outcome[p.id], p.cards_played) for p in game.players]
        )
        for p in game.players:
            s = await db.get_stats(p.id)
            lang = L(p.id)
            new_elo, delta = res[p.id]["elo"], res[p.id]["delta"]
            lvl_old, lvl_new = level_of(new_elo - delta), level_of(new_elo)
            line = t(lang, "elo_line", elo=new_elo, delta=fmt_delta(delta),
                     lvl=level_label(lvl_new, lang), wr=winrate(s) if s else 0)
            if lvl_new > lvl_old:
                line += "\n" + t(lang, "level_up", lvl=level_short(lvl_new, lang))
            elif lvl_new < lvl_old:
                line += "\n" + t(lang, "level_down", lvl=level_short(lvl_new, lang))
            lines[p.id] = line
    except Exception:
        logging.exception("Не удалось сохранить статистику")
    return lines


def with_line(text, line):
    return text + (f"\n\n{line}" if line else "")


async def finish(game):
    await cleanup(game)
    lines = await settle(game, reason="normal")
    for p in humans(game):
        opp = game.other(p)
        last_match[p.id] = {"opp": None if game.vs_bot else opp.id, "opp_name": opp.name,
                            "size": game.size, "bot": game.vs_bot}
    for p in humans(game):
        lang = L(p.id)
        opp = game.other(p)
        if game.draw:
            head = t(lang, "fin_draw")
        elif p is game.winner:
            head = t(lang, "fin_win", opp=opp.name)
        else:
            head = t(lang, "fin_lose", opp=opp.name)
        extra = t(lang, "fin_bot_note") if game.vs_bot else lines.get(p.id)
        await send_final(p.id, with_line(head, extra), rematch=True)


def top_text(rows, lang):
    medals = ["🥇", "🥈", "🥉"]
    out = [t(lang, "top_title")]
    for i, r in enumerate(rows):
        mark = medals[i] if i < 3 else f"{i + 1}."
        out.append(t(lang, "top_line", mark=mark, name=r["name"], elo=r["elo"],
                     lvl=level_tag(level_of(r["elo"]), lang), wr=winrate(r)))
    return "\n".join(out)


def admin_text(s):
    if not s:
        return "🔧 База данных не подключена."
    lines = [
        "🔧 Статистика бота", "",
        f"👥 Пользователей: {s['users_total']} (за сутки +{s['users_day']}, за неделю +{s['users_week']})",
        f"🎮 Играли с людьми: {s['players_total']}, активны за неделю: {s['active_week']}", "",
        f"🃏 Партий всего: {s['total']} (с людьми {s['pvp']}, с ботом {s['bot']})",
        f"За сутки: {s['day']} · за неделю: {s['week']}",
        f"Досрочно (сдача, таймер): {s['early']}",
    ]
    if s["top"]:
        lines += ["", "🏆 Топ по ELO:"]
        lines += [f"{i}. {r['name']} — {r['elo']} ({r['games']} игр)" for i, r in enumerate(s["top"], 1)]
    return "\n".join(lines)


# ---------- главное меню ----------
@dp.callback_query(F.data.startswith("menu|"))
async def cb_menu(cb: CallbackQuery):
    action = cb.data.split("|")[1]
    uid = cb.from_user.id
    lang = L(uid)
    awaiting_code.pop(uid, None)
    if action in ("play", "new"):
        if uid in user_game:
            await cb.answer(t(lang, "in_game"), show_alert=True)
            return
        await show(cb, t(lang, "mode_text"), mode_kb(uid))
    elif action == "home":
        await show(cb, t(lang, "home"), home_kb(uid))
    elif action == "rules":
        await show(cb, t(lang, "rules"), back_kb(uid))
    elif action == "lang":
        user_lang[uid] = "en" if lang == "ru" else "ru"
        try:
            await db.set_lang(uid, user_lang[uid])
        except Exception:
            logging.exception("Не удалось сохранить язык")
        await show(cb, t(L(uid), "home"), home_kb(uid))
    elif action == "feedback":
        if not ADMIN_ID:
            await cb.answer(t(lang, "fb_unavailable_alert"), show_alert=True)
            return
        mid = await show(cb, t(lang, "fb_prompt"), feedback_cancel_kb(uid))
        awaiting_feedback[uid] = (time.monotonic(), mid)
    elif action == "stats":
        s = await db.get_stats(uid) if db.enabled() else None
        if not s:
            await cb.answer(t(lang, "no_games"), show_alert=True)
            return
        await cb.answer()
        await stats_screen(uid, cb.message.message_id)
        return
    elif action == "top":
        rows = await db.top(10) if db.enabled() else []
        if not rows:
            await cb.answer(t(lang, "top_empty"), show_alert=True)
            return
        await show(cb, top_text(rows, lang), back_kb(uid))
    elif action == "admin":
        if uid != ADMIN_ID:                      # для остальных кнопки не существует
            await cb.answer()
            return
        s = await db.admin_stats() if db.enabled() else None
        await show(cb, admin_text(s), admin_kb())
    await cb.answer()


# ---------- команды ----------
@dp.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject):
    spawn(track_new_user(message.from_user))
    uid = message.from_user.id
    if command.args:
        await join_game(message, command.args.strip())
    else:
        await send_screen(uid, t(L(uid), "hello") + t(L(uid), "home"), home_kb(uid))


@dp.message(Command("menu"))
@dp.message(Command("help"))
async def cmd_menu(message: Message):
    uid = message.from_user.id
    await send_screen(uid, t(L(uid), "home"), home_kb(uid))


@dp.message(Command("rules"))
async def cmd_rules(message: Message):
    uid = message.from_user.id
    await send_screen(uid, t(L(uid), "rules"), back_kb(uid))


@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    if not ADMIN_ID or message.from_user.id != ADMIN_ID:
        return                                   # посторонним бот не отвечает вовсе
    s = await db.admin_stats() if db.enabled() else None
    await send_screen(message.from_user.id, admin_text(s), admin_kb())


@dp.message(Command("new"))
async def cmd_new(message: Message):
    uid = message.from_user.id
    if uid in user_game:
        await message.answer(t(L(uid), "in_game_cmd"))
        return
    await send_screen(uid, t(L(uid), "mode_text"), mode_kb(uid))


@dp.callback_query(F.data.startswith("mode|"))
async def cb_mode(cb: CallbackQuery):
    mode = cb.data.split("|")[1]
    uid = cb.from_user.id
    awaiting_code.pop(uid, None)
    if mode == "friend":
        await show(cb, t(L(uid), "friend_text"), friend_kb(uid))
    else:
        await show(cb, t(L(uid), "size_text"), size_kb(uid, mode))
    await cb.answer()


@dp.callback_query(F.data.startswith("friend|"))
async def cb_friend(cb: CallbackQuery):
    action = cb.data.split("|")[1]
    uid = cb.from_user.id
    lang = L(uid)
    if uid in user_game:
        await cb.answer(t(lang, "in_game"), show_alert=True)
        return
    if action == "create":
        awaiting_code.pop(uid, None)
        await show(cb, t(lang, "size_text"), size_kb(uid, "friend"))
    elif action == "join":
        awaiting_feedback.pop(uid, None)
        mid = await show(cb, t(lang, "join_prompt"), join_prompt_kb(uid))
        awaiting_code[uid] = (time.monotonic(), mid)
    await cb.answer()


async def start_bot_game(user, size, host_msg_id=None):
    """Новая партия против бота; сообщение хозяина (если есть) удалится вместе с партией."""
    uid = user.id
    lang = L(uid)
    code = new_code()
    game = Game(code, size)
    host = Player(uid, nick(user))
    if host_msg_id:
        host.msgs.append(host_msg_id)
    game.players.append(host)
    game.players.append(Player(ai.BOT_ID, "🤖 " + t(lang, "bot_name")))
    games[code] = game
    user_game[uid] = code
    old = final_msg.pop(uid, None)
    if old and old != host_msg_id:
        await safe_delete(uid, old)
    if host_msg_id:
        try:
            await bot.edit_message_text(t(lang, "game_with_bot", size=size),
                                        chat_id=uid, message_id=host_msg_id)
        except Exception:
            pass
    await begin(game)


@dp.callback_query(F.data.startswith("size|"))
async def cb_size(cb: CallbackQuery):
    uid = cb.from_user.id
    lang = L(uid)
    if uid in user_game:
        await cb.answer(t(lang, "in_game"), show_alert=True)
        return
    _, mode, n = cb.data.split("|")
    size = int(n)
    await cb.answer()
    if mode == "bot":
        await start_bot_game(cb.from_user, size, cb.message.message_id)
        return
    code = new_code()
    game = Game(code, size)
    game.players.append(Player(uid, nick(cb.from_user)))
    games[code] = game
    user_game[uid] = code
    old = final_msg.pop(uid, None)
    if old and old != cb.message.message_id:
        await safe_delete(uid, old)
    await safe_delete(uid, cb.message.message_id)          # меню выбора колоды больше не нужно
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={code}"
    caption_text = t(lang, "lobby_caption", size=size, code=code)
    try:
        msg = await bot.send_photo(
            uid, BufferedInputFile(waiting_image(lang, size, code), filename="waiting.jpg"),
            caption=caption_text, reply_markup=lobby_kb(uid, code, link),
        )
    except Exception:
        logging.exception("Не удалось отправить картинку ожидания")
        msg = await bot.send_message(uid, caption_text, reply_markup=lobby_kb(uid, code, link))
    game.lobby_msg = (uid, msg.message_id)
    save(game)


@dp.callback_query(F.data.startswith("lobby|cancel|"))
async def cb_lobby_cancel(cb: CallbackQuery):
    code = cb.data.split("|")[2]
    uid = cb.from_user.id
    lang = L(uid)
    async with locks.setdefault(code, asyncio.Lock()):
        game = games.get(code)
        if not game or len(game.players) >= 2 or game.players[0].id != uid:
            await cb.answer(t(lang, "game_over_alert"), show_alert=True)
            await safe_delete(cb.message.chat.id, cb.message.message_id)
            return
        await cb.answer()
        await cleanup(game)
    await send_final(uid, t(lang, "game_cancelled"))


async def begin(game):
    """Раздача, стартовые сообщения и (если ходит бот) его первый ход."""
    if game.lobby_msg:
        await safe_delete(*game.lobby_msg)
        game.lobby_msg = None
    game.start()
    first = game.attacker
    for p in humans(game):
        lang = L(p.id)
        m = await bot.send_photo(
            p.id, photo(game.trump_card, 230, lang),
            caption=t(lang, "start_caption", size=game.size,
                      trump=card_label(game.trump_card, lang), first=first.name),
        )
        p.msgs.append(m.message_id)
    await refresh(game)
    async with locks.setdefault(game.id, asyncio.Lock()):
        await run_bot(game)


async def run_bot(game):
    """Пока ходит бот — делает ходы (с небольшой паузой, чтобы было похоже на человека)."""
    moved = False
    while not game.finished and games.get(game.id) is game and game.actor.is_bot:
        await asyncio.sleep(random.uniform(1.0, 2.0))
        if games.get(game.id) is not game:
            return
        me = game.actor
        act = ai.choose(game)
        if act[0] == "play":
            err, ev = game.play(me.id, act[1])
        elif act[0] == "take":
            err, ev = game.take(me.id)
        else:
            err, ev = game.done(me.id)
        if err:
            logging.error("Ошибка хода бота: %s %s", err, act)
            err, ev = game.take(me.id)
            if err:
                err, ev = game.done(me.id)
            if err:
                break
        moved = True
        await send_events(game, ev)
    if games.get(game.id) is not game:
        return
    if game.finished:
        await finish(game)
    elif moved:
        await refresh(game)


async def reserve_join(user, code):
    """Занимает место в чужой игре. Возвращает (игра, None) или (None, код ошибки)."""
    uid = user.id
    if uid in user_game:
        return None, "in_game"
    async with locks.setdefault(code, asyncio.Lock()):
        game = games.get(code)
        if not game or len(game.players) >= 2:
            return None, "not_found"
        game.players.append(Player(uid, nick(user)))
        user_game[uid] = code
    old = final_msg.pop(uid, None)
    if old:
        await safe_delete(uid, old)
    return game, None


async def join_game(message: Message, code: str):
    lang = L(message.from_user.id)
    game, err = await reserve_join(message.from_user, code)
    if err == "in_game":
        await message.answer(t(lang, "in_game_cmd"))
    elif err:
        await message.answer(t(lang, "join_fail"))
    else:
        await begin(game)


def is_awaiting_code(uid):
    item = awaiting_code.get(uid)
    if not item:
        return False
    if time.monotonic() - item[0] > 600:
        awaiting_code.pop(uid, None)
        return False
    return True


async def handle_code(message):
    """Игрок нажал «Присоединиться» и прислал текст — ждём четыре цифры."""
    uid = message.from_user.id
    lang = L(uid)
    prompt = awaiting_code[uid][1]
    code = message.text.strip()
    await safe_delete(uid, message.message_id)             # убираем набранный код из чата
    err_key = None
    if not re.fullmatch(r"\d{4}", code):
        err_key = "join_bad_format"
    else:
        game, err = await reserve_join(message.from_user, code)
        if err is None:
            awaiting_code.pop(uid, None)
            if prompt:
                await safe_delete(uid, prompt)
            await begin(game)
            return
        err_key = "in_game" if err == "in_game" else "join_not_found"
    if prompt:                                             # ошибку показываем в том же сообщении
        try:
            await bot.edit_message_text(t(lang, err_key), chat_id=uid, message_id=prompt,
                                        reply_markup=join_prompt_kb(uid))
        except Exception:
            pass


@dp.message(Command("join"))
async def cmd_join(message: Message, command: CommandObject):
    if not command.args:
        await message.answer(t(L(message.from_user.id), "join_usage"))
        return
    await join_game(message, command.args.strip())


@dp.message(Command("stop"))
async def cmd_stop(message: Message):
    uid = message.from_user.id
    lang = L(uid)
    code = user_game.get(uid)
    game = games.get(code)
    if not game:
        await message.answer(t(lang, "not_in_game"))
        return
    if len(game.players) < 2 or game.vs_bot:
        # игра ещё не началась или идёт против бота — просто выходим, без рейтинга
        await cleanup(game)
        await send_final(uid, t(lang, "game_cancelled"))
        return
    await message.answer(
        t(lang, "stop_confirm"),
        reply_markup=_kb([[_btn(t(lang, "btn_surrender"), f"stop|{code}|yes"),
                           _btn(t(lang, "btn_continue"), f"stop|{code}|no")]]),
    )


@dp.callback_query(F.data.startswith("stop|"))
async def cb_stop(cb: CallbackQuery):
    _, code, answer = cb.data.split("|")
    uid = cb.from_user.id
    lang = L(uid)
    game = games.get(code)
    if not game or game.player(uid) is None:
        await cb.answer(t(lang, "game_over_alert"), show_alert=True)
        await safe_delete(cb.message.chat.id, cb.message.message_id)
        return
    if answer == "no":
        await cb.answer(t(lang, "continuing"))
        await safe_delete(cb.message.chat.id, cb.message.message_id)
        return
    async with locks.setdefault(code, asyncio.Lock()):
        if games.get(code) is not game:
            await cb.answer(t(lang, "game_over_alert"), show_alert=True)
            return
        me = game.player(uid)
        opp = game.other(me)
        await cleanup(game)
        lines = await settle(game, loser=me, reason="forfeit")
        await cb.answer()
        await safe_delete(cb.message.chat.id, cb.message.message_id)
        await send_final(me.id, with_line(t(lang, "surrendered"), lines.get(me.id)))
        await send_final(opp.id, with_line(t(L(opp.id), "opp_left", name=me.name), lines.get(opp.id)))


@dp.message(Command("stats"))
async def cmd_stats(message: Message):
    uid = message.from_user.id
    lang = L(uid)
    if not db.enabled():
        await message.answer(t(lang, "stats_off"))
        return
    if not await stats_screen(uid):
        await message.answer(t(lang, "no_games_cmd"))


@dp.message(Command("top"))
async def cmd_top(message: Message):
    lang = L(message.from_user.id)
    if not db.enabled():
        await message.answer(t(lang, "stats_off"))
        return
    rows = await db.top(10)
    if not rows:
        await message.answer(t(lang, "top_empty_cmd"))
        return
    await message.answer(top_text(rows, lang))


# ---------- ходы ----------
async def handle_action(cb: CallbackQuery, action):
    code = cb.data.split("|")[1]
    uid = cb.from_user.id
    game = games.get(code)
    if not game or game.player(uid) is None:
        await cb.answer(t(L(uid), "game_over_alert"), show_alert=True)
        return
    lock = locks.setdefault(code, asyncio.Lock())
    async with lock:
        err, events = action(game)
        if err:
            await cb.answer(t(L(uid), "err_" + err), show_alert=True)
            return
        await cb.answer()
        await send_events(game, events)
        if game.finished:
            await finish(game)
        else:
            await refresh(game)
            await run_bot(game)


@dp.callback_query(F.data.startswith("c|"))
async def cb_card(cb: CallbackQuery):
    card = parse_card(cb.data.split("|")[2])
    await handle_action(cb, lambda g: g.play(cb.from_user.id, card))


@dp.callback_query(F.data.startswith("t|"))
async def cb_take(cb: CallbackQuery):
    await handle_action(cb, lambda g: g.take(cb.from_user.id))


@dp.callback_query(F.data.startswith("b|"))
async def cb_done(cb: CallbackQuery):
    await handle_action(cb, lambda g: g.done(cb.from_user.id))


# ---------- быстрые реплики ----------
@dp.callback_query(F.data.startswith("say|"))
async def cb_say(cb: CallbackQuery):
    _, code, key = cb.data.split("|")
    uid = cb.from_user.id
    lang = L(uid)
    game = games.get(code)
    if not game or game.player(uid) is None or game.vs_bot or key not in SAYS:
        await cb.answer(t(lang, "game_over_alert"), show_alert=True)
        return
    now = time.monotonic()
    if now - last_say.get(uid, -1e9) < SAY_COOLDOWN:
        await cb.answer(t(lang, "say_wait"))
        return
    last_say[uid] = now
    me = game.player(uid)
    opp = game.other(me)
    old = game.say_msg.pop(opp.id, None)          # прошлую реплику убираем: чат не растёт
    if old:
        await safe_delete(opp.id, old)
    ol = L(opp.id)
    m = await bot.send_message(opp.id, t(ol, "say_line", name=me.name, phrase=t(ol, "say_" + key)))
    game.say_msg[opp.id] = m.message_id
    opp.msgs.append(m.message_id)
    save(game)
    await cb.answer(t(lang, "say_sent"))


# ---------- реванш ----------
@dp.callback_query(F.data == "rm|go")
async def cb_rematch(cb: CallbackQuery):
    uid = cb.from_user.id
    lang = L(uid)
    m = last_match.get(uid)
    if not m:
        await cb.answer(t(lang, "rm_none"), show_alert=True)
        return
    if uid in user_game:
        await cb.answer(t(lang, "in_game"), show_alert=True)
        return
    if m["bot"]:                                   # с ботом — сразу новая партия
        final_msg.pop(uid, None)
        await cb.answer()
        await start_bot_game(cb.from_user, m["size"], cb.message.message_id)
        return
    opp = m["opp"]
    if opp in user_game:
        await cb.answer(t(lang, "rm_busy"), show_alert=True)
        return
    now = time.monotonic()
    back = rematch_offers.get((opp, uid))
    if back and now - back["ts"] < REMATCH_TTL:    # соперник уже предлагал — сразу играем
        await accept_rematch(opp, uid, nick(cb.from_user), None)
        await cb.answer()
        return
    mine = rematch_offers.get((uid, opp))
    if mine and now - mine["ts"] < REMATCH_TTL:
        await cb.answer(t(lang, "rm_already"))
        return
    rematch_offers[(uid, opp)] = {"ts": now, "size": m["size"], "name": nick(cb.from_user)}
    try:
        await bot.send_message(
            opp, t(L(opp), "rm_offer", name=nick(cb.from_user)),
            reply_markup=_kb([[_btn(t(L(opp), "btn_accept"), f"rm|yes|{uid}"),
                               _btn(t(L(opp), "btn_decline"), f"rm|no|{uid}")]]),
        )
    except Exception:
        logging.exception("Не удалось отправить предложение реванша")
    await cb.answer(t(lang, "rm_sent"))


async def accept_rematch(a, b, b_name, prompt_msg):
    """a предлагал, b соглашается. Убираем старые экраны и начинаем партию."""
    offer = rematch_offers.pop((a, b), None)
    rematch_offers.pop((b, a), None)
    if prompt_msg:
        await safe_delete(b, prompt_msg)
    for uid in (a, b):
        old = final_msg.pop(uid, None)
        if old:
            await safe_delete(uid, old)
    code = new_code()
    game = Game(code, offer["size"])
    game.players += [Player(a, offer["name"]), Player(b, b_name)]
    games[code] = game
    user_game[a] = user_game[b] = code
    await begin(game)


@dp.callback_query(F.data.startswith("rm|yes|"))
async def cb_rematch_yes(cb: CallbackQuery):
    a = int(cb.data.split("|")[2])
    b = cb.from_user.id
    lang = L(b)
    offer = rematch_offers.get((a, b))
    if not offer or time.monotonic() - offer["ts"] > REMATCH_TTL:
        rematch_offers.pop((a, b), None)
        await cb.answer(t(lang, "rm_expired"), show_alert=True)
        await safe_delete(b, cb.message.message_id)
        return
    if a in user_game or b in user_game:
        await cb.answer(t(lang, "rm_busy"), show_alert=True)
        return
    await cb.answer()
    await accept_rematch(a, b, nick(cb.from_user), cb.message.message_id)


@dp.callback_query(F.data.startswith("rm|no|"))
async def cb_rematch_no(cb: CallbackQuery):
    a = int(cb.data.split("|")[2])
    b = cb.from_user.id
    offer = rematch_offers.pop((a, b), None)
    await safe_delete(b, cb.message.message_id)
    await cb.answer()
    if offer:
        try:
            await bot.send_message(a, t(L(a), "rm_declined", name=nick(cb.from_user)))
        except Exception:
            logging.exception("Не удалось сообщить об отказе")


# ---------- обратная связь ----------
def is_awaiting(uid):
    item = awaiting_feedback.get(uid)
    if not item:
        return False
    if time.monotonic() - item[0] > 600:            # передумал — подсказка устарела
        awaiting_feedback.pop(uid, None)
        return False
    return True


async def deliver_feedback(message, text, photo_id=None, limit=FEEDBACK_MAX):
    user = message.from_user
    uid = user.id
    lang = L(uid)
    if len(text) > limit:
        await message.answer(t(lang, "fb_too_long", n=len(text), limit=limit))
        return
    wait = FEEDBACK_COOLDOWN - (time.monotonic() - last_feedback.get(uid, -1e9))
    if wait > 0:
        await message.answer(t(lang, "fb_wait", n=math.ceil(wait)))
        return
    uname = f"@{user.username}" if user.username else "без username"
    header = f"📩 Отзыв от {user.full_name} ({uname}, id {uid})"
    try:
        if photo_id:
            await bot.send_photo(ADMIN_ID, photo_id, caption=f"{header}\n\n{text}")
        else:
            await bot.send_message(ADMIN_ID, f"{header}\n\n{text}")
    except Exception:
        logging.exception("Не удалось отправить отзыв владельцу")
        await message.answer(t(lang, "fb_fail"))
        return
    last_feedback[uid] = time.monotonic()
    item = awaiting_feedback.pop(uid, None)
    done = t(lang, "fb_thanks")
    if item and item[1]:
        try:
            await bot.edit_message_text(done, chat_id=uid, message_id=item[1], reply_markup=home_kb(uid))
            return
        except Exception:
            pass
    await send_screen(uid, done, home_kb(uid))


async def relay_reply(message):
    """Владелец отвечает (reply) на сообщение с отзывом — ответ уходит автору отзыва."""
    src = message.reply_to_message
    first_line = ((src.text or src.caption or "").split("\n") or [""])[0]
    found = re.match(r"^📩 Отзыв от .*id (\d+)\)\s*$", first_line)
    if not found:
        await message.answer("Ответить можно только на сообщение с отзывом (оно начинается с 📩).")
        return
    target = int(found.group(1))
    try:
        await bot.send_message(target, t(L(target), "author_reply") + message.text)
        await message.answer("✅ Ответ отправлен")
    except Exception:
        logging.exception("Не удалось отправить ответ на отзыв")
        await message.answer("Не получилось отправить (возможно, человек заблокировал бота).")


@dp.message(Command("feedback"))
async def cmd_feedback(message: Message):
    uid = message.from_user.id
    if not ADMIN_ID:
        await message.answer(t(L(uid), "fb_unavailable"))
        return
    await send_screen(uid, t(L(uid), "fb_prompt"), feedback_cancel_kb(uid))
    awaiting_feedback[uid] = (time.monotonic(), final_msg.get(uid))


@dp.callback_query(F.data == "fb|cancel")
async def cb_feedback_cancel(cb: CallbackQuery):
    uid = cb.from_user.id
    awaiting_feedback.pop(uid, None)
    await show(cb, t(L(uid), "home"), home_kb(uid))
    await cb.answer()


@dp.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message):
    uid = message.from_user.id
    if ADMIN_ID and uid == ADMIN_ID and message.reply_to_message:
        await relay_reply(message)
    elif is_awaiting_code(uid):
        await handle_code(message)
    elif ADMIN_ID and is_awaiting(uid):
        await deliver_feedback(message, message.text.strip())


@dp.message(F.photo)
async def on_photo(message: Message):
    if ADMIN_ID and is_awaiting(message.from_user.id):
        caption_text = (message.caption or "").strip() or "(без подписи)"
        await deliver_feedback(message, caption_text, photo_id=message.photo[-1].file_id,
                               limit=FEEDBACK_MAX_PHOTO)


# ---------- таймер бездействия ----------
def minutes_text(lang):
    mins = f"{TURN_TIMEOUT / 60:g}"
    return mins.replace(".", ",") if lang == "ru" else mins


async def time_out(game, loser):
    """Игрок долго не ходил: засчитываем поражение и завершаем партию."""
    opp = game.other(loser)
    await cleanup(game)
    lines = await settle(game, loser=loser, reason="timeout")
    try:
        if game.vs_bot:
            await send_final(loser.id, t(L(loser.id), "timeout_bot"))
            return
        await send_final(loser.id, with_line(
            t(L(loser.id), "timeout_lose", mins=minutes_text(L(loser.id))), lines.get(loser.id)))
        await send_final(opp.id, with_line(
            t(L(opp.id), "timeout_win", name=loser.name), lines.get(opp.id)))
    except Exception:
        logging.exception("Не удалось отправить итог после таймаута")


async def check_timeout(game):
    now = time.monotonic()
    if len(game.players) < 2:                       # ждём друга в лобби
        if now - game.created > LOBBY_TIMEOUT:
            host = game.players[0]
            await cleanup(game)
            try:
                await send_final(host.id, t(L(host.id), "lobby_expired"))
            except Exception:
                logging.exception("Не удалось отправить сообщение об отмене")
        return
    if game.finished or game.actor.is_bot:
        return
    if now - game.last_move < TURN_TIMEOUT - WARN_BEFORE:
        return                                      # время ещё есть, ничего не делаем
    async with locks.setdefault(game.id, asyncio.Lock()):
        if games.get(game.id) is not game or game.finished:
            return
        actor = game.actor
        if actor.is_bot:
            return
        idle = time.monotonic() - game.last_move
        if idle >= TURN_TIMEOUT:
            await time_out(game, actor)
            return
        left = min(WARN_BEFORE, max(1, math.ceil(TURN_TIMEOUT - idle)))
        if game.warn_msg is None:
            if game.warned:                         # отправка уже не удалась — не долбим Telegram
                return
            game.warned = True
            try:
                msg = await bot.send_message(actor.id, t(L(actor.id), "warn", n=left))
                game.warn_msg = (actor.id, msg.message_id)
                game.warn_left = left
                actor.msgs.append(msg.message_id)
                save(game)
            except Exception:
                logging.exception("Не удалось отправить предупреждение")
        elif game.warn_left - left >= COUNTDOWN_STEP:
            game.warn_left = left                   # даже при ошибке, чтобы не долбить Telegram
            try:
                await bot.edit_message_text(
                    t(L(actor.id), "warn", n=left),
                    chat_id=game.warn_msg[0], message_id=game.warn_msg[1],
                )
            except Exception:
                logging.debug("Не удалось обновить отсчёт", exc_info=True)


async def watchdog():
    while True:
        await asyncio.sleep(1)
        for game in list(games.values()):
            try:
                await check_timeout(game)
            except Exception:
                logging.exception("Ошибка проверки таймера")


# ---------- запуск ----------
async def health(request):
    return web.Response(text="ok")  # Render требует, чтобы сервис слушал порт


COMMANDS = {
    "ru": [("menu", "Главное меню"), ("new", "Создать игру"), ("join", "Войти по коду"),
           ("stop", "Выйти из игры"), ("stats", "Моя статистика"), ("top", "Таблица лучших"),
           ("rules", "Правила игры"), ("feedback", "Написать автору")],
    "en": [("menu", "Main menu"), ("new", "New game"), ("join", "Join by code"),
           ("stop", "Leave the game"), ("stats", "My stats"), ("top", "Leaderboard"),
           ("rules", "Game rules"), ("feedback", "Contact the author")],
}


async def set_bot_texts():
    """Описание бота на пустом экране и краткое описание — на русском и английском.
    Английский — по умолчанию (для всех языков без перевода), русский — для ru/uk/be/kk."""
    variants = [(None, "en")] + [(code, "ru") for code in ABOUT_RU_CODES]
    for code, lang in variants:
        try:
            await bot.set_my_description(description=BOT_ABOUT[lang]["description"], language_code=code)
            await bot.set_my_short_description(short_description=BOT_ABOUT[lang]["short"], language_code=code)
        except Exception:
            logging.exception("Не удалось обновить описание бота (%s)", code)


async def acquire_lease(max_wait=90):
    """Ждём, пока предыдущая копия бота остановится и отдаст «замок»,
    чтобы две копии не работали одновременно и не разошлись в состоянии партий."""
    for waited in range(max_wait):
        try:
            if await db.acquire_lease(INSTANCE_ID):
                return True
        except Exception:
            logging.exception("Не удалось проверить замок")
        if waited == 0:
            logging.info("Ждём остановки предыдущей копии бота…")
        await asyncio.sleep(1)
    logging.warning("Замок не освободился за %s с — запускаемся без него", max_wait)
    return False


async def heartbeat_loop():
    while True:
        await asyncio.sleep(5)
        try:
            if not await db.heartbeat(INSTANCE_ID):
                logging.error("Замок перехвачен другой копией бота")
        except Exception:
            logging.exception("Не удалось обновить замок")


async def restore_games():
    """Поднимает из базы партии, которые шли, когда бот остановился."""
    restored = []
    for code, raw in await db.load_games():
        try:
            data = json.loads(raw)
            game = Game.from_dict(data)
            for uid, lang in (data.get("langs") or {}).items():
                user_lang.setdefault(int(uid), lang)
        except Exception:
            logging.exception("Не удалось восстановить партию %s", code)
            await db.delete_game(code)
            continue
        if game.finished or not game.players or code in games:
            await db.delete_game(code)
            continue
        games[code] = game
        for p in humans(game):
            user_game[p.id] = code
            await load_lang(p.id)
        restored.append(game)
    if restored:
        logging.info("Восстановлено партий: %s", len(restored))
    return restored


async def resume_game(game):
    """Сообщает игрокам, что партия продолжается, и показывает свежее поле."""
    if len(game.players) < 2:        # ждали друга: сообщение с кнопками осталось в чате
        return
    async with locks.setdefault(game.id, asyncio.Lock()):
        if games.get(game.id) is not game:
            return
        game.touch()
        for p in humans(game):
            try:
                msg = await bot.send_message(p.id, t(L(p.id), "resume_notice"))
                p.msgs.append(msg.message_id)
            except Exception:
                logging.exception("Не удалось сообщить о продолжении партии")
        await refresh(game)
        await run_bot(game)


async def shutdown():
    """Перед остановкой дописываем в базу всё, что не успело записаться, и отдаём замок."""
    for task in list(bg_tasks):
        task.cancel()
    if persist_tasks:
        await asyncio.wait(list(persist_tasks), timeout=10)
    if db.enabled():
        for game in list(games.values()):
            if game.finished:
                continue
            try:
                await asyncio.wait_for(db.save_game(game.id, snapshot(game)), 5)
            except Exception:
                logging.exception("Не удалось сохранить партию при остановке")
        try:
            await db.release_lease(INSTANCE_ID)
        except Exception:
            logging.exception("Не удалось отдать замок")


async def main():
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    await web.TCPSite(runner, "0.0.0.0", port).start()      # Render видит, что мы живы, и останавливает старую копию
    await db.init(os.environ.get("DATABASE_URL"))
    restored = []
    if db.enabled():
        await acquire_lease()
        spawn(heartbeat_loop())
        try:
            restored = await restore_games()
        except Exception:
            logging.exception("Не удалось восстановить партии")
    dp.message.outer_middleware(LangMiddleware())
    dp.callback_query.outer_middleware(LangMiddleware())
    await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in COMMANDS["ru"]])
    await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in COMMANDS["en"]],
                              language_code="en")
    await set_bot_texts()
    for game in restored:
        spawn(resume_game(game))
    spawn(watchdog())
    try:
        await dp.start_polling(bot)
    finally:
        await shutdown()


if __name__ == "__main__":
    asyncio.run(main())
