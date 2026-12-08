"""The weekly AdCut Short: the product photos, the real AdCut ad they became, then "Try AdCut".

Ads live in assets/adcut/<name>.mp4 with <name>.json beside them:
    {"caption": "...", "headline": "...", "offer": "...", "cta": "...", "style": "motion",
     "product": "Christmas bookmarks and cards", "photos": ["photos/<name>-1.jpg", ...]}
Each ad gets its own Short once: assets/adcut/used.txt lists the ones already made.
"""
import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

from . import motion, screen, sound, voice

ROOT = Path(__file__).resolve().parent.parent


def ad_dir(cfg):
    return ROOT / cfg.get("promo", {}).get("showcase_dir", "assets/adcut")


def load_ad(mp4: Path) -> dict:
    meta = mp4.with_suffix(".json")
    ad = json.loads(meta.read_text()) if meta.exists() else {}
    ad["name"] = mp4.stem
    ad["photos_img"] = [Image.open(mp4.parent / p).convert("RGB") for p in ad.get("photos", [])
                        if (mp4.parent / p).exists()]
    return ad


def next_unused(cfg):
    """The first ad that hasn't had its own Short yet, or None."""
    d = ad_dir(cfg)
    used = set((d / "used.txt").read_text().split()) if (d / "used.txt").exists() else set()
    for mp4 in sorted(d.glob("*.mp4")):
        if mp4.stem not in used and mp4.with_suffix(".json").exists():
            return mp4
    return None


def _duration(mp4: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                          str(mp4)], capture_output=True, text=True).stdout
    return float(out.strip() or 10)


def metadata(ad: dict, cfg: dict):
    """Title, description and tags. They name AdCut, so the AdCut comment goes on this video."""
    n = len(ad.get("photos", [])) or 3
    what = ad.get("product") or "product"
    photos = "photo" if n == 1 else "photos"
    title = f"{n} product {photos} → a Reel ad in minutes with AdCut"
    promo = cfg.get("promo", {})
    desc = "\n\n".join(x for x in [
        promo.get("description", "").strip() if promo.get("enabled") else "",
        f"Made with AdCut: {n} {photos} of {what} turned into a ready-to-post ad for Reels, Shorts and "
        "WhatsApp Status. AdCut's AI writes the headline, the offer and the captions, and AI Motion brings "
        "the photos to life.",
        "Try AdCut: https://adcut.onrender.com",
        "#Shorts #AdCut #AIvideo #smallbusiness"] if x)
    tags = ["adcut", "ai video ad", "product video", "reels ad", "ai ad maker", "small business marketing",
            "shorts"]
    return title, desc, tags


def build(mp4: Path, out_mp4: Path, work: Path, cfg: dict, channel: str):
    """Render the Short. Returns its length in seconds."""
    from .render import SHORT, _chunks, _write_ass  # render imports screen; avoid a cycle at import time
    work.mkdir(parents=True, exist_ok=True)
    ad = load_ad(mp4)
    n = len(ad["photos_img"]) or 3
    photos = "photo" if n == 1 else "photos"
    size = SHORT
    lines = [
        (f"I gave AdCut {n} product {photos}." if ad["photos_img"] else "I gave AdCut a few product photos."),
        "And two minutes later, it made this ad.",
        "Try AdCut for your own products. The link is in the description.",
    ]
    vo = [voice.speak(x, cfg) for x in lines]
    hook_d = 2.0
    photos_d = max(3.2, len(vo[0]) / voice.RATE - hook_d + 0.6) if ad["photos_img"] else 0.0
    ad_d = _duration(mp4)
    end_d = max(3.5, len(vo[2]) / voice.RATE + 0.3)
    total = hook_d + photos_d + ad_d + end_d
    t_ad, t_end = hook_d + photos_d, hook_d + photos_d + ad_d

    track = np.zeros(int((total + 1) * voice.RATE), dtype=np.float32)
    caps = []
    for a, at, text in [(vo[0], 0.15, lines[0]), (vo[1], t_ad + 0.3, lines[1]), (vo[2], t_end + 0.2, lines[2])]:
        p = int(at * voice.RATE)
        track[p:p + len(a)] += a[: len(track) - p]
        caps += list(_chunks(text, at, len(a) / voice.RATE, 4))
    fx = sound.effects(total, [(0.0, "whoosh", 0), (hook_d, "whoosh", 0), (t_ad, "whoosh", 0), (t_end, "whoosh", 0)]
                       + [(hook_d + 0.25 + i * 0.35, "pop", 0) for i in range(len(ad["photos_img"]))])
    track[: len(fx)] += fx * 0.6
    wav = work / "voice.wav"
    voice.save(np.clip(track[: int(total * voice.RATE)], -1, 1), wav)
    music = work / "music.wav"
    voice.save(sound.music(total + 1, seed=7), music)
    ass = work / "captions.ass"
    _write_ass(caps, ass, size)

    # music under the photos and the end card, the ad's own soundtrack while it plays, voice on top
    fc = (f"[0:v]format=yuv420p,ass=filename={ass}:fontsdir={screen.FONTS}[v];"
          f"[1:a]asplit[vo][key];"
          f"[2:a]aresample=48000,volume='if(between(t,{t_ad:.2f},{t_end:.2f}),0,0.2)':eval=frame[m];"
          f"[3:a]aresample=48000,adelay={int(t_ad * 1000)}|{int(t_ad * 1000)},volume=0.55[ada];"
          f"[m][ada]amix=inputs=2:duration=first:normalize=0[bed];"
          f"[bed][key]sidechaincompress=threshold=0.03:ratio=6:release=500[duck];"
          f"[vo]aresample=48000[vo48];[vo48][duck]amix=inputs=2:duration=first:normalize=0,"
          f"loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    has_audio = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                                "-of", "csv=p=0", str(mp4)], capture_output=True, text=True).stdout.strip()
    ad_audio = ["-i", str(mp4)] if has_audio else ["-f", "lavfi", "-t", "1", "-i", "anullsrc=r=48000:cl=stereo"]
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", str(motion.FPS), "-i", "-",
           "-i", str(wav), "-i", str(music), *ad_audio, "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
           "-shortest", "-movflags", "+faststart", str(out_mp4)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    director = screen.Director(size, channel)
    hook = f"{n} {photos} → this ad" if ad["photos_img"] else "Product photos → this ad"
    from .render import _AdFrames
    frames = _AdFrames(mp4, size)
    label = f"Just {n} product {photos}" if n > 1 else "Just 1 product photo"
    for k in range(int(round(total * motion.FPS))):
        t = k / motion.FPS
        if t < hook_d:
            img = director.hook(hook, t)
        elif t < t_ad:
            img = screen.photo_stack(ad["photos_img"], size, t - hook_d, label)
        elif t < t_end:
            img = screen.ad_fullscreen(frames.next(), size, t - t_ad)
        else:
            img = screen.try_card(size, t - t_end, "Make your own ad with AdCut", "adcut.onrender.com")
        proc.stdin.write(img.tobytes())
    frames.close()
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    return total
