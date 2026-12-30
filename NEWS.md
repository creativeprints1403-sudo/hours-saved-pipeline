# Trending AI news series

Twice a week, at no cost, the channel gets news-style Shorts about the most talked-about AI
stories, plus a weekly roundup video on Mondays.

| When (UTC) | What happens |
|---|---|
| Mon and Thu 03:07 | "AI news - find trending stories" action ranks AI stories from Hacker News, Reddit, Google News and Google Trends into `news/trends.json` |
| Mon and Thu ~04:15 | A scheduled Claude task picks the stories, checks each at its source and writes `plans/news/<date>.json` (`NEWS-WRITING.md`) |
| right after | "AI news - make videos" renders the Shorts (and the Monday roundup) and puts them in the Drive folder `Hours Saved - AI news` with `POST-THIS.txt` |

What the videos look like: each story opens with a bold spoken hook over the article's own
image, then a browser shows the article page; it scrolls to the key sentence while a
highlighter sweeps over it, and the key points pop in. Shorts have word-by-word captions.
The roundup has a TV-style news bar, chapters and a sources list.

Post them quickly: news is worth most in its first day. `POST-THIS.txt` lists the claims to
check, with links, and suggested times.

Change things in `news.toml`: how many Shorts per run, publish times, the Drive folder, and
whether AdCut's description lines and end card appear. The AdCut comment is never posted on
news videos.

Make one by hand: Actions tab, "AI news - make videos", Run workflow, and type a plan path.
Test on your computer: `python -m hs.news_run make --plan examples/news-plan-example.json`.
