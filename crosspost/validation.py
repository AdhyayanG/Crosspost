"""Server-side checks for the per-platform fields (the UI shows the same limits live)."""
from __future__ import annotations

import re

HASHTAG = re.compile(r"(?<![\w&])#\w+", re.UNICODE)
MENTION = re.compile(r"(?<![\w.])@[\w.]+", re.UNICODE)

LIMITS = {
    "youtube": {"title": 100, "description": 5000, "tags_chars": 500},
    "instagram": {"caption": 2200, "hashtags": 30, "mentions": 20},
    "facebook": {"description": 63000},
}


def count_hashtags(text: str) -> int:
    return len(HASHTAG.findall(text or ""))


def count_mentions(text: str) -> int:
    return len(MENTION.findall(text or ""))


def validate(platform: str, d: dict) -> list[str]:
    errors: list[str] = []
    if platform == "youtube":
        title = (d.get("title") or "").strip()
        if not title:
            errors.append("YouTube needs a title.")
        elif len(title) > 100:
            errors.append(f"YouTube title is {len(title)} characters. The limit is 100.")
        if "<" in title or ">" in title:
            errors.append("YouTube titles cannot contain < or >.")
        if len(d.get("description") or "") > 5000:
            errors.append("YouTube description is over 5000 characters.")
        tags = d.get("tags") or []
        if isinstance(tags, str):
            tags = [t for t in (x.strip() for x in tags.split(",")) if t]
        if sum(len(t) for t in tags) + max(0, len(tags) - 1) > LIMITS["youtube"]["tags_chars"]:
            errors.append("YouTube tags are over 500 characters in total.")
        if d.get("privacy", "public") not in ("public", "unlisted", "private"):
            errors.append("YouTube privacy must be public, unlisted or private.")
        if not str(d.get("category", "20")).isdigit():
            errors.append("YouTube category must be a numeric id.")
    elif platform == "instagram":
        caption = d.get("caption") or ""
        if len(caption) > 2200:
            errors.append(f"Instagram caption is {len(caption)} characters. The limit is 2200.")
        if count_hashtags(caption) > 30:
            errors.append(f"Instagram allows at most 30 hashtags. You have {count_hashtags(caption)}.")
        if count_mentions(caption) > 20:
            errors.append(f"Instagram allows at most 20 @mentions. You have {count_mentions(caption)}.")
        offset = d.get("cover_offset")
        if offset not in (None, ""):
            try:
                if float(offset) < 0:
                    raise ValueError
            except (TypeError, ValueError):
                errors.append("Instagram cover offset must be a number of seconds, 0 or more.")
    elif platform == "facebook":
        if len(d.get("description") or "") > LIMITS["facebook"]["description"]:
            errors.append("Facebook description is too long.")
    return errors
