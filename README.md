# Hours Saved video pipeline

Every Wednesday this repository makes the week's videos on its own:

1. takes the next topic from `topics.csv`
2. uses the script a scheduled Claude task saved in `plans/` (see PLAN-WRITING.md), or writes one with the Claude API if `ANTHROPIC_API_KEY` is set
3. records the narration with a free AI voice (Kokoro)
4. renders a 1080p tutorial and three vertical Shorts with captions, in a screen-recording look: each scene plays
   in a real-looking app window (AI chat, spreadsheet or notes) with typing, a moving mouse and a camera that zooms
   in on the action. Each video ends with a real AdCut ad playing on a phone, then the AdCut call to action
5. makes the thumbnail
6. sends everything to Google Drive (`mode = "drive"`) or uploads private, scheduled drafts to YouTube (`mode = "youtube"`)
7. marks the topic as done

You review the videos once a week and approve them. Nothing goes public without you.

## Change things without code

- **Topics:** edit `topics.csv` on GitHub. Add rows with status `todo`. Change a row back to `todo` to remake it.
- **Voice, schedule, links:** edit `config.toml`.
- **AdCut promo:** the `[promo]` section of `config.toml` puts the AdCut pitch at the top of every
  description, adds a call to action on screen in the last seconds of each video, and writes a comment
  for the AdCut comment. Once `GOOGLE_YOUTUBE_REFRESH_TOKEN` is set, the "Post AdCut comment" action
  posts that comment each hour on public videos whose own title, tags or description mention AdCut. YouTube's API can't pin comments, so pinning
  stays one tap: open the video's comments, three dots, Pin. Set `enabled = false` to turn it all off.
- **AdCut in the videos:** long videos end with "how AdCut works" (photos in, AI writes the copy, pick a
  style, then the finished ad plays on a phone). Each week there's also a separate **AdCut Short**: the product
  photos, the real AdCut ad they became, then "Try AdCut". Its title and description name AdCut, so the AdCut
  comment goes on it. Each ad gets one Short (`assets/adcut/used.txt` lists the used ones), posted on
  `adcut_short_publish` in `[weekly]`. When the ads run out, the run says so and skips the AdCut Short.
- **Adding AdCut ads:** make the ad in AdCut, then add `assets/adcut/<name>.json` (headline, offer, cta, style,
  product, photos) with its photos in `assets/adcut/photos/`, and a line in `assets/adcut/add.txt`:
  `<name> | <download link> | From 3 product photos, in about 2 minutes`. Committing runs "Add AdCut showcase
  ads", which downloads the video. Download links expire after about 6 hours. Claude can do all of this for you.
- **Look:** `[video] look = "screen"` (screen recording) or `"cards"` (the older animated text cards).
- **Promo on videos already posted:** Actions tab, "Add promo to existing videos". Run it unticked first
  to see the list, then ticked to apply. Needs the `GOOGLE_YOUTUBE_REFRESH_TOKEN` secret (see the table).
- **Make a video now:** Actions tab, "Weekly videos", "Run workflow". Type a topic number or leave it empty for the next one.
- **Fix a script and re-render:** download `plan.json` from the run's files, edit the text, then run locally with
  `python -m hs.run make --topic 3 --plan plan.json`.

## Secrets (Settings, Secrets and variables, Actions)

| Name | Where it comes from |
|---|---|
| `ANTHROPIC_API_KEY` | optional: only if you don't use the scheduled Claude task for scripts |
| `GOOGLE_CLIENT_ID` | Google Cloud console, Credentials, OAuth client |
| `GOOGLE_CLIENT_SECRET` | same place |
| `GOOGLE_REFRESH_TOKEN` | Google OAuth Playground (see the setup guide) |
| `GOOGLE_YOUTUBE_REFRESH_TOKEN` | optional: a second OAuth Playground token with only `youtube.force-ssl`, for automatic comments and updating old videos |
| `ELEVENLABS_API_KEY` | optional, only if `engine = "elevenlabs"` |

## Run it on your own computer

```
pip install -r requirements.txt          # also needs ffmpeg
mkdir -p models && curl -L https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-en-v0_19.tar.bz2 | tar xj -C models
mv models/kokoro-en-v0_19 models/kokoro
python -m hs.run make --topic 1 --plan examples/plan-topic-1.json   # no API key needed
```

Files land in `out/`. `POST-THIS.txt` has the title, description, tags, schedule and the
review checklist for each video.

## Costs

GitHub Actions is free for this (about 30 of the 2,000 free minutes per run). Claude costs
about $0.20 per tutorial. The voice, Drive and YouTube APIs are free.
