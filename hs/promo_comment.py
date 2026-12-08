"""Post the [promo] pinned_comment from config.toml on the channel's public videos.

    python -m hs.promo_comment            # posts on public videos that don't have it yet
    python -m hs.promo_comment --dry-run  # only lists them

Runs every hour from GitHub Actions, so a scheduled video gets its comment within about an
hour of going public (YouTube doesn't allow comments on private or scheduled videos). It can't
pin the comment: YouTube's API has no way to do that, so pin it in YouTube Studio or the app.
Needs the GOOGLE_YOUTUBE_REFRESH_TOKEN secret (youtube.force-ssl scope).
"""
import argparse
import re

from googleapiclient.errors import HttpError

from . import google_apis
from .run import load_config

RECENT = 50  # newest uploads to look at each run (older ones were handled by earlier runs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--all", action="store_true", help="look at every upload, not just the newest 50")
    args = ap.parse_args()
    promo = load_config().get("promo", {})
    text = promo.get("pinned_comment", "").strip()
    if not (promo.get("enabled") and text):
        print("[promo] is off or has no pinned_comment in config.toml: nothing to do.")
        return
    link = re.search(r"https?://\S+", text)
    marker = link.group(0) if link else text

    yt = google_apis.youtube_promo()
    me, ids = google_apis.channel_uploads(yt, None if args.all else RECENT)
    posted = 0
    for start in range(0, len(ids), 50):
        videos = yt.videos().list(part="snippet,status", id=",".join(ids[start:start + 50])).execute()["items"]
        for v in videos:
            title = v["snippet"]["title"]
            if v["status"]["privacyStatus"] != "public":
                continue
            try:
                found = yt.commentThreads().list(part="snippet", videoId=v["id"], searchTerms=marker,
                                                 maxResults=100).execute()["items"]
            except HttpError as e:
                if e.resp.status == 403:  # comments turned off on this video
                    print(f"Skipped (comments off): {title}")
                    continue
                raise
            if any(t["snippet"]["topLevelComment"]["snippet"].get("authorChannelId", {}).get("value") == me
                   for t in found):
                continue
            print(("Would comment on: " if args.dry_run else "Commenting on: ") + title)
            if not args.dry_run:
                yt.commentThreads().insert(part="snippet", body={"snippet": {
                    "videoId": v["id"], "topLevelComment": {"snippet": {"textOriginal": text}}}}).execute()
                print(f"  Pin it: https://studio.youtube.com/video/{v['id']}/comments")
            posted += 1
    print(f"{'Would post' if args.dry_run else 'Posted'} {posted} comment(s).")


if __name__ == "__main__":
    main()
