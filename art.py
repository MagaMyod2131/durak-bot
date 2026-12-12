"""Картинка «ждём соперника»: рубашки карт веером на зелёном сукне, код игры."""
import io

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from cards import FONT_PATH
from i18n import t

SS = 2   # рисуем вдвое крупнее и уменьшаем — края получаются гладкими


def _font(size):
    return ImageFont.truetype(FONT_PATH, int(size))


def _felt(w, h):
    base = Image.new("RGB", (w, h), "#27603a")
    vign = Image.new("L", (w, h), 0)
    ImageDraw.Draw(vign).ellipse((-w * 0.25, -h * 0.5, w * 1.25, h * 1.5), fill=255)
    vign = vign.filter(ImageFilter.GaussianBlur(min(w, h) // 4))
    return Image.composite(base, Image.new("RGB", (w, h), "#12301d"), vign)


def card_back(width):
    """Рубашка карты (RGBA): красное поле с ромбической сеткой и белой рамкой."""
    w, h = width, round(width * 340 / 240)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = round(w * 0.1)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=r, fill="white", outline="#8a8a8a", width=max(2, w // 80))
    m = round(w * 0.07)
    inner = Image.new("RGBA", (w - 2 * m, h - 2 * m), "#a31f34")
    idr = ImageDraw.Draw(inner)
    step = max(8, w // 12)
    for k in range(-inner.height, inner.width + inner.height, step):        # ромбическая сетка
        idr.line((k, 0, k + inner.height, inner.height), fill="#c43a4f", width=max(1, w // 120))
        idr.line((k, inner.height, k + inner.height, 0), fill="#c43a4f", width=max(1, w // 120))
    cx, cy, rr = inner.width // 2, inner.height // 2, round(w * 0.2)
    idr.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill="#7d1526", outline="#f1d9dc", width=max(2, w // 60))
    idr.ellipse((cx - rr // 2, cy - rr // 2, cx + rr // 2, cy + rr // 2), outline="#f1d9dc", width=max(2, w // 80))
    mask = Image.new("L", inner.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, inner.width - 1, inner.height - 1), radius=max(4, r - m), fill=255)
    img.paste(inner, (m, m), mask)
    return img


def _fan(width, spread, n=3):
    ch = round(width * 340 / 240)
    size = ch * 2 + 60
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    back = card_back(width)
    for i in range(n):
        ang = -spread / 2 + spread * i / (n - 1)
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        sh = Image.new("RGBA", back.size, (0, 0, 0, 0))
        sh.putalpha(back.getchannel("A").point(lambda a: a * 110 // 255))
        off = max(3, width // 40)
        layer.alpha_composite(sh.filter(ImageFilter.GaussianBlur(off)),
                              (size // 2 - width // 2 + off, size // 2 - ch + off))
        layer.alpha_composite(back, (size // 2 - width // 2, size // 2 - ch))
        out.alpha_composite(layer.rotate(-ang, resample=Image.BICUBIC))
    return out


def _ink(d, left, top, text, font, fill):
    b = d.textbbox((0, 0), text, font=font)
    d.text((left - b[0], top - b[1]), text, font=font, fill=fill)
    return b[2] - b[0], b[3] - b[1]


def waiting_image(lang, size, code):
    """Картинка 800×450 (JPEG, bytes) для сообщения «ждём соперника»."""
    k = SS
    W, H = 800 * k, 450 * k
    img = _felt(W, H)

    fan = _fan(150 * k, 44)
    px, py = 600 * k, 380 * k                       # точка, из которой растёт веер
    img.paste(fan, (px - fan.width // 2, py - fan.height // 2), fan)

    d = ImageDraw.Draw(img, "RGBA")
    left = 56 * k
    _ink(d, left, 62 * k, t(lang, "wait_title"), _font(52 * k), "#ffffff")
    _ink(d, left, 142 * k, t(lang, "wait_sub", size=size), _font(28 * k), "#d8ecdc")

    label = t(lang, "wait_code")
    lw, lh = _ink(d, left, 236 * k, label, _font(26 * k), "#a9d1b3")
    f_code = _font(112 * k)
    b = d.textbbox((0, 0), code, font=f_code)
    cw, ch = b[2] - b[0], b[3] - b[1]
    padx, pady = 28 * k, 16 * k
    top = 276 * k
    d.rounded_rectangle((left, top, left + cw + 2 * padx, top + ch + 2 * pady), radius=22 * k, fill=(0, 0, 0, 105))
    d.text((left + padx - b[0], top + pady - b[1]), code, font=f_code, fill="#ffcf33")

    out = img.resize((800, 450), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=92)
    return buf.getvalue()
