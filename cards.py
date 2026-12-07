import io
import os

from PIL import Image, ImageDraw, ImageFont

FONT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "DejaVuSans-Bold.ttf")
W, H = 240, 340
_cache = {}


def card_image(card):
    """Рисует картинку карты (PNG, bytes). card = (ранг, масть)."""
    if card in _cache:
        return _cache[card]
    rank, suit = card
    color = "#c62828" if suit in "♥♦" else "#111111"

    img = Image.new("RGB", (W, H), "#2b2b2b")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, W - 5, H - 5), radius=24, fill="white", outline="#999999", width=3)

    f_rank = ImageFont.truetype(FONT_PATH, 52)
    f_small = ImageFont.truetype(FONT_PATH, 44)
    f_big = ImageFont.truetype(FONT_PATH, 140)

    d.text((W // 2, H // 2 + 6), suit, font=f_big, fill=color, anchor="mm")

    corner = Image.new("RGBA", (90, 120), (0, 0, 0, 0))
    cd = ImageDraw.Draw(corner)
    cd.text((45, 36), rank, font=f_rank, fill=color, anchor="mm")
    cd.text((45, 88), suit, font=f_small, fill=color, anchor="mm")
    img.paste(corner, (14, 12), corner)
    img.paste(corner.rotate(180), (W - 104, H - 132), corner.rotate(180))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    _cache[card] = buf.getvalue()
    return _cache[card]
