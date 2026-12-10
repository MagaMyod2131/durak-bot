"""Уровни по ELO (как на Faceit): 1–10 по сотням очков, выше 1000 — «Легенда»,
и картинки: значок уровня и карточка статистики."""
import io

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from cards import FONT_PATH
from i18n import t

LEGEND = 11           # номер «уровня» для тех, у кого больше 1000 ELO
SS = 3                # рисуем в 3 раза крупнее, затем уменьшаем — края гладкие


def level_of(elo):
    """0–100 → 1, 101–200 → 2, … 901–1000 → 10, больше 1000 → Легенда."""
    if elo > 1000:
        return LEGEND
    return max(1, -(-elo // 100))        # потолок деления без math


def level_label(level, lang):
    return t(lang, "legend") if level == LEGEND else t(lang, "level", n=level)


def level_short(level, lang):
    return t(lang, "legend") if level == LEGEND else str(level)


def level_tag(level, lang):
    return t(lang, "legend") if level == LEGEND else t(lang, "level_short", n=level)


def progress(elo):
    """(уровень, доля заполнения шкалы 0..1, строка-подсказка не нужна — только числа)."""
    level = level_of(elo)
    if level == LEGEND:
        return level, 1.0, None
    frac = min(1.0, max(0.0, (elo - (level - 1) * 100) / 100))
    return level, frac, level * 100 + 1 - elo      # очков до следующего уровня


def tier_color(level):
    if level == LEGEND:
        return "#ffcf33"        # золото
    if level == 1:
        return "#c9ced6"        # серый
    if level <= 3:
        return "#38d96a"        # зелёный
    if level <= 7:
        return "#ffb21f"        # жёлтый
    return "#ff5a2b"            # красно-оранжевый


def _font(size):
    return ImageFont.truetype(FONT_PATH, int(size))


def badge(level, size=256):
    """Круглый значок уровня: кольцо из 10 сегментов (горит столько, какой уровень) и число."""
    S = size * SS
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    color = tier_color(level)
    if level == LEGEND:                                   # мягкое золотое свечение
        glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(glow).ellipse((S * 0.02, S * 0.02, S * 0.98, S * 0.98), fill=(255, 207, 51, 110))
        img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(S * 0.035)))
    d = ImageDraw.Draw(img)
    d.ellipse((S * 0.05, S * 0.05, S * 0.95, S * 0.95), fill="#12161d")
    d.ellipse((S * 0.05, S * 0.05, S * 0.95, S * 0.95), outline="#242b36", width=max(2, int(S * 0.012)))
    ring = int(S * 0.075)
    box = (S * 0.115, S * 0.115, S * 0.885, S * 0.885)
    lit = 10 if level == LEGEND else level
    for i in range(10):
        a0 = (270 + i * 36 + 5) % 360
        a1 = (270 + (i + 1) * 36 - 5) % 360
        d.arc(box, a0, a1, fill=color if i < lit else "#2a313c", width=ring)
    d.ellipse((S * 0.27, S * 0.27, S * 0.73, S * 0.73), fill="#1a202a")
    c = S / 2
    if level == LEGEND:
        d.text((c, c + S * 0.012), "★", font=_font(S * 0.36), fill=color, anchor="mm")
    else:
        txt = str(level)
        d.text((c, c + S * 0.012), txt, font=_font(S * (0.30 if len(txt) > 1 else 0.36)),
               fill="#ffffff", anchor="mm")
    return img.resize((size, size), Image.LANCZOS)


def _felt(w, h):
    base = Image.new("RGB", (w, h), "#27603a")
    vign = Image.new("L", (w, h), 0)
    ImageDraw.Draw(vign).ellipse((-w * 0.25, -h * 0.5, w * 1.25, h * 1.5), fill=255)
    vign = vign.filter(ImageFilter.GaussianBlur(min(w, h) // 4))
    return Image.composite(base, Image.new("RGB", (w, h), "#12301d"), vign)


def stats_image(lang, elo):
    """Карточка статистики: значок уровня, ELO и шкала прогресса до следующего уровня (PNG, bytes)."""
    k = 2
    W, H = 900 * k, 360 * k
    img = _felt(W, H)
    level, frac, pts = progress(elo)
    color = tier_color(level)
    b = badge(level, 240 * k)
    img.paste(b, (46 * k, 60 * k), b)

    d = ImageDraw.Draw(img)
    x = 330 * k
    d.text((x, 40 * k), "ELO", font=_font(30 * k), fill="#a9d1b3")
    d.text((x, 72 * k), str(elo), font=_font(104 * k), fill=color)
    d.text((x, 196 * k), level_label(level, lang), font=_font(38 * k), fill="#ffffff")

    x1, y0, h = 860 * k, 262 * k, 22 * k
    d.rounded_rectangle((x, y0, x1, y0 + h), radius=h // 2, fill="#12301d")
    if frac > 0:
        d.rounded_rectangle((x, y0, max(x + (x1 - x) * frac, x + h), y0 + h), radius=h // 2, fill=color)
    if level == LEGEND:
        hint = t(lang, "max_level")
    elif level == 10:
        hint = t(lang, "to_legend", pts=pts)
    else:
        hint = t(lang, "next_level", n=level + 1, pts=pts)
    d.text((x, 298 * k), hint, font=_font(26 * k), fill="#d8ecdc")

    out = img.resize((900, 360), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def levels_sheet(lang="ru"):
    """Лист со всеми 11 значками (для предпросмотра)."""
    size, cols = 150, 6
    rows = 2
    W, H = cols * (size + 30) + 30, rows * (size + 70) + 30
    img = _felt(W, H)
    d = ImageDraw.Draw(img)
    rngs = ["0–100", "101–200", "201–300", "301–400", "401–500", "501–600",
            "601–700", "701–800", "801–900", "901–1000", "1001+"]
    for i, level in enumerate(list(range(1, 11)) + [LEGEND]):
        r, c = divmod(i, cols)
        x, y = 30 + c * (size + 30), 30 + r * (size + 70)
        b = badge(level, size)
        img.paste(b, (x, y), b)
        d.text((x + size // 2, y + size + 22), level_label(level, lang), font=_font(20), fill="#ffffff", anchor="mm")
        d.text((x + size // 2, y + size + 46), rngs[i], font=_font(16), fill="#a9d1b3", anchor="mm")
    return img
