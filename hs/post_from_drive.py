"""Post the finished videos waiting in the Drive folder to YouTube, on a schedule.

    python -m hs.post_from_drive --dry-run   # list what would be posted and when
    python -m hs.post_from_drive --max 5     # upload up to 5 (YouTube's free quota is ~6 uploads a day)

Reads each Drive subfolder's POST-THIS.txt for titles, descriptions and tags, skips anything whose
title is already on the channel, and uploads long videos first (oldest topic first), then Shorts.
Every upload is scheduled: long videos one a day at [weekly] long time (14:00 UTC), Shorts two a day.
Times already used are kept in logs/posted.json so later runs continue the schedule.
"""
import argparse
import datetime as dt
import json
import re
import time
from pathlib import Path

from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

from . import google_apis
from .run import ROOT, load_config

LOG = ROOT / "logs" / "posted.json"
LONG_HOUR = (14, 0)                 # 7:30 pm IST, morning in the US
SHORT_HOURS = [(6, 30), (11, 30)]   # 12 pm and 5 pm IST
SEP = "\n" + "=" * 60 + "\n"


def parse_sheet(text):
    """POST-THIS.txt -> {file name: {title, description, tags, thumbnail}}."""
    out = {}
    for block in text.split(SEP)[1:]:
        m = re.match(r"FILE: (\S+)", block)
        if not m:
            continue
        title = re.search(r"\nTITLE:\n(.*)\n", block).group(1).strip()
        desc = re.search(r"\nDESCRIPTION:\n(.*?)\n\nTAGS:\n", block, re.S).group(1).strip()
        tags = re.search(r"\nTAGS:\n(.*)\n", block).group(1)
        thumb = re.search(r"\nTHUMBNAIL: (\S+)", block)
        post_at = re.search(r"\nPOST AT: \w+ (\d+ \w+), (\d+:\d+ [AP]M) IST", block)
        out[m.group(1)] = {"title": title, "description": desc,
                           "tags": [t.strip() for t in tags.split(",") if t.strip()],
                           "thumbnail": thumb.group(1) if thumb else None,
                           "post_at": _ist(*post_at.groups()) if post_at else None}
    return out


def _ist(day_month, clock, now=None):
    """'31 Dec', '07:30 PM' (IST, no year) -> UTC datetime in the year that puts it nearest to now."""
    now = now or dt.datetime.now(dt.timezone.utc)
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    best = None
    for year in (now.year - 1, now.year, now.year + 1):
        t = dt.datetime.strptime(f"{day_month} {year} {clock}", "%d %b %Y %I:%M %p").replace(tzinfo=ist)
        if best is None or abs(t - now) < abs(best - now):
            best = t
    return best.astimezone(dt.timezone.utc)


def drive_items(drive, root_name, news=False):
    root = drive.files().list(q=f"name = '{root_name}' and mimeType = 'application/vnd.google-apps.folder' "
                                "and trashed = false", fields="files(id)").execute()["files"]
    if not root:
        return []
    subs = drive.files().list(q=f"'{root[0]['id']}' in parents and trashed = false and "
                                "mimeType = 'application/vnd.google-apps.folder'",
                              fields="files(id,name)", pageSize=200).execute()["files"]
    items = []
    for sub in subs:
        files = {f["name"]: f["id"] for f in drive.files().list(
            q=f"'{sub['id']}' in parents and trashed = false", fields="files(id,name)").execute()["files"]}
        if "POST-THIS.txt" not in files:
            continue
        sheet = parse_sheet(drive.files().get_media(fileId=files["POST-THIS.txt"]).execute().decode())
        topic = int(re.match(r"(\d+)", sub["name"]).group(1)) if re.match(r"\d+", sub["name"]) else 999
        for name, meta in sheet.items():
            if name in files:
                items.append({**meta, "folder": sub["name"], "topic": topic, "file": name,
                              "file_id": files[name], "short": "short" in name, "news": news,
                              "thumb_id": files.get(meta["thumbnail"]) if meta["thumbnail"] else None})
    return items


def download(drive, file_id, path):
    with open(path, "wb") as f:
        dl = MediaIoBaseDownload(f, drive.files().get_media(fileId=file_id), chunksize=50 * 1024 * 1024)
        done = False
        while not done:
            _, done = dl.next_chunk()


def slots(log, short, now):
    """Next free publish times after everything already scheduled of this kind."""
    used = [dt.datetime.fromisoformat(e["publish_at"]) for e in log if e["short"] == short and not e.get("news")]
    t = max(used + [now + dt.timedelta(hours=1)])
    hours = SHORT_HOURS if short else [LONG_HOUR]
    day = t.date()
    while True:
        for h, m in hours:
            cand = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=dt.timezone.utc)
            if cand > t:
                t = cand
                yield cand
        day += dt.timedelta(days=1)


def _news_folder():
    import tomllib
    f = ROOT / "news.toml"
    if not f.exists():
        return None
    n = tomllib.loads(f.read_text())
    return n.get("drive_folder", "Hours Saved - AI news") if n.get("enabled", True) else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    log = json.loads(LOG.read_text()) if LOG.exists() else []
    now = dt.datetime.now(dt.timezone.utc)

    drive = build("drive", "v3", credentials=google_apis._creds(), cache_discovery=False)
    news_folder = _news_folder()
    # News first (it goes stale), then long tutorials (oldest topic first), then their Shorts.
    items = drive_items(drive, news_folder, news=True) if news_folder else []
    items = sorted(items, key=lambda i: (i["post_at"] or now, i["file"]))
    items = [i for i in items if not i["post_at"] or i["post_at"] > now - dt.timedelta(hours=24)]
    items += sorted(drive_items(drive, cfg["youtube"]["drive_folder"]),
                    key=lambda i: (i["short"], i["topic"], i["file"]))
    yt = google_apis.youtube_promo()   # switches to the YouTube token from here on
    _, ids = google_apis.channel_uploads(yt)
    on_channel = set()
    for s in range(0, len(ids), 50):
        for v in yt.videos().list(part="snippet", id=",".join(ids[s:s + 50])).execute()["items"]:
            on_channel.add(v["snippet"]["title"].strip().lower())
    ours = {e["title"].strip().lower() for e in log}
    by_hand = on_channel - ours
    on_channel |= ours

    def posted(title, among=on_channel):  # titles are sometimes shortened or added to by hand
        t = re.sub(r"[^a-z0-9 ]", "", title.lower()).strip()
        return any(t.startswith(c) or c.startswith(t) for c in
                   (re.sub(r"[^a-z0-9 ]", "", x).strip() for x in among) if len(c) >= 20)

    # A folder whose long video was posted by hand had its Shorts posted too (often under other titles).
    done_folders = {i["folder"] for i in items if not i["short"] and posted(i["title"], by_hand)}
    todo = [i for i in items if i["folder"] not in done_folders and not posted(i["title"])]
    print(f"Drive has {len(items)} videos; {len(todo)} not on the channel yet.")

    gens = {False: slots(log, False, now), True: slots(log, True, now)}
    work = Path("/tmp/post-from-drive")
    work.mkdir(exist_ok=True)
    news_after = now + dt.timedelta(minutes=20)
    for it in todo[: args.max]:
        if it["news"]:  # at its own planned time, or soon if that has passed; 3 h apart
            when = max(it["post_at"] or news_after, news_after)
            news_after = when + dt.timedelta(hours=3)
        else:
            when = next(gens[it["short"]])
        print(f"{'Short' if it['short'] else 'Long '} {it['folder']}/{it['file']}: {it['title']} "
              f"-> {when:%a %d %b %H:%M} UTC")
        if args.dry_run:
            continue
        path = work / f"{it['folder']}-{it['file']}"
        download(drive, it["file_id"], path)
        body = {"snippet": {"title": it["title"][:100], "description": it["description"][:5000],
                            "tags": it["tags"][:30], "categoryId": "25" if it["news"] else cfg["youtube"]["category_id"],
                            "defaultLanguage": "en"},
                "status": {"privacyStatus": "private", "publishAt": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "selfDeclaredMadeForKids": False, "containsSyntheticMedia": False}}
        req = yt.videos().insert(part="snippet,status", body=body,
                                 media_body=MediaFileUpload(str(path), chunksize=-1, resumable=True))
        resp = None
        while resp is None:
            _, resp = req.next_chunk()
        vid = resp["id"]
        st = resp.get("status", {})
        print(f"  uploaded https://youtu.be/{vid}  status: {st.get('privacyStatus')}, "
              f"publishAt: {st.get('publishAt')}, upload: {st.get('uploadStatus')}")
        if it["thumb_id"]:
            tp = work / f"{it['folder']}-thumb.jpg"
            download(drive, it["thumb_id"], tp)
            try:
                yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(tp))).execute()
            except Exception as e:  # custom thumbnails need a verified channel
                print(f"  thumbnail skipped: {e}")
        log.append({"title": it["title"], "video_id": vid, "short": it["short"], "news": it["news"], "folder": it["folder"],
                    "file": it["file"], "publish_at": when.isoformat(), "uploaded": now.isoformat()})
        LOG.write_text(json.dumps(log, indent=1, ensure_ascii=False) + "\n")
        path.unlink()
        if not st.get("publishAt"):
            raise SystemExit("YouTube dropped the schedule: this Google project's uploads are locked as "
                             "private until its API audit is approved. Stopping so nothing else is uploaded.")
        time.sleep(5)


if __name__ == "__main__":
    main()
