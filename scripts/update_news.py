import json
import os
import time
import urllib.parse
from datetime import datetime, timezone
import feedparser
import requests

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
OUTPUT_PATH = "data/news.json"

# 既存 index.html のノードIDと紐付けた検索クエリ（資源＋戦争・紛争）
QUERIES = {
    "global_conflict": {
        "label": "世界の戦争・紛争",
        "ja": "戦争 OR 紛争 OR 軍事衝突 OR 停戦",
        "en": "war OR armed conflict OR airstrike OR ceasefire",
    },
    "global_resources": {
        "label": "世界の資源・供給網",
        "ja": "原油 OR LNG OR レアアース OR 銅 OR ウラン OR 穀物",
        "en": "crude oil OR LNG OR rare earths OR copper OR uranium supply",
    },
    "c1": {"label": "ウクライナ東部・南部", "ja": "ウクライナ 戦況 OR 穀物 OR エネルギー", "en": "Ukraine war grain OR energy"},
    "c2": {"label": "中東・レバント周辺", "ja": "中東 紛争 OR 原油 OR LNG", "en": "Middle East conflict oil OR LNG"},
    "c3": {"label": "サヘル地域（マリ・ニジェール等）", "ja": "ニジェール OR マリ ウラン OR 紛争", "en": "Sahel OR Niger uranium OR conflict"},
    "c4": {"label": "コンゴ民主共和国東部", "ja": "コンゴ 紛争 OR コバルト", "en": "DRC Congo conflict OR cobalt"},
    "c5": {"label": "台湾海峡", "ja": "台湾海峡 軍事 OR 半導体", "en": "Taiwan Strait military OR semiconductor"},
    "k1": {"label": "ホルムズ海峡", "ja": "ホルムズ海峡 原油 OR LNG OR 緊張", "en": "Strait of Hormuz oil OR military"},
    "k2": {"label": "バブ・エル・マンデブ海峡（紅海）", "ja": "紅海 攻撃 OR 海運 OR 原油", "en": "Red Sea shipping OR Houthi"},
    "k3": {"label": "マラッカ海峡", "ja": "マラッカ海峡 原油 OR 海上輸送", "en": "Malacca Strait shipping OR oil"},
    "k4": {"label": "パナマ運河", "ja": "パナマ運河 通航 OR LNG OR 穀物", "en": "Panama Canal shipping OR LNG"},
    "k5": {"label": "ボスポラス海峡", "ja": "黒海 OR ボスポラス海峡 小麦 OR 原油", "en": "Black Sea grain OR oil"},
    "m1": {"label": "チリ北部・アタカマ", "ja": "チリ 銅 OR リチウム", "en": "Chile copper OR lithium"},
    "m3": {"label": "中国・内モンゴル", "ja": "中国 レアアース 輸出 OR 規制", "en": "China rare earth export"},
    "e4": {"label": "カザフスタン", "ja": "カザフスタン ウラン OR 原油", "en": "Kazakhstan uranium OR oil"},
}


def translate_to_ja(texts: list[str]) -> list[str]:
    """GEMINI_API_KEY が設定されている場合のみ一括和訳する"""
    if not GEMINI_API_KEY or not texts:
        return texts
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    prompt = (
        "以下のニュース見出し配列を、意味を正確に保ったまま簡潔な日本語に翻訳し、"
        "同じ要素数のJSON文字列配列のみを返してください。固有名詞・兵器名・機関名は正確に表記してください。\n\n"
        + json.dumps(texts, ensure_ascii=False)
    )
    try:
        res = requests.post(
            url,
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=30,
        )
        res.raise_for_status()
        raw = res.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        translated = json.loads(raw)
        if isinstance(translated, list) and len(translated) == len(texts):
            return translated
    except Exception as e:
        print(f"[warn] translation skipped: {e}")
    return texts


def fetch_google_rss(query: str, lang: str = "ja", limit: int = 5) -> list[dict]:
    hl, gl, ceid = ("ja", "JP", "JP:ja") if lang == "ja" else ("en-US", "US", "US:en")
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl={hl}&gl={gl}&ceid={ceid}"
    feed = feedparser.parse(url)
    items = []
    for entry in feed.entries[:limit]:
        raw_title = getattr(entry, "title", "").strip()
        parts = raw_title.rsplit(" - ", 1)
        title = parts[0] if len(parts) == 2 else raw_title
        source = getattr(getattr(entry, "source", None), "title", None) or (parts[1] if len(parts) == 2 else "Google News")
        items.append({
            "title_original": title,
            "title_ja": title if lang == "ja" else "",
            "source_name": source,
            "source_url": getattr(entry, "link", ""),
            "published_at": getattr(entry, "published", ""),
            "lang": lang,
        })
    return items


def fetch_gdelt_conflict(query_en: str, limit: int = 5) -> list[dict]:
    """GDELT DOC 2.0 API（レート制限対策で5秒間隔を推奨）"""
    url = (
        "https://api.gdeltproject.org/api/v2/doc/doc"
        f"?query={urllib.parse.quote(query_en)}&mode=ArtList&maxrecords={limit}&format=json&timespan=1d"
    )
    try:
        res = requests.get(url, timeout=15)
        if res.status_code != 200:
            return []
        articles = res.json().get("articles", [])
        return [
            {
                "title_original": a.get("title", "").strip(),
                "title_ja": "",
                "source_name": a.get("domain", "GDELT"),
                "source_url": a.get("url", ""),
                "published_at": a.get("seendate", ""),
                "lang": a.get("language", "en"),
            }
            for a in articles if a.get("url")
        ]
    except Exception as e:
        print(f"[warn] GDELT error: {e}")
        return []


def main():
    os.makedirs("data", exist_ok=True)
    result = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "sources_used": [
            "Google News RSS (JA/EN)",
            "GDELT DOC 2.0 API (ArtList)",
        ],
        "feeds": {},
    }

    for node_id, cfg in QUERIES.items():
        articles = []
        articles.extend(fetch_google_rss(cfg["ja"], lang="ja", limit=4))
        en_items = fetch_google_rss(cfg["en"], lang="en", limit=3)
def _fallback_translate_google(texts: list[str]) -> list[str]:
    """APIキー無し/失敗時のフォールバック和訳（1件ずつ安全に試行）"""
    out = []
    for t in texts:
        if not t:
            out.append(t)
            continue
        try:
            r = requests.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "auto", "tl": "ja", "dt": "t", "q": t},
                timeout=10,
            )
            r.raise_for_status()
            data = r.json()
            ja = "".join(seg[0] for seg in data[0] if seg and seg[0])
            out.append(ja or t)
        except Exception:
            out.append(t)
        time.sleep(0.15)
    return out


def translate_to_ja(texts: list[str]) -> list[str]:
    """GEMINI_API_KEY優先で一括和訳し、失敗時はフォールバック和訳"""
    if not texts:
        return texts
    if GEMINI_API_KEY:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
        prompt = (
            "以下のニュース見出し配列を、意味を正確に保ったまま簡潔な日本語に翻訳し、"
            "同じ要素数のJSON文字列配列のみを返してください。固有名詞・兵器名・機関名は正確に表記してください。\n\n"
            + json.dumps(texts, ensure_ascii=False)
        )
        try:
            res = requests.post(
                url,
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=30,
            )
            res.raise_for_status()
            raw = res.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            translated = json.loads(raw)
            if isinstance(translated, list) and len(translated) == len(texts):
                return translated
        except Exception as e:
            print(f"[warn] Gemini translation fallback: {e}")
    return _fallback_translate_google(texts)
        if node_id == "global_conflict":
            en_items.extend(fetch_gdelt_conflict(cfg["en"], limit=4))
            time.sleep(5)  # GDELT DOC 2.0 APIの1リクエスト/5秒制限に配慮

        # 英語記事を一括和訳
  
    """GEMINI_API_KEY優先で一括和訳し、失敗時はフォールバック和訳"""
    if not texts:
        return texts
    if GEMINI_API_KEY:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
        prompt = (
            "以下のニュース見出し配列を、意味を正確に保ったまま簡潔な日本語に翻訳し、"
            "同じ要素数のJSON文字列配列のみを返してください。固有名詞・兵器名・機関名は正確に表記してください。\n\n"
            + json.dumps(texts, ensure_ascii=False)
        )
        try:
            res = requests.post(
                url,
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=30,
            )
            res.raise_for_status()
            raw = res.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            translated = json.loads(raw)
            if isinstance(translated, list) and len(translated) == len(texts):
                return translated
        except Exception as e:
            print(f"[warn] Gemini translation fallback: {e}")
    return _fallback_translate_google(texts)    
    """GEMINI_API_KEY優先で一括和訳し、失敗時はフォールバック和訳"""
    if not texts:
        return texts
    if GEMINI_API_KEY:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
        prompt = (
            "以下のニュース見出し配列を、意味を正確に保ったまま簡潔な日本語に翻訳し、"
            "同じ要素数のJSON文字列配列のみを返してください。固有名詞・兵器名・機関名は正確に表記してください。\n\n"
            + json.dumps(texts, ensure_ascii=False)
        )
        try:
            res = requests.post(
                url,
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=30,
            )
            res.raise_for_status()
            raw = res.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            translated = json.loads(raw)
            if isinstance(translated, list) and len(translated) == len(texts):
                return translated
        except Exception as e:
            print(f"[warn] Gemini translation fallback: {e}")
    return _fallback_translate_google(texts)
        articles.extend(en_items)
        # URL重複排除
        seen = set()
        deduped = []
        for a in articles:
            u = a["source_url"]
            if u and u not in seen:
                seen.add(u)
                deduped.append(a)

        result["feeds"][node_id] = {
            "label": cfg["label"],
            "items": deduped,
        }

    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"Saved {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
