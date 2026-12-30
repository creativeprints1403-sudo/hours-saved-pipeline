"""Print the channel's public numbers: subscribers, views, uploads and per-video views.

    python -m hs.channel_stats

Uses the GOOGLE_YOUTUBE_REFRESH_TOKEN secret (read-only calls). Watch hours and Shorts views
over 90 days are only in YouTube Studio (Earn tab), because the token has no Analytics scope.
"""
from . import google_apis


def main():
    yt = google_apis.youtube_promo()
    ch = yt.channels().list(part="snippet,statistics", mine=True).execute()["items"][0]
    s = ch["statistics"]
    print(f"Channel: {ch['snippet']['title']}  created {ch['snippet']['publishedAt'][:10]}")
    print(f"Subscribers: {s.get('subscriberCount')} (hidden={s.get('hiddenSubscriberCount')})")
    print(f"Total views: {s.get('viewCount')}  Videos: {s.get('videoCount')}")
    _, ids = google_apis.channel_uploads(yt, None)
    rows = []
    for start in range(0, len(ids), 50):
        for v in yt.videos().list(part="snippet,status,statistics,contentDetails",
                                  id=",".join(ids[start:start + 50])).execute()["items"]:
            st = v.get("statistics", {})
            rows.append((v["snippet"]["publishedAt"][:10], v["status"]["privacyStatus"] + (f" until {v['status']['publishAt'][:16]}" if v["status"].get("publishAt") else ""),
                         v["contentDetails"]["duration"], int(st.get("viewCount", 0)),
                         st.get("likeCount", "-"), st.get("commentCount", "-"), v["snippet"]["title"]))
    print(f"\nUploads found: {len(rows)}")
    print("published | privacy | length | views | likes | comments | title")
    for r in sorted(rows, reverse=True):
        print(" | ".join(str(x) for x in r))


if __name__ == "__main__":
    main()
