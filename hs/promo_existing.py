"""Put the [promo] description from config.toml at the top of videos already on the channel.

    python -m hs.promo_existing            # dry run: lists what would change
    python -m hs.promo_existing --apply    # updates the descriptions

Needs a Google refresh token with the youtube.force-ssl scope. The weekly run's token in
"drive" mode only has drive.file, so make a second one in the OAuth Playground (YouTube Data
API v3, youtube.force-ssl) and save it as the GOOGLE_YOUTUBE_REFRESH_TOKEN secret.
Videos that already contain the promo link are skipped, so running it twice is safe.
"""
import argparse
import os
import re

from googleapiclient.discovery import build

from . import google_apis
from .run import load_config


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="really update the descriptions")
    args = ap.parse_args()
    promo = load_config().get("promo", {})
    text = promo.get("description", "").strip()
    if not (promo.get("enabled") and text):
        raise SystemExit("[promo] is turned off or has no description in config.toml.")
    link = re.search(r"https?://\S+", text)
    marker = link.group(0) if link else text.splitlines()[0]

    if os.environ.get("GOOGLE_YOUTUBE_REFRESH_TOKEN"):
        os.environ["GOOGLE_REFRESH_TOKEN"] = os.environ["GOOGLE_YOUTUBE_REFRESH_TOKEN"]
    yt = build("youtube", "v3", credentials=google_apis._creds(), cache_discovery=False)
    ch = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]

    ids, page = [], None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50,
                                    pageToken=page).execute()
        ids += [i["contentDetails"]["videoId"] for i in r["items"]]
        page = r.get("nextPageToken")
        if not page:
            break

    changed = skipped = 0
    for start in range(0, len(ids), 50):
        for v in yt.videos().list(part="snippet", id=",".join(ids[start:start + 50])).execute()["items"]:
            sn = v["snippet"]
            if marker in sn.get("description", ""):
                skipped += 1
                continue
            new = f"{text}\n\n{sn.get('description', '')}".strip()[:5000]
            print(("Updating: " if args.apply else "Would update: ") + sn["title"])
            if args.apply:
                body = {"id": v["id"], "snippet": {k: sn[k] for k in
                        ("title", "categoryId", "tags", "defaultLanguage") if k in sn}}
                body["snippet"]["description"] = new
                yt.videos().update(part="snippet", body=body).execute()
            changed += 1
    verb = "Updated" if args.apply else "Would update"
    print(f"{verb} {changed} video(s); {skipped} already had the link.")
    if not args.apply and changed:
        print("Dry run only. Run again with --apply (or tick 'apply' in GitHub Actions) to save.")


if __name__ == "__main__":
    main()
