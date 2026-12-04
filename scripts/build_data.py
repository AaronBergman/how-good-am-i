"""Fetch the Artificial Analysis LLM benchmark data and write data/benchmarks.json.

Run by the daily GitHub Action (and runnable locally): `python scripts/build_data.py`.
Needs an Artificial Analysis API key in AA_API_KEY (or ARTIFICIAL_ANALYSIS_API_KEY /
ARTIFICIAL_ANALYTICS_API_KEY). Free keys: https://artificialanalysis.ai/ (Insights Platform).

Uses the documented V2 API (/api/v2/language/models/free for free keys, automatically upgrading
to /api/v2/language/models for Pro/Commercial keys) with pagination. Only stable, benchmark-like
fields are kept (no prices or speeds), so the file only changes when AA adds a model or
re-scores one. All models are kept so any model can be matched.
"""

import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

FREE_API_URL = "https://artificialanalysis.ai/api/v2/language/models/free"
PRO_API_URL = "https://artificialanalysis.ai/api/v2/language/models"
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "benchmarks.json"
KEY_ENV_VARS = ["AA_API_KEY", "ARTIFICIAL_ANALYSIS_API_KEY", "ARTIFICIAL_ANALYTICS_API_KEY"]
TIMEOUT_S = 60
MAX_PAGES = 50


def api_key():
    for name in KEY_ENV_VARS:
        if os.environ.get(name):
            return os.environ[name]
    sys.exit(f"No Artificial Analysis API key found (set one of: {', '.join(KEY_ENV_VARS)})")


def slugify(text):
    if not text:
        return None
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-") or None


def fetch_page(base_url, key, page):
    url = base_url if page == 1 else f"{base_url}?page={page}"
    req = urllib.request.Request(url, headers={"x-api-key": key, "User-Agent": "how-good-am-i/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.load(r)


def fetch_all(base_url, key, first_payload=None):
    rows = []
    seen = set()
    ii_version = None
    for page in range(1, MAX_PAGES + 1):
        payload = first_payload if (page == 1 and first_payload is not None) else fetch_page(base_url, key, page)
        if ii_version is None and payload.get("intelligence_index_version") is not None:
            ii_version = payload.get("intelligence_index_version")
        data = payload.get("data")
        if not isinstance(data, list):
            sys.exit(f"Unexpected API response on page {page} (data is not a list); not overwriting")
        for m in data:
            slug = m.get("slug")
            if slug and slug not in seen:
                seen.add(slug)
                rows.append(m)
        pag = payload.get("pagination") or {}
        if not pag.get("has_more"):
            break
    else:
        sys.exit(f"Exceeded MAX_PAGES ({MAX_PAGES}) fetching {base_url}; aborting")
    return rows, ii_version


def fetch():
    key = api_key()
    # /free accepts any valid key and reports the key's actual tier in the response body.
    first = fetch_page(FREE_API_URL, key, 1)
    tier = (first.get("tier") or "free").lower()
    if tier in ("pro", "commercial") and not os.environ.get("AA_FORCE_FREE"):
        base_url = PRO_API_URL
        rows, ii_version = fetch_all(base_url, key)
    else:
        base_url = FREE_API_URL
        rows, ii_version = fetch_all(base_url, key, first_payload=first)
    if len(rows) < 50:
        sys.exit(f"Unexpected API response (data has {len(rows)} rows); not overwriting")
    endpoint = base_url.replace("https://artificialanalysis.ai", "")
    return rows, endpoint, tier, ii_version


def compact(m):
    ev = {k: round(v, 4) for k, v in (m.get("evaluations") or {}).items() if isinstance(v, (int, float))}
    creator = m.get("model_creator") or {}
    return {
        "id": m.get("id"),
        "slug": m.get("slug"),
        "name": m.get("name"),
        "creator": creator.get("name"),
        "creator_slug": creator.get("slug") or slugify(creator.get("name")),
        "released": m.get("release_date"),
        "ev": ev,
    }


def main():
    raw, endpoint, tier, ii_version = fetch()
    models = [compact(m) for m in raw if m.get("slug") and m.get("name")]
    models.sort(key=lambda m: (m["creator_slug"] or "", m["released"] or "", m["slug"]))
    new_body = {
        "source": f"Artificial Analysis (https://artificialanalysis.ai/), {tier} API {endpoint}",
        "attribution": "Benchmark data from Artificial Analysis, https://artificialanalysis.ai/",
        "n_models": len(models),
        "models": models,
    }
    if ii_version is not None:
        new_body["intelligence_index_version"] = ii_version
    # Keep fetched_at stable when nothing changed, so the daily Action only commits real changes.
    if OUT_PATH.exists():
        old = json.loads(OUT_PATH.read_text())
        if {k: v for k, v in old.items() if k != "fetched_at"} == new_body:
            print(f"No change ({len(models)} models); leaving {OUT_PATH.name} untouched")
            return
    out = {"fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **new_body}
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False))
    tmp.replace(OUT_PATH)
    print(f"Wrote {len(models)} models (tier={tier}, II v{ii_version}) to {OUT_PATH} ({OUT_PATH.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
