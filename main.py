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

from cards import card_image
from game import Game, Player, cs, parse_card, sort_hand

logging.basicConfig(level=logging.INFO)

bot = Bot(token=os.environ["BOT_TOKEN"])
dp = Dispatcher()

games = {}      # код игры -> Game
user_game = {}  # id пользователя -> код игры
locks = {}      # код игры -> asyncio.Lock

HELP = (
    "Играем в дурака 🃏\n\n"
    "/new — создать игру\n"
    "/join КОД — войти в игру по коду\n"
    "/stop — выйти из игры\n\n"
    "Создайте игру и отправьте другу ссылку — он нажмёт на неё и сразу окажется в партии."
)


def nick(user):
    return user.username or user.first_name or str(user.id)


def photo(card):
    return BufferedInputFile(card_image(card), filename="card.png")


async def safe_delete(chat_id, msg_id):
    try:
        await bot.delete_message(chat_id, msg_id)
    except Exception:
        pass


# ---------- отправка событий и статуса ----------
async def send_events(game, events):
    for kind, text, card in events:
        for p in game.players:
            if card:
                await bot.send_photo(p.id, photo(card), caption=text)
            else:
                await bot.send_message(p.id, text)


def table_text(game):
    if not game.table:
        return "пусто"
    parts = []
    for atk, dfn in game.table:
        parts.append(f"{cs(atk)} ← {cs(dfn) if dfn else '?'}")
    return "   ".join(parts)


def status_text(game, p):
    opp = game.other(p)
    lines = [
        f"Козырь: {game.trump} | В колоде: {len(game.deck)}",
        f"Соперник {opp.name}: {len(opp.hand)} карт",
        f"Стол: {table_text(game)}",
        "",
        "Ваши карты: " + "  ".join(cs(c) for c in sort_hand(p.hand)),
        "",
    ]
    if game.actor is p:
        if game.phase == "defend":
            lines.append(f"🛡 Побейте {cs(game.table[-1][0])} или возьмите.")
        elif game.phase == "take":
            lines.append(f"{game.defender.name} берёт. Можете подкинуть ещё или нажать «Готово».")
        elif not game.table:
            lines.append("🗡 Ваш ход — выберите карту.")
        else:
            lines.append("Подкиньте карту или нажмите «Бито».")
    else:
        lines.append(f"⏳ Ходит {game.actor.name}…")
    return "\n".join(lines)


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
    for p in game.players:
        if p.status_msg:
            await safe_delete(p.id, p.status_msg)
        m = await bot.send_message(p.id, status_text(game, p), reply_markup=keyboard(game, p))
        p.status_msg = m.message_id


async def cleanup(game):
    for p in game.players:
        user_game.pop(p.id, None)
        if p.status_msg:
            await safe_delete(p.id, p.status_msg)
    games.pop(game.id, None)
    locks.pop(game.id, None)


async def finish(game):
    await cleanup(game)
    for p in game.players:
        await bot.send_message(p.id, "Игра окончена. Сыграем ещё? /new")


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
        InlineKeyboardButton(text=f"{n} карт", callback_data=f"new|{n}") for n in (24, 36, 52)
    ]])
    await message.answer("Подкидной дурак. Сколько карт в колоде?", reply_markup=kb)


@dp.callback_query(F.data.startswith("new|"))
async def cb_new(cb: CallbackQuery):
    uid = cb.from_user.id
    if uid in user_game:
        await cb.answer("Вы уже в игре", show_alert=True)
        return
    size = int(cb.data.split("|")[1])
    code = str(random.randint(1000, 9999))
    while code in games:
        code = str(random.randint(1000, 9999))
    game = Game(code, size)
    game.players.append(Player(uid, nick(cb.from_user)))
    games[code] = game
    user_game[uid] = code
    me = await bot.get_me()
    await cb.message.edit_text(
        f"Игра создана: подкидной, {size} карт.\n\n"
        f"Отправьте другу эту ссылку:\nhttps://t.me/{me.username}?start={code}\n\n"
        f"Или пусть он напишет боту: /join {code}\n\n"
        "Отменить: /stop"
    )
    await cb.answer()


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
    game.start()
    first = game.attacker
    for p in game.players:
        await bot.send_photo(
            p.id, photo(game.trump_card),
            caption=(f"Игра началась! Подкидной, {game.size} карт.\n"
                     f"Козырь: {cs(game.trump_card)}\nПервым ходит: {first.name}"),
        )
    await refresh(game)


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
    await cleanup(game)
    for p in game.players:
        text = "Игра отменена." if p.id == message.from_user.id else \
            f"{nick(message.from_user)} вышел из игры."
        await bot.send_message(p.id, text + " Новая игра: /new")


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
    await bot.set_my_commands([
        BotCommand(command="new", description="Создать игру"),
        BotCommand(command="join", description="Войти по коду"),
        BotCommand(command="stop", description="Выйти из игры"),
    ])
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
