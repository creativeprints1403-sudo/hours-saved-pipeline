"""Post the [promo] pinned_comment from config.toml on the channel's public AdCut videos.

    python -m hs.promo_comment            # posts on public AdCut videos that don't have it yet
    python -m hs.promo_comment --dry-run  # only lists what it would do
    python -m hs.promo_comment --cleanup  # also deletes the channel's AdCut comment from other videos

Only videos whose own title, tags or description mention AdCut count as AdCut videos. The
[promo] description the pipeline adds to every video is ignored for this check.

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

def is_adcut(snippet, promo_text):
    desc = snippet.get("description", "").replace(promo_text, "")
    text = " ".join([snippet.get("title", ""), " ".join(snippet.get("tags", [])), desc])
    return "adcut" in text.lower().replace(" ", "")


RECENT = 50  # newest uploads to look at each run (older ones were handled by earlier runs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--cleanup", action="store_true", help="delete our comment from non-AdCut videos")
    ap.add_argument("--all", action="store_true", help="look at every upload, not just the newest 50")
    args = ap.parse_args()
    promo = load_config().get("promo", {})
    text = promo.get("pinned_comment", "").strip()
    if not (promo.get("enabled") and text):
        print("[promo] is off or has no pinned_comment in config.toml: nothing to do.")
        return
    link = re.search(r"https?://\S+", text)
    marker = link.group(0) if link else text
    promo_desc = promo.get("description", "").strip()

    yt = google_apis.youtube_promo()
    me, ids = google_apis.channel_uploads(yt, None if args.all else RECENT)
    posted = removed = 0
    for start in range(0, len(ids), 50):
        videos = yt.videos().list(part="snippet,status", id=",".join(ids[start:start + 50])).execute()["items"]
        for v in videos:
            title = v["snippet"]["title"]
            if v["status"]["privacyStatus"] != "public":
                continue
            adcut = is_adcut(v["snippet"], promo_desc)
            if not adcut and not args.cleanup:
                continue
            try:
                found = yt.commentThreads().list(part="snippet", videoId=v["id"], searchTerms=marker,
                                                 maxResults=100).execute()["items"]
            except HttpError as e:
                if e.resp.status == 403:  # comments turned off on this video
                    print(f"Skipped (comments off): {title}")
                    continue
                raise
            ours = [t["snippet"]["topLevelComment"]["id"] for t in found
                    if t["snippet"]["topLevelComment"]["snippet"].get("authorChannelId", {}).get("value") == me]
            if not adcut:
                for cid in ours:
                    print(("Would remove from: " if args.dry_run else "Removing from: ") + title)
                    if not args.dry_run:
                        yt.comments().delete(id=cid).execute()
                    removed += 1
                continue
            if ours:
                continue
            print(("Would comment on: " if args.dry_run else "Commenting on: ") + title)
            if not args.dry_run:
                yt.commentThreads().insert(part="snippet", body={"snippet": {
                    "videoId": v["id"], "topLevelComment": {"snippet": {"textOriginal": text}}}}).execute()
                print(f"  Pin it: https://studio.youtube.com/video/{v['id']}/comments")
            posted += 1
    print(f"{'Would post' if args.dry_run else 'Posted'} {posted} comment(s).")
    if args.cleanup:
        print(f"{'Would remove' if args.dry_run else 'Removed'} {removed} comment(s) from non-AdCut videos.")


if __name__ == "__main__":
    main()
