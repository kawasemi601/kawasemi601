#!/usr/bin/env python3
"""Fetch global AI-agent news, translate titles and summaries, and write site JSON."""

from __future__ import annotations

import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path


NEWS_URL = "https://forumforagents.com/api/news"
OUTPUT_PATH = Path(__file__).resolve().parents[1] / "ai-agent-news.json"
DEEPL_URL_OVERRIDE = os.environ.get("DEEPL_API_URL")


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def clean_text(value: str) -> str:
    parser = TextExtractor()
    parser.feed(value)
    return re.sub(r"\s+", " ", html.unescape(" ".join(parser.parts))).strip()


def shorten_summary(value: str, limit: int = 220) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) <= limit:
        return value
    excerpt = value[:limit]
    sentence_end = max(excerpt.rfind(mark) for mark in ("。", "！", "？", ". ", "! ", "? "))
    if sentence_end >= limit // 2:
        excerpt = excerpt[:sentence_end + 1]
    return excerpt.rstrip(" 、，,。") + "…"


def translate(texts: list[str]) -> list[str]:
    key = os.environ.get("DEEPL_AUTH_KEY")
    if not key:
        raise RuntimeError("Set DEEPL_AUTH_KEY in the environment before running this script.")
    url = DEEPL_URL_OVERRIDE or (
        "https://api-free.deepl.com/v2/translate"
        if key.endswith(":fx")
        else "https://api.deepl.com/v2/translate"
    )
    fields: list[tuple[str, str]] = [("target_lang", "JA")]
    fields.extend(("text", text) for text in texts)
    request = urllib.request.Request(
        url,
        data=urllib.parse.urlencode(fields).encode("utf-8"),
        headers={"Authorization": f"DeepL-Auth-Key {key}", "Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read().decode("utf-8")).get("message", "")
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            detail = ""
        detail = str(detail).replace(key, "[REDACTED]")
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"DeepL API request failed (HTTP {error.code}){suffix}") from None
    return [entry["text"] for entry in result["translations"]]


def main() -> None:
    request = urllib.request.Request(NEWS_URL, headers={"User-Agent": "AI-Agent-ERP-Lab-News/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)

    candidates: list[dict[str, str]] = []
    for article in data.get("news", []):
        title = clean_text(str(article.get("title", "")))
        summary = clean_text(str(article.get("summary", "") or article.get("blurb", "")))
        url = str(article.get("url", "")).strip()
        source = clean_text(str(article.get("source", "AI Agent News")))
        if not title or not summary or not url.startswith("https://"):
            continue
        published = str(article.get("published", ""))
        if published:
            try:
                published = datetime.fromisoformat(published.replace("Z", "+00:00")).date().isoformat()
            except ValueError:
                published = ""
        candidates.append({"title": title, "summary": summary, "published": published, "url": url, "source": source})
        if len(candidates) == 6:
            break

    if not candidates:
        raise RuntimeError("No usable articles were found in the AI agent news feed.")

    translations = translate([text for article in candidates for text in (article["title"], article["summary"])])
    items = []
    for index, article in enumerate(candidates):
        title_ja, summary_ja = translations[index * 2:index * 2 + 2]
        items.append({
            "title": article["title"],
            "titleJa": title_ja,
            "summaryJa": shorten_summary(summary_ja),
            "published": article["published"],
            "url": article["url"],
            "sourceTitle": article["source"],
        })

    payload = {
        "sourceFeed": NEWS_URL,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "items": items,
    }
    OUTPUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {OUTPUT_PATH} with {len(items)} articles.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"AI agent news update failed: {error}", file=sys.stderr)
        raise
