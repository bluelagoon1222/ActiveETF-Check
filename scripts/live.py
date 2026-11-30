#!/usr/bin/env python3
"""
Active ETF CHECK - intraday price refresher.

One call to Naver's ETF list (finance.naver.com/api/sise/etfItemList.nhn) gives price, NAV, change and AUM for every
listed ETF. This script keeps only the ETFs already in data/latest.json (and their benchmark proxy ETFs) and writes a
small data/live.json that the page overlays on top of latest.json. Holdings, period returns and everything else still
come from the full collector (collect.py).

  python scripts/live.py            # one refresh
  python scripts/live.py --loop     # refresh every LIVE_INTERVAL_MIN minutes during KRX hours, until the
                                    # time budget (LIVE_BUDGET_MIN) or 15:45 KST, committing each change
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LATEST_PATH = os.path.join(ROOT, "data", "latest.json")
LIVE_PATH = os.path.join(ROOT, "data", "live.json")
KST = dt.timezone(dt.timedelta(hours=9))
URL = "https://finance.naver.com/api/sise/etfItemList.nhn"
HEADERS = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
           "Accept": "application/json, text/plain, */*", "Accept-Language": "ko-KR,ko;q=0.9",
           "Referer": "https://finance.naver.com/"}
OPEN = dt.time(8, 50)    # first refresh (pre-open quotes = previous close)
CLOSE = dt.time(15, 45)  # last refresh (closing auction settles 15:30)


def num(x):
    try:
        if x is None or x == "":
            return None
        return float(str(x).replace(",", ""))
    except ValueError:
        return None


def wanted_codes():
    try:
        with open(LATEST_PATH, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:  # noqa
        return None
    codes = set(d.get("etfs", {}))
    codes |= {e.get("bm_proxy") for e in d.get("etfs", {}).values() if e.get("bm_proxy")}
    return codes


def fetch():
    last = None
    for i in range(3):
        try:
            r = requests.get(URL, headers=HEADERS, timeout=25)
            r.raise_for_status()
            return r.json()["result"]["etfItemList"]
        except Exception as e:  # noqa
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError("Naver ETF list failed: %s" % last)


def refresh():
    codes = wanted_codes()
    items = {}
    for i in fetch():
        c = i.get("itemcode")
        if codes is not None and c not in codes:
            continue
        px, nav = num(i.get("nowVal")), num(i.get("nav"))
        chg = num(i.get("changeRate"))
        if chg is None:
            cv = num(i.get("changeVal"))
            if cv is not None and px:
                rf = str(i.get("risefall", ""))
                cv = -abs(cv) if rf in ("4", "5") else cv
                chg = round(cv / (px - cv) * 100, 2) if px - cv else None
        aum = num(i.get("marketSum"))
        items[c] = [px, nav, chg, aum * 1e8 if aum is not None else None]
    now = dt.datetime.now(KST)
    out = {"updated_at": now.strftime("%Y-%m-%d %H:%M KST"), "date": now.strftime("%Y%m%d"),
           "source": "네이버 금융 ETF 시세", "fields": ["close", "nav", "chg_pct", "aum"], "items": items}
    tmp = LIVE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, LIVE_PATH)
    print(now.strftime("%H:%M:%S"), "live prices:", len(items), flush=True)


def git(*a):
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)


def commit_push():
    git("add", "data/live.json")
    if git("diff", "--cached", "--quiet").returncode == 0:
        return
    git("commit", "-q", "-m", "live: " + dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"))
    for i in range(4):
        git("pull", "-q", "--rebase", "origin", "main")
        if git("push", "-q", "origin", "HEAD:main").returncode == 0:
            return
        time.sleep(5 * (i + 1))
    print("push failed", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", action="store_true")
    args = ap.parse_args()
    if not args.loop:
        refresh()
        return
    interval = int(os.environ.get("LIVE_INTERVAL_MIN", "10")) * 60
    deadline = time.time() + int(os.environ.get("LIVE_BUDGET_MIN", "340")) * 60
    while True:
        now = dt.datetime.now(KST)
        if now.weekday() >= 5 or now.time() > CLOSE:
            print("outside KRX hours, stop", now.strftime("%a %H:%M"))
            return
        if now.time() >= OPEN:
            try:
                refresh()
                commit_push()
            except Exception as e:  # noqa
                print("refresh failed:", e, file=sys.stderr)
        if time.time() + interval > deadline:
            print("time budget used, stop")
            return
        time.sleep(interval)


if __name__ == "__main__":
    main()
