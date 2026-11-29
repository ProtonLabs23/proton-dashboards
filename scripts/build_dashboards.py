"""Rebuild the passcode-protected Proton Labs client dashboards in d/ with fresh Meta numbers from Windsor.ai.

Added 2026-11-29. Runs on GitHub Actions every hour (.github/workflows/dashboards.yml).

Settings (nothing sensitive is ever written into this repo):
  WINDSOR_API_KEY  (Actions secret)   - Windsor.ai API key
  PROTON_CODES     (Actions secret)   - JSON: {"<slug>": "XXXX-XXXX", ...}  one passcode per brand
  PROTON_BRANDS    (Actions variable) - JSON: {"<slug>": {"name": "Raw & Rare", "file": "d/raw-and-rare-1a2b3c4d.html",
                                          "accounts": [{"id": "1014526917262044", "label": "Main account"}, ...],
                                          "cycle_start": "2026-11-11", "cycle_days": 60}, ...}
A brand can have any number of ad accounts; the headline numbers add them all up (2026-11-29).
"cycle_start" is the first day of any one billing cycle; the page works out the current cycle itself and
rolls over every "cycle_days" days. Leave it out and the billing timeline stays hidden for that brand.
Newsletter posts come from newsletter.json and are shown on every dashboard, newest first.
Each brand's data is encrypted with its passcode (AES-GCM, key from PBKDF2-SHA256), so the public site only
holds ciphertext. No numbers are printed to the logs.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
RANGES = {"7d": "Last 7 days", "30d": "Last 30 days", "mtd": "This month"}
FIELDS = ["date", "account_id", "spend", "action_values_omni_purchase", "actions_omni_purchase"]


def windsor(date_from: dt.date, date_to: dt.date, key: str) -> list[dict]:
    q = urllib.parse.urlencode({"api_key": key, "fields": ",".join(FIELDS),
                                "date_from": date_from.isoformat(), "date_to": date_to.isoformat()})
    with urllib.request.urlopen(f"https://connectors.windsor.ai/facebook?{q}", timeout=300) as r:
        body = json.loads(r.read().decode())
    if isinstance(body, dict) and "data" in body:
        return body["data"]
    raise RuntimeError("Unexpected response from Windsor (check WINDSOR_API_KEY)")


def paise(v) -> int:
    try:
        return int(round(float(v or 0) * 100))
    except (TypeError, ValueError):
        return 0


def bounds(key: str, today: dt.date) -> tuple[dt.date, dt.date]:
    if key == "30d":
        return today - dt.timedelta(days=29), today
    if key == "mtd":
        return today.replace(day=1), today
    return today - dt.timedelta(days=6), today


def totals(rows: list[dict]) -> dict:
    spend = sum(r["spend"] for r in rows)
    sales = sum(r["sales"] for r in rows)
    orders = sum(r["orders"] for r in rows)
    return {"spend": spend, "sales": sales, "orders": orders, "roas": round(sales / spend, 2) if spend else None}


def change(now, before):
    if now is None or not before:
        return None
    return round((now - before) / before * 100, 1)


def per_account(rows: list[dict], ids: list[str]) -> dict:
    """{account_id: {date: {spend, sales, orders}}} in paise, for this brand's accounts only."""
    out = {i: {} for i in ids}
    for r in rows:
        a = str(r.get("account_id"))
        if a not in out:
            continue
        d = dt.date.fromisoformat(str(r["date"])[:10])
        x = out[a].setdefault(d, {"spend": 0, "sales": 0, "orders": 0})
        x["spend"] += paise(r.get("spend"))
        x["sales"] += paise(r.get("action_values_omni_purchase"))
        x["orders"] += int(float(r.get("actions_omni_purchase") or 0))
    return out


def build(brand: dict, rows: list[dict], today: dt.date, since: dt.date, now: dt.datetime, news: list[dict]) -> dict:
    accounts = [{"id": str(a["id"]), "label": a.get("label") or f"Account {i + 1}"} for i, a in enumerate(brand["accounts"])]
    by = per_account(rows, [a["id"] for a in accounts])
    ranges = {}
    for key, label in RANGES.items():
        start, end = bounds(key, today)
        span = (end - start).days + 1
        pstart, pend = start - dt.timedelta(days=span), start - dt.timedelta(days=1)
        pick = lambda acct, a, b: [v for d, v in by[acct].items() if a <= d <= b]  # noqa: E731
        acct_rows, cur_all, prev_all = [], [], []
        for a in accounts:
            cur = pick(a["id"], start, end)
            cur_all += cur
            prev_all += pick(a["id"], pstart, pend)
            acct_rows.append({"label": a["label"], **totals(cur)})
        t = totals(cur_all)
        # "vs previous" only when the whole previous period is inside the data we were given (2026-11-29)
        p = totals(prev_all) if pstart >= since else None
        series, d = [], start
        while d <= end:
            day = totals([by[a["id"]][d] for a in accounts if d in by[a["id"]]])
            series.append({"day": d.isoformat(), "spend": day["spend"], "sales": day["sales"], "orders": day["orders"]})
            d += dt.timedelta(days=1)
        ranges[key] = {"label": label, "start": start.isoformat(), "end": end.isoformat(),
                       "kpis": {**t, "change": {k: (change(t[k], p[k]) if p else None) for k in ("spend", "sales", "orders", "roas")}},
                       "series": series, "accounts": acct_rows}
    billing = None
    if brand.get("cycle_start"):
        billing = {"start": str(brand["cycle_start"])[:10], "days": int(brand.get("cycle_days") or 60)}
    return {"brand": brand["name"], "accounts": [{"label": a["label"]} for a in accounts], "updated": now.isoformat(),
            "ranges": ranges, "billing": billing, "newsletter": news}


def encrypt(data: str, code: str) -> dict:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=250000).derive(code.encode())
    ct = AESGCM(key).encrypt(iv, data.encode(), None)
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return {"s": b(salt), "i": b(iv), "c": b(ct)}


def loose_json(raw: str) -> dict:
    """Read a pasted JSON object even if the first or last curly bracket was missed while copying (2026-11-29)."""
    raw = (raw or "").strip()
    if not raw:
        return {}
    if not raw.startswith("{"):
        raw = "{" + raw
    if not raw.endswith("}"):
        raw = raw.rstrip(",") + "}"
    return json.loads(raw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", help="local JSON file of Windsor rows (testing only; skips the Windsor call)")
    ap.add_argument("--preview", help="folder for unlocked preview pages (testing only; never publish these)")
    args = ap.parse_args()
    brands = json.loads(os.environ.get("PROTON_BRANDS", "{}") or "{}")
    codes = loose_json(os.environ.get("PROTON_CODES", ""))
    key = os.environ.get("WINDSOR_API_KEY", "").strip()
    if not brands or (not args.rows and not key) or (not args.preview and not codes):
        print("Missing WINDSOR_API_KEY, PROTON_CODES or PROTON_BRANDS")
        return 1
    now = dt.datetime.now(IST)
    today = now.date()
    # Windsor's trial serves the last 30 days only; a paid plan can widen this via WINDSOR_DAYS (60 gives
    # "vs previous" on every date range).
    days = int(os.environ.get("WINDSOR_DAYS", "30") or 30)
    since = today - dt.timedelta(days=days - 1)
    rows = json.load(open(args.rows, encoding="utf-8")) if args.rows else windsor(since, today, key)
    try:
        news = json.load(open(os.path.join(ROOT, "newsletter.json"), encoding="utf-8"))
        news = sorted([n for n in news if n.get("title")], key=lambda n: n.get("date", ""), reverse=True)[:6]
    except (OSError, ValueError):
        news = []
    tpl = open(os.path.join(ROOT, "scripts", "dash_template.html"), encoding="utf-8").read()
    built = 0
    for slug, b in brands.items():
        data = build(b, rows, today, since, now, news)
        if args.preview:
            enc, path = {"plain": data}, os.path.join(args.preview, slug + ".html")
        elif slug in codes:
            enc, path = encrypt(json.dumps(data, ensure_ascii=False), codes[slug]), os.path.join(ROOT, b["file"])
        else:
            print(f"{slug}: no passcode in PROTON_CODES, skipped")
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        html = tpl.replace("{{NAME}}", b["name"]).replace("{{SLUG}}", slug).replace("{{ENC}}", json.dumps(enc, ensure_ascii=False))
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        built += 1
        print(f"{slug}: updated")
    print(f"Done: {built}/{len(brands)} dashboards updated at {now:%d %b %H:%M} IST")
    return 0 if built else 1


if __name__ == "__main__":
    sys.exit(main())
