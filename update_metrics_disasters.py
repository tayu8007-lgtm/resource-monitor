import csv
import io
import json
import os
from datetime import datetime, timezone
import requests

OUTPUT_PATH = "data/alerts_metrics.json"

# 必要に応じて FRED のシリーズIDを調整（例: DCOILWTICO=WTI, GOLDAMGBD228NLBM=金 等は要確認）
FRED_SERIES = [
    {"label": "WTI原油", "series_id": "DCOILWTICO", "unit": "USD/bbl", "source": "FRED/EIA"},
    {"label": "ブレント原油", "series_id": "DCOILBRENTEU", "unit": "USD/bbl", "source": "FRED/EIA"},
]


def fetch_fred_latest(series_id: str):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    try:
        r = requests.get(url, timeout=20)
        r.raise_for_status()
        reader = csv.reader(io.StringIO(r.text))
        header = next(reader, None)
        if not header:
            return None
        rows = [row for row in reader if len(row) >= 2 and row[1] not in ("", ".", "NaN")]
        if not rows:
            return None
        date_str, val_str = rows[-1][0], rows[-1][1]
        return {"value": val_str, "as_of": date_str}
    except Exception as e:
        print(f"[warn] FRED {series_id} failed: {e}")
        return None


def fetch_usgs_earthquakes(min_mag: float = 6.0, limit: int = 8):
    url = "https://earthquake.usgs.gov/fdsnws/event/1/query"
    params = {"format": "geojson", "starttime": "2026-12-01", "minmagnitude": min_mag, "limit": limit}
    try:
        r = requests.get(url, params=params, timeout=20)
        r.raise_for_status()
        feats = r.json().get("features", [])
        out = []
        for f in feats:
            props = f.get("properties", {})
            geom = f.get("geometry", {}).get("coordinates", [])
            if len(geom) < 2:
                continue
            lon, lat = geom[0], geom[1]
            mag = props.get("mag")
            place = props.get("place") or "不明"
            ts_ms = props.get("time")
            as_of = ""
            if isinstance(ts_ms, (int, float)):
                as_of = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            out.append({
                "id": f"usgs-{f.get('id', '')}",
                "node_id": "",
                "kind": f"地震 M{mag}",
                "severity": "HIGH" if (mag or 0) >= 7.0 else "WATCH",
                "lat": lat,
                "lon": lon,
                "region": place,
                "summary": f"USGS検知（{as_of}）。津波・港湾・インフラ影響を確認。",
                "impact": "沿岸港湾・海底ケーブル・発電網",
                "source_title": "USGS Earthquake API",
                "source_url": props.get("url") or "https://earthquake.usgs.gov/",
            })
        return out
    except Exception as e:
        print(f"[warn] USGS failed: {e}")
        return []


def main():
    os.makedirs("data", exist_ok=True)
    existing = {}
    if os.path.exists(OUTPUT_PATH):
        with open(OUTPUT_PATH, "r", encoding="utf-8") as f:
            existing = json.load(f)

    metrics_by_label = {m["label"]: m for m in existing.get("metrics", []) if "label" in m}
    for cfg in FRED_SERIES:
        latest = fetch_fred_latest(cfg["series_id"])
        if latest:
            metrics_by_label[cfg["label"]] = {
                "label": cfg["label"],
                "value": latest["value"],
                "unit": cfg["unit"],
                "as_of": latest["as_of"],
                "source": cfg["source"],
                "url": f"https://fred.stlouisfed.org/series/{cfg['series_id']}",
            }

    usgs_disasters = fetch_usgs_earthquakes(min_mag=6.0, limit=8)
    manual_disasters = [
        d for d in existing.get("disasters", [])
        if not str(d.get("id", "")).startswith("usgs-")
    ]

    result = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "verified_date": existing.get("verified_date", "2026-12"),
        "policy": existing.get("policy", "一次/準一次APIと手動キュレーションの併用。"),
        "metrics": list(metrics_by_label.values()),
        "disasters": usgs_disasters + manual_disasters,
        "alerts": existing.get("alerts", []),
    }

    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"Updated {OUTPUT_PATH} (disasters={len(result['disasters'])})")


if __name__ == "__main__":
    main()
