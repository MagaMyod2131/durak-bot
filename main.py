import asyncio
import logging
import math
import os
import random
import re
import time

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiohttp import web

import ai
import db
import notify
from cards import card_image, render_board
from game import Game, Player, cs, parse_card, sort_hand

logging.basicConfig(level=logging.INFO)

bot = Bot(token=os.environ["BOT_TOKEN"])
dp = Dispatcher()

games = {}      # код игры -> Game
user_game = {}  # id пользователя -> код игры
locks = {}      # код игры -> asyncio.Lock
final_msg = {}  # id пользователя -> последнее итоговое сообщение с кнопками

_admin = os.environ.get("ADMIN_ID", "").strip()
ADMIN_ID = int(_admin) if _admin.lstrip("-").isdigit() else None   # ваш Telegram ID
bg_tasks = set()

TURN_TIMEOUT = int(os.environ.get("TURN_TIMEOUT", "180"))   # сек. на ход, потом поражение
WARN_BEFORE = 30                                            # за сколько секунд начать отсчёт
COUNTDOWN_STEP = 2                                          # как часто менять число (сек.)

FEEDBACK_MAX = 1500          # макс. длина отзыва (с фото — 800, из-за лимита подписи)
FEEDBACK_MAX_PHOTO = 800
FEEDBACK_COOLDOWN = 30       # сек. между отзывами одного человека
awaiting_feedback = {}       # id пользователя -> (когда нажал, id сообщения-подсказки)
last_feedback = {}           # id пользователя -> когда отправил последний отзыв
FEEDBACK_PROMPT = ("Напишите отзыв, идею или что сломалось — я передам автору. "
                   "Можно приложить один скриншот с подписью.")
LOBBY_TIMEOUT = 30 * 60                                     # сколько ждём друга, сек.

HOME_TEXT = (
    "🃏 Подкидной дурак\n\n"
    "Играйте с другом по ссылке или с ботом. Выберите действие:"
)

RULES = (
    "📖 Правила (подкидной дурак, 2 игрока)\n\n"
    "Колода: 24, 36 или 52 карты. От младшей к старшей: 2 … 10, В, Д, К, Т. "
    "Каждому раздаётся по 6 карт, масть нижней карты колоды — козырная. "
    "Первым ходит владелец младшего козыря (если козырей ни у кого нет — случайный игрок).\n\n"
    "Ход. Атакующий кладёт карту. Защищающийся бьёт её старшей картой той же масти "
    "или любым козырем; козырь можно побить только старшим козырем.\n\n"
    "Подкидывание. После отбоя атакующий может положить ещё карту того же достоинства, "
    "что уже лежит на столе (карты кладутся по одной). За круг — не больше 6 карт и "
    "не больше, чем карт у защищающегося.\n\n"
    "Беру. Если не можешь или не хочешь бить — нажми «Беру»: все карты со стола твои, "
    "а соперник может подкинуть ещё (кнопка «Готово» завершает). Атакует тот же игрок.\n\n"
    "Бито. Когда защищающийся отбил всё и атакующий нажал «Бито», карты уходят из игры, "
    "оба добирают до 6 (сначала атакующий), роли меняются.\n\n"
    "Конец. Когда колода закончилась, выигрывает тот, кто первым остался без карт; "
    "оставшийся с картами — дурак. Если карт не осталось у обоих — ничья.\n\n"
    "Раздача. Слишком неровные стартовые руки (перекос по цвету или 5+ карт одной масти) "
    "пересдаются автоматически."
)


def nick(user):
    return user.username or user.first_name or str(user.id)


def humans(game):
    return [p for p in game.players if not p.is_bot]


def photo(card, w=170):
    return BufferedInputFile(card_image(card, w), filename="card.png")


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


def _btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def _stats_row():
    return [_btn("📊 Статистика", "menu|stats"), _btn("🏆 Топ", "menu|top")]


def home_kb():
    rows = [[_btn("🎮 Играть", "menu|play")]]
    if db.enabled():
        rows.append(_stats_row())
    last = [_btn("📖 Правила", "menu|rules")]
    if ADMIN_ID:
        last.append(_btn("💬 Написать автору", "menu|feedback"))
    rows.append(last)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_kb(target="home"):
    return InlineKeyboardMarkup(inline_keyboard=[[_btn("« Назад", f"menu|{target}")]])


def feedback_cancel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[[_btn("« Отмена", "fb|cancel")]])


def mode_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("👥 С другом", "mode|friend"), _btn("🤖 С ботом", "mode|bot")],
        [_btn("« Назад", "menu|home")],
    ])


def size_kb(mode):
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn(f"{n} карт", f"size|{mode}|{n}") for n in (24, 36, 52)],
        [_btn("« Назад", "menu|play")],
    ])


def after_kb():
    rows = [[_btn("🎮 Новая игра", "menu|play")]]
    if db.enabled():
        rows.append(_stats_row())
    rows.append([_btn("☰ Меню", "menu|home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_screen(uid, text, kb):
    """Экран с кнопками. Прошлый такой экран убираем, чтобы чат не разрастался."""
    old = final_msg.pop(uid, None)
    if old:
        await safe_delete(uid, old)
    m = await bot.send_message(uid, text, reply_markup=kb)
    final_msg[uid] = m.message_id


async def send_final(uid, text):
    await send_screen(uid, text, after_kb())


async def show(cb, text, kb):
    """Меняет текст и кнопки того же сообщения (без новых сообщений в чате)."""
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except Exception:
        pass


# ---------- отправка событий и статуса ----------
async def send_events(game, events):
    for kind, text, card in events:
        for p in humans(game):
            if card:
                m = await bot.send_photo(p.id, photo(card), caption=text)
            else:
                m = await bot.send_message(p.id, text)
            p.msgs.append(m.message_id)


def caption(game, p):
    if game.actor is p:
        if game.phase == "defend":
            return f"🛡 Побейте {cs(game.table[-1][0])} или возьмите."
        if game.phase == "take":
            return f"{game.defender.name} берёт. Можете подкинуть ещё или нажать «Готово»."
        if not game.table:
            return "🗡 Ваш ход — выберите карту."
        return "Подкиньте карту или нажмите «Бито»."
    return f"⏳ Ходит {game.actor.name}…"


def board_photo(game, p):
    opp = game.other(p)
    playable = set(game.options()) if game.actor is p else None
    data = render_board(game.trump_card, len(game.deck), opp.name, len(opp.hand),
                        game.table, sort_hand(p.hand), playable)
    return BufferedInputFile(data, filename="board.jpg")


def keyboard(game, p):
    if game.actor is not p:
        return None
    rows, row = [], []
    for c in sort_hand(game.options()):
        row.append(InlineKeyboardButton(text=cs(c), callback_data=f"c|{game.id}|{cs(c)}"))
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if game.phase == "defend":
        rows.append([InlineKeyboardButton(text="🤲 Беру", callback_data=f"t|{game.id}")])
    elif game.phase == "take":
        rows.append([InlineKeyboardButton(text="✅ Готово", callback_data=f"b|{game.id}")])
    elif game.table:
        rows.append([InlineKeyboardButton(text="✅ Бито", callback_data=f"b|{game.id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
    games.pop(game.id, None)
    locks.pop(game.id, None)


def winrate(s):
    return round(s["wins"] / s["games"] * 100) if s["games"] else 0


def stats_text(s):
    return (f"📊 {s['name']}\n"
            f"Игр: {s['games']}\n"
            f"Побед: {s['wins']} · Поражений: {s['losses']} · Ничьих: {s['draws']}\n"
            f"Винрейт: {winrate(s)}%")


async def finish(game):
    await cleanup(game)
    extra = {}
    if game.vs_bot:
        extra = {p.id: "\n\n(Игры с ботом в статистику не идут.)" for p in humans(game)}
    elif db.enabled():
        try:
            if game.draw:
                results = [(p.id, p.name, "draw") for p in game.players]
            else:
                results = [(p.id, p.name, "win" if p is game.winner else "loss")
                           for p in game.players]
            await db.record_game(results)
            for p in game.players:
                s = await db.get_stats(p.id)
                if s:
                    extra[p.id] = f"\n\n📊 Всего: {s['games']} игр, " \
                                  f"{s['wins']} побед ({winrate(s)}%)"
        except Exception:
            logging.exception("Не удалось сохранить статистику")
    for p in humans(game):
        if game.draw:
            head = "🤝 Ничья!"
        elif p is game.winner:
            head = f"🏆 Вы выиграли! Дурак — {game.other(p).name}"
        else:
            head = f"🃏 Вы остались в дураках. Победил {game.winner.name}"
        await send_final(p.id, head + extra.get(p.id, ""))


def top_text(rows):
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 Лучшие игроки (по числу побед)\n"]
    for i, r in enumerate(rows):
        mark = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{mark} {r['name']} — {r['wins']} побед из {r['games']} ({winrate(r)}%)")
    return "\n".join(lines)


@dp.callback_query(F.data.startswith("menu|"))
async def cb_menu(cb: CallbackQuery):
    action = cb.data.split("|")[1]
    uid = cb.from_user.id
    if action in ("play", "new"):
        if uid in user_game:
            await cb.answer("Вы уже в игре", show_alert=True)
            return
        await show(cb, "Подкидной дурак. С кем играем?", mode_kb())
    elif action == "home":
        await show(cb, HOME_TEXT, home_kb())
    elif action == "rules":
        await show(cb, RULES, back_kb())
    elif action == "feedback":
        if not ADMIN_ID:
            await cb.answer("Сейчас недоступно", show_alert=True)
            return
        awaiting_feedback[uid] = (time.monotonic(), cb.message.message_id)
        await show(cb, FEEDBACK_PROMPT, feedback_cancel_kb())
    elif action == "stats":
        s = await db.get_stats(uid) if db.enabled() else None
        if not s:
            await cb.answer("Пока нет сыгранных партий", show_alert=True)
            return
        await cb.answer(
            f"📊 Игр: {s['games']} · Побед: {s['wins']} · Поражений: {s['losses']} · "
            f"Ничьих: {s['draws']} · Винрейт: {winrate(s)}%", show_alert=True)
        return
    elif action == "top":
        rows = await db.top(10) if db.enabled() else []
        if not rows:
            await cb.answer("Пока никто не сыграл ни одной партии", show_alert=True)
            return
        await show(cb, top_text(rows), back_kb())
    await cb.answer()


# ---------- команды ----------
@dp.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject):
    spawn(track_new_user(message.from_user))
    if command.args:
        await join_game(message, command.args.strip())
    else:
        await send_screen(message.from_user.id, "Привет! " + HOME_TEXT, home_kb())


@dp.message(Command("menu"))
@dp.message(Command("help"))
async def cmd_menu(message: Message):
    await send_screen(message.from_user.id, HOME_TEXT, home_kb())


@dp.message(Command("rules"))
async def cmd_rules(message: Message):
    await send_screen(message.from_user.id, RULES, back_kb())


@dp.message(Command("new"))
async def cmd_new(message: Message):
    if message.from_user.id in user_game:
        await message.answer("Вы уже в игре. Чтобы выйти, отправьте /stop")
        return
    await send_screen(message.from_user.id, "Подкидной дурак. С кем играем?", mode_kb())


@dp.callback_query(F.data.startswith("mode|"))
async def cb_mode(cb: CallbackQuery):
    mode = cb.data.split("|")[1]
    await show(cb, "Сколько карт в колоде?", size_kb(mode))
    await cb.answer()


@dp.callback_query(F.data.startswith("size|"))
async def cb_size(cb: CallbackQuery):
    uid = cb.from_user.id
    if uid in user_game:
        await cb.answer("Вы уже в игре", show_alert=True)
        return
    _, mode, n = cb.data.split("|")
    size = int(n)
    code = str(random.randint(1000, 9999))
    while code in games:
        code = str(random.randint(1000, 9999))
    game = Game(code, size)
    host = Player(uid, nick(cb.from_user))
    host.msgs.append(cb.message.message_id)   # это сообщение удалится вместе с партией
    game.players.append(host)
    games[code] = game
    user_game[uid] = code
    old = final_msg.pop(uid, None)
    if old and old != cb.message.message_id:
        await safe_delete(uid, old)
    await cb.answer()
    if mode == "bot":
        game.players.append(Player(ai.BOT_ID, "🤖 Бот"))
        await cb.message.edit_text(f"Играем с ботом: подкидной, {size} карт.")
        await begin(game)
        return
    me = await bot.get_me()
    await cb.message.edit_text(
        f"Игра создана: подкидной, {size} карт.\n\n"
        f"Отправьте другу эту ссылку:\nhttps://t.me/{me.username}?start={code}\n\n"
        f"Или пусть он напишет боту: /join {code}\n\n"
        "Отменить: /stop"
    )


async def begin(game):
    """Раздача, стартовые сообщения и (если ходит бот) его первый ход."""
    game.start()
    first = game.attacker
    for p in humans(game):
        m = await bot.send_photo(
            p.id, photo(game.trump_card, 230),
            caption=(f"Игра началась! Подкидной, {game.size} карт.\n"
                     f"Козырь: {cs(game.trump_card)}\nПервым ходит: {first.name}"),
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


async def join_game(message: Message, code: str):
    uid = message.from_user.id
    game = games.get(code)
    if uid in user_game:
        await message.answer("Вы уже в игре. Чтобы выйти, отправьте /stop")
        return
    if not game or len(game.players) >= 2:
        await message.answer("Игра не найдена или уже началась.")
        return
    game.players.append(Player(uid, nick(message.from_user)))
    user_game[uid] = code
    old = final_msg.pop(uid, None)
    if old:
        await safe_delete(uid, old)
    await begin(game)


@dp.message(Command("join"))
async def cmd_join(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Напишите код: /join 1234")
        return
    await join_game(message, command.args.strip())


@dp.message(Command("stop"))
async def cmd_stop(message: Message):
    code = user_game.get(message.from_user.id)
    game = games.get(code)
    if not game:
        await message.answer("Вы сейчас не в игре.")
        return
    if len(game.players) < 2 or game.vs_bot:
        # игра ещё не началась или идёт против бота — просто выходим, без статистики
        await cleanup(game)
        await send_final(message.from_user.id, "Игра отменена.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🏳 Да, сдаюсь", callback_data=f"stop|{code}|yes"),
        InlineKeyboardButton(text="Продолжить игру", callback_data=f"stop|{code}|no"),
    ]])
    await message.answer(
        "Выйти из партии? Вам засчитается поражение, сопернику — победа.", reply_markup=kb
    )


@dp.callback_query(F.data.startswith("stop|"))
async def cb_stop(cb: CallbackQuery):
    _, code, answer = cb.data.split("|")
    game = games.get(code)
    if not game or game.player(cb.from_user.id) is None:
        await cb.answer("Эта игра уже закончилась", show_alert=True)
        await safe_delete(cb.message.chat.id, cb.message.message_id)
        return
    if answer == "no":
        await cb.answer("Продолжаем!")
        await safe_delete(cb.message.chat.id, cb.message.message_id)
        return
    async with locks.setdefault(code, asyncio.Lock()):
        if games.get(code) is not game:
            await cb.answer("Эта игра уже закончилась", show_alert=True)
            return
        me = game.player(cb.from_user.id)
        opp = game.other(me)
        await cleanup(game)
        if db.enabled():
            try:
                await db.record_game([(me.id, me.name, "loss"), (opp.id, opp.name, "win")])
            except Exception:
                logging.exception("Не удалось сохранить статистику")
        await cb.answer()
        await safe_delete(cb.message.chat.id, cb.message.message_id)
        await send_final(me.id, "Вы сдались — засчитано поражение.")
        await send_final(opp.id, f"{me.name} вышел из игры. Вам засчитана победа 🏆")


@dp.message(Command("stats"))
async def cmd_stats(message: Message):
    if not db.enabled():
        await message.answer("Статистика пока не подключена.")
        return
    s = await db.get_stats(message.from_user.id)
    if not s:
        await message.answer("У вас пока нет сыгранных партий. Начните: /new")
        return
    await message.answer(stats_text(s))


@dp.message(Command("top"))
async def cmd_top(message: Message):
    if not db.enabled():
        await message.answer("Статистика пока не подключена.")
        return
    rows = await db.top(10)
    if not rows:
        await message.answer("Пока никто не сыграл ни одной партии.")
        return
    await message.answer(top_text(rows))


# ---------- ходы ----------
async def handle_action(cb: CallbackQuery, action):
    code = cb.data.split("|")[1]
    game = games.get(code)
    if not game or game.player(cb.from_user.id) is None:
        await cb.answer("Эта игра уже закончилась", show_alert=True)
        return
    lock = locks.setdefault(code, asyncio.Lock())
    async with lock:
        err, events = action(game)
        if err:
            await cb.answer(err, show_alert=True)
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
    if len(text) > limit:
        await message.answer(f"Слишком длинно ({len(text)} симв.). Сократите до {limit}.")
        return
    wait = FEEDBACK_COOLDOWN - (time.monotonic() - last_feedback.get(uid, -1e9))
    if wait > 0:
        await message.answer(f"Подождите {math.ceil(wait)} сек. и отправьте снова.")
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
        await message.answer("Не получилось отправить. Попробуйте чуть позже.")
        return
    last_feedback[uid] = time.monotonic()
    item = awaiting_feedback.pop(uid, None)
    done = "Спасибо! Сообщение передано автору 👍"
    if item and item[1]:
        try:
            await bot.edit_message_text(done, chat_id=uid, message_id=item[1], reply_markup=home_kb())
            return
        except Exception:
            pass
    await send_screen(uid, done, home_kb())


async def relay_reply(message):
    """Владелец отвечает (reply) на сообщение с отзывом — ответ уходит автору отзыва."""
    src = message.reply_to_message
    first_line = ((src.text or src.caption or "").split("\n") or [""])[0]
    found = re.match(r"^📩 Отзыв от .*id (\d+)\)\s*$", first_line)
    if not found:
        await message.answer("Ответить можно только на сообщение с отзывом (оно начинается с 📩).")
        return
    try:
        await bot.send_message(int(found.group(1)), "💬 Ответ от автора:\n\n" + message.text)
        await message.answer("✅ Ответ отправлен")
    except Exception:
        logging.exception("Не удалось отправить ответ на отзыв")
        await message.answer("Не получилось отправить (возможно, человек заблокировал бота).")


@dp.message(Command("feedback"))
async def cmd_feedback(message: Message):
    if not ADMIN_ID:
        await message.answer("Сейчас обратная связь недоступна.")
        return
    uid = message.from_user.id
    await send_screen(uid, FEEDBACK_PROMPT, feedback_cancel_kb())
    awaiting_feedback[uid] = (time.monotonic(), final_msg.get(uid))


@dp.callback_query(F.data == "fb|cancel")
async def cb_feedback_cancel(cb: CallbackQuery):
    awaiting_feedback.pop(cb.from_user.id, None)
    await show(cb, HOME_TEXT, home_kb())
    await cb.answer()


@dp.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message):
    uid = message.from_user.id
    if ADMIN_ID and uid == ADMIN_ID and message.reply_to_message:
        await relay_reply(message)
    elif ADMIN_ID and is_awaiting(uid):
        await deliver_feedback(message, message.text.strip())


@dp.message(F.photo)
async def on_photo(message: Message):
    if ADMIN_ID and is_awaiting(message.from_user.id):
        caption = (message.caption or "").strip() or "(без подписи)"
        await deliver_feedback(message, caption, photo_id=message.photo[-1].file_id,
                               limit=FEEDBACK_MAX_PHOTO)


# ---------- таймер бездействия ----------
async def time_out(game, loser):
    """Игрок долго не ходил: засчитываем поражение и завершаем партию."""
    opp = game.other(loser)
    await cleanup(game)
    minutes = TURN_TIMEOUT / 60
    mins = f"{minutes:g}".replace(".", ",")
    try:
        if game.vs_bot:
            await send_final(loser.id, "⏰ Игра завершена: вы слишком долго не ходили.")
            return
        if db.enabled():
            try:
                await db.record_game([(loser.id, loser.name, "loss"), (opp.id, opp.name, "win")])
            except Exception:
                logging.exception("Не удалось сохранить статистику")
        await send_final(
            loser.id,
            f"⏰ Время вышло: вы не ходили {mins} мин. Засчитано поражение."
        )
        await send_final(
            opp.id,
            f"⏰ {loser.name} долго не отвечал. Вам засчитана победа 🏆"
        )
    except Exception:
        logging.exception("Не удалось отправить итог после таймаута")


async def check_timeout(game):
    now = time.monotonic()
    if len(game.players) < 2:                       # ждём друга в лобби
        if now - game.created > LOBBY_TIMEOUT:
            host = game.players[0]
            await cleanup(game)
            try:
                await send_final(host.id, "Игра отменена: никто не присоединился за 30 минут.")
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
                msg = await bot.send_message(actor.id, f"⏰ Ваш ход! ({left})")
                game.warn_msg = (actor.id, msg.message_id)
                game.warn_left = left
                actor.msgs.append(msg.message_id)
            except Exception:
                logging.exception("Не удалось отправить предупреждение")
        elif game.warn_left - left >= COUNTDOWN_STEP:
            game.warn_left = left                   # даже при ошибке, чтобы не долбить Telegram
            try:
                await bot.edit_message_text(
                    f"⏰ Ваш ход! ({left})",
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


async def main():
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    await db.init(os.environ.get("DATABASE_URL"))
    await bot.set_my_commands([
        BotCommand(command="menu", description="Главное меню"),
        BotCommand(command="new", description="Создать игру"),
        BotCommand(command="join", description="Войти по коду"),
        BotCommand(command="stop", description="Выйти из игры"),
        BotCommand(command="stats", description="Моя статистика"),
        BotCommand(command="top", description="Таблица лучших"),
        BotCommand(command="rules", description="Правила игры"),
        BotCommand(command="feedback", description="Написать автору"),
    ])
    spawn(watchdog())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
