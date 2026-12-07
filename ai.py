"""Простой «мозг» бота: выбирает ход для текущего игрока (game.actor)."""
import random

from game import RANK_ORDER, rank_val

BOT_ID = -1


def choose(game):
    """Возвращает ('play', карта) | ('take',) | ('done',)."""
    me = game.actor
    opts = game.options()
    trump = game.trump
    non_trump = [c for c in opts if c[1] != trump]

    # ---- защита ----
    if game.phase == "defend":
        if not opts:
            return ("take",)
        if non_trump:
            return ("play", min(non_trump, key=rank_val))
        # побить можно только козырем: на мелкую карту иногда выгоднее взять
        atk = game.table[-1][0]
        trumps_in_hand = sum(1 for c in me.hand if c[1] == trump)
        if (rank_val(atk) <= RANK_ORDER.index("9") and len(game.deck) > 2
                and trumps_in_hand <= 2):
            return ("take",)
        return ("play", min(opts, key=rank_val))

    # ---- первая атакующая карта ----
    if not game.table:
        pool = non_trump or opts
        return ("play", min(pool, key=rank_val))

    # ---- подкидывание ----
    if non_trump:
        if game.phase == "take":          # соперник уже берёт — подкидываем всё лишнее
            return ("play", min(non_trump, key=rank_val))
        if random.random() < 0.75:        # соперник отбился — иногда продолжаем
            return ("play", min(non_trump, key=rank_val))
    return ("done",)
