"""Screen-recording look for the videos.

Every scene plays out inside a real-looking app window on a desktop: an AI chat app where the
prompt is typed into the message box and the answer streams in, a spreadsheet where the formula is
typed into a cell, or a notes page that fills in line by line. A mouse cursor moves and clicks, and
a virtual camera glides and zooms in on whatever is happening, like a screen-recording editor.

The screen is drawn SS times bigger than the video, so text stays sharp when the camera zooms in.
`Director` keeps the camera and cursor between frames, so motion carries smoothly across scenes.
"""
import math
import re
import zlib
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .cards import FONTS, NAVY, WHITE, YELLOW, fit, wrap
from .motion import FPS, back_out, clamp, ease_out, slots
from .motion import background as motion_bg

SS = 1.5  # supersampling: the screen is drawn 1.5x the video size

DESK = (232, 236, 244)
WIN = (255, 255, 255)
BAR = (240, 241, 245)
LINE = (222, 225, 232)
TEXT = (30, 32, 38)
MUTED = (112, 118, 130)
BLUE = (37, 99, 235)
BLUE_SOFT = (225, 235, 254)
BUBBLE = (240, 242, 246)
SIDEBAR = (247, 247, 249)
AMBER = (217, 119, 6)
AMBER_SOFT = (255, 247, 230)
RED = (220, 60, 60)
RED_SOFT = (254, 238, 238)
GREEN = (22, 128, 61)
SHEET_HEAD = (243, 244, 247)
SELECT = (26, 115, 232)

HIGHLIGHT = (255, 226, 110)
COVERS = [((255, 94, 98), (255, 195, 113)), ((67, 97, 238), (76, 201, 240)), ((131, 58, 180), (253, 29, 29)),
          ((17, 153, 142), (56, 239, 125)), ((252, 70, 107), (63, 94, 251)), ((247, 151, 30), (255, 210, 0))]

AI_NAMES = ("ai", "chatgpt", "claude", "gemini", "copilot", "assistant")
LABELS = {"warning": "Watch out", "tip": "Tip", "recap": "Recap"}


@lru_cache(maxsize=64)
def ui(size: int, kind: str = "regular") -> ImageFont.FreeTypeFont:
    name = {"regular": "Inter-Regular.otf", "semi": "Inter-SemiBold.otf", "mono": "DejaVuSansMono-Bold.ttf",
            "brand": "Montserrat-ExtraBold.ttf"}[kind]
    return ImageFont.truetype(str(FONTS / name), max(8, int(size)))


def fit_ui(d, text, kind, width, max_lines, start, smallest):
    """Largest UI font size at which text wraps into max_lines within width."""
    size = int(start)
    while size > smallest:
        f = ui(size, kind)
        lines = wrap(d, text, f, width)
        if len(lines) <= max_lines:
            return f, lines
        size -= 2
    f = ui(smallest, kind)
    return f, wrap(d, text, f, width)


def typed(text, start, t, cps=26.0, max_time=None):
    """Characters of text visible at time t when typing starts at `start`."""
    if t < start:
        return ""
    speed = max(cps, len(text) / max_time) if max_time else cps
    return text[: int((t - start) * speed) + 1]


def type_time(text, max_time):
    return min(len(text) / 26.0, max_time)


def split_chat(text):
    who, sep, msg = text.partition(":")
    if sep and who.strip().lower() in AI_NAMES + ("you", "me", "user"):
        return who.strip().lower() in AI_NAMES, msg.strip()
    return False, text.strip()


def is_formula(line):
    return line.strip().startswith("=")


def formula_groups(lines):
    """Formulas (joined when the script splits one over several lines) and notes, by line index."""
    formulas, notes = [], []
    for i, line in enumerate(lines):
        prev = formulas[-1][1] if formulas and formulas[-1][2] == i - 1 else None
        if is_formula(line):
            formulas.append([i, line.strip(), i])
        elif prev is not None and (line[:1].isspace() or prev.rstrip().endswith((",", "(", "&", "+"))):
            formulas[-1][1] = prev.rstrip() + " " + line.strip()
            formulas[-1][2] = i
        else:
            notes.append((i, line))
    return [(i, f) for i, f, _ in formulas], notes


def app_for(card):
    if card.kind == "chat" and card.lines:
        return "chat"
    if card.kind == "code" and any(is_formula(l) for l in card.lines):
        return "sheet"
    return "notes"


def events(card, dur):
    """(time, kind, length) sound cues: keyboard 'type' spans and mouse 'click's."""
    out = []
    app = app_for(card)
    for (st, ln), text in zip(slots(len(card.lines), dur), card.lines):
        if app == "chat":
            ai, msg = split_chat(text)
            if not ai:
                tt = type_time(msg, max(0.6, min(2.2, ln * 0.6)))
                out += [(max(0, st - 0.12), "click", 0), (st, "type", tt), (st + tt + 0.15, "click", 0)]
        elif app == "sheet":
            continue
        elif card.kind != "title":
            tt = type_time(text, max(0.35, min(1.4, ln * 0.45)))
            out.append((st, "type", tt))
            if card.kind in ("steps", "recap"):
                out.append((st + ln * 0.85, "click", 0))
    if app == "sheet":
        times = slots(len(card.lines), dur)
        for i, f in formula_groups(card.lines)[0]:
            st, ln = times[i]
            out += [(max(0, st - 0.12), "click", 0), (st, "type", type_time(f, min(1.8, ln * 0.6)))]
    return out


# ---------- the desktop and the window ----------
class Screen:
    def __init__(self, size):
        self.out = size
        self.vertical = size[1] > size[0]
        self.W, self.H = int(size[0] * SS), int(size[1] * SS)
        W, H = self.W, self.H
        self.u = W / 1920 if not self.vertical else W / 1080 * 1.3
        u = self.u
        if self.vertical:
            self.win = (int(26 * u), int(70 * u), W - int(26 * u), H - int(60 * u))
        else:
            self.win = (int(70 * u), int(46 * u), W - int(70 * u), H - int(56 * u))
        x0, y0, x1, y1 = self.win
        self.bar_h = int(48 * u)
        self.addr_h = int(50 * u)
        self.content = (x0, y0 + self.bar_h + self.addr_h, x1, y1)

    @lru_cache(maxsize=4)
    def wallpaper(self):
        """Soft, out-of-focus desktop wallpaper."""
        W, H = self.W, self.H
        small = Image.new("RGB", (W // 8, H // 8), DESK)
        d = ImageDraw.Draw(small)
        w, h = small.size
        for cx, cy, r, c in [(0.15, 0.2, 0.55, (196, 214, 245)), (0.9, 0.85, 0.6, (240, 214, 226)),
                             (0.85, 0.1, 0.35, (214, 236, 232)), (0.1, 0.95, 0.4, (226, 220, 248))]:
            R = int(r * max(w, h))
            d.ellipse([cx * w - R, cy * h - R, cx * w + R, cy * h + R], fill=c)
        small = small.filter(ImageFilter.GaussianBlur(max(w, h) // 6))
        return small.resize((W, H), Image.BICUBIC)

    @lru_cache(maxsize=4)
    def desktop(self):
        """Wallpaper with the window's shadow baked in."""
        W, H = self.W, self.H
        img = self.wallpaper().copy()
        x0, y0, x1, y1 = self.win
        sh = Image.new("L", (W // 4, H // 4), 0)
        ImageDraw.Draw(sh).rounded_rectangle([x0 // 4, y0 // 4 + 6, x1 // 4, y1 // 4 + 10], radius=8, fill=90)
        sh = sh.filter(ImageFilter.GaussianBlur(14)).resize((W, H), Image.BICUBIC)
        img.paste((30, 40, 60), (0, 0), sh)
        return img

    @lru_cache(maxsize=6)
    def window(self, app, tab):
        """Desktop plus an empty app window with title bar, tab and address bar."""
        img = self.desktop().copy()
        d = ImageDraw.Draw(img)
        u = self.u
        x0, y0, x1, y1 = self.win
        r = int(14 * u)
        d.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=WIN, outline=(205, 209, 218), width=max(1, int(u)))
        d.rounded_rectangle([x0, y0, x1, y0 + self.bar_h + r], radius=r, fill=BAR)
        d.rectangle([x0, y0 + self.bar_h, x1, y0 + self.bar_h + self.addr_h], fill=WIN)
        d.line([(x0, y0 + self.bar_h + self.addr_h), (x1, y0 + self.bar_h + self.addr_h)], fill=LINE,
               width=max(1, int(u)))
        for i, c in enumerate([(255, 95, 87), (254, 188, 46), (40, 200, 64)]):
            cx = x0 + int((26 + i * 22) * u)
            cy = y0 + self.bar_h // 2
            d.ellipse([cx - int(7 * u), cy - int(7 * u), cx + int(7 * u), cy + int(7 * u)], fill=c)
        # one tab
        tf = ui(15 * u, "semi")
        tx0 = x0 + int(100 * u)
        label = tab if d.textlength(tab, font=tf) < 320 * u else tab[:28] + "…"
        tw = max(int(200 * u), int(d.textlength(label, font=tf) + 60 * u))
        d.rounded_rectangle([tx0, y0 + int(8 * u), tx0 + tw, y0 + self.bar_h + int(10 * u)], radius=int(9 * u),
                            fill=WIN)
        icon = {"chat": BLUE, "sheet": GREEN, "notes": AMBER, "adcut": (124, 58, 237)}[app]
        d.rounded_rectangle([tx0 + int(14 * u), y0 + int(19 * u), tx0 + int(30 * u), y0 + int(35 * u)],
                            radius=int(4 * u), fill=icon)
        d.text((tx0 + int(40 * u), y0 + int(17 * u)), label, font=tf, fill=TEXT)
        # address bar: a neutral workspace label (no real product names or logos)
        ay0 = y0 + self.bar_h + int(9 * u)
        ay1 = y0 + self.bar_h + self.addr_h - int(9 * u)
        ax0 = x0 + int(110 * u)
        ax1 = x1 - int(110 * u) if not self.vertical else x1 - int(20 * u)
        for i in range(3):  # back, forward, reload
            cx = x0 + int((24 + i * 28) * u)
            d.ellipse([cx - int(4 * u), (ay0 + ay1) // 2 - int(4 * u), cx + int(4 * u), (ay0 + ay1) // 2 + int(4 * u)],
                      fill=(190, 194, 204))
        d.rounded_rectangle([ax0, ay0, ax1, ay1], radius=(ay1 - ay0) // 2, fill=BAR)
        lx, ly = ax0 + int(18 * u), (ay0 + ay1) // 2
        d.rounded_rectangle([lx, ly - int(2 * u), lx + int(11 * u), ly + int(7 * u)], radius=int(2 * u), fill=MUTED)
        d.arc([lx + int(2 * u), ly - int(9 * u), lx + int(9 * u), ly + int(2 * u)], 180, 360, fill=MUTED,
              width=max(1, int(2 * u)))
        place = {"chat": "workspace / AI assistant / new chat", "sheet": "workspace / spreadsheets / sales-2026",
                 "adcut": "adcut.onrender.com / new ad",
                 "notes": "workspace / notes / " + re.sub(r"[^a-z0-9]+", "-", tab.lower()).strip("-")[:30]}[app]
        d.text((lx + int(24 * u), ay0 + int(7 * u)), place, font=ui(15 * u), fill=MUTED)
        return img


@lru_cache(maxsize=16)
def _cover(seed, w, h):
    """Bright gradient cover banner for a notes page, coloured by its title."""
    c1, c2 = COVERS[zlib.crc32(seed.encode()) % len(COVERS)]
    small = Image.new("RGB", (64, 8))
    for x in range(64):
        k = x / 63
        ImageDraw.Draw(small).line([(x, 0), (x, 8)], fill=tuple(int(c1[j] * (1 - k) + c2[j] * k) for j in range(3)))
    img = small.resize((w, h), Image.BICUBIC)
    d = ImageDraw.Draw(img)
    for i in range(5):  # soft circles for texture
        r = int(h * (0.6 + 0.25 * i))
        cx = int(w * (0.15 + 0.2 * i))
        d.ellipse([cx - r, h // 2 - r, cx + r, h // 2 + r], outline=(255, 255, 255), width=max(1, h // 40))
    return Image.blend(small.resize((w, h), Image.BICUBIC), img, 0.25)


# ---------- app contents: each returns (focus xy, zoom, cursor xy, last click time) ----------
def _caret(d, x, y, h, u, t, color=TEXT):
    if int(t * 2.2) % 2 == 0:
        d.rectangle([x + int(2 * u), y, x + int(4.5 * u), y + h], fill=color)


def _notes(scr, img, card, label, t, dur):
    d = ImageDraw.Draw(img)
    u, v = scr.u, scr.vertical
    cx0, cy0, cx1, cy1 = scr.content
    side = 0 if v else int(250 * u)
    if side:
        d.rectangle([cx0 + 1, cy0 + 1, cx0 + side, cy1 - int(14 * u)], fill=SIDEBAR)
        sf = ui(16 * u)
        pages = ["Inbox", "Meeting notes", card.heading, "Ideas", "Weekly plan"]
        for i, p in enumerate(pages):
            y = cy0 + int((30 + i * 40) * u)
            p = p if d.textlength(p, font=sf) < side - 60 * u else p[:18] + "…"
            if i == 2:
                d.rounded_rectangle([cx0 + int(12 * u), y - int(8 * u), cx0 + side - int(12 * u), y + int(28 * u)],
                                    radius=int(7 * u), fill=(232, 234, 240))
            d.text((cx0 + int(26 * u), y), p, font=ui(16 * u, "semi" if i == 2 else "regular"),
                   fill=TEXT if i == 2 else MUTED)
    px0 = cx0 + side + int((70 if not v else 46) * u)
    px1 = cx1 - int((70 if not v else 46) * u)
    width = px1 - px0
    lead = min(0.8, dur * 0.12)
    title = card.kind == "title"
    bh = int((150 if title else 96) * u * (1.2 if v else 1))
    img.paste(_cover(card.heading, cx1 - (cx0 + side) - 2, bh), (cx0 + side + 1, cy0 + 1))
    y = cy0 + bh + int((60 if title and not v else 40) * u)
    focus, zoom, cursor, click = None, (1.22 if not v else 1.06), (px1 - 80 * u, cy1 - 120 * u), None
    if label:
        d.text((px0, y), label.upper(), font=ui(17 * u, "semi"), fill=BLUE)
        y += int(36 * u)
    hsize = (68 if title else 54) * u * (1.05 if v else 1)
    hf, hl = fit_ui(d, card.heading, "semi", width, 3, int(hsize), int(hsize * 0.6))
    shown = typed(card.heading, 0.05, t, max_time=max(0.3, lead - 0.1)) if not title else card.heading
    rest = shown
    for n, line in enumerate(hl):
        part, rest = rest[: len(line)], rest[len(line):].lstrip()
        if n == 0:  # highlighter pen sweeps under the first heading line once it's written
            p = ease_out((t - (0 if title else lead)) / 0.45)
            if p > 0:
                lw = d.textlength(line, font=hf)
                d.rectangle([px0 - int(8 * u), y + int(hf.size * 0.55), px0 - int(8 * u) + (lw + int(16 * u)) * p,
                             y + int(hf.size * 1.12)], fill=HIGHLIGHT)
        d.text((px0, y), part, font=hf, fill=TEXT)
        if part and len(part) < len(line):
            focus = (px0 + d.textlength(part, font=hf), y + hf.size / 2)
            _caret(d, px0 + d.textlength(part, font=hf), y, hf.size, u, t)
        y += int(hf.size * 1.25)
    y += int(22 * u)
    if title:
        d.rectangle([px0, y, px0 + int(120 * u * ease_out(t / 0.8)), y + int(5 * u)], fill=YELLOW)
        y += int(40 * u)
        zoom = 1.0 + 0.12 * ease_out(t / max(dur, 1))  # slow push-in
        focus = ((px0 + px1) / 2, (cy0 + y) / 2)

    body = ui((42 if title else 36) * u * (1.08 if v else 1), "regular")
    mono = ui(31 * u * (1.08 if v else 1), "mono")
    callout = card.kind in ("tip", "warning")
    if callout:
        col, soft = (AMBER, AMBER_SOFT) if card.kind == "tip" else (RED, RED_SOFT)
        top = y
        inner = width - int(70 * u)
        hgt = int(70 * u)
        for text in card.lines:
            hgt += len(wrap(d, text, body, inner - int(30 * u))) * int(body.size * 1.45) + int(14 * u)
        a = ease_out((t - lead * 0.5) / 0.3)
        d.rounded_rectangle([px0, top, px0 + int(width * (0.9 + 0.1 * a)), top + hgt], radius=int(12 * u), fill=soft)
        d.rectangle([px0, top, px0 + int(6 * u), top + hgt], fill=col)
        d.text((px0 + int(30 * u), top + int(20 * u)), LABELS[card.kind], font=ui(19 * u, "semi"), fill=col)
        y = top + int(64 * u)
        px0 += int(30 * u)
        width = inner
    code = card.kind == "code"
    for i, ((st, ln), text) in enumerate(zip(slots(len(card.lines), dur), card.lines)):
        if t < st:
            break
        mt = max(0.35, min(1.4, ln * 0.45))
        shown = typed(text, st, t, max_time=mt) if not title else text
        if title:
            a = ease_out((t - st) / 0.5)
            fnt = body
            lines = wrap(d, text, fnt, width)
            for line in lines:
                d.text((px0, y + int((1 - a) * 14 * u)), line, font=fnt, fill=tuple(
                    int(MUTED[k] * a + WIN[k] * (1 - a)) for k in range(3)))
                y += int(fnt.size * 1.4)
            continue
        fnt = mono if code else body
        indent = int(48 * u)
        if code:
            lines = wrap(d, text, fnt, width - int(40 * u))
            bh = len(lines) * int(fnt.size * 1.5) + int(28 * u)
            d.rounded_rectangle([px0, y, px1 if not callout else px0 + width, y + bh], radius=int(10 * u),
                                fill=(246, 247, 250), outline=LINE)
            tx, ty = px0 + int(20 * u), y + int(14 * u)
        else:
            lines = wrap(d, text, fnt, width - indent)
            tx, ty = px0 + indent, y
            if card.kind in ("steps", "recap"):
                bx, by, bs = px0 + int(4 * u), y + int(fnt.size * 0.2), int(fnt.size * 0.95)
                tick_at = st + ln * 0.85
                if t >= tick_at:
                    p = clamp(back_out((t - tick_at) / 0.25), 0, 1.15)
                    d.rounded_rectangle([bx, by, bx + bs, by + bs], radius=int(6 * u), fill=BLUE)
                    if p > 0.5:
                        d.line([(bx + bs * 0.22, by + bs * 0.52), (bx + bs * 0.42, by + bs * 0.72),
                                (bx + bs * 0.78, by + bs * 0.3)], fill=WHITE, width=max(2, int(3.5 * u)))
                else:
                    d.rounded_rectangle([bx, by, bx + bs, by + bs], radius=int(6 * u), outline=(160, 166, 178),
                                        width=max(2, int(2.5 * u)))
                if tick_at - 0.45 <= t:
                    cursor = (bx + bs * 0.6, by + bs * 0.6)
                    if t >= tick_at:
                        click = tick_at
            else:
                r = int(fnt.size * 0.14)
                cy = y + int(fnt.size * 0.62)
                d.ellipse([px0 + int(14 * u) - r, cy - r, px0 + int(14 * u) + r, cy + r], fill=TEXT)
        rest = shown
        for line in lines:
            part, rest = rest[: len(line)], rest[len(line):].lstrip()
            d.text((tx, ty), part, font=fnt, fill=(150, 90, 0) if code else TEXT)
            if len(shown) < len(text) and part and len(part) < len(line) + 1 and not rest:
                ex = tx + d.textlength(part, font=fnt)
                _caret(d, ex, ty, fnt.size, u, t)
                focus = (ex, ty + fnt.size / 2)
            ty += int(fnt.size * (1.5 if code else 1.45))
        if len(shown) < len(text):
            zoom = 1.4 if not v else 1.16
        if focus is None or len(shown) >= len(text):
            focus = (px0 + width * 0.45, ty)
        y = ty + int((28 if code else 16) * u)
    if callout:
        zoom = max(zoom, 1.2 if not v else 1.08)
    if focus is None:
        focus = ((px0 + px1) / 2, y)
    return focus, zoom, cursor, click


def _wrap_msg(d, msg, fnt, width):
    out = []
    for para in msg.split("\n"):
        out += wrap(d, para, fnt, width) or [""]
    return out


def _chat(scr, img, card, t, dur, state):
    d = ImageDraw.Draw(img)
    u, v = scr.u, scr.vertical
    cx0, cy0, cx1, cy1 = scr.content
    cw = cx1 - cx0
    col = int(min(cw - 80 * u, 980 * u))
    mx0 = cx0 + (cw - col) // 2
    mx1 = mx0 + col
    fnt = ui(29 * u * (1.1 if v else 1))
    lh = int(fnt.size * 1.5)
    # composer at the bottom
    lines_info = list(zip(slots(len(card.lines), dur), card.lines))
    draft, focus, zoom = "", None, 1.1
    cursor, click = (mx1 - 30 * u, cy1 - 70 * u), None
    sent = []
    for (st, ln), text in lines_info:
        ai, msg = split_chat(text)
        if t < st - (0 if ai else 0.5):
            break
        if ai:
            think = min(0.6, ln * 0.25)
            stream = max(0.4, min(3.0, ln * 0.7))
            words = msg.split(" ")
            if t < st + think:
                sent.append(("think", "", st))
            else:
                n = int(len(words) * clamp((t - st - think) / stream)) + 1
                sent.append(("ai", " ".join(words[:n]), st if n < len(words) else None))
        else:
            mt = max(0.6, min(2.2, ln * 0.6))
            tt = type_time(msg, mt)
            send = st + tt + 0.15
            cursor = (mx0 + 80 * u, cy1 - 70 * u)
            if t >= st - 0.12:
                click = st - 0.12
            if t < send:
                draft = typed(msg, st, t, max_time=mt)
                if t > st + tt - 0.1:
                    cursor = (mx1 - 52 * u, cy1 - 64 * u)
            else:
                cursor, click = (mx1 - 52 * u, cy1 - 64 * u), send
                sent.append(("you", msg, None))
    # composer box grows with the draft
    cf = fnt
    dl = _wrap_msg(d, draft, cf, col - int(140 * u)) if draft else []
    dl = dl[-5:]
    ch = max(int(76 * u), len(dl) * lh + int(36 * u))
    by1 = cy1 - int(26 * u)
    by0 = by1 - ch
    d.rounded_rectangle([mx0, by0, mx1, by1], radius=int(26 * u), fill=WIN, outline=(200, 205, 214),
                        width=max(2, int(2 * u)))
    if not draft:
        d.text((mx0 + int(30 * u), by0 + int(22 * u)), "Message the assistant", font=cf, fill=(160, 165, 175))
    ty = by0 + int(18 * u)
    for i, line in enumerate(dl):
        d.text((mx0 + int(30 * u), ty), line, font=cf, fill=TEXT)
        if i == len(dl) - 1:
            ex = mx0 + int(30 * u) + d.textlength(line, font=cf)
            _caret(d, ex, ty, cf.size, u, t)
            focus, zoom = ((mx0 + mx1) / 2, (by0 + by1) / 2 - lh), (1.38 if not v else 1.12)
        ty += lh
    sx, sy, sr = mx1 - int(48 * u), by1 - int(38 * u), int(22 * u)
    d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=TEXT if draft else (205, 208, 215))
    d.polygon([(sx, sy - int(10 * u)), (sx - int(9 * u), sy + int(1 * u)), (sx + int(9 * u), sy + int(1 * u))], fill=WHITE)
    d.rectangle([sx - int(2 * u), sy - int(2 * u), sx + int(2 * u), sy + int(11 * u)], fill=WHITE)

    # thread, laid out bottom-up and scrolled so the newest message sits above the composer
    blocks = []
    for kind, msg, streaming in sent:
        if kind == "you":
            ls = _wrap_msg(d, msg, fnt, int(col * 0.7) - int(48 * u))
            h = len(ls) * lh + int(36 * u)
        elif kind == "ai":
            ls = _wrap_msg(d, msg, fnt, col - int(70 * u))
            h = len(ls) * lh + int(10 * u)
        else:
            ls, h = [], int(40 * u)
        blocks.append((kind, ls, h, streaming))
    gap = int(34 * u)
    total = sum(b[2] for b in blocks) + gap * max(0, len(blocks) - 1)
    top_limit = cy0 + int(40 * u)
    avail = by0 - int(40 * u) - top_limit
    target = max(0, total - avail)
    if t < 1.5 / FPS or state.get("card") is not card:
        state.update(card=card, scroll=target)
    state["scroll"] += (target - state["scroll"]) * (1 - math.exp(-1 / FPS / 0.18))
    y = top_limit - int(state["scroll"])
    layer = Image.new("RGB", (cx1 - cx0, max(1, by0 - int(14 * u) - cy0)), WIN)
    ld = ImageDraw.Draw(layer)
    ox, oy = cx0, cy0
    for kind, ls, h, streaming in blocks:
        if kind == "you":
            wmax = max(ld.textlength(l, font=fnt) for l in ls)
            x1 = mx1
            x0 = x1 - wmax - int(48 * u)
            ld.rounded_rectangle([x0 - ox, y - oy, x1 - ox, y + h - oy], radius=int(24 * u), fill=BUBBLE)
            ty = y + int(18 * u)
            for l in ls:
                ld.text((x0 + int(24 * u) - ox, ty - oy), l, font=fnt, fill=TEXT)
                ty += lh
        else:
            ar = int(17 * u)
            ld.ellipse([mx0 - ox, y - oy, mx0 + 2 * ar - ox, y + 2 * ar - oy], fill=BLUE)
            ld.ellipse([mx0 + ar * 0.6 - ox, y + ar * 0.6 - oy, mx0 + ar * 1.4 - ox, y + ar * 1.4 - oy], fill=WHITE)
            tx = mx0 + int(60 * u)
            if kind == "think":
                k = 0.5 + 0.5 * math.sin(t * 7)
                c = tuple(int(150 + 60 * k) for _ in range(3))
                ld.text((tx - ox, y + int(4 * u) - oy), "Thinking…", font=fnt, fill=c)
                focus, zoom = focus or (mx0 + col * 0.3, y), (1.22 if not v else 1.1)
            else:
                ty = y
                for l in ls:
                    ld.text((tx - ox, ty - oy), l, font=fnt, fill=TEXT)
                    ty += lh
                if streaming is not None:
                    focus, zoom = (mx0 + col * 0.4, y + h - state["scroll"] * 0 - lh), (1.2 if not v else 1.08)
                    focus = (focus[0], min(focus[1], by0 - lh))
        y += h + gap
    img.paste(layer, (cx0, cy0))
    if focus is None:
        focus = ((mx0 + mx1) / 2, (cy0 + by1) / 2)
    return focus, zoom, cursor, click


# sample data for the spreadsheet: plain, made-up office numbers
_REGIONS = ["North", "South", "East", "West"]
_REPS = ["A. Patel", "J. Smith", "M. Garcia", "L. Chen", "S. Okafor", "R. Brown", "K. Novak"]
_PRODUCTS = ["Laptop", "Monitor", "Desk", "Chair", "Headset", "Keyboard"]


def _sheet_rows(n):
    out = []
    for i in range(n):
        h = zlib.crc32(f"row{i}".encode())
        units = 3 + h % 40
        price = [899, 249, 420, 180, 79, 59][h // 7 % 6]
        out.append([f"{(i % 28) + 1:02d}/03/2026", _REPS[h // 11 % 7], _REGIONS[h // 3 % 4],
                    _PRODUCTS[h // 7 % 6], f"{units * price:,}"])
    return out


def _result(formula):
    f = formula.upper()
    h = zlib.crc32(formula.encode())
    if any(k in f for k in ("LOOKUP", "INDEX")):
        return _REPS[h % 7]
    if f.startswith("=IF") and "IFS(" not in f:
        return ["Yes", "On track", "Over budget"][h % 3]
    if not any(k in f for k in ("SUM", "COUNT", "AVERAGE", "MAX", "MIN")) and \
            any(k in f for k in ("TEXT", "CONCAT", "&", "LEFT", "RIGHT", "PROPER", "TRIM", "UPPER")):
        return f"{_REGIONS[h % 4]}-{_PRODUCTS[h % 6]}"
    if "COUNT" in f:
        return str(4 + h % 60)
    if "AVERAGE" in f:
        return f"{1000 + h % 9000:,}.{h % 100:02d}"
    return f"{10000 + h % 190000:,}"


def _sheet(scr, img, card, t, dur):
    d = ImageDraw.Draw(img)
    u, v = scr.u, scr.vertical
    cx0, cy0, cx1, cy1 = scr.content
    lf = ui(22 * u * (1.15 if v else 1))
    hf = ui(19 * u * (1.15 if v else 1), "semi")
    mono = ui(24 * u * (1.15 if v else 1), "mono")
    times = slots(len(card.lines), dur)
    formulas, notes = formula_groups(card.lines)
    headers = ["Date", "Salesperson", "Region", "Product", "Amount"]
    keep = [0, 1, 2, 3, 4] if not v else [1, 2, 4]
    letters = ["ABCDE"[k] for k in keep] + ["F"]
    ncols = len(keep) + 1
    # formula bar
    fb_h = int(56 * u)
    cur_i, cur_f = formulas[0]
    for i, f in formulas:
        if t >= times[i][0] - 0.5:
            cur_i, cur_f = i, f
    st, ln = times[cur_i]
    mt = min(1.8, ln * 0.6)
    shown = typed(cur_f, st, t, max_time=mt)
    done_at = st + type_time(cur_f, mt) + 0.25
    ref_col = "F"
    cells = {}
    for k, (i, f) in enumerate(formulas):
        cells[i] = 2 + 2 * k
    ref = f"{ref_col}{cells[cur_i]}"
    d.rectangle([cx0 + 1, cy0, cx1 - 1, cy0 + fb_h], fill=WIN)
    d.rounded_rectangle([cx0 + int(16 * u), cy0 + int(10 * u), cx0 + int(110 * u), cy0 + fb_h - int(10 * u)],
                        radius=int(6 * u), outline=LINE, width=max(1, int(1.5 * u)))
    d.text((cx0 + int(30 * u), cy0 + int(16 * u)), ref, font=lf, fill=TEXT)
    d.text((cx0 + int(128 * u), cy0 + int(14 * u)), "fx", font=ui(22 * u, "semi"), fill=MUTED)
    fx0 = cx0 + int(170 * u)
    mono_fb = ui(min(mono.size, 22 * u * (1.15 if v else 1)), "mono")
    bar_text = shown if t < done_at else cur_f
    maxw = cx1 - fx0 - int(30 * u)
    while d.textlength(bar_text, font=mono_fb) > maxw and len(bar_text) > 4:
        bar_text = bar_text[1:]
    d.text((fx0, cy0 + int(16 * u)), bar_text, font=mono_fb, fill=TEXT)
    d.line([(cx0, cy0 + fb_h), (cx1, cy0 + fb_h)], fill=LINE, width=max(1, int(u)))
    # grid
    gx0, gy0 = cx0, cy0 + fb_h
    rh = int(46 * u * (1.2 if v else 1))
    rn_w = int(52 * u)
    gw = cx1 - gx0 - rn_w
    widths = [0.9, 1.0, 0.8, 0.9, 0.85] if not v else [1.0, 0.8, 0.9]
    widths = widths + [1.5]
    tot = sum(widths)
    xs = [gx0 + rn_w]
    for wv in widths:
        xs.append(xs[-1] + gw * wv / tot)
    rows = max(4, (cy1 - gy0) // rh - 1)
    data = _sheet_rows(rows)
    d.rectangle([gx0, gy0, cx1 - 1, gy0 + rh], fill=SHEET_HEAD)
    d.rectangle([gx0, gy0, gx0 + rn_w, cy1 - int(14 * u)], fill=SHEET_HEAD)
    for c in range(ncols):
        letter = letters[c]
        d.text(((xs[c] + xs[c + 1]) / 2 - d.textlength(letter, font=hf) / 2, gy0 + int(12 * u)), letter, font=hf,
               fill=MUTED)
    for r in range(rows + 1):
        y = gy0 + rh * (r + 1)
        if y > cy1 - int(14 * u):
            break
        d.line([(gx0, y), (cx1, y)], fill=LINE, width=1)
        d.text((gx0 + rn_w / 2 - d.textlength(str(r + 1), font=hf) / 2, y + int(12 * u)), str(r + 1), font=hf,
               fill=MUTED)
        if r == 0:
            vals = [headers[k] for k in keep] + ["Result"]
            fn = ui(lf.size, "semi")
        elif r - 1 < len(data):
            vals = [data[r - 1][k] for k in keep] + [""]
            fn = lf
        else:
            continue
        for c, val in enumerate(vals):
            if not val:
                continue
            x = xs[c] + int(12 * u)
            right = c < len(keep) and keep[c] == 4 and r > 0
            if right:
                x = xs[c + 1] - int(12 * u) - d.textlength(val, font=fn)
            d.text((x, y + int(11 * u)), val, font=fn, fill=TEXT)
    for x in xs:
        d.line([(x, gy0), (x, cy1 - int(14 * u))], fill=LINE, width=1)
    # results already entered, then the active cell
    tx0, tx1 = xs[-2], xs[-1]
    focus, zoom, click = None, (1.15 if not v else 1.0), None
    for k, (i, f) in enumerate(formulas):
        s_i, l_i = times[i]
        r = cells[i]
        y = gy0 + rh * r
        fin = s_i + type_time(f, min(1.8, l_i * 0.6)) + 0.25
        if t >= fin:
            val = _result(f)
            d.rectangle([tx0 + 2, y + 2, tx1 - 2, y + rh - 2], fill=WIN)
            p = ease_out((t - fin) / 0.25)
            col = tuple(int(GREEN[j] * (1 - p) + TEXT[j] * p) for j in range(3))
            vx = tx0 + (tx1 - tx0) * 0.55 - d.textlength(val, font=lf)  # kept clear of the window edge
            d.text((max(tx0 + int(12 * u), vx), y + int(11 * u)), val, font=lf, fill=col)
            if t - fin < 1.2:
                focus, zoom = ((tx0 + tx1) / 2 - (tx1 - tx0) * 0.3, y), (1.3 if not v else 1.1)
    y = gy0 + rh * cells[cur_i]
    cursor = (tx0 + (tx1 - tx0) * 0.55, y + rh * 0.6)
    if t >= st - 0.12:
        click = st - 0.12
    if t < done_at:
        txt = shown
        d.rectangle([tx0 + 2, y + 2, cx1 - 2, y + rh - 2], fill=WIN)
        while d.textlength(txt, font=mono) > cx1 - tx0 - int(30 * u) and len(txt) > 4:
            txt = txt[1:]
        d.text((tx0 + int(10 * u), y + int(9 * u)), txt, font=mono, fill=TEXT)
        if t >= st:
            _caret(d, tx0 + int(10 * u) + d.textlength(txt, font=mono), y + int(8 * u), mono.size, u, t)
            focus, zoom = ((tx0 + tx1) / 2 - (tx1 - tx0) * 0.3, y), (1.45 if not v else 1.2)
    d.rectangle([tx0, y, tx1, y + rh], outline=SELECT, width=max(2, int(3 * u)))
    d.rectangle([tx1 - int(5 * u), y + rh - int(5 * u), tx1 + int(5 * u), y + rh + int(5 * u)], fill=SELECT)
    # notes as comment boxes next to the active cell
    ny = gy0 + rh * 2
    nf = ui(22 * u * (1.15 if v else 1))
    nw = int((420 if not v else 560) * u)
    nx = min(tx0 - nw - int(20 * u), cx1 - nw - int(20 * u)) if not v else cx0 + int(40 * u)
    if v:
        ny = gy0 + rh * (cells[formulas[-1][0]] + 2)
    for i, text in notes:
        s_i, _ = times[i]
        a = ease_out((t - s_i) / 0.3)
        if a <= 0:
            continue
        ls = wrap(d, text, nf, nw - int(40 * u))
        nh = len(ls) * int(nf.size * 1.4) + int(30 * u)
        d.rounded_rectangle([nx + 4 * u, ny + 6 * u, nx + nw + 4 * u, ny + nh + 6 * u], radius=int(8 * u),
                            fill=(205, 205, 190))
        d.rounded_rectangle([nx, ny, nx + nw, ny + nh], radius=int(8 * u), fill=(255, 249, 196),
                            outline=(230, 214, 120))
        ty = ny + int(15 * u)
        for l in ls:
            d.text((nx + int(20 * u), ty + (1 - a) * 10 * u), l, font=nf, fill=(70, 60, 20))
            ty += int(nf.size * 1.4)
        if t - s_i < 1.5:
            focus, zoom = (nx + nw / 2, ny + nh / 2), (1.25 if not v else 1.1)
        ny += nh + int(20 * u)
    if focus is None:
        focus = ((tx0 + gx0) / 2 if not v else (cx0 + cx1) / 2, y)
    return focus, zoom, cursor, click


CURSOR = [(0, 0), (0, 17), (4.5, 13), (7.5, 20), (10, 19), (7, 12.5), (12.5, 12.5)]


class Director:
    """Draws frames for one video, keeping the camera and mouse moving smoothly across scenes."""

    def __init__(self, size, channel):
        self.size = size
        self.channel = channel
        self.scr = Screen(size)
        W, H = self.scr.W, self.scr.H
        self.cam = [W / 2, H / 2, 1.0]
        self.mouse = [W * 0.75, H * 0.8]
        self.state = {}

    def _camera(self, focus, zoom, t, settle=0.55):
        W, H = self.scr.W, self.scr.H
        k = 1 - math.exp(-1 / FPS / settle)
        fx = focus[0]
        fy = focus[1]
        # pan only as far as needed: keep the focus inside the middle of the frame
        self.cam[2] += (zoom - self.cam[2]) * k
        z = self.cam[2]
        self.cam[0] += (fx - self.cam[0]) * k
        self.cam[1] += (fy - self.cam[1]) * k
        cw, ch = W / z, H / z
        cx = clamp(self.cam[0], cw / 2, W - cw / 2)
        cy = clamp(self.cam[1], ch / 2, H - ch / 2)
        return (cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2)

    def _mouse(self, img, target, click, t):
        u = self.scr.u
        k = 1 - math.exp(-1 / FPS / 0.11)
        self.mouse[0] += (target[0] - self.mouse[0]) * k
        self.mouse[1] += (target[1] - self.mouse[1]) * k
        x, y = self.mouse
        d = ImageDraw.Draw(img)
        if click is not None and 0 <= t - click < 0.35:
            p = (t - click) / 0.35
            r = int((10 + 26 * p) * u)
            c = tuple(int(BLUE[j] * (1 - p) + 255 * p) for j in range(3))
            d.ellipse([x - r, y - r, x + r, y + r], outline=c, width=max(2, int(3 * u * (1 - p)) + 1))
        sc = 2.0 * u * (0.9 if click is not None and 0 <= t - click < 0.12 else 1)
        pts = [(x + px * sc, y + py * sc) for px, py in CURSOR]
        d.polygon([(px + 1.5 * u, py + 2 * u) for px, py in pts], fill=(150, 155, 165))
        d.polygon(pts, fill=(20, 20, 20), outline=WHITE)
        d.line(pts + [pts[0]], fill=WHITE, width=max(1, int(1.6 * u)))

    def _finish(self, img, box, progress):
        w, h = self.size
        out = img.resize((w, h), Image.BICUBIC, box=box)
        d = ImageDraw.Draw(out)
        s = w / 1920 if w > h else w / 1080 * 1.3
        if progress is not None:
            y = h - int(8 * s)
            d.rectangle([0, y, w, h], fill=(210, 214, 222))
            d.rectangle([0, y, int(w * clamp(progress)), h], fill=YELLOW)
        return out

    def scene(self, card, label, t, dur, progress=None):
        app = app_for(card)
        tab = card.heading
        img = self.scr.window(app, tab).copy()
        if app == "chat":
            focus, zoom, cursor, click = _chat(self.scr, img, card, t, dur, self.state)
        elif app == "sheet":
            focus, zoom, cursor, click = _sheet(self.scr, img, card, t, dur)
        else:
            focus, zoom, cursor, click = _notes(self.scr, img, card, label, t, dur)
        if t < 0.35:  # a beat on the whole window when the scene changes
            zoom = min(zoom, 1.05)
        self._mouse(img, cursor, click, t)
        box = self._camera(focus, zoom, t)
        return self._finish(img, box, progress)

    @lru_cache(maxsize=1)
    def _hook_bg(self):
        w, h = self.size
        img = self.scr.window("notes", self.channel).resize((w, h), Image.BICUBIC)
        img = img.filter(ImageFilter.GaussianBlur(int(w * 0.02)))
        return Image.blend(img, Image.new("RGB", (w, h), (12, 18, 34)), 0.62)

    def hook(self, text, t):
        """First seconds of a Short: big words punch in over the blurred desktop."""
        w, h = self.size
        img = self._hook_bg().copy()
        d = ImageDraw.Draw(img)
        s = w / 1080 * 1.3 if h > w else w / 1920
        margin = int(70 * s)
        hf, hl = fit(d, text.upper(), "bold", w - 2 * margin, 6, int(120 * s), int(60 * s))
        y = int(h * 0.30)
        k = 0
        for i, line in enumerate(hl):
            x = margin
            for word in line.split():
                a = clamp(back_out((t - k * 0.09) / 0.3), 0, 1)
                if a > 0:
                    col = YELLOW if i == 0 else WHITE
                    d.text((x, y + int((1 - a) * 50 * s)), word, font=hf,
                           fill=tuple(int(col[j] * a + 20 * (1 - a)) for j in range(3)))
                x += d.textlength(word + " ", font=hf)
                k += 1
            y += int(hf.size * 1.15)
        return img


# ---------- opening hook for long videos: the painful "before", crossed out, then the "after" ----------
def intro(before, after, tool, size, t):
    w, h = size
    s = w / 1920 if w > h else w / 1080 * 1.3
    img = motion_bg(size, t * 3)  # brand navy with drifting warm and blue light
    d = ImageDraw.Draw(img)
    margin = int(110 * s)
    width = w - 2 * margin
    if tool:
        a = ease_out(t / 0.3)
        tf = ui(int(34 * s), "brand")
        tw = d.textlength(tool.upper(), font=tf)
        y0 = int(h * 0.16) - int((1 - a) * 30 * s)
        d.rounded_rectangle([margin, y0, margin + tw + int(50 * s), y0 + int(70 * s)], radius=int(35 * s),
                            fill=tuple(int(c * a) for c in YELLOW))
        d.text((margin + int(25 * s), y0 + int(14 * s)), tool.upper(), font=tf, fill=NAVY)
    bf, bl = fit(d, before.upper(), "bold", width, 2, int(112 * s), int(60 * s)) if before else (None, [])
    y = int(h * 0.32) if before else int(h * 0.42)
    a = clamp(back_out((t - 0.15) / 0.35), 0, 1)
    top = y
    for line in bl:
        d.text((margin, y + int((1 - a) * 40 * s)), line, font=bf,
               fill=tuple(int(c * a + 30 * (1 - a)) for c in (200, 206, 220)))
        y += int(bf.size * 1.12)
    strike = ease_out((t - 0.8) / 0.25)
    if strike > 0:
        for i, line in enumerate(bl):
            ly = top + int(bf.size * 1.12) * i + int(bf.size * 0.55)
            lw = d.textlength(line, font=bf)
            d.line([(margin - 10 * s, ly + 8 * s), (margin + (lw + 20 * s) * strike, ly - 8 * s)], fill=(235, 64, 52),
                   width=int(14 * s))
    y += int(50 * s) if before else 0
    pa = clamp(back_out((t - (1.25 if before else 0.3)) / 0.35), 0, 1.1)
    if pa > 0:
        af, al = fit(d, after.upper(), "bold", width - int(140 * s), 2, int(140 * s), int(70 * s))
        r = int(48 * s * pa)
        cx, cy = margin + int(48 * s), y + int(af.size * 0.55)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(34, 197, 94))
        if pa > 0.7:
            d.line([(cx - 22 * s, cy), (cx - 6 * s, cy + 18 * s), (cx + 24 * s, cy - 16 * s)], fill=WHITE,
                   width=int(11 * s))
        a2 = clamp(pa, 0, 1)
        for line in al:
            d.text((margin + int(130 * s), y + int((1 - a2) * 40 * s)), line, font=af,
                   fill=tuple(int(c * a2 + 30 * (1 - a2)) for c in YELLOW))
            y += int(af.size * 1.12)
    return img


# ---------- the AdCut showcase: a real AdCut ad playing on a phone ----------
@lru_cache(maxsize=2)
def _phone_bg(size):
    scr = Screen(size)
    w, h = size
    return scr.wallpaper().resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(int(w * 0.01)))


def phone_geometry(size):
    """Where the phone's screen sits in the frame: (x, y, width, height), 9:16."""
    w, h = size
    if h > w:
        ph = int(h * 0.64) // 2 * 2
        pw = int(ph * 9 / 16) // 2 * 2
        return (w - pw) // 2, int(h * 0.205), pw, ph
    ph = int(h * 0.84) // 2 * 2
    pw = int(ph * 9 / 16) // 2 * 2
    return int(w * 0.30 - pw / 2), int(h * 0.08), pw, ph


def showcase(ad_frame, size, t, title, subtitle):
    """One frame: the ad (an RGB image already sized to the phone screen) inside a phone."""
    w, h = size
    vertical = h > w
    img = _phone_bg(size).copy()
    d = ImageDraw.Draw(img)
    x, y, pw, ph = phone_geometry(size)
    a = ease_out(t / 0.5)
    y += int((1 - a) * h * 0.05)
    s = w / 1920 if not vertical else w / 1080 * 1.3
    bez = int(14 * s)
    sh = Image.new("L", (w, h), 0)
    ImageDraw.Draw(sh).rounded_rectangle([x - bez + 8, y - bez + 18, x + pw + bez + 8, y + ph + bez + 18],
                                         radius=int(56 * s), fill=110)
    sh = sh.filter(ImageFilter.GaussianBlur(int(22 * s)))
    img.paste((20, 24, 40), (0, 0), sh)
    d.rounded_rectangle([x - bez, y - bez, x + pw + bez, y + ph + bez], radius=int(56 * s), fill=(18, 18, 22))
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, pw - 1, ph - 1], radius=int(44 * s), fill=255)
    img.paste(ad_frame, (x, y), mask)
    d.rounded_rectangle([x + pw // 2 - int(50 * s), y + int(12 * s), x + pw // 2 + int(50 * s), y + int(40 * s)],
                        radius=int(14 * s), fill=(10, 10, 12))
    # label
    if vertical:
        lf = ui(int(40 * s), "brand")
        tw = d.textlength(title, font=lf)
        lx, ly = (w - tw) / 2 - int(30 * s), y + ph + bez + int(28 * s)
        d.rounded_rectangle([lx, ly, lx + tw + int(60 * s), ly + int(78 * s)], radius=int(39 * s), fill=NAVY)
        d.text((lx + int(30 * s), ly + int(16 * s)), title, font=lf, fill=YELLOW)
    else:
        tx = int(w * 0.52)
        tf, tl = fit(d, title.upper(), "bold", int(w * 0.42), 2, int(96 * s), int(60 * s))
        ty = int(h * 0.16)
        for line in tl:
            d.text((tx, ty + int((1 - a) * 30 * s)), line, font=tf, fill=NAVY)
            ty += int(tf.size * 1.12)
        d.rectangle([tx, ty + int(16 * s), tx + int(160 * s * a), ty + int(28 * s)], fill=YELLOW)
        sf = ui(int(40 * s), "semi")
        ty += int(60 * s)
        for line in wrap(d, subtitle, sf, int(w * 0.42)):
            d.text((tx, ty), line, font=sf, fill=(60, 70, 90))
            ty += int(sf.size * 1.4)
    return img


# ---------- AdCut: how it works (long videos), and the separate AdCut Short ----------
STYLES = [("sale", "Sale"), ("elegant", "Elegant"), ("bold", "Bold"), ("festival", "Festival"),
          ("motion", "AI Motion"), ("splash", "AI Splash")]
PURPLE = (124, 58, 237)


def _thumb(photo, w, h):
    """Cover-crop a photo to w x h."""
    pw, ph = photo.size
    k = max(w / pw, h / ph)
    im = photo.resize((max(1, int(pw * k)), max(1, int(ph * k))), Image.BICUBIC)
    x, y = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


class AdcutDemo:
    """A simplified AdCut screen that walks through making the ad: photos in, AI copy, pick a style,
    render. Then the finished ad plays on a phone. phases: times (s) of step 1, 2, 3 and the ad."""

    def __init__(self, size, ad, photos, phases):
        self.size = size
        self.d = Director(size, "AdCut")
        self.ad = ad            # dict: headline, offer, cta, style, caption
        self.photos = photos    # PIL images
        self.phases = phases

    def frame(self, t, ad_frame):
        p1, p2, p3, p4 = self.phases
        if t >= p4:
            return showcase(ad_frame, self.size, t - p4, "Made with AdCut", self.ad.get("caption", ""))
        scr = self.d.scr
        img = scr.window("adcut", "AdCut - new ad").copy()
        dr = ImageDraw.Draw(img)
        u, v = scr.u, scr.vertical
        cx0, cy0, cx1, cy1 = scr.content
        step = 0 if t < p1 else 1 if t < p2 else 2 if t < p3 else 3
        # step list along the top
        names = ["Add photos", "AI writes the copy", "Pick a style"]
        sf = ui(26 * u * (1.1 if v else 1), "semi")
        x, y = cx0 + int(40 * u), cy0 + int(30 * u)
        for i, n in enumerate(names):
            on = step == i + 1
            done = step > i + 1
            col = PURPLE if on else GREEN if done else (170, 175, 186)
            r = int(18 * u)
            dr.ellipse([x, y, x + 2 * r, y + 2 * r], fill=col)
            num = "✓" if done else str(i + 1)
            nf = ui(20 * u, "semi") if not done else ui(20 * u, "mono")
            dr.text((x + r - dr.textlength(num, font=nf) / 2, y + int(6 * u)), num, font=nf, fill=WHITE)
            if not v or on:
                dr.text((x + 2 * r + int(12 * u), y + int(5 * u)), n, font=sf, fill=TEXT if on else MUTED)
                x += int(2 * r + 12 * u + dr.textlength(n, font=sf) + 40 * u)
            else:
                x += int(2 * r + 20 * u)
        top = y + int(80 * u)
        focus, zoom, cursor, click = ((cx0 + cx1) / 2, (top + cy1) / 2), 1.08, (cx1 - 200 * u, cy1 - 150 * u), None
        n = len(self.photos)
        cols = min(n, 4) if not v else min(n, 2)
        gap = int(24 * u)
        tw = int((cx1 - cx0 - 80 * u - gap * (cols - 1)) / cols) if not v else int((cx1 - cx0 - 80 * u - gap) / 2)
        tw = min(tw, int(400 * u))
        th = tw
        if step <= 1:
            # upload area with photos dropping in
            dz = [cx0 + int(40 * u), top, cx1 - int(40 * u), cy1 - int(40 * u)]
            dr.rounded_rectangle(dz, radius=int(18 * u), outline=(196, 181, 253), width=max(2, int(3 * u)),
                                 fill=(250, 248, 255))
            hint = "Drop product photos here"
            hf = ui(26 * u, "semi")
            shown = 0
            if step == 1:
                shown = min(n, int((t - p1) / max(0.3, (p2 - p1) * 0.7 / n)) + 1)
            if not shown:
                dr.text(((dz[0] + dz[2]) / 2 - dr.textlength(hint, font=hf) / 2, (dz[1] + dz[3]) / 2), hint,
                        font=hf, fill=PURPLE)
            gx = dz[0] + int(40 * u)
            gy = dz[1] + int(40 * u)
            for i in range(shown):
                c, r = i % cols, i // cols
                x0 = gx + c * (tw + gap)
                y0 = gy + r * (th + gap)
                a = ease_out((t - p1 - i * max(0.3, (p2 - p1) * 0.7 / n)) / 0.3)
                img.paste(_thumb(self.photos[i], tw, th), (x0, int(y0 - (1 - a) * 40 * u)))
                cursor = (x0 + tw * 0.6, y0 + th * 0.6)
            if shown:
                click = p1
                focus, zoom = ((dz[0] + dz[2]) / 2, gy + th), 1.08
        else:
            # left: small photo strip; right: the form
            sx = cx0 + int(40 * u)
            small = int(190 * u)
            for i in range(n):
                img.paste(_thumb(self.photos[i], small, small), (sx + i * (small + int(12 * u)), top))
            fy = top + small + int(40 * u)
            lf = ui(21 * u, "semi")
            vf = ui(36 * u * (1.1 if v else 1))
            fields = [("Headline", self.ad.get("headline", "")), ("Offer", self.ad.get("offer", "")),
                      ("Call to action", self.ad.get("cta", ""))]
            if step == 2:
                for k, (label, val) in enumerate(fields):
                    st = p2 + 0.3 + k * (p3 - p2 - 0.5) / 3
                    shown = typed(val, st, t, cps=40, max_time=(p3 - p2) / 3.5)
                    dr.text((sx, fy), label.upper(), font=lf, fill=MUTED)
                    box = [sx, fy + int(30 * u), cx1 - int(40 * u), fy + int(30 * u) + int(vf.size * 1.9)]
                    dr.rounded_rectangle(box, radius=int(10 * u), outline=LINE, width=max(1, int(2 * u)))
                    txt = shown
                    while txt and dr.textlength(txt, font=vf) > box[2] - box[0] - 40 * u:
                        txt = txt[1:]
                    dr.text((sx + int(18 * u), box[1] + int(vf.size * 0.42)), txt, font=vf, fill=TEXT)
                    if shown and len(shown) < len(val):
                        ex = sx + int(18 * u) + dr.textlength(txt, font=vf)
                        _caret(dr, ex, box[1] + int(vf.size * 0.4), vf.size, u, t)
                        focus, zoom = ((cx0 + cx1) / 2, box[1]), 1.12 if not v else 1.05
                    fy = box[3] + int(30 * u)
                badge = "Written by AdCut AI"
                bf = ui(20 * u, "semi")
                dr.rounded_rectangle([sx, fy, sx + dr.textlength(badge, font=bf) + int(36 * u), fy + int(44 * u)],
                                     radius=int(22 * u), fill=(237, 233, 254))
                dr.text((sx + int(18 * u), fy + int(10 * u)), badge, font=bf, fill=PURPLE)
            else:
                # style chips, a click on the ad's style, then a progress bar
                dr.text((sx, fy), "STYLE", font=lf, fill=MUTED)
                fy += int(40 * u)
                cf = ui(32 * u * (1.1 if v else 1), "semi")
                chosen = self.ad.get("style", "motion")
                x = sx
                pick_at = p3 + (p4 - p3) * 0.3
                for sid, name in STYLES:
                    cw = int(dr.textlength(name, font=cf) + 50 * u)
                    if x + cw > cx1 - int(40 * u):
                        x = sx
                        fy += int(80 * u)
                    on = sid == chosen and t >= pick_at
                    dr.rounded_rectangle([x, fy, x + cw, fy + int(60 * u)], radius=int(30 * u),
                                         fill=PURPLE if on else WIN, outline=PURPLE if sid == chosen else LINE,
                                         width=max(1, int(2 * u)))
                    dr.text((x + int(25 * u), fy + int(14 * u)), name, font=cf, fill=WHITE if on else TEXT)
                    if sid == chosen:
                        cursor = (x + cw * 0.6, fy + int(40 * u))
                        focus, zoom = ((cx0 + cx1) / 2, fy), 1.1 if not v else 1.04
                        if t >= pick_at - 0.1:
                            click = pick_at - 0.1
                    x += cw + int(16 * u)
                fy += int(110 * u)
                go_at = p3 + (p4 - p3) * 0.55
                bw = int(300 * u)
                btn = [sx, fy, sx + bw, fy + int(70 * u)]
                dr.rounded_rectangle(btn, radius=int(14 * u), fill=TEXT)
                bt = "Make video"
                bfn = ui(28 * u, "semi")
                dr.text((sx + bw / 2 - dr.textlength(bt, font=bfn) / 2, fy + int(18 * u)), bt, font=bfn, fill=WHITE)
                if t >= go_at - 0.4:
                    cursor = (sx + bw * 0.6, fy + int(45 * u))
                if t >= go_at:
                    click = go_at
                    prog = ease_out((t - go_at) / max(0.3, p4 - go_at))
                    py = fy + int(100 * u)
                    dr.rounded_rectangle([sx, py, cx1 - int(40 * u), py + int(16 * u)], radius=int(8 * u),
                                         fill=(233, 235, 240))
                    dr.rounded_rectangle([sx, py, sx + (cx1 - int(40 * u) - sx) * prog, py + int(16 * u)],
                                         radius=int(8 * u), fill=PURPLE)
                    msg = "Bringing your photos to life…" if prog < 0.95 else "Your ad is ready"
                    dr.text((sx, py + int(30 * u)), msg, font=ui(22 * u), fill=MUTED)
                    focus, zoom = ((cx0 + cx1) / 2, py), 1.06 if not v else 1.02
        self.d._mouse(img, cursor, click, t)
        box = self.d._camera(focus, zoom, t)
        return self.d._finish(img, box, None)


def photo_stack(photos, size, t, label):
    """The AdCut Short's 'before': the product photos fanned out, landing one by one."""
    w, h = size
    s = w / 1080 * 1.3 if h > w else w / 1920
    img = motion_bg(size, t * 2)
    d = ImageDraw.Draw(img)
    n = len(photos)
    pw = int(w * (0.62 if n == 1 else 0.5))
    for i, ph in enumerate(photos):
        a = clamp(back_out((t - 0.25 - i * 0.35) / 0.35), 0, 1.1)
        if a <= 0:
            continue
        ang = (i - (n - 1) / 2) * 9
        th = _thumb(ph, pw, pw).convert("RGBA")
        frame = Image.new("RGBA", (pw + 24, pw + 24), (255, 255, 255, 255))
        frame.paste(th, (12, 12))
        k = 0.6 + 0.4 * clamp(a, 0, 1)
        frame = frame.resize((int(frame.width * k), int(frame.height * k)), Image.BICUBIC)
        frame = frame.rotate(ang, expand=True, resample=Image.BICUBIC)
        cx = w / 2 + (i - (n - 1) / 2) * w * 0.12
        cy = h * 0.52 + abs(i - (n - 1) / 2) * h * 0.015
        img.paste(frame, (int(cx - frame.width / 2), int(cy - frame.height / 2)), frame)
    lf, ll = fit(d, label.upper(), "bold", w - int(140 * s), 2, int(96 * s), int(56 * s))
    y = int(h * 0.14)
    a = ease_out(t / 0.3)
    for line in ll:
        d.text(((w - d.textlength(line, font=lf)) / 2, y - (1 - a) * 30 * s), line, font=lf, fill=YELLOW)
        y += int(lf.size * 1.12)
    return img


def ad_fullscreen(ad_frame, size, t):
    """The real AdCut ad, full screen, with a small 'Made with AdCut' tag."""
    w, h = size
    img = ad_frame.copy() if ad_frame.size == size else _thumb(ad_frame, w, h)
    d = ImageDraw.Draw(img)
    s = w / 1080 * 1.3
    tag = "Made with AdCut"
    f = ui(int(30 * s), "brand")
    tw = d.textlength(tag, font=f)
    a = ease_out((t - 0.4) / 0.4)
    x, y = int(40 * s), int(h * 0.05) - int((1 - a) * 40 * s)
    d.rounded_rectangle([x, y, x + tw + int(44 * s), y + int(62 * s)], radius=int(31 * s), fill=NAVY)
    d.text((x + int(22 * s), y + int(14 * s)), tag, font=f, fill=YELLOW)
    return img


def try_card(size, t, title, url):
    """End of the AdCut Short."""
    w, h = size
    s = w / 1080 * 1.3 if h > w else w / 1920
    img = motion_bg(size, t * 2)
    d = ImageDraw.Draw(img)
    a = clamp(back_out(t / 0.35), 0, 1)
    tf, tl = fit(d, title.upper(), "bold", w - int(140 * s), 3, int(110 * s), int(60 * s))
    y = int(h * 0.33)
    for line in tl:
        d.text(((w - d.textlength(line, font=tf)) / 2, y + (1 - a) * 40 * s), line, font=tf, fill=WHITE)
        y += int(tf.size * 1.12)
    y += int(40 * s)
    uf = ui(int(40 * s), "semi")
    uw = d.textlength(url, font=uf)
    d.rounded_rectangle([(w - uw) / 2 - int(36 * s), y, (w + uw) / 2 + int(36 * s), y + int(84 * s)],
                        radius=int(42 * s), fill=YELLOW)
    d.text(((w - uw) / 2, y + int(18 * s)), url, font=uf, fill=NAVY)
    y += int(130 * s)
    sub = "Link in the description"
    sf = ui(int(36 * s), "semi")
    d.text(((w - d.textlength(sub, font=sf)) / 2, y), sub, font=sf, fill=(200, 206, 220))
    ay = y + int(70 * s) + int(abs(math.sin(t * 4)) * 14 * s)
    r = int(26 * s)
    d.polygon([(w / 2 - r, ay), (w / 2 + r, ay), (w / 2, ay + int(r * 1.4))], fill=YELLOW)
    return img
