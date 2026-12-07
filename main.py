import asyncio
import logging
import os
import random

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
from cards import card_image, render_board
from game import Game, Player, cs, parse_card, sort_hand

logging.basicConfig(level=logging.INFO)

bot = Bot(token=os.environ["BOT_TOKEN"])
dp = Dispatcher()

games = {}      # код игры -> Game
user_game = {}  # id пользователя -> код игры
locks = {}      # код игры -> asyncio.Lock

HELP = (
    "Играем в дурака 🃏\n\n"
    "/new — создать игру (с другом или с ботом)\n"
    "/join КОД — войти в игру по коду\n"
    "/stop — выйти из игры\n"
    "/stats — ваша статистика\n"
    "/top — таблица лучших\n\n"
    "Создайте игру и отправьте другу ссылку — он нажмёт на неё и сразу окажется в партии."
)


def nick(user):
    return user.username or user.first_name or str(user.id)


def humans(game):
    return [p for p in game.players if not p.is_bot]


def photo(card, w=170):
    return BufferedInputFile(card_image(card, w), filename="card.png")


async def safe_delete(chat_id, msg_id):
    try:
        await bot.delete_message(chat_id, msg_id)
    except Exception:
        pass


# ---------- отправка событий и статуса ----------
async def send_events(game, events):
    for kind, text, card in events:
        for p in humans(game):
            if card:
                await bot.send_photo(p.id, photo(card), caption=text)
            else:
                await bot.send_message(p.id, text)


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


async def refresh(game):
    for p in humans(game):
        if p.status_msg:
            await safe_delete(p.id, p.status_msg)
        m = await bot.send_photo(p.id, board_photo(game, p), caption=caption(game, p),
                                 reply_markup=keyboard(game, p))
        p.status_msg = m.message_id


async def cleanup(game):
    for p in game.players:
        user_game.pop(p.id, None)
        if p.status_msg:
            await safe_delete(p.id, p.status_msg)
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
        extra = {p.id: "\n(Игры с ботом в статистику не идут.)" for p in humans(game)}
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
                    extra[p.id] = f"\n\n📊 Ваша статистика: {s['games']} игр, " \
                                  f"{s['wins']} побед ({winrate(s)}%). Подробнее: /stats"
        except Exception:
            logging.exception("Не удалось сохранить статистику")
    for p in humans(game):
        await bot.send_message(p.id, "Игра окончена. Сыграем ещё? /new" + extra.get(p.id, ""))


# ---------- команды ----------
@dp.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject):
    if command.args:
        await join_game(message, command.args.strip())
    else:
        await message.answer("Привет! " + HELP)


@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(HELP)


@dp.message(Command("new"))
async def cmd_new(message: Message):
    if message.from_user.id in user_game:
        await message.answer("Вы уже в игре. Чтобы выйти, отправьте /stop")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="👥 С другом", callback_data="mode|friend"),
        InlineKeyboardButton(text="🤖 С ботом", callback_data="mode|bot"),
    ]])
    await message.answer("Подкидной дурак. С кем играем?", reply_markup=kb)


@dp.callback_query(F.data.startswith("mode|"))
async def cb_mode(cb: CallbackQuery):
    mode = cb.data.split("|")[1]
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"{n} карт", callback_data=f"size|{mode}|{n}")
        for n in (24, 36, 52)
    ]])
    await cb.message.edit_text("Сколько карт в колоде?", reply_markup=kb)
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
    game.players.append(Player(uid, nick(cb.from_user)))
    games[code] = game
    user_game[uid] = code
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
        await bot.send_photo(
            p.id, photo(game.trump_card, 230),
            caption=(f"Игра началась! Подкидной, {game.size} карт.\n"
                     f"Козырь: {cs(game.trump_card)}\nПервым ходит: {first.name}"),
        )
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
        await message.answer("Игра отменена. Новая игра: /new")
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
        await bot.send_message(me.id, "Вы сдались — засчитано поражение. Новая игра: /new")
        await bot.send_message(
            opp.id, f"{me.name} вышел из игры. Вам засчитана победа 🏆 Новая игра: /new"
        )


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
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 Лучшие игроки (по числу побед)\n"]
    for i, r in enumerate(rows):
        mark = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{mark} {r['name']} — {r['wins']} побед из {r['games']} ({winrate(r)}%)")
    await message.answer("\n".join(lines))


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
        BotCommand(command="new", description="Создать игру"),
        BotCommand(command="join", description="Войти по коду"),
        BotCommand(command="stop", description="Выйти из игры"),
        BotCommand(command="stats", description="Моя статистика"),
        BotCommand(command="top", description="Таблица лучших"),
    ])
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
