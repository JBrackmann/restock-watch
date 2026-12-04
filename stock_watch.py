#!/usr/bin/env python3
"""Restock watcher: pushes a phone alert via ntfy whenever a watched item is in stock.

Watches:
  - G.H. Bass Larson Weejuns penny loafer, Wine, 8.5 Wide
  - Uniqlo Wool Blend Short Coat, Black, size M

Runs every 10 minutes from cron on the PC and on GitHub Actions (repo JBrackmann/restock-watch),
so it keeps checking while the PC is off. While an item stays in stock it alerts again every
30 minutes. Before sending, it reads ntfy's recent messages so the two copies don't double up.

  stock_watch.py            normal run
  stock_watch.py --status   print current stock, never notify
  stock_watch.py --test     send a test push
"""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOPIC = (os.environ.get("NTFY_TOPIC") or (HERE / "topic.txt").read_text()).strip()
IN_CLOUD = os.environ.get("GITHUB_ACTIONS") == "true"
STATE_FILE = HERE / "state.json"
LOG_FILE = HERE / "log.txt"
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"
REALERT_MINUTES = 30       # while in stock, alert again this often
FAIL_ALERT_AFTER = 12      # PC copy only: ~2 hours of failed checks before warning once
BLOCK_PAUSE_HOURS = 3      # PC copy only: if a site blocks us (403/429), stop asking it for this long


def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def bass_wine_85w():
    d = fetch_json("https://www.ghbass.com/products/men-larson-weejuns-penny-loafer-wine.js")
    for v in d["variants"]:
        if v["title"].replace(" ", "") == "8.5/Wide":
            return bool(v["available"])
    raise ValueError("8.5 / Wide variant not found")


def uniqlo_coat_black_m():
    d = fetch_json(
        "https://www.uniqlo.com/us/api/commerce/v5/en/products/E486818-000/price-groups/00/l2s"
        "?withPrices=true&withStocks=true&httpFailure=true"
    )["result"]
    for l2 in d["l2s"]:
        if l2["color"]["displayCode"] == "09" and l2["size"]["displayCode"] == "004":
            st = d["stocks"][l2["l2Id"]]
            return st.get("statusCode") in ("IN_STOCK", "LOW_STOCK") or (st.get("quantity") or 0) > 0
    raise ValueError("Black / M variant not found")


ITEMS = {
    "bass_wine_85w": {
        "check": bass_wine_85w,
        "title": "Bass loafers back in stock",
        "message": "Larson Weejuns WINE 8.5 Wide is in stock. Tap to order.",
        "url": "https://www.ghbass.com/products/men-larson-weejuns-penny-loafer-wine",
    },
    "uniqlo_coat_black_m": {
        "check": uniqlo_coat_black_m,
        "title": "Uniqlo coat back in stock",
        "message": "Wool Blend Short Coat BLACK size M is in stock. Tap to order before it sells out.",
        "url": "https://www.uniqlo.com/us/en/products/E486818-000/00?colorDisplayCode=09&sizeDisplayCode=004",
    },
}


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M} {'[cloud] ' if IN_CLOUD else ''}{msg}"
    print(line)
    if IN_CLOUD:
        return
    lines = LOG_FILE.read_text().splitlines(keepends=True) if LOG_FILE.exists() else []
    LOG_FILE.write_text("".join((lines + [line + "\n"])[-1500:]))


def recently_sent(title, minutes):
    """True if ntfy already has a message with this title in the last `minutes`."""
    try:
        req = urllib.request.Request(f"https://ntfy.sh/{TOPIC}/json?poll=1&since={minutes}m", headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            for line in r.read().decode().splitlines():
                if line.strip() and json.loads(line).get("title") == title:
                    return True
    except Exception as e:
        log(f"couldn't read ntfy history ({e!r}); sending anyway")
    return False


def push(title, message, url=None, priority=5):
    body = {"topic": TOPIC, "title": title, "message": message, "priority": priority, "tags": ["shopping_bags"]}
    if url:
        body["click"] = url
    req = urllib.request.Request("https://ntfy.sh/", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": UA})
    urllib.request.urlopen(req, timeout=30).read()


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def main():
    if "--test" in sys.argv:
        where = "GitHub (runs even when your PC is off)" if IN_CLOUD else "your PC"
        push("Stock watcher test", f"Restock alerts from {where} are working. You'll get one every 30 minutes while an item is in stock.", priority=5)
        print("test push sent")
        return

    status_only = "--status" in sys.argv
    state = load_state()
    for key, item in ITEMS.items():
        s = state.setdefault(key, {})
        s.setdefault("fails", 0)
        s.setdefault("fail_alerted", False)
        paused_until = s.get("paused_until")
        if paused_until and not status_only and datetime.now() < datetime.fromisoformat(paused_until):
            continue  # the site blocked us recently; give it a rest so the block can expire
        try:
            in_stock = item["check"]()
            s["fails"], s["fail_alerted"] = 0, False
            s.pop("paused_until", None)
        except Exception as e:  # network hiccup, site change, or blocked request
            if isinstance(e, urllib.error.HTTPError) and e.code in (403, 429):
                if not IN_CLOUD and not status_only:
                    s["paused_until"] = (datetime.now() + timedelta(hours=BLOCK_PAUSE_HOURS)).isoformat(timespec="minutes")
                log(f"{key}: site is blocking checks from here (HTTP {e.code}); pausing {BLOCK_PAUSE_HOURS}h")
                continue
            s["fails"] += 1
            log(f"{key}: CHECK FAILED ({s['fails']}x): {e!r}")
            if not status_only and not IN_CLOUD and s["fails"] >= FAIL_ALERT_AFTER and not s["fail_alerted"]:
                push("Stock watcher problem", f"Can't check {key} for ~2 hours. The site may have changed; check it manually.", item["url"], priority=3)
                s["fail_alerted"] = True
            continue
        log(f"{key}: {'IN STOCK' if in_stock else 'sold out'}")
        if status_only or not in_stock:
            continue
        if recently_sent(item["title"], REALERT_MINUTES):
            log(f"{key}: alert already sent in the last {REALERT_MINUTES} min")
            continue
        push(item["title"], item["message"], item["url"])
        log(f"{key}: notified")

    if not status_only and not IN_CLOUD:
        STATE_FILE.write_text(json.dumps(state, indent=2))


if __name__ == "__main__":
    main()
