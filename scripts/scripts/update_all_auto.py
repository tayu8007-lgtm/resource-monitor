import json
import os
import re
import time
import urllib.parse
from datetime import datetime, timezone
import feedparser
import requests

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()

INFRA_PATH = "data/infrastructure.json"
WEAPONS_PATH = "data/weapons.json"
DEPLOY_PATH = "data/deployments.json"


def load_json(path: str, default: dict) -> dict:
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def fetch_rss_headlines(query: str, limit: int = 5) -> list[dict]:
    url = (
        f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}"
        "&hl=en-US&gl=US&ceid=US:en"
    )
    try:
        feed = feedparser.parse(url)
        out = []
        for e in feed.entries[:limit]:
            raw = getattr(e, "title", "").strip()
            parts = raw.rsplit(" - ", 1)
            out.append({
                "title": parts[0],
                "source": parts[1] if len(parts) == 2 else "Google News",
                "url": getattr(e, "link", ""),
                "published": getattr(e, "published", ""),
            })
        return out
    except Exception as e:
        print(f"[warn] RSS failed ({query}): {e}")
        return []


def gemini_extract_json(prompt: str):
    if not GEMINI_API_KEY:
        return None
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    )
    try:
        r = requests.post(
            url,
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout=35,
        )
        r.raise_for_status()
        raw = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        return json.loads(raw)
    except Exception as e:
        print(f"[warn] Gemini extract failed: {e}")
        return None


def fetch_wiki_summary(title: str) -> dict | None:
    q = urllib.parse.quote(title.replace(" ", "_"))
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{q}"
    try:
        r = requests.get(
            url,
            headers={"User-Agent": "ResourceMonitorBot/1.0"},
            timeout=15,
        )
        if r.status_code != 200:
            return None
        d = r.json()
        return {
            "extract": d.get("extract", ""),
            "url": d.get("content_urls", {}).get("desktop", {}).get("page", ""),
        }
    except Exception:
        return None


def update_lng_infrastructure(infra: dict) -> dict:
    items = infra.get("items", [])
    for item in items:
        if item.get("type") != "lng":
