"""Draw and render the trending AI news videos.

They look like a screen recording of someone reading the news: the real article's own preview
image, a browser window with the publisher's address, the page scrolling to the key sentence
while a highlighter sweeps over it, and the key points appearing one by one. Shorts open with a
bold spoken hook over the story's image and have word-by-word captions; the long roundup has a
TV-style lower third. Pure Pillow and ffmpeg, like the rest of the pipeline.
"""
import html as htmllib
import io
import math
import re
import subprocess
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import sound, voice
from .cards import FONTS, font, wrap

FPS = 30
LONG = (1920, 1080)
SHORT = (1080, 1920)
RED = (226, 30, 45)
YELLOW = (252, 196, 25)
HILITE = (255, 236, 110)
INK = (24, 26, 31)
GREY = (110, 116, 128)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def serif(size, bold=True):
    return ImageFont.truetype(str(FONTS / ("PTSerif-Bold.ttf" if bold else "PTSerif-Regular.ttf")), size)


def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def ease(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def back_out(x):
    x = clamp(x)
    return 1 + 2.7 * (x - 1) ** 3 + 1.7 * (x - 1) ** 2


# ---------------------------------------------------------------- images from the web
def _get(url, limit=8_000_000, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit)


def og_image(page_url):
    """The article's own preview image (what shows when the link is shared)."""
    page = _get(page_url, 1_500_000).decode("utf-8", "ignore")
    for prop in ("og:image:secure_url", "og:image", "twitter:image", "twitter:image:src"):
        for pat in (rf'<meta[^>]+(?:property|name)=["\']{prop}["\'][^>]*content=["\']([^"\']+)',
                    rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']{prop}["\']'):
            m = re.search(pat, page, re.I)
            if m:
                return urllib.parse.urljoin(page_url, htmllib.unescape(m.group(1)))
    return ""


def story_image(story, cache: Path):
    """Download the story's image once. Returns a PIL image, or None if there isn't one."""
    if cache.exists():
        return Image.open(cache).convert("RGB")
    try:
        url = story.image_url or og_image(story.source_url)
        if not url:
            return None
        img = Image.open(io.BytesIO(_get(url))).convert("RGB")
        if img.width < 300:
            return None
        img.thumbnail((2400, 2400))
        cache.parent.mkdir(parents=True, exist_ok=True)
        img.save(cache, quality=92)
        return img
    except Exception as e:
        print(f"  no image for '{story.headline[:40]}': {e}")
        return None


def favicon(domain, cache: Path):
    try:
        if not cache.exists():
            data = _get(f"https://www.google.com/s2/favicons?domain={domain}&sz=128", 500_000)
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(data)
        return Image.open(cache).convert("RGBA")
    except Exception:
        return None


def placeholder(story, size=(1600, 900)):
    """A clean branded picture when the article has no usable image."""
    w, h = size
    img = Image.new("RGB", size)
    d = ImageDraw.Draw(img)
    for y in range(h):
        k = y / h
        d.line([(0, y), (w, y)], fill=(int(30 + 60 * k), int(20 + 10 * k), int(70 + 40 * (1 - k))))
    g = Image.new("L", size, 0)
    ImageDraw.Draw(g).ellipse([w * 0.55, -h * 0.3, w * 1.3, h * 0.9], fill=160)
    img = Image.composite(Image.new("RGB", size, (240, 60, 90)), img, g.filter(ImageFilter.GaussianBlur(160)))
    d = ImageDraw.Draw(img)
    f = font(int(h * 0.16), "bold")
    name = story.source_name.upper()
    while d.textlength(name, font=f) > w * 0.8 and f.size > 30:
        f = font(f.size - 8, "bold")
    d.text(((w - d.textlength(name, font=f)) / 2, h * 0.38), name, font=f, fill=(255, 255, 255))
    return img


def cover(img, size):
    return ImageOps.fit(img, size, Image.LANCZOS)


def domain_of(url):
    host = urllib.parse.urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


# ---------------------------------------------------------------- the article page
def article_page(story, img, fav, width):
    """The story as a clean news article page. Returns (page, anchors)."""
    s = width / 1000
    pad = int(54 * s)
    inner = width - 2 * pad
    tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    hf = serif(int(62 * s))
    head = wrap(tmp, story.headline, hf, inner)
    bf = serif(int(36 * s), bold=False)
    hl_lines = wrap(tmp, story.highlight, bf, inner)
    body = [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z])", story.long_voiceover) if p.strip()]
    paras, para = [], []
    for sent in body:  # paragraphs of about two sentences
        para.append(sent)
        if len(para) == 2:
            paras.append(" ".join(para))
            para = []
    if para:
        paras.append(" ".join(para))
    pf = font(int(34 * s), "body")
    points = [wrap(tmp, p, pf, inner - int(60 * s)) for p in story.key_points]
    img_h = int(inner * 9 / 16)

    lh_head, lh_body = int(hf.size * 1.18), int(bf.size * 1.5)
    height = (int(120 * s) + int(60 * s) + len(head) * lh_head + int(70 * s) + img_h + int(80 * s)
              + len(hl_lines) * lh_body + int(60 * s) + int(70 * s)
              + sum(len(p) * int(pf.size * 1.35) + int(28 * s) for p in points) + int(50 * s)
              + sum(len(wrap(tmp, p, bf, inner)) * lh_body + int(30 * s) for p in paras) + int(200 * s))
    page = Image.new("RGB", (width, max(height, int(width * 1.6))), (255, 255, 255))
    d = ImageDraw.Draw(page)
    a = {}

    # masthead
    y = int(34 * s)
    x = pad
    if fav:
        fv = fav.resize((int(52 * s), int(52 * s)), Image.LANCZOS)
        page.paste(fv, (x, y), fv)
        x += int(70 * s)
    mf = serif(int(40 * s))
    d.text((x, y + int(4 * s)), story.source_name, font=mf, fill=INK)
    y += int(86 * s)
    d.line([(pad, y), (width - pad, y)], fill=(225, 228, 233), width=max(2, int(2 * s)))
    y += int(34 * s)
    d.text((pad, y), "ARTIFICIAL INTELLIGENCE", font=font(int(24 * s), "bold"), fill=RED)
    y += int(50 * s)
    a["headline"] = y
    for line in head:
        d.text((pad, y), line, font=hf, fill=INK)
        y += lh_head
    y += int(10 * s)
    d.text((pad, y), story.published, font=font(int(26 * s), "body"), fill=GREY)
    y += int(60 * s)
    a["image"] = y
    page.paste(cover(img, (inner, img_h)), (pad, y))
    y += img_h + int(14 * s)
    d.text((pad, y), f"Image: {story.source_name}", font=font(int(20 * s), "body"), fill=GREY)
    y += int(66 * s)

    a["highlight"] = y
    a["hl_boxes"] = []
    for line in hl_lines:
        d.text((pad, y), line, font=bf, fill=INK)
        a["hl_boxes"].append((pad - int(6 * s), y - int(4 * s),
                              pad + int(d.textlength(line, font=bf)) + int(6 * s), y + int(bf.size * 1.22)))
        y += lh_body
    y += int(50 * s)

    a["points"] = y
    d.text((pad, y), "Key points", font=font(int(32 * s), "bold"), fill=INK)
    y += int(62 * s)
    a["point_boxes"] = []
    for lines in points:
        top = y
        d.ellipse([pad, y + int(12 * s), pad + int(16 * s), y + int(28 * s)], fill=RED)
        for line in lines:
            d.text((pad + int(40 * s), y), line, font=pf, fill=INK)
            y += int(pf.size * 1.35)
        y += int(28 * s)
        a["point_boxes"].append((0, top - int(6 * s), width, y - int(14 * s)))
    y += int(30 * s)
    a["body"] = y
    for p in paras:
        for line in wrap(d, p, bf, inner):
            d.text((pad, y), line, font=bf, fill=(55, 60, 70))
            y += lh_body
        y += int(30 * s)
    a["end"] = y
    return page, a


@lru_cache(maxsize=8)
def _window_mask(w, h, r):
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    return m


def browser(view, url_text, title, s):
    """Wrap a page viewport in a generic browser window (no real browser branding)."""
    vw, vh = view.size
    bar = int(92 * s)
    w, h = vw, vh + bar
    win = Image.new("RGB", (w, h), (236, 238, 242))
    d = ImageDraw.Draw(win)
    r = int(9 * s)
    for i, c in enumerate([(255, 95, 87), (254, 188, 46), (40, 200, 64)]):
        cx = int(28 * s) + i * int(26 * s)
        d.ellipse([cx - r, int(24 * s) - r, cx + r, int(24 * s) + r], fill=c)
    tf = font(int(19 * s), "body")
    tab = title if len(title) < 42 else title[:40] + "…"
    tx = int(120 * s)
    d.rounded_rectangle([tx, int(8 * s), tx + int(430 * s), int(44 * s)], radius=int(10 * s), fill=(255, 255, 255))
    d.text((tx + int(16 * s), int(15 * s)), tab, font=tf, fill=(60, 64, 72))
    d.rounded_rectangle([int(20 * s), int(50 * s), w - int(20 * s), int(84 * s)], radius=int(17 * s),
                        fill=(255, 255, 255))
    lx, ly = int(40 * s), int(58 * s)  # padlock
    d.rounded_rectangle([lx, ly + int(7 * s), lx + int(14 * s), ly + int(19 * s)], radius=2, fill=(90, 96, 108))
    d.arc([lx + int(2 * s), ly, lx + int(12 * s), ly + int(14 * s)], 180, 360, fill=(90, 96, 108), width=max(2, int(2 * s)))
    uf = font(int(20 * s), "body")
    d.text((int(66 * s), int(56 * s)), url_text, font=uf, fill=(70, 74, 84))
    win.paste(view, (0, bar))
    return win, _window_mask(w, h, int(18 * s))


def paste_window(frame, win, mask, x, y, s):
    sh = Image.new("L", frame.size, 0)
    sh.paste(mask, (x, y + int(18 * s)))
    sh = sh.filter(ImageFilter.GaussianBlur(int(28 * s))).point(lambda v: v * 0.55)
    frame.paste((0, 0, 0), (0, 0), sh)
    frame.paste(win, (x, y), mask)


def cursor(frame, x, y, s, pressed=False):
    d = ImageDraw.Draw(frame)
    k = 1.0 * s * (0.85 if pressed else 1)
    pts = [(0, 0), (0, 34), (9, 26), (15, 40), (21, 37), (15, 24), (27, 24)]
    pts = [(x + px * k, y + py * k) for px, py in pts]
    d.polygon(pts, fill=(255, 255, 255), outline=(0, 0, 0))
    d.line(pts + [pts[0]], fill=(0, 0, 0), width=max(2, int(2 * s)))


def chip(d, x, y, text, s, fill=RED, fg=(255, 255, 255), size=30):
    f = font(int(size * s), "bold")
    tw = d.textlength(text, font=f)
    p = int(16 * s)
    d.rounded_rectangle([x, y, x + tw + 2 * p, y + int(f.size * 1.55)], radius=int(8 * s), fill=fill)
    d.text((x + p, y + int(f.size * 0.22)), text, font=f, fill=fg)
    return x + tw + 2 * p


# ---------------------------------------------------------------- one prepared story
class Prepared:
    """Everything about a story that doesn't change from frame to frame."""

    def __init__(self, story, work: Path, idx: int, vertical: bool):
        self.story = story
        img = story_image(story, work / f"img-{idx}.jpg")
        self.real_image = img is not None
        self.image = img or placeholder(story)
        dom = domain_of(story.source_url)
        fav = favicon(dom, work / f"fav-{idx}.png")
        path = urllib.parse.urlparse(story.source_url).path.strip("/")
        self.url = dom + ("/" + path if path else "")
        if len(self.url) > 54:
            self.url = self.url[:52] + "…"
        self.vertical = vertical
        if vertical:
            self.s = 1.0
            self.view = (980, 990)
            self.pos = (50, 300)
        else:
            self.s = 0.9
            self.view = (1240, 760)
            self.pos = ((1920 - 1240) // 2, 70)
        self.page, self.a = article_page(story, self.image, fav, self.view[0])
        self.bg = {}

    def background(self, size):
        if size not in self.bg:
            w, h = size
            big = cover(self.image, (int(w * 1.15), int(h * 1.15)))
            big = big.filter(ImageFilter.GaussianBlur(int(min(w, h) * 0.03)))
            self.bg[size] = Image.blend(big, Image.new("RGB", big.size, (8, 10, 18)), 0.62)
        return self.bg[size]


def _bg_at(prep, size, t):
    big = prep.background(size)
    w, h = size
    ox = int((big.width - w) * (0.5 + 0.45 * math.sin(t * 0.21)))
    oy = int((big.height - h) * (0.5 + 0.45 * math.cos(t * 0.17)))
    return big.crop((ox, oy, ox + w, oy + h))


def story_times(dur):
    """When each part of the story scene happens (seconds into the scene)."""
    return {"hl_start": dur * 0.26, "hl_end": dur * 0.42, "points_start": dur * 0.50,
            "points_gap": dur * 0.11}


def story_cues(prep, st, dur):
    t = story_times(dur)
    cues = [(st, "whoosh", 0)]
    cues += [(st + t["points_start"] + i * t["points_gap"], "pop", 0) for i in range(len(prep.story.key_points))]
    return cues


def story_frame(prep, size, lt, dur, gt):
    """The article being read: scroll, highlighter, key points, mouse."""
    vw, vh = prep.view
    a, page, s = prep.a, prep.page, prep.s
    T = story_times(dur)
    max_y = max(0, page.height - vh)
    keys = [(0.0, 0), (0.10, 0), (0.22, a["highlight"] - vh * 0.45), (0.46, a["highlight"] - vh * 0.30),
            (0.56, a["points"] - vh * 0.30), (1.0, a["points"] - vh * 0.22)]
    f = lt / max(dur, 0.1)
    y = keys[-1][1]
    for (f0, y0), (f1, y1) in zip(keys, keys[1:]):
        if f <= f1:
            y = y0 + (y1 - y0) * ease((f - f0) / max(f1 - f0, 1e-6))
            break
    y = int(clamp(y, 0, max_y))
    zoom = 1.0 + 0.05 * ease(f)
    cw, ch = int(vw / zoom), int(vh / zoom)
    cx = (vw - cw) // 2
    view = page.crop((cx, y, cx + cw, y + ch))
    off = (cx, y)
    view = view.resize((vw, vh), Image.BILINEAR) if zoom > 1.001 else view.copy()

    def to_view(bx, by):
        return (bx - off[0]) * zoom, (by - off[1]) * zoom

    # highlighter sweeps over the key sentence, line by line
    p = clamp((lt - T["hl_start"]) / max(T["hl_end"] - T["hl_start"], 0.1))
    mouse = None
    if p > 0:
        over = Image.new("RGB", view.size, (255, 255, 255))
        od = ImageDraw.Draw(over)
        boxes = a["hl_boxes"]
        total = sum(b[2] - b[0] for b in boxes) or 1
        left = p * total
        for x0, y0, x1, y1 in boxes:
            seg = min(left, x1 - x0)
            if seg <= 0:
                break
            vx0, vy0 = to_view(x0, y0)
            vx1, vy1 = to_view(x0 + seg, y1)
            od.rectangle([vx0, vy0, vx1, vy1], fill=HILITE)
            mouse = (vx1, vy1 - 6 * s)
            left -= seg
        view = ImageChops.multiply(view, over)
    # key points: hidden until their time, then they slide in
    shown = 0
    for i, (x0, y0, x1, y1) in enumerate(a["point_boxes"]):
        at = T["points_start"] + i * T["points_gap"]
        vx0, vy0 = to_view(x0, y0)
        vx1, vy1 = to_view(x1, y1)
        if lt < at:
            ImageDraw.Draw(view).rectangle([0, vy0, vw, vy1], fill=(255, 255, 255))
        else:
            shown = i + 1
            k = clamp((lt - at) / 0.35)
            if k < 1:
                band = view.crop((0, int(vy0), vw, int(vy1)))
                ImageDraw.Draw(view).rectangle([0, vy0, vw, vy1], fill=(255, 255, 255))
                shift = int((1 - ease(k)) * 60 * s)
                view.paste(Image.blend(Image.new("RGB", band.size, (255, 255, 255)), band, ease(k)),
                           (shift, int(vy0)))
            if lt - at < 1.2:
                d = ImageDraw.Draw(view)
                d.rectangle([0, vy0, int(8 * s), vy1], fill=RED)

    win, mask = browser(view, prep.url, prep.story.headline, s)
    frame = _bg_at(prep, size, gt)
    x, y0 = prep.pos
    entry = ease(lt / 0.45)
    paste_window(frame, win, mask, x, int(y0 + (1 - entry) * 80 * s), s)
    if mouse:
        cursor(frame, int(x + mouse[0]), int(y0 + 92 * s + mouse[1]), s)
    else:
        cursor(frame, int(x + vw * (0.78 + 0.05 * math.sin(gt * 0.7))), int(y0 + vh * (0.5 + 0.1 * math.cos(gt * 0.5))), s)
    return frame, shown


def overlay_short(frame, prep, lt, dur, tag_text):
    d = ImageDraw.Draw(frame)
    s = 1.0
    x = chip(d, 50, 150, "AI NEWS", s, size=34)
    chip(d, x + 14, 150, prep.story.tag.upper()[:16], s, fill=(255, 255, 255), fg=INK, size=34)
    d.text((52, 228), prep.story.published, font=font(28, "body"), fill=(225, 228, 236))
    return frame


def overlay_long(frame, prep, lt, dur, idx, count):
    w, h = frame.size
    d = ImageDraw.Draw(frame)
    x = chip(d, 40, 30, "AI NEWS", 1.0, size=26)
    chip(d, x + 10, 30, f"STORY {idx} OF {count}", 1.0, fill=(255, 255, 255), fg=INK, size=26)
    # lower third: tag box + rotating key point, like a TV news bar
    pts = prep.story.key_points
    k = min(len(pts) - 1, int(lt / max(dur, 0.1) * len(pts))) if pts else 0
    text = pts[k] if pts else prep.story.headline
    y = h - 150
    slide = ease(lt / 0.5)
    tf = font(30, "bold")
    tag = prep.story.tag.upper()[:16]
    tw = int(d.textlength(tag, font=tf)) + 44
    x0 = int(-700 * (1 - slide))
    d.rectangle([x0, y, x0 + tw, y + 84], fill=RED)
    d.text((x0 + 22, y + 22), tag, font=tf, fill=(255, 255, 255))
    bf = font(36, "bold")
    msg = prep.story.headline if lt < dur * 0.18 else text
    while d.textlength(msg, font=bf) > w - tw - 160 and bf.size > 22:
        bf = font(bf.size - 2, "bold")
    d.rectangle([x0 + tw, y, x0 + tw + int(d.textlength(msg, font=bf)) + 60, y + 84], fill=(255, 255, 255))
    d.text((x0 + tw + 30, y + 42 - bf.size // 2 - 4), msg, font=bf, fill=INK)
    d.rectangle([x0, y + 84, x0 + tw + int(d.textlength(msg, font=bf)) + 60, y + 92], fill=YELLOW)
    return frame


def hook_frame(prep, size, text, lt, dur):
    """Short opening: the story image, slowly zooming, with the hook popping in word by word."""
    w, h = size
    z = 1.0 + 0.10 * (lt / max(dur, 0.1))
    base = cover(prep.image, (int(w * 1.1), int(h * 1.1)))
    cw, ch = int(w * 1.1 / z), int(h * 1.1 / z)
    ox, oy = (base.width - cw) // 2, (base.height - ch) // 2
    frame = base.crop((ox, oy, ox + cw, oy + ch)).resize(size, Image.BILINEAR)
    frame = Image.blend(frame, Image.new("RGB", size, (0, 0, 0)), 0.30)
    frame = Image.composite(Image.new("RGB", size, (0, 0, 0)), frame, _shade(size))
    d = ImageDraw.Draw(frame)
    x = chip(d, 50, 150, "AI NEWS", 1.0, size=34)
    chip(d, x + 14, 150, prep.story.tag.upper()[:16], 1.0, fill=(255, 255, 255), fg=INK, size=34)
    words = text.upper().split()
    f = font(104, "bold")
    lines = wrap(d, " ".join(words), f, w - 140)
    while len(lines) > 4 and f.size > 60:
        f = font(f.size - 8, "bold")
        lines = wrap(d, " ".join(words), f, w - 140)
    n = len(words)
    shown = int(clamp(lt / max(dur * 0.75, 0.1)) * n) + 1
    lh = int(f.size * 1.12)
    y = int(h * 0.60) - len(lines) * lh // 2
    count = 0
    for li, line in enumerate(lines):
        lw = line.split()
        x = (w - d.textlength(line, font=f)) / 2
        for wi, word in enumerate(lw):
            count += 1
            if count > shown:
                break
            col = YELLOW if li == len(lines) - 1 else (255, 255, 255)
            d.text((x, y), word, font=f, fill=col, stroke_width=7, stroke_fill=(0, 0, 0))
            x += d.textlength(word + " ", font=f)
        y += lh
    return frame


@lru_cache(maxsize=4)
def _shade(size):
    w, h = size
    g = Image.new("L", (1, 256))
    for i in range(256):
        g.putpixel((0, i), int(40 + 150 * (i / 255) ** 1.6))
    return g.resize(size)


def intro_frame(preps, size, lt, dur):
    """Roundup opening: each story's image flashes by with its headline."""
    w, h = size
    n = len(preps)
    i = min(n - 1, int(lt / max(dur, 0.1) * n))
    seg = dur / n
    t = lt - i * seg
    prep = preps[i]
    z = 1.0 + 0.08 * t / max(seg, 0.1)
    base = cover(prep.image, (int(w * 1.1), int(h * 1.1)))
    cw, ch = int(w * 1.1 / z), int(h * 1.1 / z)
    ox, oy = (base.width - cw) // 2, (base.height - ch) // 2
    frame = base.crop((ox, oy, ox + cw, oy + ch)).resize(size, Image.BILINEAR)
    frame = Image.composite(Image.new("RGB", size, (0, 0, 0)), frame, _shade(size))
    d = ImageDraw.Draw(frame)
    chip(d, 70, 60, "AI NEWS THIS WEEK", 1.0, size=40)
    f = font(78, "bold")
    lines = wrap(d, prep.story.headline.upper(), f, w - 200)[:3]
    y = h - 120 - len(lines) * 92
    k = back_out(t / 0.4)
    for li, line in enumerate(lines):
        d.text((100 - (1 - k) * 200, y), line, font=f, fill=YELLOW if li == 0 else (255, 255, 255),
               stroke_width=5, stroke_fill=(0, 0, 0))
        y += 92
    return frame


def outro_frame(preps, size, lt, dur, line1, line2):
    w, h = size
    frame = Image.new("RGB", size, (12, 14, 22))
    n = min(4, len(preps))
    cols = 2
    tw, th = 640, 360
    gx = (w - cols * tw - 40) // 2
    for i in range(n):
        k = back_out((lt - i * 0.15) / 0.5)
        if k <= 0:
            continue
        r, c = divmod(i, cols)
        x = gx + c * (tw + 40)
        y = 230 + r * (th + 30)
        im = cover(preps[i].image, (tw, th))
        frame.paste(im, (x, int(y + (1 - k) * 60)))
    d = ImageDraw.Draw(frame)
    f = font(56, "bold")
    for j, (txt, col) in enumerate([(line1, (255, 255, 255)), (line2, YELLOW)]):
        tx = (w - d.textlength(txt, font=f)) / 2
        d.text((tx, 50 + j * 80), txt, font=f, fill=col, stroke_width=4, stroke_fill=(0, 0, 0))
    return frame


# ---------------------------------------------------------------- captions
def _ts(t, sep=","):
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d}{sep}{int((s % 1) * 1000):03d}"


def word_times(text, start, dur):
    """Each word's (start, end), shared out by its length."""
    words = text.split()
    speech = max(dur - 0.45, 0.5)  # voice.speak adds a 0.45 s pause
    total = sum(len(w) + 1 for w in words) or 1
    t, out = start, []
    for w in words:
        d = speech * (len(w) + 1) / total
        out.append((w, t, t + d))
        t += d
    return out


def write_srt(segments, path, per=9):
    n = 0
    with open(path, "w") as f:
        for text, st, dur in segments:
            wt = word_times(text, st, dur)
            for i in range(0, len(wt), per):
                grp = wt[i:i + per]
                n += 1
                f.write(f"{n}\n{_ts(grp[0][1])} --> {_ts(grp[-1][2])}\n{' '.join(w for w, _, _ in grp)}\n\n")


def write_ass(segments, path, size, margin_v):
    """Bold word-by-word captions: three words at a time, the spoken one in yellow and bigger."""
    w, h = size
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Montserrat ExtraBold,86,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,7,2,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    clean = lambda x: re.sub(r"[{}\\]", "", x.upper())
    with open(path, "w") as f:
        f.write(head)
        for text, st, dur in segments:
            wt = word_times(text, st, dur)
            for i in range(0, len(wt), 3):
                grp = wt[i:i + 3]
                for j, (_, a, b) in enumerate(grp):
                    end = grp[j + 1][1] if j + 1 < len(grp) else b
                    parts = [("{\\c&H19C4FC&\\fscx112\\fscy112}" + clean(x) + "{\\r}") if k == j else clean(x)
                             for k, (x, _, _) in enumerate(grp)]
                    f.write(f"Dialogue: 0,{_ts(a, '.')[1:-1]},{_ts(end, '.')[1:-1]},Default,,0,0,0,,{' '.join(parts)}\n")


# ---------------------------------------------------------------- render
def render(segments, out_mp4: Path, work: Path, size, cfg, captions="srt", cta=None):
    """segments: list of dicts with 'kind' (hook/story/intro/outro), 'text' (spoken) and drawing data.
    Returns [(start, segment)], total seconds."""
    work.mkdir(parents=True, exist_ok=True)
    audio, cues, starts, spoken = [], [], [], []
    t = 0.0
    for sg in segments:
        a = voice.speak(sg["text"], cfg)
        dur = len(a) / voice.RATE
        audio.append(a)
        sg["start"], sg["dur"] = t, dur
        starts.append((t, sg))
        if sg["kind"] == "story":
            cues += story_cues(sg["prep"], t, dur)
        else:
            cues.append((t, "whoosh", 0))
        if sg.get("caption", True):
            spoken.append((sg["text"], t, dur))
        t += dur
    total = t
    vo = np.concatenate(audio)
    fx = sound.effects(len(vo) / voice.RATE, cues)
    fx = np.pad(fx[: len(vo)], (0, max(0, len(vo) - len(fx))))
    wav = work / "voice.wav"
    voice.save(np.clip(vo + fx * 0.5, -1, 1), wav)
    music = work / "music.wav"
    voice.save(sound.music(total + 1, seed=7, bpm=116), music)

    vf = "format=yuv420p"
    if captions == "burn":
        ass = work / "captions.ass"
        write_ass(spoken, ass, size, margin_v=int(size[1] * 0.21))
        vf += f",ass=filename={ass}:fontsdir={FONTS}"
    write_srt(spoken, out_mp4.with_suffix(".srt"))
    loud = "loudnorm=I=-14:TP=-1.5:LRA=11"
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", str(FPS), "-i", "-",
           "-i", str(wav), "-i", str(music), "-filter_complex",
           f"[0:v]{vf}[v];[1:a]asplit[vo][key];[2:a]volume=0.20[m];"
           f"[m][key]sidechaincompress=threshold=0.03:ratio=6:release=500[duck];"
           f"[vo][duck]amix=inputs=2:duration=first:normalize=0,{loud}[a]",
           "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
           "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-shortest", "-movflags", "+faststart", str(out_mp4)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    k = 0
    for sg in segments:
        end = int(round((sg["start"] + sg["dur"]) * FPS))
        while k < end:
            gt = k / FPS
            lt = gt - sg["start"]
            img = sg["draw"](lt, sg["dur"], gt)
            if cta and gt >= total - cta["seconds"]:
                img = cta["draw"](img, gt - (total - cta["seconds"]), total - gt)
            proc.stdin.write(img.tobytes())
            k += 1
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    return starts, total


def short_segments(prep, size):
    sh = prep.story.short
    end_pill = 2.6

    def story_draw(lt, dur, gt):
        frame, _ = story_frame(prep, size, lt, dur, gt)
        overlay_short(frame, prep, lt, dur, prep.story.tag)
        if dur - lt < end_pill:  # last seconds: follow prompt above the captions
            d = ImageDraw.Draw(frame)
            k = back_out((end_pill - (dur - lt)) / 0.4)
            txt = "FOLLOW FOR MORE AI NEWS"
            f = font(40, "bold")
            tw = d.textlength(txt, font=f)
            x = (size[0] - tw) / 2 - 30
            y = 1300 + (1 - k) * 80
            d.rounded_rectangle([x, y, x + tw + 60, y + 76], radius=38, fill=RED)
            d.text((x + 30, y + 14), txt, font=f, fill=(255, 255, 255))
        return frame

    return [{"kind": "hook", "text": sh.hook, "caption": False,
             "draw": lambda lt, dur, gt: hook_frame(prep, size, sh.hook, lt, dur)},
            {"kind": "story", "text": sh.voiceover, "prep": prep, "draw": story_draw}]


def long_segments(preps, plan, size):
    segs = [{"kind": "intro", "text": plan.intro_voiceover,
             "draw": lambda lt, dur, gt: intro_frame(preps, size, lt, dur)}]
    for i, prep in enumerate(preps, 1):
        def draw(lt, dur, gt, prep=prep, i=i):
            frame, _ = story_frame(prep, size, lt, dur, gt)
            return overlay_long(frame, prep, lt, dur, i, len(preps))
        segs.append({"kind": "story", "text": prep.story.long_voiceover, "prep": prep, "draw": draw,
                     "chapter": prep.story.chapter})
    segs.append({"kind": "outro", "text": plan.outro_voiceover,
                 "draw": lambda lt, dur, gt: outro_frame(preps, size, lt, dur, "WHICH STORY MATTERS MOST?",
                                                         "TELL ME IN THE COMMENTS")})
    return segs


def thumbnail(preps, words, path):
    """Roundup thumbnail: the biggest story's image, big words, red AI NEWS badge, two more stories."""
    W, H = 1280, 720
    img = Image.new("RGB", (W, H), (10, 12, 20))
    hw = int(W * 0.62)
    hero = cover(preps[0].image, (hw, H))
    fade = Image.new("L", (hw, 1))
    for x in range(hw):
        fade.putpixel((x, 0), int(255 * clamp(x / (hw * 0.35))))
    img.paste(hero, (W - hw, 0), fade.resize((hw, H)))
    d = ImageDraw.Draw(img)
    chip(d, 40, 36, "AI NEWS", 1.0, size=48)
    f = font(120, "bold")
    lines = wrap(d, words.upper(), f, 700)
    while len(lines) > 3 and f.size > 60:
        f = font(f.size - 8, "bold")
        lines = wrap(d, words.upper(), f, 700)
    y = 360 - len(lines) * int(f.size * 1.05) // 2 + 30
    for i, line in enumerate(lines):
        d.text((44, y), line, font=f, fill=YELLOW if i == len(lines) - 1 else (255, 255, 255),
               stroke_width=6, stroke_fill=(0, 0, 0))
        y += int(f.size * 1.05)
    for j, p in enumerate(preps[1:3]):
        im = cover(p.image, (300, 169))
        x, y = W - 330, 330 + j * 190
        d.rectangle([x - 6, y - 6, x + 306, y + 175], fill=(255, 255, 255))
        img.paste(im, (x, y))
    d.rectangle([0, H - 14, W, H], fill=RED)
    img.save(path, quality=92)
