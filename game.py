import random
import time
from collections import Counter

RANK_ORDER = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "В", "Д", "К", "Т"]
SUITS = ["♠", "♥", "♦", "♣"]
MIN_RANK = {24: "9", 36: "6", 52: "2"}


def make_deck(size):
    start = RANK_ORDER.index(MIN_RANK[size])
    return [(r, s) for s in SUITS for r in RANK_ORDER[start:]]


def rank_val(c):
    return RANK_ORDER.index(c[0])


def cs(c):
    """Карта -> строка, например '6♥'."""
    return c[0] + c[1]


def parse_card(s):
    return (s[:-1], s[-1])


COLOR = {"♠": "b", "♣": "b", "♥": "r", "♦": "r"}


def bad_hand(hand):
    """Неудачная раздача: цвета перекошены (меньше 2 карт какого-то цвета)
    или 5+ карт одной масти."""
    blacks = sum(COLOR[c[1]] == "b" for c in hand)
    if blacks < 2 or blacks > len(hand) - 2:
        return True
    return max(Counter(c[1] for c in hand).values()) >= 5


def sort_hand(hand):
    return sorted(hand, key=lambda c: (SUITS.index(c[1]), rank_val(c)))


class Player:
    def __init__(self, uid, name):
        self.id = uid
        self.name = name
        self.is_bot = uid < 0
        self.hand = []
        self.status_msg = None
        self.msgs = []        # id сообщений бота в этой партии (удаляются после неё)
        self.cards_played = 0  # сколько карт выложил за партию


class Game:
    """Подкидной дурак на двоих."""

    def __init__(self, gid, size):
        self.id = gid
        self.size = size
        self.players = []
        self.deck = []
        self.trump = None
        self.trump_card = None
        self.att = 0
        self.table = []  # список [атакующая карта, бьющая карта или None]
        self.phase = "wait"  # attack / defend / take
        self.limit = 6
        self.finished = False
        self.winner = None   # Player-победитель (None — ничья)
        self.draw = False
        self.created = time.monotonic()
        self.last_move = time.monotonic()   # когда в последний раз кто-то ходил
        self.warned = False                 # предупреждение о таймере уже отправлено
        self.warn_msg = None                # (chat_id, message_id) сообщения с отсчётом
        self.warn_left = None               # последнее показанное число секунд
        self.say_msg = {}                   # id игрока -> id сообщения с репликой соперника
        self.lobby_msg = None               # (chat_id, message_id) сообщения «ждём соперника»

    # ---------- сохранение и восстановление (чтобы партия пережила перезапуск бота) ----------
    def to_dict(self):
        return {
            "id": self.id, "size": self.size,
            "players": [{"id": p.id, "name": p.name, "hand": p.hand, "status_msg": p.status_msg,
                         "msgs": p.msgs, "cards_played": p.cards_played} for p in self.players],
            "deck": self.deck, "trump": self.trump, "trump_card": self.trump_card,
            "att": self.att, "table": self.table, "phase": self.phase, "limit": self.limit,
            "finished": self.finished, "draw": self.draw,
            "winner": self.players.index(self.winner) if self.winner is not None else None,
            "warn_msg": self.warn_msg, "say_msg": self.say_msg, "lobby_msg": self.lobby_msg,
        }

    @classmethod
    def from_dict(cls, d):
        g = cls(d["id"], d["size"])
        for pd in d["players"]:
            p = Player(pd["id"], pd["name"])
            p.hand = [tuple(c) for c in pd["hand"]]
            p.status_msg = pd["status_msg"]
            p.msgs = list(pd["msgs"])
            p.cards_played = pd["cards_played"]
            g.players.append(p)
        g.deck = [tuple(c) for c in d["deck"]]
        g.trump = d["trump"]
        g.trump_card = tuple(d["trump_card"]) if d["trump_card"] else None
        g.att, g.phase, g.limit = d["att"], d["phase"], d["limit"]
        g.table = [[tuple(a), tuple(b) if b else None] for a, b in d["table"]]
        g.finished, g.draw = d["finished"], d["draw"]
        g.winner = g.players[d["winner"]] if d["winner"] is not None else None
        g.warn_msg = tuple(d["warn_msg"]) if d["warn_msg"] else None
        g.say_msg = {int(k): v for k, v in d["say_msg"].items()}
        g.lobby_msg = tuple(d["lobby_msg"]) if d["lobby_msg"] else None
        g.touch()          # время простоя начинается заново: пока бот обновлялся, игроки не виноваты
        return g

    # ---------- вспомогательное ----------
    @property
    def vs_bot(self):
        return any(p.is_bot for p in self.players)

    @property
    def attacker(self):
        return self.players[self.att]

    @property
    def defender(self):
        return self.players[1 - self.att]

    def player(self, uid):
        for p in self.players:
            if p.id == uid:
                return p
        return None

    def other(self, p):
        return self.players[1] if p is self.players[0] else self.players[0]

    @property
    def actor(self):
        return self.defender if self.phase == "defend" else self.attacker

    # ---------- старт ----------
    def touch(self):
        """Любое действие в партии сбрасывает таймер бездействия."""
        self.last_move = time.monotonic()
        self.warned = False

    def start(self):
        # Пересдаём, пока ни у кого нет «кривой» руки
        while True:
            deck = make_deck(self.size)
            random.shuffle(deck)
            hands = [[deck.pop() for _ in range(6)] for _ in self.players]
            if not any(bad_hand(h) for h in hands):
                break
        for p, h in zip(self.players, hands):
            p.hand = h
        self.trump_card = deck[0]  # лежит внизу колоды, берётся последней
        self.trump = deck[0][1]
        self.deck = deck
        best = None
        for i, p in enumerate(self.players):
            for c in p.hand:
                if c[1] == self.trump and (best is None or rank_val(c) < best[0]):
                    best = (rank_val(c), i)
        self.att = best[1] if best else random.randrange(2)
        self._begin_round()
        self.touch()

    def _begin_round(self):
        self.table = []
        self.limit = min(6, len(self.defender.hand))
        self.phase = "attack"

    # ---------- правила ----------
    def beats(self, c, atk):
        if c[1] == atk[1]:
            return rank_val(c) > rank_val(atk)
        return c[1] == self.trump

    def attack_options(self):
        if self.phase not in ("attack", "take"):
            return []
        if len(self.table) >= self.limit:
            return []
        a = self.attacker
        if not self.table:
            return list(a.hand)
        ranks = {c[0] for pair in self.table for c in pair if c}
        return [c for c in a.hand if c[0] in ranks]

    def defend_options(self):
        if self.phase != "defend":
            return []
        atk = self.table[-1][0]
        return [c for c in self.defender.hand if self.beats(c, atk)]

    def options(self):
        return self.defend_options() if self.phase == "defend" else self.attack_options()

    # ---------- действия (возвращают (ошибка, события)) ----------
    def play(self, uid, card):
        if self.finished:
            return "finished", []
        p = self.player(uid)
        if p is None or p is not self.actor:
            return "not_turn", []
        if card not in self.options():
            return "bad_card", []
        p.hand.remove(card)
        p.cards_played += 1
        self.touch()

        if self.phase == "defend":
            self.table[-1][1] = card
            ev = [("defend", {"name": p.name}, card)]
            self.phase = "attack"
            if not self.attack_options() or not self.defender.hand:
                ev += self._end_beaten()
            return None, ev

        first = not self.table
        self.table.append([card, None])
        ev = [("attack" if first else "add", {"name": p.name}, card)]
        if self.phase == "take":
            if not self.attack_options():
                ev += self._end_take()
        else:
            self.phase = "defend"
        return None, ev

    def take(self, uid):
        if self.finished:
            return "finished", []
        p = self.player(uid)
        if self.phase != "defend" or p is not self.defender:
            return "cant_now", []
        self.phase = "take"
        self.touch()
        ev = [("take", {"name": p.name}, None)]
        if not self.attack_options():
            ev += self._end_take()
        return None, ev

    def done(self, uid):
        """Кнопка «Бито» (после отбоя) или «Готово» (когда соперник берёт)."""
        if self.finished:
            return "finished", []
        p = self.player(uid)
        if p is not self.attacker:
            return "not_turn", []
        if self.phase == "take":
            self.touch()
            return None, self._end_take()
        if self.phase == "attack" and self.table:
            self.touch()
            return None, self._end_beaten()
        return "play_first", []

    # ---------- конец раунда ----------
    def _draw(self):
        for p in (self.attacker, self.defender):
            while len(p.hand) < 6 and self.deck:
                p.hand.append(self.deck.pop())

    def _end_beaten(self):
        ev = [("bito", {}, None)]
        self.table = []
        self._draw()
        self.att = 1 - self.att
        return ev + self._next_round()

    def _end_take(self):
        d = self.defender
        for pair in self.table:
            for c in pair:
                if c:
                    d.hand.append(c)
        self.table = []
        ev = [("taken", {"name": d.name}, None)]
        self._draw()
        return ev + self._next_round()

    def _next_round(self):
        if not self.deck:
            empty = [p for p in self.players if not p.hand]
            if len(empty) == 2:
                self.finished = True
                self.draw = True
                return [("draw", {}, None)]
            if len(empty) == 1:
                self.finished = True
                w = empty[0]
                self.winner = w
                return [("win", {"name": w.name, "loser": self.other(w).name}, None)]
        self._begin_round()
        return []
