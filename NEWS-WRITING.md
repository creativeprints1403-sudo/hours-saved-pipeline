# Writing the AI news script (for the scheduled Claude task)

Every Monday and Thursday a scheduled Claude task writes the AI news script, so the series
needs no paid API. The "AI news - make videos" action renders it as soon as it is pushed.

1. Today's file is `plans/news/<YYYY-MM-DD>.json` (UTC date). If it exists, stop.
2. Read `news/trends.json` (written at 03:07 UTC by the "find trending stories" action). It lists
   AI stories ranked by engagement, freshness and how many sources share them, plus `hot_names`.
   If it is missing or older than a day, search the web for the biggest AI news of the last 72
   hours instead.
3. Pick 3 to 5 stories (`shorts_per_run` in `news.toml` is how many become Shorts). Pick for
   views: stories a normal person cares about or can try today (a new free tool, a big name
   launching something, a feature in apps they already use, money, jobs, privacy, safety,
   something surprising). Big names in the title (ChatGPT, Gemini, Apple, Google, Nvidia) get
   searched. Skip funding rounds, research papers and enterprise deals unless they are huge.
   Skip anything older than 4 days, and anything already covered in an earlier `plans/news/`
   file unless there is genuinely new news.
4. Open each story's original source (the company's announcement or a reputable publisher)
   with web fetch and check every fact you will say: names, numbers, dates, who can get it,
   price. Never state a rumour or leak as fact; if the story is a leak or report, say so
   ("according to The Verge"). Put each claim and its source link in `fact_check`. Use the
   source you checked as `source_url`, not an aggregator or a social post when a better one
   exists.
5. Write the JSON to match `NewsPlan` in `hs/news.py` (field descriptions there are the brief);
   `examples/news-plan-example.json` shows the shape and tone. Set `roundup` to true on Mondays
   only (the weekly roundup video), false on Thursdays. Rules:
   - Hooks: under 10 words, the surprising payoff first. No "In today's video", no clickbait
     that the video doesn't deliver.
   - Short narration: 70-110 words after the hook, plain words, short sentences, one concrete
     example, end with a question that invites comments.
   - Titles: the news itself with the searched name first, under 60 characters.
   - Leave `image_url` empty unless the article's own image is wrong; the renderer uses it.
6. Check it loads: `pip install -q pydantic && python3 -m hs.news plans/news/<date>.json`
7. Commit only that file with the message `AI news script <date>` and push it to `main`.

Accuracy beats speed: a wrong fact in a news Short gets corrected in the comments and hurts
the channel. If you can't verify a story, drop it.
