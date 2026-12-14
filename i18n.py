"""Тексты бота на двух языках (ru / en)."""

LANGS = ("ru", "en")
RU_LIKE = ("ru", "uk", "be", "kk")      # языки Telegram, для которых по умолчанию русский


def detect_lang(code):
    code = (code or "").lower()
    return "ru" if code.split("-")[0] in RU_LIKE or not code else "en"


# Достоинства внутри игры хранятся русскими буквами; на английском показываем J Q K A
EN_RANKS = {"В": "J", "Д": "Q", "К": "K", "Т": "A"}


def rank_label(rank, lang):
    return EN_RANKS.get(rank, rank) if lang == "en" else rank


def card_label(card, lang):
    return rank_label(card[0], lang) + card[1]


def t(lang, key, **kw):
    text = TEXTS.get(lang, TEXTS["ru"]).get(key)
    if text is None:
        text = TEXTS["ru"][key]
    return text.format(**kw) if kw else text


TEXTS = {
    "ru": {
        # --- главное меню ---
        "home": "🃏 Подкидной дурак\n\nИграйте с другом по ссылке или с ботом. Выберите действие:",
        "hello": "Привет! ",
        "btn_play": "🎮 Играть",
        "btn_stats": "📊 Статистика",
        "btn_top": "🏆 Топ",
        "btn_rules": "📖 Правила",
        "btn_feedback": "💬 Написать автору",
        "btn_lang": "🌐 English",
        "btn_back": "« Назад",
        "btn_cancel": "« Отмена",
        "btn_newgame": "🎮 Новая игра",
        "btn_menu": "☰ Меню",
        "btn_rematch": "🔁 Реванш",
        "mode_text": "Подкидной дурак. С кем играем?",
        "btn_friend": "👥 С другом",
        "btn_bot": "🤖 С ботом",
        "size_text": "Сколько карт в колоде?",
        "btn_size": "{n} карт",
        "bot_name": "Бот",
        # --- создание игры ---
        "in_game": "Вы уже в игре",
        "in_game_cmd": "Вы уже в игре. Чтобы выйти, отправьте /stop",
        "game_with_bot": "Играем с ботом: подкидной, {size} карт.",
        "friend_text": "Игра с другом. Что делаем?",
        "resume_notice": "♻️ Бот обновился — партия продолжается.",
        "btn_create": "➕ Создать игру",
        "btn_join": "🔑 Присоединиться",
        "join_prompt": "Введите код игры (4 цифры), который прислал друг:",
        "join_bad_format": "Код — это 4 цифры. Попробуйте ещё раз:",
        "join_not_found": "Игра с таким кодом не найдена или уже началась. Проверьте код и отправьте ещё раз:",
        "lobby_caption": ("Игра создана: подкидной, {size} карт.\nКод: {code}\n\n"
                          "Нажмите «Пригласить», чтобы отправить другу ссылку, или передайте ему код."),
        "wait_title": "Ждём соперника…",
        "wait_sub": "Подкидной · {size} карт",
        "wait_code": "Код игры",
        "btn_invite": "📨 Пригласить друга",
        "btn_copy_link": "📋 Ссылка",
        "btn_copy_code": "🔢 Код",
        "btn_cancel_game": "❌ Отменить игру",
        "invite_text": "Сыграем в подкидного дурака? Код игры: {code}",
        "join_usage": "Напишите код: /join 1234",
        "join_fail": "Игра не найдена или уже началась.",
        "not_in_game": "Вы сейчас не в игре.",
        "game_cancelled": "Игра отменена.",
        "lobby_expired": "Игра отменена: никто не присоединился за 30 минут.",
        "start_caption": ("Игра началась! Подкидной, {size} карт.\n"
                          "Козырь: {trump}\nПервым ходит: {first}"),
        # --- выход из партии ---
        "stop_confirm": "Выйти из партии? Вам засчитается поражение, сопернику — победа.",
        "btn_surrender": "🏳 Да, сдаюсь",
        "btn_continue": "Продолжить игру",
        "continuing": "Продолжаем!",
        "game_over_alert": "Эта игра уже закончилась",
        "surrendered": "Вы сдались — засчитано поражение.",
        "opp_left": "{name} вышел из игры. Вам засчитана победа 🏆",
        # --- ход игры ---
        "cap_defend": "🛡 Побейте {c} или возьмите.",
        "cap_take": "{name} берёт. Можете подкинуть ещё или нажать «Готово».",
        "cap_first": "🗡 Ваш ход — выберите карту.",
        "cap_add": "Подкиньте карту или нажмите «Бито».",
        "cap_wait": "⏳ Ходит {name}…",
        "btn_take": "🤲 Беру",
        "btn_done": "✅ Готово",
        "btn_bito": "✅ Бито",
        "ev_attack": "{name} ходит: {c}",
        "ev_add": "{name} подкидывает: {c}",
        "ev_defend": "{name} бьёт: {c}",
        "ev_take": "{name} берёт",
        "ev_taken": "{name} забрал карты",
        "ev_bito": "Бито ✅",
        "ev_draw": "🤝 Ничья!",
        "ev_win": "🏆 {name} выиграл!\n🃏 Дурак: {loser}",
        "err_finished": "Игра окончена",
        "err_not_turn": "Сейчас не ваш ход",
        "err_bad_card": "Этой картой нельзя",
        "err_cant_now": "Сейчас нельзя",
        "err_play_first": "Сначала сходите",
        # --- поле ---
        "board_trump": "Козырь",
        "board_deck": "В колоде: {n}",
        "board_opp": "{name}: {n} карт",
        "board_table": "Стол",
        "board_empty": "пусто",
        "board_hand": "Ваши карты",
        # --- итоги, ELO, статистика ---
        "fin_draw": "🤝 Ничья!",
        "fin_win": "🏆 Вы выиграли! Дурак — {opp}",
        "fin_lose": "🃏 Вы остались в дураках. Победил {opp}",
        "fin_bot_note": "(Игры с ботом в рейтинг не идут.)",
        "elo_line": "⭐ ELO: {elo} ({delta}) · {lvl} · Винрейт: {wr}%",
        "level": "Уровень {n}",
        "level_short": "ур. {n}",
        "legend": "Легенда",
        "level_up": "🔼 Новый уровень: {lvl}!",
        "level_down": "🔽 Уровень понижен: {lvl}",
        "next_level": "До уровня {n}: {pts} ELO",
        "to_legend": "До «Легенды»: {pts} ELO",
        "max_level": "Максимальный уровень",
        "calc_elo": "⏳ Подсчёт ELO",
        "stats_caption": "📊 {name}\n⭐ ELO: {elo} · {lvl}\nВинрейт: {wr}%\n🃏 Карт выброшено: {cards}",
        "no_games": "Пока нет сыгранных партий",
        "no_games_cmd": "У вас пока нет сыгранных партий. Начните: /new",
        "stats_off": "Статистика пока не подключена.",
        "top_title": "🏆 Лучшие игроки (по ELO)\n",
        "top_line": "{mark} {name} — {elo} ELO · {lvl} ({wr}%)",
        "top_empty": "Пока никто не сыграл ни одной партии",
        "top_empty_cmd": "Пока никто не сыграл ни одной партии.",
        # --- таймер ---
        "warn": "⏰ Ваш ход! ({n})",
        "timeout_lose": "⏰ Время вышло: вы не ходили {mins} мин. Засчитано поражение.",
        "timeout_win": "⏰ {name} долго не отвечал. Вам засчитана победа 🏆",
        "timeout_bot": "⏰ Игра завершена: вы слишком долго не ходили.",
        # --- обратная связь ---
        "fb_prompt": ("Напишите отзыв, идею или что сломалось — я передам автору. "
                      "Можно приложить один скриншот с подписью."),
        "fb_thanks": "Спасибо! Сообщение передано автору 👍",
        "fb_too_long": "Слишком длинно ({n} симв.). Сократите до {limit}.",
        "fb_wait": "Подождите {n} сек. и отправьте снова.",
        "fb_fail": "Не получилось отправить. Попробуйте чуть позже.",
        "fb_unavailable": "Сейчас обратная связь недоступна.",
        "fb_unavailable_alert": "Сейчас недоступно",
        "author_reply": "💬 Ответ от автора:\n\n",
        # --- реплики ---
        "say_ok": "👍 Хорошо",
        "say_haha": "😂 Ну ты даёшь!",
        "say_hurry": "⏳ Быстрее!",
        "say_gg": "🤝 Хорошая игра!",
        "say_line": "💬 {name}: {phrase}",
        "say_sent": "Отправлено",
        "say_wait": "Не так часто 🙂",
        # --- реванш ---
        "rm_none": "Реванш недоступен",
        "rm_sent": "Предложение отправлено, ждём ответа…",
        "rm_already": "Вы уже предложили реванш",
        "rm_offer": "🔁 {name} предлагает реванш. Играем?",
        "btn_accept": "✅ Играем",
        "btn_decline": "Отказаться",
        "rm_declined": "{name} отказался от реванша.",
        "rm_expired": "Предложение устарело",
        "rm_busy": "Соперник уже в другой игре",
        # --- правила ---
        "rules": (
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
            "Рейтинг. За победу +33 ELO, за поражение −33, за ничью 0. "
            "Уровни: 0–100 ELO — уровень 1, 101–200 — уровень 2 и так далее до 1000 "
            "(уровень 10); выше 1000 — «Легенда». "
            "Игры с ботом в рейтинг не идут. Если не ходить 3 минуты, засчитывается поражение.\n\n"
            "Раздача. Слишком неровные стартовые руки (перекос по цвету или 5+ карт одной масти) "
            "пересдаются автоматически."
        ),
    },
    "en": {
        "home": "🃏 Podkidnoy Durak\n\nPlay with a friend via a link, or against the bot. Choose an action:",
        "hello": "Hi! ",
        "btn_play": "🎮 Play",
        "btn_stats": "📊 Stats",
        "btn_top": "🏆 Top",
        "btn_rules": "📖 Rules",
        "btn_feedback": "💬 Contact the author",
        "btn_lang": "🌐 Русский",
        "btn_back": "« Back",
        "btn_cancel": "« Cancel",
        "btn_newgame": "🎮 New game",
        "btn_menu": "☰ Menu",
        "btn_rematch": "🔁 Rematch",
        "mode_text": "Podkidnoy Durak. Who do you want to play with?",
        "btn_friend": "👥 With a friend",
        "btn_bot": "🤖 With the bot",
        "size_text": "How many cards in the deck?",
        "btn_size": "{n} cards",
        "bot_name": "Bot",
        "in_game": "You are already in a game",
        "in_game_cmd": "You are already in a game. Send /stop to leave it",
        "game_with_bot": "Playing against the bot: podkidnoy, {size} cards.",
        "friend_text": "Game with a friend. What do you want to do?",
        "resume_notice": "♻️ The bot was updated — your game goes on.",
        "btn_create": "➕ Create a game",
        "btn_join": "🔑 Join a game",
        "join_prompt": "Enter the 4-digit game code your friend sent you:",
        "join_bad_format": "The code is 4 digits. Please try again:",
        "join_not_found": "No game with this code, or it has already started. Check the code and send it again:",
        "lobby_caption": ("Game created: podkidnoy, {size} cards.\nCode: {code}\n\n"
                          "Tap “Invite” to send your friend a link, or give them the code."),
        "wait_title": "Waiting for opponent…",
        "wait_sub": "Podkidnoy · {size} cards",
        "wait_code": "Game code",
        "btn_invite": "📨 Invite a friend",
        "btn_copy_link": "📋 Link",
        "btn_copy_code": "🔢 Code",
        "btn_cancel_game": "❌ Cancel game",
        "invite_text": "Want to play Podkidnoy Durak? Game code: {code}",
        "join_usage": "Send the code: /join 1234",
        "join_fail": "Game not found or already started.",
        "not_in_game": "You are not in a game right now.",
        "game_cancelled": "Game cancelled.",
        "lobby_expired": "Game cancelled: nobody joined within 30 minutes.",
        "start_caption": ("The game has started! Podkidnoy, {size} cards.\n"
                          "Trump: {trump}\nFirst move: {first}"),
        "stop_confirm": "Leave the game? You will lose, and your opponent will win.",
        "btn_surrender": "🏳 Yes, I give up",
        "btn_continue": "Keep playing",
        "continuing": "Let's continue!",
        "game_over_alert": "This game is already over",
        "surrendered": "You gave up — counted as a loss.",
        "opp_left": "{name} left the game. You win 🏆",
        "cap_defend": "🛡 Beat {c} or take the cards.",
        "cap_take": "{name} is taking the cards. You can add more or press “Done”.",
        "cap_first": "🗡 Your move — pick a card.",
        "cap_add": "Add a card or press “Beaten”.",
        "cap_wait": "⏳ {name} is moving…",
        "btn_take": "🤲 Take",
        "btn_done": "✅ Done",
        "btn_bito": "✅ Beaten",
        "ev_attack": "{name} plays: {c}",
        "ev_add": "{name} adds: {c}",
        "ev_defend": "{name} beats with: {c}",
        "ev_take": "{name} takes the cards",
        "ev_taken": "{name} picked up the cards",
        "ev_bito": "Beaten ✅",
        "ev_draw": "🤝 Draw!",
        "ev_win": "🏆 {name} wins!\n🃏 Durak: {loser}",
        "err_finished": "The game is over",
        "err_not_turn": "It's not your turn",
        "err_bad_card": "You can't play this card",
        "err_cant_now": "Not possible right now",
        "err_play_first": "Make your move first",
        "board_trump": "Trump",
        "board_deck": "Deck: {n}",
        "board_opp": "{name}: {n} cards",
        "board_table": "Table",
        "board_empty": "empty",
        "board_hand": "Your cards",
        "fin_draw": "🤝 Draw!",
        "fin_win": "🏆 You won! Durak — {opp}",
        "fin_lose": "🃏 You are the durak. {opp} wins",
        "fin_bot_note": "(Games against the bot don't affect your rating.)",
        "elo_line": "⭐ ELO: {elo} ({delta}) · {lvl} · Win rate: {wr}%",
        "level": "Level {n}",
        "level_short": "lvl {n}",
        "legend": "Legend",
        "level_up": "🔼 New level: {lvl}!",
        "level_down": "🔽 Level down: {lvl}",
        "next_level": "To level {n}: {pts} ELO",
        "to_legend": "To Legend: {pts} ELO",
        "max_level": "Maximum level",
        "calc_elo": "⏳ Calculating ELO",
        "stats_caption": "📊 {name}\n⭐ ELO: {elo} · {lvl}\nWin rate: {wr}%\n🃏 Cards played: {cards}",
        "no_games": "No games played yet",
        "no_games_cmd": "You haven't played any games yet. Start: /new",
        "stats_off": "Stats are not connected yet.",
        "top_title": "🏆 Top players (by ELO)\n",
        "top_line": "{mark} {name} — {elo} ELO · {lvl} ({wr}%)",
        "top_empty": "Nobody has played a game yet",
        "top_empty_cmd": "Nobody has played a game yet.",
        "warn": "⏰ Your turn! ({n})",
        "timeout_lose": "⏰ Time is up: you didn't move for {mins} min. Counted as a loss.",
        "timeout_win": "⏰ {name} didn't respond for too long. You win 🏆",
        "timeout_bot": "⏰ Game over: you took too long to move.",
        "fb_prompt": ("Write your feedback, an idea, or what's broken — I'll pass it to the author. "
                      "You can attach one screenshot with a caption."),
        "fb_thanks": "Thanks! Your message has been sent to the author 👍",
        "fb_too_long": "Too long ({n} chars). Please shorten it to {limit}.",
        "fb_wait": "Please wait {n} sec. and send again.",
        "fb_fail": "Couldn't send it. Please try again a bit later.",
        "fb_unavailable": "Feedback is not available right now.",
        "fb_unavailable_alert": "Not available right now",
        "author_reply": "💬 Reply from the author:\n\n",
        "say_ok": "👍 OK",
        "say_haha": "😂 Nice one!",
        "say_hurry": "⏳ Hurry up!",
        "say_gg": "🤝 Good game!",
        "say_line": "💬 {name}: {phrase}",
        "say_sent": "Sent",
        "say_wait": "Not so fast 🙂",
        "rm_none": "Rematch is not available",
        "rm_sent": "Offer sent, waiting for an answer…",
        "rm_already": "You've already offered a rematch",
        "rm_offer": "🔁 {name} offers a rematch. Play?",
        "btn_accept": "✅ Let's play",
        "btn_decline": "Decline",
        "rm_declined": "{name} declined the rematch.",
        "rm_expired": "The offer has expired",
        "rm_busy": "Your opponent is already in another game",
        "rules": (
            "📖 Rules (podkidnoy durak, 2 players)\n\n"
            "Deck: 24, 36 or 52 cards. From lowest to highest: 2 … 10, J, Q, K, A. "
            "Each player gets 6 cards; the suit of the bottom card of the deck is trump. "
            "The player with the lowest trump goes first (if nobody has a trump — random).\n\n"
            "Move. The attacker plays a card. The defender beats it with a higher card of the same "
            "suit or with any trump; a trump can only be beaten by a higher trump.\n\n"
            "Adding cards. After a card is beaten, the attacker may add a card of the same rank as "
            "one already on the table (cards are played one at a time). At most 6 cards per round, "
            "and no more than the defender has in hand.\n\n"
            "Take. If you can't or don't want to beat, press “Take”: you pick up all cards on the "
            "table, and the attacker may add more (“Done” finishes). The same player attacks again.\n\n"
            "Beaten. When the defender has beaten everything and the attacker presses “Beaten”, the "
            "cards are discarded, both players draw up to 6 (attacker first), and the roles swap.\n\n"
            "End. When the deck is empty, the first player to run out of cards wins; the one left "
            "with cards is the durak. If both run out at once — it's a draw.\n\n"
            "Rating. A win is +33 ELO, a loss is −33, a draw is 0. "
            "Levels: 0–100 ELO is level 1, 101–200 is level 2, and so on up to 1000 "
            "(level 10); above 1000 you are a Legend. "
            "Games against the bot don't count. If you don't move for 3 minutes, you lose.\n\n"
            "Dealing. Very uneven starting hands (colour imbalance or 5+ cards of one suit) are "
            "re-dealt automatically."
        ),
    },
}


# Описание бота на пустом экране (до нажатия «Запустить») и краткое описание в профиле.
# Бот сам выставляет их при запуске для каждого языка (картинка — только через @BotFather).
BOT_ABOUT = {
    "ru": {
        "description": (
            "Подкидной дурак в Telegram. Колода на 24, 36 или 52 карты. Можно играть с другом "
            "по ссылке или против бота, если друзей рядом нет. Ходы приходят картинками, есть "
            "рейтинг ELO с уровнями и таблица лучших.\n\n"
            "Нажмите «Запустить» и выберите, с кем играть."
        ),
        "short": "Подкидной дурак: с другом по ссылке или против бота. 24, 36 и 52 карты.",
    },
    "en": {
        "description": (
            "Podkidnoy Durak in Telegram. A deck of 24, 36 or 52 cards. Play a friend via a link, "
            "or take on the bot when nobody is around. Moves arrive as card pictures, with an ELO "
            "rating, levels and a leaderboard.\n\n"
            "Tap “Start” and choose who to play with."
        ),
        "short": "Podkidnoy Durak: with a friend by link or against the bot. 24, 36 and 52 cards.",
    },
}
# Для каких языков Telegram показывать русский текст; для остальных (в том числе без перевода) — английский.
ABOUT_RU_CODES = ("ru", "uk", "be", "kk")
