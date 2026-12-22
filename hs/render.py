"""Assemble cards and narration into an MP4 with ffmpeg, plus caption files."""
import json
import re
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

from . import cards, motion, screen, sound, voice

LONG = (1920, 1080)
SHORT = (1080, 1920)
MUSIC = Path(__file__).resolve().parent.parent / "assets" / "music.mp3"


def _ts(t: float, sep=","):
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d}{sep}{int((s % 1) * 1000):03d}"


def _chunks(text: str, start: float, dur: float, max_words: int):
    """Split narration into caption chunks timed by their share of the characters."""
    words = text.split()
    groups, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= max_words or re.search(r"[.!?,:;]$", w) and len(cur) >= max_words // 2:
            groups.append(" ".join(cur))
            cur = []
    if cur:
        groups.append(" ".join(cur))
    total = sum(len(g) for g in groups) or 1
    speech = max(dur - 0.45, 0.5)  # voice.speak adds a 0.45 s pause
    t = start
    for g in groups:
        d = speech * len(g) / total
        yield t, t + d, g
        t += d


def build(scenes, out_mp4: Path, work: Path, channel: str, size=LONG, hook: str = "",
          burn_captions: bool = False, cfg: dict = None, showcase: Path = None, intro=None):
    """Render an animated video from scenes. Returns (chapter starts, total seconds).

    showcase: an AdCut ad (mp4) to play on a phone at the end, with the promo voice line.
    intro: (before, after, tool) for a 3-second before/after hook at the very start."""
    work.mkdir(parents=True, exist_ok=True)
    vertical = size[1] > size[0]
    cfg = cfg or {}
    promo = cfg.get("promo", {})
    look = cfg.get("video", {}).get("look", "screen")
    events = screen.events if look == "screen" else motion.events

    # 1. Voice first, so every scene's length is known before drawing.
    parts = []  # (kind, payload, start, dur)
    audio, captions, starts, cues = [], [], [], []
    t = 0.0
    if intro and intro[1] and look == "screen":
        dur = 3.0
        audio.append(np.zeros(int(dur * voice.RATE), dtype=np.float32))
        parts.append(("intro", intro, t, dur, ""))
        cues += [(0.15, "pop", 0), (0.8, "whoosh", 0), (1.25, "pop", 0)]
        t += dur
    if hook:
        a = voice.speak(hook, cfg)
        dur = len(a) / voice.RATE
        audio.append(a)
        parts.append(("hook", hook, t, dur, ""))
        captions += list(_chunks(hook, t, dur, 4 if burn_captions else 10))
        t += dur
    step = 0
    for sc in scenes:
        a = voice.speak(sc.voiceover, cfg)
        dur = len(a) / voice.RATE
        audio.append(a)
        starts.append((t, sc))
        if sc.card.kind == "steps":
            step += 1
        label = f"STEP {step}" if sc.card.kind == "steps" else ""
        parts.append(("scene", sc.card, t, dur, label))
        cues.append((t, "whoosh", 0))
        cues += [(t + ct, kind, ln) for ct, kind, ln in events(sc.card, dur)]
        captions += list(_chunks(sc.voiceover, t, dur, 4 if burn_captions else 10))
        t += dur
    show_line = promo.get("showcase_voiceover_short" if vertical else "showcase_voiceover", "")
    if promo.get("enabled") and showcase and showcase.exists() and show_line:
        a = voice.speak(show_line, cfg)
        dur = max(len(a) / voice.RATE, 5.0)
        a = np.pad(a, (0, int(dur * voice.RATE) - len(a)))
        audio.append(a)
        parts.append(("showcase", showcase, t, dur, _phases(show_line, len(a) / voice.RATE)))
        cues.append((t, "whoosh", 0))
        captions += list(_chunks(show_line, t, len(a) / voice.RATE, 4 if burn_captions else 10))
        t += dur
    total = t

    vo = np.concatenate(audio)
    fx = sound.effects(len(vo) / voice.RATE, cues)
    wav = work / "voice.wav"
    # The effects track can come out a sample shorter than the voice through float rounding.
    fx = np.pad(fx[: len(vo)], (0, max(0, len(vo) - len(fx))))
    voice.save(np.clip(vo + fx * 0.6, -1, 1), wav)
    music = work / "music.wav"
    if MUSIC.exists():
        music = MUSIC
    else:
        voice.save(sound.music(total + 1), music)

    srt = out_mp4.with_suffix(".srt")
    with open(srt, "w") as f:
        for i, (a, b, text) in enumerate(captions, 1):
            f.write(f"{i}\n{_ts(a)} --> {_ts(b)}\n{text}\n\n")

    # 2. Frames, streamed straight into ffmpeg.
    vf = "format=yuv420p"
    if burn_captions:
        ass = work / "captions.ass"
        _write_ass(captions, ass, size)
        vf += f",ass=filename={ass}:fontsdir={cards.FONTS}"
    loud = "loudnorm=I=-14:TP=-1.5:LRA=11"  # YouTube plays everything at about -14 LUFS
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", str(motion.FPS), "-i", "-",
           "-i", str(wav), "-stream_loop", "-1", "-i", str(music), "-filter_complex",
           f"[0:v]{vf}[v];[1:a]asplit[vo][key];[2:a]aresample=24000,volume=0.22[m];"
           f"[m][key]sidechaincompress=threshold=0.03:ratio=6:release=500[duck];"
           f"[vo][duck]amix=inputs=2:duration=first:normalize=0,{loud}[a]",
           "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-shortest", "-movflags", "+faststart", str(out_mp4)]
    cta_len = 0.0
    if promo.get("enabled") and promo.get("cta_title"):
        cta_len = min(float(promo.get("cta_seconds_short" if vertical else "cta_seconds", 10)), total * 0.4)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    director = screen.Director(size, channel)
    fade = int(0.25 * motion.FPS)  # short crossfade between scenes, like cutting between windows
    k = 0
    last = None
    for kind, payload, st, dur, label in parts:
        end = int(round((st + dur) * motion.FPS))
        first = k
        ad = _AdFrames(payload, screen.phone_geometry(size)[2:]) if kind == "showcase" else None
        demo = None
        if kind == "showcase" and not vertical:
            from .adcut_short import load_ad
            info = load_ad(payload)
            if info["photos_img"]:
                demo = screen.AdcutDemo(size, info, info["photos_img"], label)
        while k < end:
            gt = k / motion.FPS
            lt = gt - st
            if kind == "intro":
                img = screen.intro(*payload, size, lt)
            elif kind == "hook":
                img = (director.hook(payload, lt) if look == "screen"
                       else motion.hook(payload, size, channel, lt, gt))
            elif demo:
                img = demo.frame(lt, ad.next() if lt >= label[3] else None)
            elif kind == "showcase":
                img = screen.showcase(ad.next(), size, lt, promo.get("showcase_title", "Made with AdCut"),
                                      _caption(payload))
            elif look == "screen":
                img = director.scene(payload, label, lt, dur, None if vertical else gt / total)
            else:
                img = motion.scene(payload, size, channel, label, lt, dur, gt,
                                   None if vertical else gt / total)
            if last is not None and k - first < fade:
                img = Image.blend(last, img, (k - first + 1) / (fade + 1))
            if cta_len and gt >= total - cta_len:
                img = motion.cta(img, size, promo["cta_title"], promo.get("cta_subtitle", ""),
                                 gt - (total - cta_len), total - gt)
            proc.stdin.write(img.tobytes())
            k += 1
            if k == end:
                last = img
        if ad:
            ad.close()
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    return starts, total


def _phases(text, dur):
    """When the AdCut walkthrough reaches step 1, 2, 3 and the finished ad, from where the narration
    says "step one", "step two", "step three" and "later" (falls back to even quarters)."""
    low = text.lower()
    out = []
    for i, key in enumerate(["step one", "step two", "step three", "later"]):
        k = low.find(key)
        out.append(dur * k / len(low) if k >= 0 else dur * (0.15 + 0.2 * i))
    return tuple(out)


def _caption(mp4: Path) -> str:
    meta = mp4.with_suffix(".json")
    if meta.exists():
        return json.loads(meta.read_text()).get("caption", "")
    return ""


class _AdFrames:
    """Frames of an AdCut ad, decoded by ffmpeg at the phone's screen size, looping."""

    def __init__(self, mp4: Path, size):
        self.size = (int(size[0]) // 2 * 2, int(size[1]) // 2 * 2)
        self.orig = size
        w, h = self.size
        self.proc = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-stream_loop", "-1", "-i", str(mp4), "-an",
             "-vf", f"fps={motion.FPS},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
        self.last = Image.new("RGB", self.size, (0, 0, 0))

    def next(self):
        w, h = self.size
        buf = self.proc.stdout.read(w * h * 3)
        if len(buf) == w * h * 3:
            self.last = Image.frombytes("RGB", self.size, buf)
        return self.last.resize(tuple(map(int, self.orig))) if self.size != tuple(map(int, self.orig)) else self.last

    def close(self):
        self.proc.kill()
        self.proc.wait()


def _write_ass(captions, path: Path, size):
    w, h = size
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Montserrat ExtraBold,84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,7,2,2,60,60,{int(h * 0.12)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(path, "w") as f:
        f.write(head)
        for a, b, text in captions:
            # word by word: the chunk pops in, and the word being spoken turns yellow and grows
            words = text.upper().replace("\n", " ").replace("{", "(").replace("}", ")").split()
            total = sum(len(x) for x in words) or 1
            t0 = a
            for i, word in enumerate(words):
                t1 = t0 + (b - a) * len(word) / total
                pop = r"{\fscx85\fscy85\t(0,90,\fscx100\fscy100)}" if i == 0 else ""
                line = " ".join(r"{\c&H0011A3FC&\fscx112\fscy112}" + x + r"{\c&H00FFFFFF&\fscx100\fscy100}"
                                if j == i else x for j, x in enumerate(words))
                f.write(f"Dialogue: 0,{_ts(t0, '.')[1:-1]},{_ts(t1, '.')[1:-1]},Default,,0,0,0,,{pop}{line}\n")
                t0 = t1
