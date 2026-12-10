"""The script format for the trending AI news series ("AI news" Shorts plus a weekly roundup).

The scheduled Claude task writes one of these to plans/news/<YYYY-MM-DD>.json (see NEWS-WRITING.md).
It costs nothing: no API key is used. Each story becomes its own vertical Short. When `roundup`
is true the stories are also joined into one long "AI news this week" video.
"""
import json
from typing import List

from pydantic import BaseModel, Field


class NewsShort(BaseModel):
    title: str = Field(description="Shorts title under 60 characters: the news itself, specific, no hashtags. "
                       "Lead with the name people search (e.g. 'Gemini 3 Can Now Watch Your Screen')")
    hook: str = Field(description="First words spoken and shown, under 10 words. A surprising fact or "
                      "the payoff, never 'In today's video'. E.g. 'Google just made Siri look old.'")
    voiceover: str = Field(description="Rest of the narration, 70-110 words (about 30-40 seconds): what "
                           "happened, why it matters to a normal person, one concrete example, and a "
                           "question that invites comments at the end")
    description: str = Field(description="1-2 sentences for the YouTube description, with the key names")
    tags: List[str] = Field(description="5-8 search tags about this story")


class Story(BaseModel):
    headline: str = Field(description="On-screen headline, max 70 characters, factual (as the source puts it)")
    tag: str = Field(description="Label on the red news chip, max 16 characters: NEW MODEL, JUST LAUNCHED, "
                     "LEAKED, LAWSUIT, FREE NOW, UPDATE, RECORD, WARNING ...")
    source_name: str = Field(description="Publisher shown on screen, e.g. 'The Verge' or 'OpenAI blog'")
    source_url: str = Field(description="Link to the original article or announcement you checked")
    published: str = Field(description="Date of the news as it should appear on screen, e.g. 'Dec 7, 2026'")
    image_url: str = Field(default="", description="Optional direct link to the article's main image. "
                           "Leave empty: the renderer takes the article's own preview image")
    highlight: str = Field(description="The one sentence that sums it up, max 160 characters, shown "
                           "highlighted on the article page")
    key_points: List[str] = Field(description="2-4 short lines (max 48 characters each) that pop up on screen")
    chapter: str = Field(description="Short chapter name for the roundup video, e.g. 'Gemini 3 Flash'")
    long_voiceover: str = Field(description="Narration for this story in the roundup video, 110-170 words")
    short: NewsShort


class NewsPlan(BaseModel):
    date: str = Field(description="YYYY-MM-DD, the day the plan was written (same as the file name)")
    roundup: bool = Field(description="true to also make the long weekly roundup video from these stories")
    title: str = Field(description="Roundup title under 60 characters, leading with the biggest story")
    title_options: List[str]
    thumbnail_words: str = Field(description="2-4 punchy words for the roundup thumbnail, e.g. 'GPT-6 IS HERE'")
    description_intro: str = Field(description="2 sentences on what the roundup covers")
    tags: List[str] = Field(description="8-15 search tags for the roundup")
    intro_voiceover: str = Field(description="Roundup opening, 25-45 words: tease the biggest story first")
    outro_voiceover: str = Field(description="Roundup closing, 20-35 words: ask which story matters most "
                                 "to them in the comments, and to subscribe for AI news twice a week")
    stories: List[Story] = Field(description="3-5 stories, the most viral first")
    fact_check: List[str] = Field(description="Claims Helvia should double-check before posting, with "
                                  "the source link for each")


def load(path) -> NewsPlan:
    return NewsPlan.model_validate(json.loads(open(path).read()))


if __name__ == "__main__":
    import sys
    p = load(sys.argv[1])
    print(f"OK: {len(p.stories)} stories, roundup={p.roundup}")
    for s in p.stories:
        words = len((s.short.hook + " " + s.short.voiceover).split())
        print(f"  - {s.short.title}  ({words} words, about {words / 2.6:.0f} s)")
