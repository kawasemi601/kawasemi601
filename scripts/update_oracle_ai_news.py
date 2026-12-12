#!/usr/bin/env python3
"""Fetch Oracle AI RSS, translate titles and descriptions, and write site JSON."""

from __future__ import annotations

import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path


FEED_URL = "https://blogs.oracle.com/ai-and-datascience/feed"
OUTPUT_PATH = Path(__file__).resolve().parents[1] / "oracle-ai-news.json"
DEEPL_URL_OVERRIDE = os.environ.get("DEEPL_API_URL")


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def clean_html(value: str) -> str:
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


def article_date(item: ET.Element) -> str:
    raw = item.findtext("pubDate", default="").strip()
    if raw:
        try:
            return parsedate_to_datetime(raw).date().isoformat()
        except (TypeError, ValueError, OverflowError):
            pass
    return datetime.now(timezone.utc).date().isoformat()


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
        # DeepL's response explains authentication and quota failures. Log only
        # its message, and redact the credential defensively before emitting it.
        try:
            detail = json.loads(error.read().decode("utf-8")).get("message", "")
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            detail = ""
        detail = str(detail).replace(key, "[REDACTED]")
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"DeepL API request failed (HTTP {error.code}){suffix}") from None
    return [entry["text"] for entry in result["translations"]]


def main() -> None:
    request = urllib.request.Request(FEED_URL, headers={"User-Agent": "AI-Agent-ERP-Lab-News/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        root = ET.fromstring(response.read())

    channel = root.find("channel")
    if channel is None:
        raise RuntimeError("The Oracle RSS feed did not contain a channel.")

    candidates: list[dict[str, str]] = []
    for item in channel.findall("item"):
        title = clean_html(item.findtext("title", default=""))
        url = item.findtext("link", default="").strip()
        description = clean_html(item.findtext("description", default=""))
        if not description:
            content = item.find("{http://purl.org/rss/1.0/modules/content/}encoded")
            description = clean_html(content.text or "") if content is not None else ""
        if not description:
            description = "Read the original article for details."
        if not title or not url or not url.startswith("https://blogs.oracle.com/"):
            continue
        candidates.append({
            "title": title,
            "description": description[:900],
            "published": article_date(item),
            "url": url,
        })
        if len(candidates) == 6:
            break

    if not candidates:
        raise RuntimeError("No usable article entries were found in the Oracle RSS feed.")

    translations = translate([text for item in candidates for text in (item["title"], item["description"])])
    translated_items = []
    for index, item in enumerate(candidates):
        title_ja, summary_ja = translations[index * 2:index * 2 + 2]
        translated_items.append({
            "title": item["title"],
            "titleJa": title_ja,
            "summaryJa": shorten_summary(summary_ja),
            "published": item["published"],
            "url": item["url"],
            "sourceTitle": "Oracle AI & Data Science Blog",
        })

    payload = {
        "sourceFeed": FEED_URL,
        "updatedAt": datetime.now(timezone.utc).date().isoformat(),
        "items": translated_items,
    }
    OUTPUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {OUTPUT_PATH} with {len(translated_items)} articles.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # Show a concise failure in scheduled logs.
        print(f"Oracle AI news update failed: {error}", file=sys.stderr)
        raise
