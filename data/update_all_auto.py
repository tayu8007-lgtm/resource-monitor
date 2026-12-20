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
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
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
        f"https://generativelanguage.googleapis.com/v1beta/models/"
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
        r = requests.get(url, headers={"User-Agent": "ResourceMonitorBot/1.0"}, timeout=15)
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
            continue
        query = f'"{item.get("name", "")}" LNG outage OR FID OR expansion OR train when:7d'
        news = fetch_rss_headlines(query, limit=3)
        if not news:
            continue
        item["latest_signal"] = news[0]["title"]
        item["latest_signal_url"] = news[0]["url"]
        item["latest_signal_at"] = news[0]["published"]

        extracted = gemini_extract_json(
            "次のニュース見出しから、LNG基地の稼働・拡張・被害状況の短い更新文（1文、日本語）と"
            "mtpa等の数値が明記されていれば status_patch をJSONで返してください。"
            "推測は禁止。\n"
            + json.dumps({"name": item.get("name"), "news": news}, ensure_ascii=False)
        )
        if isinstance(extracted, dict) and extracted.get("status_patch"):
            patch = str(extracted["status_patch"]).strip()
            if patch and patch not in item.get("status", ""):
                item["auto_status_note"] = patch
        time.sleep(0.4)

    infra["updated_at"] = datetime.now(timezone.utc).isoformat()
    infra["auto_sync_mode"] = "RSS+Gemini (existing capacity preserved unless verified)"
    return infra


def update_weapons_specs(weapons: dict) -> dict:
    items = weapons.get("items", [])
    for w in items:
        name = w.get("name", "")
        if not name:
            continue
        wiki = fetch_wiki_summary(name)
        news = fetch_rss_headlines(f'"{name}" procurement OR deliveries OR contract when:14d', limit=2)
        if wiki and wiki.get("extract"):
            w["wiki_summary_url"] = wiki.get("url") or (w.get("primary_source") or {}).get("url", "")
            extracted = gemini_extract_json(
                "次のテキストから、兵器・装備の公開スペック更新候補をJSONで抽出してください。"
                "機密/不明な項目は '不明（機密）' とし、既存specsにない数値だけ specs_patch に入れてください。\n"
                + json.dumps({"name": name, "wiki": wiki["extract"][:1500], "news": news}, ensure_ascii=False)
            )
            if isinstance(extracted, dict) and isinstance(extracted.get("specs_patch"), dict):
                specs = w.setdefault("specs", {})
                for k, v in extracted["specs_patch"].items():
                    if k and v and k not in specs:
                        specs[k] = str(v)
        if news:
            w["latest_procurement_note"] = news[0]["title"]
        time.sleep(0.4)

    weapons["updated_at"] = datetime.now(timezone.utc).isoformat()
    return weapons


def update_deployments(deploy: dict) -> dict:
    deployments = deploy.get("deployments", [])
    for d in deployments:
        actor = d.get("actor", "")
        if not actor:
            continue
        short_actor = re.sub(r"\(.*?\)", "", actor).strip()
        news = fetch_rss_headlines(f'"{short_actor}" deployment OR mission OR security when:7d', limit=2)
        if news:
            d["latest_update"] = news[0]["title"]
            d["latest_update_url"] = news[0]["url"]
            d["latest_update_at"] = news[0]["published"]
        # リアルタイム戦術位置は常に「不明」固定ガード
        d["exact_realtime_position"] = "不明（作戦保全のため非公開・自動更新対象外）"
        time.sleep(0.35)

    deploy["updated_at"] = datetime.now(timezone.utc).isoformat()
    return deploy


def main():
    infra = update_lng_infrastructure(load_json(INFRA_PATH, {"items": [], "ports": [], "grid_lines": []}))
    weapons = update_weapons_specs(load_json(WEAPONS_PATH, {"items": []}))
    deploy = update_deployments(load_json(DEPLOY_PATH, {"deployments": []}))

    save_json(INFRA_PATH, infra)
    save_json(WEAPONS_PATH, weapons)
    save_json(DEPLOY_PATH, deploy)
    print("Auto-updated LNG infrastructure, weapons, and deployments.")


if __name__ == "__main__":
    main()
