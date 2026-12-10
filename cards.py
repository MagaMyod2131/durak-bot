import io
import os

from PIL import Image, ImageDraw, ImageFont

from i18n import rank_label, t

FONT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "DejaVuSans-Bold.ttf")
W, H = 240, 340
FELT = "#1f4d2e"
_rgba = {}
_scaled = {}


def _font(size):
    return ImageFont.truetype(FONT_PATH, size)


def card_rgba(card, lang="ru"):
    """Карта с прозрачными углами (RGBA), размер 240x340."""
    key = (card, lang)
    if key in _rgba:
        return _rgba[key]
    rank, suit = card
    rank = rank_label(rank, lang)
    color = "#c62828" if suit in "♥♦" else "#111111"
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=24, fill="white", outline="#8a8a8a", width=3)
    d.text((W // 2, H // 2 + 6), suit, font=_font(140), fill=color, anchor="mm")

    corner = Image.new("RGBA", (90, 120), (0, 0, 0, 0))
    cd = ImageDraw.Draw(corner)
    cd.text((45, 36), rank, font=_font(52), fill=color, anchor="mm")
    cd.text((45, 88), suit, font=_font(44), fill=color, anchor="mm")
    img.alpha_composite(corner, (14, 12))
    img.alpha_composite(corner.rotate(180), (W - 104, H - 132))
    _rgba[key] = img
    return img


def small_card(card, w, lang="ru"):
    key = (card, w, lang)
    if key not in _scaled:
        im = card_rgba(card, lang)
        _scaled[key] = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
    return _scaled[key]


def card_image(card, w=170, lang="ru"):
    """Одна карта на зелёном сукне (PNG, bytes) — для сообщений о ходах."""
    im = small_card(card, w, lang)
    pad = 10
    bg = Image.new("RGB", (im.width + 2 * pad, im.height + 2 * pad), FELT)
    bg.paste(im, (pad, pad), im)
    buf = io.BytesIO()
    bg.save(buf, format="PNG")
    return buf.getvalue()


def _dim(im):
    r, g, b, a = im.split()
    rgb = Image.blend(Image.merge("RGB", (r, g, b)), Image.new("RGB", im.size, "black"), 0.6)
    out = rgb.convert("RGBA")
    out.putalpha(a)
    return out


CW, CH = 110, 156   # размер карты на поле
OFF_X, OFF_Y = 42, 30   # смещение бьющей карты
GAP = 10
BW = 1000           # ширина картинки


def render_board(trump_card, deck_n, opp_name, opp_n, table, hand, playable=None, lang="ru"):
    """Картинка игрового поля: козырь, стол и карты игрока.
    playable — карты, которыми можно сходить сейчас (остальные затемняются).
    """
    cols = (BW - GAP) // (CW + GAP)
    hand_rows = max(1, -(-len(hand) // cols))
    head, label = 165, 40
    table_h = (CH + OFF_Y) if table else 50
    height = head + label + table_h + GAP + label + hand_rows * (CH + GAP) + GAP

    img = Image.new("RGB", (BW, height), FELT)
    d = ImageDraw.Draw(img)

    # шапка: козырь и счётчики
    tc = small_card(trump_card, 100, lang)
    img.paste(tc, (GAP, GAP), tc)
    x = GAP + 100 + 24
    d.text((x, 24), t(lang, "board_trump"), font=_font(32), fill="white")
    d.text((x, 68), t(lang, "board_deck", n=deck_n), font=_font(28), fill="#d8ecdc")
    name = opp_name if len(opp_name) <= 16 else opp_name[:15] + "…"
    d.text((x, 108), t(lang, "board_opp", name=name, n=opp_n), font=_font(28), fill="#d8ecdc")

    # стол
    y0 = head
    d.text((GAP, y0 + 6), t(lang, "board_table"), font=_font(26), fill="#a9d1b3")
    y0 += label
    if table:
        for i, (atk, dfn) in enumerate(table):
            px = GAP + i * (CW + OFF_X + GAP)
            a = small_card(atk, CW, lang)
            img.paste(a, (px, y0), a)
            if dfn:
                b = small_card(dfn, CW, lang)
                img.paste(b, (px + OFF_X, y0 + OFF_Y), b)
    else:
        d.text((GAP, y0 + 8), t(lang, "board_empty"), font=_font(26), fill="#7fa88a")

    # рука
    y1 = y0 + table_h + GAP
    d.text((GAP, y1 + 6), t(lang, "board_hand"), font=_font(26), fill="#a9d1b3")
    y1 += label
    for i, c in enumerate(hand):
        r, col = divmod(i, cols)
        im = small_card(c, CW, lang)
        if playable is not None and c not in playable:
            im = _dim(im)
        img.paste(im, (GAP + col * (CW + GAP), y1 + r * (CH + GAP)), im)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()
