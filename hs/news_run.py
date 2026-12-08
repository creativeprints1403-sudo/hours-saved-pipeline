"""Trending AI news series: turn a news plan into Shorts (and a weekly roundup) and deliver them.

    python -m hs.news_run pending                 # every plan in plans/news/ not made yet -> Drive/YouTube
    python -m hs.news_run make --plan plans/news/2026-12-08.json   # files only, for testing
    python -m hs.news_run make --plan ... --only 1                 # just the first story's Short

Plans are written for free by the scheduled Claude task (NEWS-WRITING.md), from news/trends.json.
"""
import argparse
import datetime as dt
import json
import os
import shutil
import tomllib
from pathlib import Path

from . import newsroom
from .news import load
from .run import ROOT, load_config, slug

DONE = ROOT / "news" / "done.txt"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def settings(cfg):
    n = {"shorts_per_run": 3, "drive_folder": "Hours Saved - AI news", "short_times": ["14:00", "19:00", "23:30"],
         "long_time": "16:00", "adcut_description": True, "adcut_end_card": True}
    path = ROOT / "news.toml"
    if path.exists():
        with open(path, "rb") as f:
            n.update(tomllib.load(f))
    return n


def slots(times, after):
    """Endless publish times (UTC 'HH:MM' each day) strictly after `after`."""
    day = after.replace(hour=0, minute=0, second=0, microsecond=0)
    while True:
        for hm in sorted(times):
            h, m = map(int, hm.split(":"))
            t = day.replace(hour=h, minute=m)
            if t > after:
                yield t
        day += dt.timedelta(days=1)


def description(plan, n, cfg, story=None, chapters=""):
    parts = []
    promo = cfg.get("promo", {})
    if n["adcut_description"] and promo.get("enabled") and promo.get("description"):
        parts.append(promo["description"].strip())
    if story:
        parts.append(story.short.description)
        parts.append(f"Source: {story.source_name} {story.source_url}")
        if plan.roundup:
            parts.append(f"All of this week's AI news in one video on my channel: \"{plan.title}\"")
    else:
        parts.append(plan.description_intro)
        if chapters:
            parts.append("Chapters\n" + chapters)
        parts.append("Sources\n" + "\n".join(f"- {s.source_name}: {s.source_url}" for s in plan.stories))
    parts.append("New AI news every Monday and Thursday. Narrated with an AI voice; every story is checked "
                 "against its source.")
    parts.append("#AInews #Shorts #AI" if story else "#AInews #AI #ArtificialIntelligence")
    return "\n\n".join(parts)


def chapter_list(starts, total):
    fmt = lambda s: f"{int(s // 60)}:{int(s % 60):02d}"
    rows = [(0.0, "This week in AI")]
    for t, sg in starts:
        if sg.get("chapter") and t - rows[-1][0] >= 10 and total - t >= 10:
            rows.append((t, sg["chapter"]))
    return "\n".join(f"{fmt(t)} {name}" for t, name in rows) if len(rows) >= 3 else ""


def cta(cfg, n, size):
    promo = cfg.get("promo", {})
    if not (n["adcut_end_card"] and promo.get("enabled") and promo.get("cta_title")):
        return None
    try:
        from . import motion
        seconds = float(promo.get("cta_seconds", 10))
        return {"seconds": seconds, "draw": lambda img, lt, left: motion.cta(
            img, size, promo["cta_title"], promo.get("cta_subtitle", ""), lt, left)}
    except Exception as e:  # never let the end card stop the news
        print(f"No AdCut end card: {e}")
        return None


def make(plan_path, cfg, only=None):
    n = settings(cfg)
    plan = load(plan_path)
    out = ROOT / "out" / f"news-{plan.date}-{slug(plan.stories[0].short.title)[:30]}"
    work = out / "work"
    out.mkdir(parents=True, exist_ok=True)
    (out / "plan.json").write_text(plan.model_dump_json(indent=2))
    stories = plan.stories[: max(n["shorts_per_run"], 1)]
    items = []

    for i, story in enumerate(stories, 1):
        if only and i != only:
            continue
        print(f"Rendering news Short {i}: {story.short.title}")
        prep = newsroom.Prepared(story, work, i, vertical=True)
        if not prep.real_image:
            print("  (no article image found: using a plain background)")
        newsroom.render(newsroom.short_segments(prep, newsroom.SHORT), out / f"news-short-{i}.mp4",
                        work / f"s{i}", newsroom.SHORT, cfg, captions="burn")
        tags = story.short.tags + [t for t in ("ai news", "shorts") if t not in story.short.tags]
        items.append({"file": f"news-short-{i}.mp4", "title": story.short.title, "thumbnail": None,
                      "captions": None, "description": description(plan, n, cfg, story), "tags": tags,
                      "short": i, "story": story})

    if plan.roundup and not only:
        print("Rendering the weekly roundup")
        preps = [newsroom.Prepared(s, work, i, vertical=False) for i, s in enumerate(plan.stories, 1)]
        starts, total = newsroom.render(newsroom.long_segments(preps, plan, newsroom.LONG), out / "news-roundup.mp4",
                                        work / "long", newsroom.LONG, cfg, captions="srt",
                                        cta=cta(cfg, n, newsroom.LONG))
        newsroom.thumbnail(preps, plan.thumbnail_words, out / "news-roundup-thumbnail.jpg")
        items.insert(0, {"file": "news-roundup.mp4", "title": plan.title, "thumbnail": "news-roundup-thumbnail.jpg",
                         "captions": "news-roundup.srt", "short": 0, "story": None,
                         "description": description(plan, n, cfg, chapters=chapter_list(starts, total)),
                         "tags": plan.tags})
    shutil.rmtree(work, ignore_errors=True)
    return out, plan, items


def schedule(items, cfg, now):
    n = settings(cfg)
    first = now + dt.timedelta(hours=1, minutes=30)  # time to look at it before it goes out
    shorts = slots(n["short_times"], first)
    for it in items:
        it["publish_at"] = next(slots([n["long_time"]], first)) if not it["short"] else next(shorts)


def post_sheet(out, plan, items):
    lines = [f"AI NEWS ({plan.date}): REVIEW BEFORE POSTING",
             "News goes stale fast: post these as soon as you can, at the times below if possible.",
             "Check these claims against the source links while you watch:"]
    lines += [f"  [ ] {c}" for c in plan.fact_check] or ["  (none flagged)"]
    for it in items:
        when = it["publish_at"].astimezone(IST).strftime("%A %d %b, %I:%M %p IST")
        lines += ["", "=" * 60, f"FILE: {it['file']}", f"POST AT: {when}", "", "TITLE:", it["title"], "",
                  "DESCRIPTION:", it["description"], "", "TAGS:", ", ".join(it["tags"])]
        if it["story"]:
            lines += ["", f"SOURCE TO CHECK: {it['story'].source_url}"]
        if it["thumbnail"]:
            lines += ["", f"THUMBNAIL: {it['thumbnail']}"]
        lines += ["", "AUDIENCE: No, it's not made for kids.  VISIBILITY: Schedule (or Public)."]
    lines += ["", "No AdCut comment on these: they are not AdCut videos."]
    (out / "POST-THIS.txt").write_text("\n".join(lines) + "\n")


def deliver(out, items, cfg):
    from . import google_apis
    n, yc = settings(cfg), cfg["youtube"]
    if yc["mode"] == "youtube":
        for it in items:
            vid = google_apis.to_youtube(
                out / it["file"], it["title"], it["description"], it["tags"], "25",  # News & Politics
                it["publish_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                thumbnail=out / it["thumbnail"] if it["thumbnail"] else None,
                captions=out / it["captions"] if it["captions"] else None)
            print(f"Uploaded {it['file']} -> https://studio.youtube.com/video/{vid}/edit")
        return
    files = [out / "POST-THIS.txt"] + [out / it["file"] for it in items]
    files += [out / it["thumbnail"] for it in items if it["thumbnail"]]
    link, ids = google_apis.to_drive(n["drive_folder"], out.name, files)
    print(f"Saved to Drive: {link}")
    if os.environ.get("MAKE_WEBHOOK_URL"):
        import urllib.request
        for it in items:
            mb = (out / it["file"]).stat().st_size / 1e6
            if mb > yc.get("make_max_mb", 5):
                print(f"Post {it['file']} yourself: {mb:.0f} MB is over the Make limit")
                continue
            body = {"file_id": ids[it["file"]], "file_name": it["file"], "title": it["title"],
                    "description": it["description"], "tags": ",".join(it["tags"]),
                    "publish_at": it["publish_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "thumbnail_id": ids.get(it["thumbnail"], "") if it["thumbnail"] else "",
                    "category_id": "25", "pinned_comment": ""}  # never the AdCut comment on news
            req = urllib.request.Request(os.environ["MAKE_WEBHOOK_URL"], json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
            urllib.request.urlopen(req).read()
            print(f"Sent {it['file']} to Make for posting")


def pending():
    done = set(DONE.read_text().split()) if DONE.exists() else set()
    return [p for p in sorted((ROOT / "plans" / "news").glob("*.json")) if p.stem not in done]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["pending", "make"])
    ap.add_argument("--plan")
    ap.add_argument("--only", type=int, help="with make: only this story's Short")
    ap.add_argument("--upload", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    if not settings(cfg).get("enabled", True):
        raise SystemExit("[news] enabled = false in config.toml: nothing to do.")
    now = dt.datetime.now(dt.timezone.utc)
    plans = [Path(args.plan)] if args.command == "make" else pending()
    if not plans:
        print("No new news plan in plans/news/. The scheduled Claude task adds one on Mondays and Thursdays.")
        return
    for p in plans:
        if args.command == "pending" and _age_days(p, now) > 3:
            print(f"Skipping {p.name}: more than 3 days old, the news is stale.")
            mark_done(p.stem)
            continue
        out, plan, items = make(p, cfg, args.only)
        schedule(items, cfg, now)
        post_sheet(out, plan, items)
        if args.command == "pending" or args.upload:
            deliver(out, items, cfg)
            if args.command == "pending":
                mark_done(p.stem)
        print(f"Finished: {out}")


def _age_days(p, now):
    try:
        return (now.date() - dt.date.fromisoformat(p.stem[:10])).days
    except ValueError:
        return 0


def mark_done(stem):
    DONE.parent.mkdir(exist_ok=True)
    with open(DONE, "a") as f:
        f.write(stem + "\n")


if __name__ == "__main__":
    main()
