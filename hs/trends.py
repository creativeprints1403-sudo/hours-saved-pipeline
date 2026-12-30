"""Find the AI stories people are talking about right now, from free sources with no API keys.

    python -m hs.trends                # writes news/trends.json
    python -m hs.trends --print        # also prints the top stories

Sources: Hacker News (points and comments), Reddit's AI communities (upvotes), Google News
(AI headlines from the last 2 days) and Google Trends' daily US searches (only the AI ones).
Any source that fails is skipped, so one blocked site never stops the run.

A story scores higher when it has more engagement, is newer, and when the names in it (OpenAI,
Gemini, a new model...) show up across several sources at once. The scheduled Claude task that
writes the news script reads news/trends.json, checks each story at its source and picks the
ones most likely to get views (see NEWS-WRITING.md).
"""
import argparse
import datetime as dt
import html
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "news" / "trends.json"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

AI_WORDS = re.compile(
    r"\b(ai|a\.i\.|artificial intelligence|llm|chatgpt|gpt[-\w.]*|openai|anthropic|claude|gemini|"
    r"deepmind|copilot|grok|xai|llama|meta ai|mistral|deepseek|qwen|perplexity|midjourney|sora|veo|"
    r"runway|elevenlabs|nvidia|agi|chatbot|agent(ic)?|machine learning|neural|diffusion|"
    r"hugging ?face|cursor|notebooklm|siri|apple intelligence|alexa\+?)\b", re.I)
SUBREDDITS = ["artificial", "OpenAI", "singularity", "ChatGPT", "LocalLLaMA", "ClaudeAI", "GeminiAI"]
STOP = set("""a an the and or but of to in on for with by at from as is are was were be been it its this
that these those new now just how why what who when will can could would should may might than then
your you we our they their his her he she i my me not no yes all more most over into out up about after
before says said say report reports first big top best vs via using use used make makes made gets get
here there one two three year years day days week today ai""".split())


def _get(url, timeout=20, retries=2):
    """Fetch a URL. On HTTP 429 (Google rate-limits GitHub's shared IPs) wait and try again."""
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == retries:
                raise
            time.sleep(10 * (attempt + 1))


def _hours_ago(ts):
    return max(0.0, (time.time() - ts) / 3600)


def hacker_news(days=3):
    since = int(time.time() - days * 86400)
    found = {}
    for q in ["AI", "OpenAI", "LLM", "GPT", "Claude", "Gemini", "model"]:
        url = ("https://hn.algolia.com/api/v1/search?tags=story&hitsPerPage=50&query=" + urllib.parse.quote(q)
               + f"&numericFilters=created_at_i>{since},points>40")
        for h in json.loads(_get(url))["hits"]:
            title = h.get("title") or ""
            if not AI_WORDS.search(title) or h["objectID"] in found:
                continue
            found[h["objectID"]] = {
                "title": title, "url": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
                "source": "Hacker News", "engagement": h.get("points", 0) + 2 * h.get("num_comments", 0),
                "hours_ago": round(_hours_ago(h["created_at_i"]), 1),
                "discussion": f"https://news.ycombinator.com/item?id={h['objectID']}"}
    return list(found.values())


def reddit(days=3):
    out = []
    for sub in SUBREDDITS:
        try:
            data = json.loads(_get(f"https://www.reddit.com/r/{sub}/top.json?t=week&limit=30"))
        except Exception as e:  # Reddit often blocks cloud servers; that's fine
            print(f"  reddit r/{sub}: skipped ({e})")
            continue
        for c in data["data"]["children"]:
            p = c["data"]
            age = _hours_ago(p["created_utc"])
            if age > days * 24 or p.get("stickied") or p.get("over_18"):
                continue
            link = p.get("url_overridden_by_dest") or ""
            out.append({"title": html.unescape(p["title"]), "url": link if link.startswith("http") else
                        "https://www.reddit.com" + p["permalink"], "source": f"r/{sub}",
                        "engagement": p.get("score", 0) + p.get("num_comments", 0),
                        "hours_ago": round(age, 1), "discussion": "https://www.reddit.com" + p["permalink"]})
    return out


def _rss_items(xml_bytes):
    root = ET.fromstring(xml_bytes)
    return root.iter("item")


def google_news():
    out, seen = [], set()
    for q in ["artificial intelligence", "OpenAI OR ChatGPT", "Google Gemini", "Anthropic Claude",
              "AI model launch", "Nvidia AI", "Meta AI", "AI agent"]:
        url = ("https://news.google.com/rss/search?hl=en-US&gl=US&ceid=US:en&q="
               + urllib.parse.quote(q + " when:2d"))
        time.sleep(2)  # spread the queries out so Google doesn't rate-limit the runner
        try:
            items = list(_rss_items(_get(url)))
        except Exception as e:  # one blocked query shouldn't lose the others
            print(f"  Google News '{q}': skipped ({e})")
            continue
        for rank, it in enumerate(items):
            title = it.findtext("title") or ""
            src = it.findtext("source") or "Google News"
            title = re.sub(r"\s+-\s+[^-]+$", "", title).strip()  # drop " - Publisher"
            key = title.lower()[:60]
            if key in seen or not AI_WORDS.search(title):
                continue
            seen.add(key)
            try:
                when = dt.datetime.strptime(it.findtext("pubDate"), "%a, %d %b %Y %H:%M:%S %Z")
                age = _hours_ago(when.replace(tzinfo=dt.timezone.utc).timestamp())
            except Exception:
                age = 24.0
            # Google News has no vote counts: rank in the results stands in for engagement
            out.append({"title": title, "url": it.findtext("link"), "source": f"Google News ({src})",
                        "engagement": max(0, 60 - rank * 3), "hours_ago": round(age, 1)})
    return out


def google_trends():
    """Today's fastest-rising searches in the US and India; keeps only the AI ones, with their
    approximate volume. India is the channel owner's home market."""
    ns = {"ht": "https://trends.google.com/trending/rss"}
    out = []
    for geo in ["US", "IN"]:
        try:
            items = list(_rss_items(_get(f"https://trends.google.com/trending/rss?geo={geo}")))
        except Exception as e:
            print(f"  Google Trends {geo}: skipped ({e})")
            continue
        out += _trend_items(items, ns, geo)
    return out


def _trend_items(items, ns, geo):
    out = []
    for it in items:
        term = it.findtext("title") or ""
        news = [n.findtext("ht:news_item_title", namespaces=ns) or "" for n in it.findall("ht:news_item", ns)]
        if not AI_WORDS.search(" ".join([term] + news)):
            continue
        traffic = int(re.sub(r"\D", "", it.findtext("ht:approx_traffic", namespaces=ns) or "0") or 0)
        first = it.find("ht:news_item", ns)
        out.append({"title": f"{term}: {news[0]}" if news else term,
                    "url": first.findtext("ht:news_item_url", namespaces=ns) if first is not None else "",
                    "source": f"Google Trends ({geo} searches)", "engagement": min(400, traffic // 250),
                    "hours_ago": 6.0, "search_term": term, "search_volume": traffic})
    return out


def _names(title):
    """Capitalised names and model numbers in a headline, e.g. OpenAI, Gemini 3, GPT-5.5."""
    toks = re.findall(r"[A-Z][\w\-.]*[\w](?:\s\d[\w.]*)?|[a-z]+[A-Z][\w\-.]*|\b\d+(?:\.\d+)?[A-Za-z]+\b", title)
    return {t.strip(".").lower() for t in toks if t.lower() not in STOP and len(t) > 1}


def score(items):
    """Engagement (log), freshness, and how many sources share the story's names."""
    names = Counter()
    sources_for = {}
    for it in items:
        for n in _names(it["title"]):
            sources_for.setdefault(n, set()).add(it["source"].split(" (")[0])
    for n, srcs in sources_for.items():
        names[n] = len(srcs)
    for it in items:
        buzz = max([names[n] for n in _names(it["title"])] or [1])
        fresh = math.exp(-it["hours_ago"] / 48)
        it["buzz_sources"] = buzz
        it["score"] = round((math.log1p(it["engagement"]) + 1) * (0.5 + fresh) * (1 + 0.6 * (buzz - 1)), 2)
    hot = [(n, c) for n, c in names.most_common(40) if c >= 2]
    return sorted(items, key=lambda x: -x["score"]), hot


def dedupe(items):
    """Keep the best-scoring item per story (headlines sharing most of their words)."""
    kept = []
    for it in items:
        words = set(re.findall(r"[a-z0-9]+", it["title"].lower())) - STOP
        dup = None
        for k in kept:
            other = k["_w"]
            if words and other and len(words & other) / min(len(words), len(other)) >= 0.6:
                dup = k
                break
        if dup:
            dup.setdefault("also_on", []).append(it["source"])
            continue
        it["_w"] = words
        kept.append(it)
    for k in kept:
        k.pop("_w")
    return kept


def collect():
    items = []
    for name, fn in [("Hacker News", hacker_news), ("Reddit", reddit), ("Google News", google_news),
                     ("Google Trends", google_trends)]:
        try:
            got = fn()
            print(f"{name}: {len(got)} AI stories")
            items += got
        except Exception as e:
            print(f"{name}: skipped ({e})")
    ranked, hot = score(items)
    return dedupe(ranked), hot


def pick(stories, top, per_source=8):
    """The top stories overall, plus the best few from each source. Hacker News points are much
    bigger numbers than the others, so without this its developer stories crowd out what the
    general public is searching for (Google Trends, Google News)."""
    chosen = stories[:top]
    for src in {s["source"].split(" (")[0] for s in stories}:
        mine = [s for s in stories if s["source"].split(" (")[0] == src][:per_source]
        chosen += [s for s in mine if s not in chosen]
    return sorted(chosen, key=lambda x: -x["score"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--print", action="store_true")
    ap.add_argument("--top", type=int, default=40)
    args = ap.parse_args()
    stories, hot = collect()
    if not stories:
        raise SystemExit("No source answered. The script writer will search the web itself this time.")
    OUT.parent.mkdir(exist_ok=True)
    data = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "hot_names": hot[:25], "stories": pick(stories, args.top)}
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print(f"Saved {len(data['stories'])} stories to {OUT.relative_to(ROOT)}")
    if args.print:
        for s in data["stories"][:15]:
            print(f"{s['score']:6.2f}  {s['title'][:90]}  [{s['source']}]")


if __name__ == "__main__":
    main()
